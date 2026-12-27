# -*- coding: utf-8 -*-
"""
以 PyMuPDF 產生的合成 PDF，測壓縮服務與壓縮檢查

頁面是邊長 SIDE_INCHES 英寸的正方形，滿版放一張影像，影像的有效 dpi 即其像素寬度除以 SIDE_INCHES。
掃描影像是淡灰底加顆粒雜訊、五條譜線與一排音符頭，像真實的掃描分譜一樣壓不太小；
乾淨影像沒有雜訊，無損壓縮就能壓得很小。

看譜用的在最後面：marked_pdf 一頁一種顏色，看得出畫面上是哪一頁；framed_pdf 沿著紙邊有黑框，量得出紙畫在哪裡；
heavy_scan_pdf 像真的掃描總譜那麼重。切譜用的：shared_pdf 各頁共用一份資源；headed_pdf 的頁首有曲名、底線、框與五線譜。
"""
import hashlib
import io
import os
from typing import List, NamedTuple, Optional, Sequence

import pymupdf
from PIL import Image, ImageDraw

SIDE_INCHES = 2
POINTS_PER_INCH = 72
ORPHAN_BYTES = 4096


def _score_image(dpi: int, grain: bool) -> Image.Image:
    """一頁譜面的 8-bit 灰階影像"""
    side = SIDE_INCHES * dpi
    if grain:
        image = Image.effect_noise((side, side), 40).point(lambda v: min(255, 200 + v // 4))
    else:
        image = Image.new("L", (side, side), 245)
    draw = ImageDraw.Draw(image)
    for i in range(5):
        y = int(side * (0.2 + 0.1 * i))
        draw.rectangle([side * 0.05, y, side * 0.95, y + max(1, dpi // 150)], fill=0)
    for i in range(10):
        x = int(side * (0.1 + 0.08 * i))
        draw.ellipse([x, side * 0.3, x + dpi * 0.08, side * 0.3 + dpi * 0.06], fill=0)
    return image


def _encode(image: Image.Image, fmt: str) -> bytes:
    """把影像編碼成 fmt 格式（JPEG 以品質 90）的位元組"""
    buffer = io.BytesIO()
    image.save(buffer, fmt, **({"quality": 90} if fmt == "JPEG" else {}))
    return buffer.getvalue()


def _save_pages(path: str, images: List[bytes], deflate: bool, **save_options) -> str:
    """把每張影像放成一頁正方形頁面，存成 PDF 並回傳路徑"""
    doc = pymupdf.open()
    side = SIDE_INCHES * POINTS_PER_INCH
    for data in images:
        page = doc.new_page(width=side, height=side)
        page.insert_image(page.rect, stream=data)
    doc.save(path, deflate=deflate, **save_options)
    doc.close()
    return path


def scanned_pdf(path: str, dpi: int, pages: int = 1, jpeg: bool = False) -> str:
    """掃描分譜：每頁一張有顆粒的 8-bit 灰階影像；jpeg 為 True 時影像以 JPEG 存，否則以 Flate 壓縮"""
    images = [_encode(_score_image(dpi, grain=True), "JPEG" if jpeg else "PNG") for _ in range(pages)]
    return _save_pages(path, images, deflate=True)


def numbered_pdf(path: str, words: str, pages: int = 1) -> str:
    """看得出是哪一份、第幾頁的小 PDF：每頁寫著 words 與頁碼（從 1 起算），words 只能是英文與數字；不同的 words 內容不同"""
    with pymupdf.open() as doc:
        for number in range(1, pages + 1):
            doc.new_page(width=200, height=280).insert_text((20, 40), f"{words} {number}")
        doc.save(path)
    return path


def uncompressed_pdf(path: str, dpi: int) -> str:
    """影像串流沒有壓縮的乾淨譜面（無損壓縮就能壓得很小）"""
    return _save_pages(path, [_encode(_score_image(dpi, grain=False), "PNG")], deflate=False)


def bilevel_pdf(path: str, dpi: int) -> str:
    """黑白 1-bit 影像，串流不壓縮"""
    image = _score_image(dpi, grain=False).point(lambda v: 255 if v > 128 else 0).convert("1")
    return _save_pages(path, [_encode(image, "PNG")], deflate=False)


def encrypted_pdf(path: str, dpi: int) -> str:
    """要密碼才打得開的掃描分譜"""
    images = [_encode(_score_image(dpi, grain=True), "PNG")]
    return _save_pages(
        path, images, deflate=True,
        encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="user", owner_pw="owner",
    )


def mislabeled_jpeg_pdf(path: str, correct_path: str = "") -> str:
    """三通道的 JPEG 卻宣告為灰階（PyMuPDF #5164 產出的那種壞檔）

    檔裡另放一段沒人參照、不壓縮的 ORPHAN_BYTES 位元組串流，存檔時不做 garbage，
    「無損」一級清掉孤兒物件後一定比原檔小，壓縮流程才會停在第一級、在那裡檢查出通道數不符。
    不能靠 PyMuPDF 自己留下的孤兒：1.28 插入 JPEG 時附的 ICC profile 改成灰階後沒人參照，2.3 起不再附。

    Args:
        path: 輸出路徑
        correct_path: 不是空字串時，另存一份宣告正確的同一個檔到這裡

    Returns:
        path
    """
    image = Image.new("RGB", (400, 400), (250, 240, 230))
    data = _encode(image, "JPEG")
    side = SIDE_INCHES * POINTS_PER_INCH
    with pymupdf.open() as doc:
        page = doc.new_page(width=side, height=side)
        page.insert_image(page.rect, stream=data)
        orphan = doc.get_new_xref()
        doc.update_object(orphan, "<<>>")
        doc.update_stream(orphan, bytes(ORPHAN_BYTES), compress=False)
        if correct_path:
            doc.save(correct_path)
        doc.xref_set_key(page.get_images(full=True)[0][0], "ColorSpace", "/DeviceGray")
        doc.save(path)
    return path


def image_pixels(path: str) -> List[tuple]:
    """各頁影像資源的（寬像素、高像素、每色版位元數），依頁序

    頁面資源裡的每個影像名稱各算一次：同一張影像以兩個名稱留在頁面上（例如換掉影像時留下的別名）會算兩次，
    PyMuPDF 存檔時把別名併回原影像或另存一份都看得出來。
    """
    doc = pymupdf.open(path)
    try:
        return [tuple(img[2:5]) for page in doc for img in page.get_images(full=True)]
    finally:
        doc.close()


def image_dpis(path: str) -> List[float]:
    """各頁影像的有效 dpi（像素寬度除以頁寬英寸），依頁序"""
    return [width / SIDE_INCHES for width, _, _ in image_pixels(path)]


def file_digest(path: str) -> str:
    """檔案內容的雜湊，確認原檔沒被改動"""
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


# --- 看譜用的 ---

A4 = (595, 842)


class MarkedPage(NamedTuple):
    """marked_pdf 的一頁

    Attributes:
        color: 頁面最上面那一塊的顏色，紅綠藍各是 0 或 1（加深也不會變）
        lines: 橫貫的線有幾條；封面最多 6 條，有樂譜的至少 20 條
        size: 寬與高（點）
    """
    color: tuple
    lines: int = 0
    size: tuple = A4


def marked_pdf(path: str, *pages: MarkedPage) -> str:
    """一頁一種顏色：最上面三分之一高的一塊，寬度不到一半（不算橫貫的線）；底下是橫貫的線"""
    with pymupdf.open() as doc:
        for color, lines, (width, height) in pages:
            page = doc.new_page(width=width, height=height)
            page.draw_rect(pymupdf.Rect(width * 0.3, 0, width * 0.7, height / 3), color=color, fill=color, width=0)
            for number in range(lines):
                y = height * (0.4 + 0.5 * number / lines)
                page.draw_line((width * 0.05, y), (width * 0.95, y), width=1)
        doc.save(path)
    return path


def dotted_pdf(path: str, *dots: tuple) -> str:
    """一頁 A4，在幾個地方各有一個純色的小方塊

    Args:
        path: 輸出路徑
        dots: 每個方塊的（顏色，橫的在哪裡，直的在哪裡），位置是占寬與高的比例
    """
    width, height = A4
    with pymupdf.open() as doc:
        page = doc.new_page(width=width, height=height)
        for color, across, down in dots:
            x, y = across * width, down * height
            page.draw_rect(pymupdf.Rect(x - 4, y - 4, x + 4, y + 4), color=color, fill=color, width=0)
        doc.save(path)
    return path


def framed_pdf(path: str, pages: int = 2) -> str:
    """線很細、有斜線與小字的向量譜，沿著紙邊有 1 點寬的黑框；每頁內容不同"""
    width, height = A4
    with pymupdf.open() as doc:
        for number in range(pages):
            page = doc.new_page(width=width, height=height)
            page.draw_rect(pymupdf.Rect(0.5, 0.5, width - 0.5, height - 0.5), width=1)
            for line in range(60):
                y = 40 + line * 12.7
                page.draw_line((30, y), (width - 30, y), width=0.4)
                page.draw_line((30 + line * 8, y), (38 + line * 8, y + 11 + number), width=0.5)
                page.insert_text((60 + line * 3, y + 4), f"{number} {line} mp cresc.", fontsize=7)
        doc.save(path)
    return path


def heavy_scan_pdf(path: str, pages: int = 1, dpi: int = 500, lines: int = 100) -> str:
    """像真的掃描總譜那麼重：A4 彩色、有顆粒的 JPEG，每頁各一張，畫一頁要幾百毫秒

    Args:
        path: 輸出路徑
        pages: 幾頁
        dpi: 掃描的 dpi
        lines: 每頁有幾條橫貫的線；20 條以上算有樂譜
    """
    width, height = (side * dpi // POINTS_PER_INCH for side in A4)
    grain = Image.effect_noise((512, 512), 40).point(lambda v: min(255, 200 + v // 4))
    scan = Image.new("L", (width, height))
    for top in range(0, height, 512):
        for left in range(0, width, 512):
            scan.paste(grain, (left, top))
    draw = ImageDraw.Draw(scan)
    for line in range(lines):
        draw.rectangle([width * 0.05, height * line / lines, width * 0.95, height * line / lines + dpi // 100], fill=0)
    with pymupdf.open() as doc:
        for number in range(1, pages + 1):
            draw.rectangle([0, 0, number * 40, 40], fill=0)  # 每頁的影像都不同，畫過一頁也不會讓下一頁變快
            page = doc.new_page(width=A4[0], height=A4[1])
            page.insert_image(page.rect, stream=_encode(scan.convert("RGB"), "JPEG"))
            page.insert_text((40, 40), f"{os.path.basename(path)} {number}".encode("ascii", "replace").decode())
        doc.save(path)
    return path


def shared_pdf(path: str, pages: int) -> str:
    """有的製譜軟體併出來的合併譜：每一頁指著同一份資源，裡面有全部的頁的影像；每頁影像不同、都壓不小"""
    with pymupdf.open() as doc:
        for _number in range(pages):
            page = doc.new_page(width=200, height=280)
            page.insert_image(page.rect, stream=_encode(Image.frombytes("L", (300, 420), os.urandom(300 * 420)), "PNG"))
            page.clean_contents()
        images = [page.get_images()[0] for page in doc]
        resources = doc.get_new_xref()
        doc.update_object(resources, "<</XObject<<" + "".join(
            f"/Im{number} {image[0]} 0 R" for number, image in enumerate(images)
        ) + ">>>>")
        for number, (page, image) in enumerate(zip(doc, images)):
            drawing, = page.get_contents()
            doc.update_stream(drawing, doc.xref_stream(drawing).replace(f"/{image[7]}".encode(), b"/Im%d" % number))
            doc.xref_set_key(page.xref, "Resources", f"{resources} 0 R")
        doc.save(path, garbage=4, deflate=True)
    return path


class HeadedPage(NamedTuple):
    """headed_pdf 的一頁

    Attributes:
        staff: 第一行五線譜在頁面多低的地方（高的比例）；沒有五線譜時為 None
        is_cover: 四周有框、中間有一個方塊，像封面
        paper: 紙多白（0 到 255）
        skew: 掃歪幾度
        spacing: 五線譜兩條線隔多少（頁寬的比例）
    """
    staff: Optional[float] = None
    is_cover: bool = False
    paper: int = 255
    skew: float = 0.0
    spacing: float = 0.008


def headed_pdf(path: str, *pages: HeadedPage) -> str:
    """像掃描的分譜：曲名底下有兩條寬寬的底線，底下是一行一行的五線譜，音符與連音的粗線壓在上面"""
    wide, tall = 1240, 1754
    with pymupdf.open() as doc:
        for staff, is_cover, paper, skew, spacing in pages:
            image = Image.new("L", (wide, tall), paper)
            draw = ImageDraw.Draw(image)
            for y in (0.09, 0.095) if staff is not None or is_cover else ():
                draw.line((wide * 0.2, tall * y, wide * 0.8, tall * y), fill=0, width=3)
            if is_cover:
                for inset in (30, 40):
                    draw.rectangle((inset, inset, wide - inset, tall - inset), outline=0, width=3)
                draw.rectangle((wide * 0.15, tall * 0.3, wide * 0.85, tall * 0.42), outline=0, width=4)
            top = tall * staff if staff is not None else tall
            while top < tall * 0.93:
                for line in range(5):
                    draw.line((wide * 0.07, top + line * wide * spacing, wide * 0.94, top + line * wide * spacing), fill=0, width=2)
                for note in range(24):
                    x, y = wide * (0.12 + 0.034 * note), top + (note % 7) * wide * spacing / 2
                    draw.ellipse((x, y, x + 12, y + 9), fill=0)
                    draw.line((x + 12, y, x + 12, y - 30), fill=0, width=2)
                    if note % 4 == 0:
                        draw.rectangle((x + 12, y - 32, x + 100, y - 27), fill=0)
                top += tall * 0.09
            page = doc.new_page(width=A4[0], height=A4[1])
            page.insert_image(page.rect, stream=_encode(image.rotate(skew, fillcolor=paper), "PNG"))
        doc.save(path)
    return path
