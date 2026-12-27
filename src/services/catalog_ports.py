# -*- coding: utf-8 -*-
"""
譜庫的兩個關口：試算表與 Drive

譜庫服務（services/catalog_service.py）只經過這兩個介面碰 Google；一次方法呼叫就是一次 Google 請求。
真正接 Google 的是通事（services/google_catalog.py），測試以記憶體裡的假 Google 實作同樣的介面。
失敗時一律丟出 CatalogError（core/catalog_errors.py），不以空值、空清單或 False 代表失敗。

範圍以 A1 表示法寫成「'工作表'!A1:C3」（見 sheet_range）；寫進試算表的值一律當成純文字（RAW），
以「=」開頭也不會變成公式。

使用範例：
    from services.catalog_ports import DrivePort, SheetsPort, SheetWrite, sheet_range
    values = sheets.read_ranges([sheet_range("曲目", "A:ZZ")])[0]
    sheets.write_cells(SheetWrite([(sheet_range("曲目", "B2"), [["春江花月夜"]])], deletes=[("曲目", 5)]))
    listing = drive.list_files("'root' in parents and trashed = false")
"""
from dataclasses import dataclass, field
from typing import List, Mapping, Protocol, Sequence, Tuple, Union

from core.catalog_layout import LayoutChange, SheetState
from core.catalog_models import DriveFile, DriveListing, DriveRevision
from core.catalog_page_compare import PageCell
from core.catalog_pages import LinkedText, NotedText, Page

# 要寫進一格的內容：文字、帶連結的文字，或帶說明（附註）的文字
SheetCell = Union[PageCell, NotedText]
# 一個範圍與要寫進去的值（由左上角往右下填）
CellWrite = Tuple[str, Sequence[Sequence[SheetCell]]]
# 一張工作表的名稱與要接在它最後一列有內容的列之後的新列；工作表有表格時加進表格
RowAppend = Tuple[str, Sequence[Sequence[SheetCell]]]
# 一張工作表的名稱、插在第幾列之後（從 1 起算）與要插入的新列
RowInsert = Tuple[str, int, Sequence[Sequence[SheetCell]]]
# 一張工作表的名稱與要刪掉的列（從 1 起算，跟 A1 的列號相同）
RowDelete = Tuple[str, int]
# 一格的紅底（人填的值看不懂）：（工作表名稱，從 1 起算的列，從 0 起算的欄號，True 是標上、False 是恢復原本的底色）
CellMark = Tuple[str, int, int, bool]


@dataclass(frozen=True)
class NewSheet:
    """要建立的一張空的工作表；hidden 時建好就是隱藏的，並設編輯警告（程式用的，人不必看到）"""

    title: str
    hidden: bool = False


@dataclass(frozen=True)
class NewPage:
    """要建立的一頁給人看的工作表：建好就有欄名、內容、格式、選單與表格

    Attributes:
        page: 欄怎麼呈現（core/catalog_pages.py）
        index: 排在試算表的第幾張（從 0 起算）
        header: 欄名與說明
        rows: 一開始的列
    """

    page: Page
    index: int
    header: Sequence[NotedText]
    rows: Sequence[Sequence[PageCell]]


@dataclass(frozen=True)
class PageMenus:
    """已經有的一頁要重設的選單：固定的選項換了語言，或選單取自的工作表重新建立

    Attributes:
        page: 欄怎麼呈現
        header: 欄名、說明與固定的選項
    """

    page: Page
    header: Sequence[NotedText]


@dataclass(frozen=True)
class ColumnMove:
    """已經有的一頁換版面：刪掉幾欄、插進幾欄（空白的，格式與選單照 page）；同一列的其他格子、人加在旁邊的欄都不動

    Attributes:
        page: 換好之後的欄
        removed: 要刪的欄，換之前的欄號（從 0 起算）
        added: 要插的欄，換好之後的欄號；不在最後一欄之後，插進來才在表格裡
    """

    page: Page
    removed: Sequence[int] = ()
    added: Sequence[int] = ()


@dataclass(frozen=True)
class SheetWrite:
    """一次寫入要送出的全部改動

    先改 renames 的名稱，其他改動都寫改了之後的；再換 columns 的版面、插 rooms 的空欄、加 wider 的欄，之後的欄號都是換好之後的；
    再建 new_sheets，之後的改動就能寫進它們。列號都以送出前的為準：先寫 cells 與
    marks，再做 inserts 與 deletes（插入的列不承襲旁邊那列的紅底），然後接 appends（所以新工作表的標題列在新列之前），最後是
    new_pages 的內容、menus 與 layout。新列由 Google 接在寫入那一刻的最後一列之後，讀與寫之間別人新增的列不會被蓋掉，
    工作表的列數不夠時也會跟著變長。

    Attributes:
        cells: （A1 範圍，值）；範圍是一格的左上角（例如 "'分譜'!B5"）
        appends: （工作表名稱，新列）
        deletes: （工作表名稱，從 1 起算的列號）
        new_sheets: 要建立的工作表，接在既有的後面
        inserts: （工作表名稱，插在第幾列之後，新列）
        new_pages: 要建立的給人看的頁
        menus: 要重設選單的頁；表格被人拿掉的頁不設固定的選項
        layout: 要隱藏、設編輯警告與重排的工作表
        marks: 要標紅底或恢復底色的格子
        renames: 要改名的工作表：現在的名稱 → 新的名稱
        columns: 要換版面的頁；欄名與新的欄的內容另外放在 cells，選單放在 menus
        rooms: （程式用的工作表名稱，插在第幾欄之前，插幾個空欄），從 0 起算；人自己加在右邊的欄往右移
        wider: （工作表名稱，最右邊加幾欄），格線不夠寬時
        guarded: 帶寫入記號

    guarded 是寫入記號：上次列出工作表（sheet_states）之後別台電腦也以它寫過時，列號可能已經不對，關口要讓整個請求失敗、丟出
    CatalogErrorKind.OUTRUN，重讀之後再試。沒有這樣寫的（舊視窗、舊版泠靈、人在網頁上改的）看不出來。

    columns 與 rooms 照讀到的欄號做，讀與寫之間別台電腦先換過就不能再做一次：關口要讓整個請求失敗，重讀之後再試。
    """
    cells: Sequence[CellWrite] = ()
    appends: Sequence[RowAppend] = ()
    deletes: Sequence[RowDelete] = ()
    new_sheets: Sequence[NewSheet] = ()
    inserts: Sequence[RowInsert] = ()
    new_pages: Sequence[NewPage] = ()
    menus: Sequence[PageMenus] = ()
    layout: LayoutChange = LayoutChange()
    marks: Sequence[CellMark] = ()
    renames: Mapping[str, str] = field(default_factory=dict)
    columns: Sequence[ColumnMove] = ()
    rooms: Sequence[Tuple[str, int, int]] = ()
    wider: Sequence[Tuple[str, int]] = ()
    guarded: bool = False

    @property
    def moves_columns(self) -> bool:
        """有沒有照讀到的欄號插欄或刪欄"""
        return bool(self.columns or self.rooms)

    @property
    def only_cells(self) -> bool:
        """除了改格子之外沒有別的改動"""
        return not (
            self.appends or self.deletes or self.new_sheets or self.inserts or self.new_pages or self.menus or self.layout.changed
            or self.marks or self.renames or self.columns or self.rooms or self.wider
        )

    @property
    def changed(self) -> bool:
        """有沒有要送出的改動"""
        return bool(self.cells) or not self.only_cells


def sheet_range(sheet: str, cells: str = "") -> str:
    """組出工作表裡的 A1 範圍，工作表名加單引號（名稱裡的單引號寫成兩個）

    Args:
        sheet: 工作表名稱
        cells: 工作表裡的範圍，例如 "A:ZZ"、"B5"、"A2:C3"；空字串為整張工作表

    Returns:
        例如 "'曲目'!A:ZZ"；整張工作表是 "'曲目'"
    """
    quoted = sheet.replace("'", "''")
    return f"'{quoted}'!{cells}" if cells else f"'{quoted}'"


class SheetsPort(Protocol):
    """試算表關口：一份譜庫目錄的讀寫，一次呼叫一次請求"""

    def read_ranges(self, ranges: Sequence[str]) -> List[List[List[str]]]:
        """讀多個範圍（values.batchGet）

        Args:
            ranges: A1 範圍

        Returns:
            依 ranges 的順序，每個範圍的列；每列結尾的空格與結尾的空列不回傳

        Raises:
            CatalogError: 讀取失敗；任一範圍的工作表不存在時整個請求失敗
        """

    def read_linked(self, ranges: Sequence[str]) -> List[List[List[LinkedText]]]:
        """同 read_ranges，連同每一格的連結（spreadsheets.get）：values.batchGet 只拿得到顯示的文字

        連結是智慧型方塊指到的網址，其次是整格的連結，再其次是文字上的連結；都沒有時為空字串。另外記著這一格是不是公式。

        Args:
            ranges: A1 範圍，或整張工作表（sheet_range 不給範圍）

        Raises:
            CatalogError: 讀取失敗；任一範圍的工作表不存在時整個請求失敗
        """

    def write_cells(self, write: SheetWrite) -> None:
        """一次寫入 write 的全部改動（一個請求，全成或全不成），先後見 SheetWrite；值一律當成純文字

        只改純文字的格子、不帶寫入記號時是一個 values.batchUpdate（RAW）；其餘是一個 spreadsheets.batchUpdate（services/sheet_requests.py）。

        Raises:
            CatalogError: 寫入失敗，什麼都沒改；要建立的工作表或表格已有同名的也是。別台先寫了是 OUTRUN（write.guarded）
        """

    def sheet_titles(self) -> List[str]:
        """列出試算表裡所有工作表的名稱（spreadsheets.get，只取名稱）

        讀不存在的工作表會讓整個讀取請求失敗，可以先以它確認工作表在不在。

        Returns:
            工作表名稱，依試算表裡的順序

        Raises:
            CatalogError: 讀取失敗
        """

    def sheet_states(self) -> List[SheetState]:
        """同 sheet_titles，連同每張工作表是不是隱藏的、設了編輯警告沒有、表格叫什麼

        Raises:
            CatalogError: 讀取失敗
        """

    def opened(self, spreadsheet_id: str) -> "SheetsPort":
        """同一個登入、連著另一份試算表的關口（剛建立的譜庫目錄接著要補上給人看的頁）；不送請求"""

    def create_spreadsheet(self, title: str, sheets: Mapping[str, Sequence[Sequence[str]]]) -> str:
        """建立一份新的試算表（spreadsheets.create，放在 Drive 的根資料夾），跟這個關口連著的那份無關

        Args:
            title: 試算表名稱
            sheets: 工作表名稱與一開始的列（第一列是標題列）；每張的標題列都凍結

        Returns:
            新試算表的 ID（也是它在 Drive 上的檔案 ID）

        Raises:
            CatalogError: 建立失敗
        """


class DrivePort(Protocol):
    """Drive 關口：一次呼叫一次請求（resumable 上傳的大檔除外：內容分段送出）"""

    def list_files(self, query: str, page_token: str = "") -> DriveListing:
        """以 Drive 的查詢字串列出檔案的一頁（files.list，依名稱排序）

        Args:
            query: Drive 的查詢字串；字串值裡的反斜線與單引號由呼叫端跳脫（見 services/catalog_service.py 的 drive_literal）
            page_token: 上一頁回傳的 next_page_token；第一頁為空字串

        Returns:
            這一頁的檔案（含 mimeType、parents、md5Checksum、headRevisionId 與 trashed）與下一頁的 token

        Raises:
            CatalogError: 列出失敗
        """

    def get_file(self, file_id: str) -> DriveFile:
        """取一個檔案的中繼資料（files.get，含 parents、md5Checksum、headRevisionId 與 trashed；在垃圾桶裡的也取得到）

        Raises:
            CatalogError: 讀取失敗；沒有這個檔或存取被拒時為找不到
        """

    def create_folder(self, name: str, parent: str, file_id: str = "") -> DriveFile:
        """在 parent 裡建立資料夾（files.create）

        Args:
            name: 資料夾名稱
            parent: 上層資料夾的 ID
            file_id: 預先以 generate_ids 要到的 ID；空字串時由 Drive 給

        Raises:
            CatalogError: 建立失敗；file_id 已經有檔案時（重送）為已經存在
        """

    def generate_ids(self, count: int) -> List[str]:
        """預先向 Drive 要 count 個檔案 ID（files.generateIds），之後以它們建檔，重送時不會建出第二份

        Raises:
            CatalogError: 要不到
        """

    def upload(self, file_id: str, name: str, parent: str, content: bytes) -> DriveFile:
        """以預先要到的 ID 在 parent 裡上傳一個 PDF（files.create，大檔用 resumable 上傳）

        Returns:
            上傳後的檔案（含 md5Checksum 與 headRevisionId）

        Raises:
            CatalogError: 上傳失敗；file_id 已經有檔案時（重送）為已經存在
        """

    def copy(self, source_id: str, file_id: str, name: str, parent: str) -> DriveFile:
        """以預先要到的 ID 把一個檔複製到 parent 裡（files.copy）；複本歸譜庫帳號所有，原檔不動

        Args:
            source_id: 要複製的檔（譜庫帳號看得到的，例如分享給它的別人的檔）
            file_id: 複本的 ID，預先以 generate_ids 要到
            name: 複本的名稱
            parent: 複本所在的資料夾

        Returns:
            複本（含 md5Checksum 與 headRevisionId）

        Raises:
            CatalogError: 複製失敗；file_id 已經有檔案時（重送）為已經存在，看不到原檔時為找不到
        """

    def update_content(
        self, file_id: str, content: bytes, name: str = "", add_parent: str = "", remove_parents: Sequence[str] = (),
    ) -> DriveFile:
        """換掉檔案的內容（files.update，檔案 ID 不變，舊內容成為 Drive 的版本），同一個請求裡改名與搬移

        Args:
            file_id: 檔案 ID
            content: 新內容
            name: 不為空時改成這個名稱
            add_parent: 不為空時加進這個資料夾
            remove_parents: 離開這些資料夾

        Returns:
            更新後的檔案（含新的 md5Checksum 與 headRevisionId）

        Raises:
            CatalogError: 更新失敗，內容、名稱與位置都沒變
        """

    def rename_or_move(self, file_id: str, name: str = "", add_parent: str = "", remove_parents: Sequence[str] = ()) -> None:
        """改名與搬移（files.update，一次請求）：name 不為空時改名，add_parent 不為空時加進那個資料夾，並離開 remove_parents

        Raises:
            CatalogError: 改不了，名稱與位置都沒變
        """

    def move_to_trash(self, file_id: str) -> None:
        """把檔案丟進 Drive 垃圾桶（files.update，trashed 設為 true）；約 30 天內可從垃圾桶救回

        Raises:
            CatalogError: 丟不進去，檔案還在原處
        """

    def take_out_of_trash(self, file_id: str) -> None:
        """從 Drive 垃圾桶拿回來（files.update，trashed 設為 false），回到原本的資料夾，連結不變

        只拿得回自己被丟掉的：上層的資料夾也在垃圾桶裡時，要先拿回資料夾。資料夾拿回來，跟著它進垃圾桶的都回來。

        Raises:
            CatalogError: 拿不回來；已經清掉的為找不到，只有擁有者能拿的為沒有權限
        """

    def download(self, file_id: str) -> bytes:
        """下載一個檔案目前的內容（files.get，alt=media）

        Returns:
            檔案內容的原始位元組

        Raises:
            CatalogError: 下載失敗；沒有這個檔時為找不到
        """

    def list_revisions(self, file_id: str) -> List[DriveRevision]:
        """列出檔案 Drive 還留著的版本（revisions.list，一頁最多 1000 個；Drive 最多留最近 100 個版本，一頁就列完）

        Returns:
            由舊到新，最後一個是目前的內容

        Raises:
            CatalogError: 列出失敗；沒有這個檔時為找不到
        """

    def keep_revision(self, file_id: str, revision_id: str, keep: bool) -> None:
        """設定一個版本要不要永久保留（revisions.update 的 keepForever）；沒設的舊版本約 30 天後會被 Drive 清掉

        Raises:
            CatalogError: 設定失敗；版本已被清掉時為找不到
        """

    def download_revision(self, file_id: str, revision_id: str) -> bytes:
        """下載檔案的一個版本的內容（revisions.get，alt=media）

        Returns:
            那個版本內容的原始位元組

        Raises:
            CatalogError: 下載失敗；版本已被清掉時為找不到
        """
