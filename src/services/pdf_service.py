# -*- coding: utf-8 -*-
"""
PDF 工具服務

提供 PDF 的頁數查詢、頁面擷取（分割模組用來寫出分譜）、分段旋轉、譜庫裡轉幾頁（turned_pdf）、縮圖與比較畫面的頁面算繪、看譜的一頁一頁畫（OpenedPdf），
以及壓縮服務用的 PDF 內容讀寫：能否開啟、無損壓縮、降解析度與壓縮檢查。

PyMuPDF 不能在多個執行緒同時使用，MuPDF 的警告（壓縮檢查會讀它）也是全程式共用一份，
所以用到 PyMuPDF 的函式都經過同一把鎖，一次只有一個在執行；在背景執行緒呼叫時要等前一個做完。
"""
import functools
import io
import math
import os
import re
import threading
from collections import Counter
from typing import Callable, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from PyPDF2 import PdfReader, PdfWriter

from core.constants import CompressionProblem
from core.paths import same_path
from core.score_page import (
    COVER_PAGE_WIDTH, HEAD_PAGE_WIDTH, HEAD_SEARCH, first_staff, has_music, head_top, line_depth,
)

POINTS_PER_INCH = 72
# 比較畫面算繪一頁的像素上限：A4 以 600 dpi 算繪約 3500 萬像素
RENDER_MAX_PIXELS = 40_000_000

_PYMUPDF_LOCK = threading.RLock()


def _exclusive(function):
    """讓用到 PyMuPDF 的函式在 _PYMUPDF_LOCK 之下執行，一次只有一個"""
    @functools.wraps(function)
    def locked(*args, **kwargs):
        """持 _PYMUPDF_LOCK 呼叫原函式"""
        with _PYMUPDF_LOCK:
            return function(*args, **kwargs)
    return locked


class PdfDefect(NamedTuple):
    """PDF 打不開或沒通過壓縮檢查的原因

    Attributes:
        problem: 原因種類
        detail: 補充說明（程式庫的錯誤訊息、頁碼或數值），沒有時為空字串
    """
    problem: CompressionProblem
    detail: str = ""


def get_page_count(pdf_path: str) -> int:
    """取得 PDF 檔案的總頁數

    Args:
        pdf_path: PDF 檔案路徑

    Returns:
        總頁數
    """
    reader = PdfReader(pdf_path)
    return len(reader.pages)


def extract_pages(
    pdf_path: str,
    page_indices: List[int],
    output_path: str,
) -> str:
    """從 PDF 擷取指定頁面（0-based）至新檔案

    Args:
        pdf_path: 來源 PDF 檔案路徑
        page_indices: 要擷取的頁面索引清單（從 0 開始）
        output_path: 輸出檔案路徑

    Returns:
        輸出檔案路徑
    """
    if same_path(output_path, pdf_path):
        raise ValueError(f"輸出路徑與來源相同，拒絕覆蓋來源：{pdf_path}")
    reader = PdfReader(pdf_path)
    writer = PdfWriter()
    total = len(reader.pages)
    for idx in page_indices:
        if 0 <= idx < total:
            writer.add_page(reader.pages[idx])
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


# 切出來的一份比照頁數該有的大多少才算不合理：各頁共用一份資源時，切一頁也帶著全部的影像
_BLOATED, _BLOATED_BYTES = 2, 65536
# 核對內容一樣時一英寸畫幾個像素
_CHECK_DPI = 72


class PageCutter:
    """把一份 PDF 切成好幾份：每一份看起來跟原本逐點相同，同樣的切法每次都一樣

    有的合併譜各頁共用一份資源，切一頁還是整份大小：這種的先把整份清一次，每一頁只留自己用到的，再從清好的切；清好的切出來
    跟原本畫起來不同時不用它。

    使用範例：
        cutter = PageCutter(content)
        first, second = cutter.cut((0, 1)), cutter.cut((2, 3, 4))
    """

    @_exclusive
    def __init__(self, content: bytes):
        """
        Args:
            content: PDF 的內容

        Raises:
            DefectivePdf: 打不開
        """
        import pymupdf
        self._content, self._clean = content, b""
        try:
            with pymupdf.open(stream=content, filetype="pdf") as doc:
                self._pages, self._is_shared = doc.page_count, _shares_images(doc)
        except Exception as e:
            raise _defective(e) from e

    @_exclusive
    def cut(self, page_indices: Sequence[int]) -> bytes:
        """切出幾頁

        Args:
            page_indices: 要哪幾頁（從 0 開始），依順序

        Returns:
            新的 PDF 的內容

        Raises:
            DefectivePdf: 切不出來，或沒有那幾頁
        """
        try:
            cut = b"" if self._is_shared else _selected(self._content, page_indices)
            fair = len(self._content) * len(page_indices) / self._pages * _BLOATED + _BLOATED_BYTES
            if cut and len(cut) <= fair:
                return cut
            if not self._clean:
                self._clean = _with_own_resources(self._content)
            smaller = _selected(self._clean, page_indices)
            if _looks_like(smaller, self._content, page_indices):
                return smaller
            return cut or _selected(self._content, page_indices)
        except Exception as e:
            raise _defective(e) from e


def _defective(error: Exception) -> "DefectivePdf":
    """打不開或切不出來的原因"""
    return DefectivePdf(PdfDefect(CompressionProblem.UNREADABLE, str(error)))


def _shares_images(doc) -> bool:
    """各頁的資源裡列著別頁的影像：每一頁列的加起來，比全部的影像大得多"""
    sizes: Dict[int, int] = {}
    listed = 0
    for number in range(doc.page_count):
        for image in doc.get_page_images(number):
            kind, length = doc.xref_get_key(image[0], "Length")
            sizes.setdefault(image[0], int(length) if kind == "int" else len(doc.xref_stream_raw(image[0]) or b""))
            listed += sizes[image[0]]
    return listed > sum(sizes.values()) * _BLOATED + _BLOATED_BYTES


def _selected(content: bytes, page_indices: Sequence[int]) -> bytes:
    """只留幾頁"""
    import pymupdf
    with pymupdf.open(stream=content, filetype="pdf") as doc:
        doc.select(list(page_indices))
        return doc.tobytes(garbage=4, no_new_id=True)


def _with_own_resources(content: bytes) -> bytes:
    """每一頁的資源只留它自己用到的"""
    import pymupdf
    with pymupdf.open(stream=content, filetype="pdf") as doc:
        for page in doc:
            page.clean_contents()
        return doc.tobytes(garbage=4, no_new_id=True)


def _looks_like(cut: bytes, content: bytes, page_indices: Sequence[int]) -> bool:
    """切出來的每一頁，畫起來跟原本的逐點相同"""
    import pymupdf
    with pymupdf.open(stream=cut, filetype="pdf") as new, pymupdf.open(stream=content, filetype="pdf") as old:
        return all(
            page.get_pixmap(dpi=_CHECK_DPI).samples == old[number].get_pixmap(dpi=_CHECK_DPI).samples
            for page, number in zip(new, page_indices)
        )


@_exclusive
def render_page_thumbnails(pdf_path: str, max_width: int = 160) -> List:
    """將 PDF 各頁面算繪為 PIL Image 縮圖

    Args:
        pdf_path: PDF 檔案路徑
        max_width: 縮圖最大寬度（像素）

    Returns:
        PIL Image 物件清單，每頁一張
    """
    try:
        import pymupdf
    except ImportError as err:
        raise ImportError(
            "缺少 PyMuPDF 套件。請執行 pip install PyMuPDF 安裝。",
        ) from err
    from PIL import Image

    doc = pymupdf.open(pdf_path)
    thumbnails = []
    for page in doc:
        scale = max_width / page.rect.width
        mat = pymupdf.Matrix(scale, scale)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        thumbnails.append(img)
    doc.close()
    return thumbnails


@_exclusive
def render_single_page(pdf_path: str, page_index: int, max_width: int = 600):
    """算繪單一頁面為較大的 PIL Image

    Args:
        pdf_path: PDF 檔案路徑
        page_index: 頁面索引（從 0 開始）
        max_width: 輸出最大寬度（像素）

    Returns:
        PIL Image 物件
    """
    try:
        import pymupdf
    except ImportError as err:
        raise ImportError(
            "缺少 PyMuPDF 套件。請執行 pip install PyMuPDF 安裝。",
        ) from err
    from PIL import Image

    doc = pymupdf.open(pdf_path)
    page = doc[page_index]
    scale = max_width / page.rect.width
    mat = pymupdf.Matrix(scale, scale)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    doc.close()
    return img


class RenderedPage(NamedTuple):
    """算繪出的一頁與整份的頁數

    Attributes:
        image: 頁面的 PIL Image
        page_count: 整份 PDF 的頁數
    """
    image: object
    page_count: int


@_exclusive
def render_page_gray(
    pdf_path: str, page_index: int, dpi: int, max_pixels: int = RENDER_MAX_PIXELS,
) -> RenderedPage:
    """以 dpi 把一頁算繪成灰階（比較畫面看指法小字用），像素數超過上限時等比縮小

    Args:
        pdf_path: PDF 檔案路徑
        page_index: 頁面索引（從 0 開始）
        dpi: 算繪的 dpi
        max_pixels: 像素數上限

    Returns:
        灰階（mode L）的頁面與整份的頁數
    """
    import pymupdf
    from PIL import Image
    with pymupdf.open(pdf_path) as doc:
        page = doc[page_index]
        scale = dpi / POINTS_PER_INCH
        pixels = page.rect.width * page.rect.height * scale * scale
        if pixels > max_pixels:
            scale *= math.sqrt(max_pixels / pixels)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY, alpha=False)
        image = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        return RenderedPage(image, doc.page_count)


class PdfProbe(NamedTuple):
    """PDF 打不打得開，與它的頁數

    Attributes:
        page_count: 頁數；打不開時為 0
        defect: 打不開的原因；打得開時為 None
    """
    page_count: int
    defect: Optional[PdfDefect] = None


@_exclusive
def probe_pdf(pdf_path: str) -> PdfProbe:
    """確認 PDF 能不能拿來壓縮：要密碼才打得開、或本身就壞到打不開時回報原因

    Args:
        pdf_path: PDF 檔案路徑

    Returns:
        頁數與打不開的原因
    """
    import pymupdf
    try:
        with pymupdf.open(pdf_path, filetype="pdf") as doc:
            if doc.needs_pass:
                return PdfProbe(0, PdfDefect(CompressionProblem.ENCRYPTED))
            if doc.page_count == 0:
                return PdfProbe(0, PdfDefect(CompressionProblem.UNREADABLE, "0 pages"))
            return PdfProbe(doc.page_count)
    except Exception as e:
        return PdfProbe(0, PdfDefect(CompressionProblem.UNREADABLE, str(e)))


class DrawnPart(NamedTuple):
    """畫好的一塊

    Attributes:
        width: 寬（像素）
        height: 高（像素）
        pixels: RGB，每色 8 位元，由左到右、由上到下，列與列之間不留空
    """
    width: int
    height: int
    pixels: bytes


class DefectivePdf(Exception):
    """PDF 打不開；defect 是原因"""

    def __init__(self, defect: PdfDefect):
        """
        Args:
            defect: 打不開的原因
        """
        super().__init__(defect.detail or defect.problem.value)
        self.defect = defect


class OpenedPdf:
    """打開著的一份譜，看譜時一頁一頁畫

    整份先讀進記憶體，檔案不佔著（Windows 上開著的檔換不掉也刪不掉）。打開著接著畫，掃描的影像不必每次重新解開，
    同一頁再畫一次快十倍。
    """

    @_exclusive
    def __init__(self, pdf_path: str):
        """
        Args:
            pdf_path: PDF 檔案路徑

        Raises:
            OSError: 檔案讀不到
            DefectivePdf: 要密碼，或壞到打不開
        """
        import pymupdf
        with open(pdf_path, "rb") as f:
            content = f.read()
        try:
            self._doc = pymupdf.open(stream=content, filetype="pdf")
            needs_password, empty = self._doc.needs_pass, not self._doc.page_count
        except Exception as e:
            raise DefectivePdf(PdfDefect(CompressionProblem.UNREADABLE, str(e))) from e
        if needs_password or empty:
            self._doc.close()
            raise DefectivePdf(
                PdfDefect(CompressionProblem.ENCRYPTED) if needs_password else PdfDefect(CompressionProblem.UNREADABLE, "0 pages"),
            )
        self._staffs: Dict[int, Optional[float]] = {}  # 看過的頁第一行五線譜在哪裡（點）

    @_exclusive
    def close(self) -> None:
        """不看了，放掉記憶體"""
        self._doc.close()

    @_exclusive
    def sizes(self) -> List[Tuple[float, float]]:
        """每一頁的寬與高（點）"""
        return [(page.rect.width, page.rect.height) for page in self._doc]

    @_exclusive
    def has_music(self, page_index: int) -> bool:
        """這一頁有沒有樂譜，不是封面

        Args:
            page_index: 頁面索引（從 0 開始）
        """
        import pymupdf
        page = self._doc[page_index]
        scale = COVER_PAGE_WIDTH / page.rect.width
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY, alpha=False)
        return has_music(pix.samples, pix.width)

    @_exclusive
    def draw(self, page_index: int, wide: int, part: Optional[Tuple[int, int, int, int]] = None) -> DrawnPart:
        """把一頁畫成剛好 wide 個像素寬，縮得小時把淡的線加深（core/score_page.py 的 line_depth）

        Args:
            page_index: 頁面索引（從 0 開始）
            wide: 整頁畫成幾個像素寬
            part: 只畫哪一塊：左、上、寬、高（像素）；整頁時為 None
        """
        import pymupdf
        page = self._doc[page_index]
        scale = wide / page.rect.width
        clip = None
        if part is not None:
            left, top, width, height = part
            clip = pymupdf.Rect(left / scale, top / scale, (left + width) / scale, (top + height) / scale)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB, clip=clip, alpha=False)
        depth = line_depth(scale)
        if depth > 1:
            pix.gamma_with(depth)
        return DrawnPart(pix.width, pix.height, pix.samples)

    @_exclusive
    def draw_head(self, page_index: int, wide: int, tall: int) -> DrawnPart:
        """只畫一頁的頁首：第一行五線譜與它上面的聲部名稱（core/score_page.py 的 head_top）；頁面不夠高的下面留白

        Args:
            page_index: 頁面索引（從 0 開始）
            wide: 畫成幾個像素寬
            tall: 幾個像素高
        """
        import pymupdf
        page = self._doc[page_index]
        if page_index not in self._staffs:
            zoom = HEAD_PAGE_WIDTH / page.rect.width
            pix = page.get_pixmap(
                matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY, alpha=False,
                clip=pymupdf.Rect(0, 0, page.rect.width, page.rect.height * HEAD_SEARCH),
            )
            staff = first_staff(pix.samples, pix.width)
            self._staffs[page_index] = None if staff is None else staff / zoom
        scale = wide / page.rect.width
        top = round(head_top(self._staffs[page_index], page.rect.height, tall / scale) * scale)
        drawn = self.draw(page_index, wide, (0, top, wide, tall))
        lacking = drawn.width * tall - drawn.width * drawn.height
        return drawn if lacking <= 0 else DrawnPart(drawn.width, tall, drawn.pixels + b"\xff" * (3 * lacking))


@_exclusive
def save_lossless(pdf_path: str, output_path: str) -> None:
    """無損壓縮：清掉沒用到的物件、壓縮沒有壓過的串流、物件收進 object stream，另存到 output_path

    不傳 compression_effort（傳 1 或 True 時幾乎不壓），不用 clean、linear。

    Args:
        pdf_path: 來源 PDF 檔案路徑（不改動）
        output_path: 輸出檔案路徑，不能是來源
    """
    import pymupdf
    _refuse_source(pdf_path, output_path)
    with pymupdf.open(pdf_path) as doc:
        doc.save(output_path, garbage=3, deflate=True, use_objstms=1)


@_exclusive
def save_downsampled(
    pdf_path: str, output_path: str, dpi: int, jpeg_quality: int, on_page: Optional[Callable[[int], None]] = None,
) -> None:
    """把 8-bit 影像降到 dpi（以 Lanczos 重取樣、存成 JPEG），另存到 output_path

    1-bit、ImageMask 與帶 SMask 的影像不動；有效 dpi 已不高於目標的影像不重新編碼。
    有效 dpi 以影像在各頁放得最大的那一處計算。不用 Document.rewrite_images（PyMuPDF #5164、#4896）。

    Args:
        pdf_path: 來源 PDF 檔案路徑（不改動）
        output_path: 輸出檔案路徑，不能是來源
        dpi: 目標 dpi
        jpeg_quality: JPEG 品質（1 到 95）
        on_page: 每處理完一頁呼叫一次，參數為已處理的頁數；它拋出的例外會中止處理、不寫出輸出
    """
    import pymupdf
    _refuse_source(pdf_path, output_path)
    with pymupdf.open(pdf_path) as doc:
        placements = _largest_placements(doc)
        done = set()
        for index, page in enumerate(doc):
            for xref in _page_image_xrefs(page):
                if xref in done or xref not in placements:
                    continue
                done.add(xref)
                jpeg = _downsampled_jpeg(doc, xref, placements[xref], dpi, jpeg_quality)
                if jpeg is not None:
                    _replace_image(page, xref, jpeg)
            if on_page:
                on_page(index + 1)
        doc.save(output_path, garbage=4, deflate=True, use_objstms=1)


def _replace_image(page, xref: int, jpeg: bytes) -> None:
    """把 xref 的影像換成 jpeg，頁面上不留第二個名稱

    Page.replace_image 先把新影像以另一個名稱插進頁面，再複製到 xref，那個名稱留在頁面資源裡。
    存檔時能否靠 garbage=4 把它併回 xref 要看 MuPDF 的版本（PyMuPDF 2.0 不會，輸出檔就多存一份影像），
    所以換完就把它從頁面資源拿掉，讓存檔時當成沒用到的物件清掉。

    Args:
        page: xref 第一次出現的頁面
        xref: 要換掉的影像
        jpeg: 新影像的 JPEG 位元組
    """
    before = set(_page_image_xrefs(page))
    page.replace_image(xref, stream=jpeg)
    for img in page.get_images(full=True):
        if img[0] not in before:
            page.parent.xref_set_key(page.xref, f"Resources/XObject/{img[7]}", "null")


def _page_image_xrefs(page) -> List[int]:
    """頁面用到的影像 xref（不含 SMask）"""
    return [img[0] for img in page.get_images(full=True)]


def _largest_placements(doc) -> dict:
    """各張可以降解析度的 8-bit 影像，在所有頁面中放得最大處的長邊（點）

    Returns:
        {xref: 長邊點數}；1-bit、ImageMask、帶 SMask 與沒有放在頁面上的影像不列入
    """
    placements = {}
    for page in doc:
        for img in page.get_images(full=True):
            xref, smask, bpc = img[0], img[1], img[4]
            if bpc != 8 or smask or doc.xref_get_key(xref, "ImageMask")[1] == "true":
                continue
            for rect in page.get_image_rects(xref):
                side = max(rect.width, rect.height)
                if side > placements.get(xref, 0):
                    placements[xref] = side
    return placements


def _downsampled_jpeg(doc, xref: int, placed_points: float, dpi: int, jpeg_quality: int) -> Optional[bytes]:
    """把一張影像降到 dpi 後編成 JPEG

    Args:
        doc: PDF 文件
        xref: 影像 xref
        placed_points: 影像放在頁面上的長邊（點）
        dpi: 目標 dpi
        jpeg_quality: JPEG 品質

    Returns:
        JPEG 位元組；有效 dpi 已不高於目標、或色彩空間無法處理時為 None
    """
    import pymupdf
    from PIL import Image
    pix = pymupdf.Pixmap(doc, xref)
    longest = max(pix.width, pix.height)
    target_longest = round(placed_points / POINTS_PER_INCH * dpi)
    if target_longest <= 0 or longest <= target_longest:
        return None
    if pix.alpha:
        return None
    if pix.n == 4:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    mode = {1: "L", 3: "RGB"}.get(pix.n)
    if mode is None:
        return None
    image = Image.frombytes(mode, (pix.width, pix.height), pix.samples)
    scale = target_longest / longest
    size = (max(1, round(pix.width * scale)), max(1, round(pix.height * scale)))
    buffer = io.BytesIO()
    image.resize(size, Image.LANCZOS).save(buffer, "JPEG", quality=jpeg_quality)
    return buffer.getvalue()


@_exclusive
def check_compressed(
    original_path: str, compressed_path: str, psnr_threshold: float, render_dpi: int,
    on_page: Optional[Callable[[int], None]] = None,
) -> Optional[PdfDefect]:
    """檢查壓縮檔有沒有壞：結構、影像通道、畫面三層依序檢查，回報第一個沒通過的

    1. 結構：開得起來、不需修復、頁數與原檔相同、逐頁算繪不出錯、MuPDF 沒有警告
    2. 影像通道：每張 /DCTDecode 影像的 JPEG 通道數與 /ColorSpace 宣告的一致
    3. 畫面：與原檔各以 render_dpi 算繪，每頁的 PSNR 都不低於門檻

    Args:
        original_path: 原檔路徑
        compressed_path: 壓縮檔路徑
        psnr_threshold: PSNR 門檻（dB）
        render_dpi: 比較畫面時算繪的 dpi
        on_page: 每比對完一頁呼叫一次，參數為已比對的頁數；它拋出的例外會中止檢查並往外拋

    Returns:
        第一個沒通過的原因；全部通過時為 None
    """
    import pymupdf
    pymupdf.TOOLS.mupdf_warnings(reset=True)
    try:
        doc = pymupdf.open(compressed_path, filetype="pdf")
    except Exception as e:
        return PdfDefect(CompressionProblem.OUTPUT_UNREADABLE, str(e))
    with doc, pymupdf.open(original_path) as original:
        if doc.is_repaired:
            return PdfDefect(CompressionProblem.REPAIRED)
        if doc.page_count != original.page_count:
            return PdfDefect(CompressionProblem.PAGE_COUNT, f"{original.page_count} → {doc.page_count}")
        worst = None
        for index in range(doc.page_count):
            try:
                compressed_image = _render_rgb(doc[index], render_dpi)
            except Exception as e:
                return PdfDefect(CompressionProblem.RENDER_ERROR, f"{index + 1}: {e}")
            warnings = pymupdf.TOOLS.mupdf_warnings(reset=True)
            if warnings:
                return PdfDefect(CompressionProblem.WARNINGS, f"{index + 1}: {warnings}")
            psnr = _psnr(_render_rgb(original[index], render_dpi), compressed_image)
            pymupdf.TOOLS.mupdf_warnings(reset=True)
            if worst is None or psnr < worst[1]:
                worst = (index + 1, psnr)
            if on_page:
                on_page(index + 1)
        mismatch = _jpeg_channel_mismatch(doc)
        if mismatch:
            return PdfDefect(CompressionProblem.CHANNELS, mismatch)
        if worst is not None and worst[1] < psnr_threshold:
            return PdfDefect(CompressionProblem.PSNR, f"{worst[0]}: {worst[1]:.1f} dB")
    return None


def _render_rgb(page, dpi: int):
    """以 dpi 把頁面算繪成 RGB 的 PIL Image"""
    import pymupdf
    from PIL import Image
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _psnr(reference, image) -> float:
    """兩張同尺寸 RGB 影像的 PSNR（dB）；尺寸不同時為 0，完全相同時為無限大"""
    from PIL import ImageChops, ImageStat
    if reference.size != image.size:
        return 0.0
    squares = ImageStat.Stat(ImageChops.difference(reference, image)).sum2
    mse = sum(squares) / (reference.width * reference.height * len(squares))
    return math.inf if mse == 0 else 10 * math.log10(255 ** 2 / mse)


# /ColorSpace 宣告的色版數；ICCBased 讀它的 /N，其他（Indexed、Separation 等）不檢查
_COLORSPACE_COMPONENTS = {
    "/DeviceGray": 1, "/CalGray": 1, "/DeviceRGB": 3, "/CalRGB": 3, "/Lab": 3, "/DeviceCMYK": 4,
}


def _jpeg_channel_mismatch(doc) -> str:
    """找出 JPEG 通道數與 /ColorSpace 宣告不一致的影像

    Returns:
        第一張不一致的影像說明（xref 與兩邊的通道數）；都一致時為空字串
    """
    from PIL import Image
    for xref in range(1, doc.xref_length()):
        try:
            if doc.xref_get_key(xref, "Subtype")[1] != "/Image" or doc.xref_get_key(xref, "Filter")[1] != "/DCTDecode":
                continue
        except Exception:
            continue
        declared = _declared_components(doc, xref)
        if declared is None:
            continue
        try:
            actual = len(Image.open(io.BytesIO(doc.xref_stream_raw(xref))).getbands())
        except Exception as e:
            return f"xref {xref}: {e}"
        if actual != declared:
            return f"xref {xref}: {declared} → {actual}"
    return ""


def _declared_components(doc, xref: int) -> Optional[int]:
    """影像 /ColorSpace 宣告的色版數；無法判定時為 None"""
    kind, value = doc.xref_get_key(xref, "ColorSpace")
    if kind == "xref":
        value = doc.xref_object(int(value.split()[0]), compressed=True)
    value = value.strip()
    if value in _COLORSPACE_COMPONENTS:
        return _COLORSPACE_COMPONENTS[value]
    icc = re.match(r"\[\s*/ICCBased\s+(\d+)\s+\d+\s+R", value)
    if icc:
        kind, n = doc.xref_get_key(int(icc.group(1)), "N")
        return int(n) if kind == "int" else None
    family = re.match(r"\[\s*(/\w+)", value)
    if family and family.group(1) in ("/CalGray", "/CalRGB", "/Lab"):
        return _COLORSPACE_COMPONENTS[family.group(1)]
    return None


def _refuse_source(pdf_path: str, output_path: str) -> None:
    """輸出路徑與來源相同時拒絕，來源不會被覆蓋"""
    if same_path(output_path, pdf_path):
        raise ValueError(f"輸出路徑與來源相同，拒絕覆蓋來源：{pdf_path}")


def rotate_pdf_sections(
    pdf_path: str,
    sections: List[Tuple[int, int, int]],
    output_path: str,
) -> str:
    """依區段旋轉 PDF 頁面

    Args:
        pdf_path: 來源 PDF 檔案路徑
        sections: 區段清單，每項為 (起始頁0based, 結束頁0based, 角度)
        output_path: 輸出檔案路徑

    Returns:
        輸出檔案路徑
    """
    reader = PdfReader(pdf_path)
    writer = PdfWriter()
    page_angles = {}
    for start, end, angle in sections:
        if angle == 0:
            continue
        for p in range(start, end + 1):
            page_angles[p] = angle
    for i, page in enumerate(reader.pages):
        if i in page_angles:
            page.rotate(page_angles[i])
        writer.add_page(page)
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with open(output_path, "wb") as f:
        writer.write(f)
    return output_path


@_exclusive
def turned_pdf(content: bytes, angles: Mapping[int, int]) -> bytes:
    """轉幾頁，其他的都不動：註記、圖層、書籤、裁切框與每一頁的大小跟原本一樣；一樣的轉法每次內容都一樣

    Args:
        content: PDF 的內容
        angles: 哪一頁（從 0 開始）再轉幾度，順時針；不列的不轉

    Returns:
        新的 PDF 的內容

    Raises:
        DefectivePdf: 打不開、轉不了，或沒有那一頁
    """
    import pymupdf
    kept = {"no_new_id": True, "encryption": pymupdf.PDF_ENCRYPT_KEEP, "garbage": 0}
    if b"/ObjStm" in content:  # 小物件原本收成一包的照樣收，不然會變大好幾倍；原本的那幾包不留
        kept.update(use_objstms=1, deflate=True, garbage=1)
    try:
        with pymupdf.open(stream=content, filetype="pdf") as doc:
            if _give_own_pages(doc, angles):
                content = doc.tobytes(**kept)
        with pymupdf.open(stream=content, filetype="pdf") as doc:
            for number, angle in angles.items():
                page = doc[number]
                page.set_rotation((page.rotation + angle) % 360)
            return doc.tobytes(**kept)
    except Exception as e:
        raise _defective(e) from e


def _give_own_pages(doc, numbers: Iterable[int]) -> bool:
    """同一個頁物件、或整組頁列了好幾次的（反覆的譜），numbers 那幾頁各換成自己的一份，改一頁才不會連別頁一起改。存好重開才讀得到

    Args:
        doc: 開好的 PDF
        numbers: 要改的是哪幾頁（從 0 開始）

    Returns:
        有沒有換；沒有這種頁時什麼都不動

    Raises:
        ValueError: 頁的排法讀不懂，分不出是哪一頁
    """
    pages = [doc.page_xref(number) for number in range(len(doc))]
    times = Counter(pages)
    shared = [number for number in numbers if times[pages[number]] > 1]
    if not shared:
        return False
    top = int(doc.xref_get_key(doc.pdf_catalog(), "Pages")[1].split()[0])
    listed = dict(_listed_under(doc, top))
    places = [place for place, kid in listed.items() if doc.xref_get_key(kid, "Kids")[0] == "null"]
    if [listed[place] for place in places] != pages:
        raise ValueError("unreadable page tree")
    times = Counter(listed.values())
    for number in shared:
        group = top
        for depth, at in enumerate(places[number], start=1):  # 從最上層往下，列了好幾次的那一組也換，裡面的才分得開
            place = places[number][:depth]
            if times[listed[place]] > 1:
                own, kids = doc.get_new_xref(), _kids(doc, group)
                doc.update_object(own, doc.xref_object(listed[place], compressed=True, ascii=True))
                kids[at] = listed[place] = own
                doc.xref_set_key(group, "Kids", f"[{' '.join(f'{kid} 0 R' for kid in kids)}]")
            group = listed[place]
    return True


def _listed_under(doc, group: int, place: Tuple[int, ...] = (), above: Tuple[int, ...] = ()) -> Iterator[Tuple[Tuple[int, ...], int]]:
    """一組頁底下的每一頁、每一組，依先後：（從最上層起，每一層是第幾個；是哪個物件）

    Args:
        doc: 開好的 PDF
        group: 哪一組
        place: 這一組在哪裡
        above: 外面的每一組；壞掉的檔可能繞回來，不再進去
    """
    for at, kid in enumerate(_kids(doc, group)):
        yield (*place, at), kid
        if kid not in (*above, group):
            yield from _listed_under(doc, kid, (*place, at), (*above, group))


def _kids(doc, group: int) -> List[int]:
    """一組頁直接列了哪幾個物件"""
    kind, value = doc.xref_get_key(group, "Kids")
    if kind == "xref":
        value = doc.xref_object(int(value.split()[0]), compressed=True)
    return [int(each) for each in re.findall(r"(\d+)\s+\d+\s+R", value)]
