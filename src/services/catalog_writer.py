# -*- coding: utf-8 -*-
"""
譜庫資料寫入試算表的唯一出口

譜庫服務（services/catalog_service.py）的每一次寫入都經 CatalogWriter.write：寫入前一刻讀要用的工作表、
由呼叫端給的 plan 看著讀到的內容把改動放進 CatalogBatch、最後以一個請求送出，全成或全不成。
plan 可以在好幾張工作表改格子、清空列、刪列與新增列，缺的標題與欄自動一起補上；列號一律以讀到的為準。
給人看的頁（core/catalog_pages.py）由 write 一起更新，各個 plan 不必知道：plan 會動到算得出頁的工作表時，連同頁與
頁面紀錄一起讀，以 plan 改完之後的內容算出頁上要改的格子（core/catalog_page_compare.py），放進同一個請求。
還沒有的頁只在 open_pages 時建立（打開譜庫與新建譜庫目錄），其他寫入不建；工作表的隱藏、編輯警告與先後
（core/catalog_layout.py）、程式用的工作表缺的欄與整張缺的工作表也在那時一起補好。已經有的頁跟現在的定義差了欄時
（core/catalog_page_layout.py），每次寫入都先換好版面再寫，新的欄跟著其他改動一起填。
寫入前先把人在頁上改的收進同一個請求（core/catalog_take_in.py），plan 看到的就是收進之後的內容；打開譜庫時 plan 是整理
（services/catalog_opening.py），整理好才收。收進了什麼、哪些資料夾要跟著改名或建立隨結果交回（Written），欄位被移動過的頁不收也不寫。
判斷不了的改動人選好了時（decisions），先試收一次，跟選的時候相同的才照做（core/catalog_decisions.py）。
同一個執行檔裡的寫入一次只有一個（_WRITING）：主視窗與譜庫視窗各有一個譜庫服務，同時收進同一列會登記兩次。
還沒有編號的列讀到的暫時的編號（core/catalog_numbering.py）不寫進去：放進 batch 時丟出「這一列還沒有編號」。

不經這裡的只有建立新的譜庫目錄（還沒有可讀、可改的內容，見 docs/architecture/modules.md）。

請求數固定，不隨列數增加：讀一次、寫一次；有 optional 的工作表或要更新頁時先列出工作表名稱一次，
還沒建立而要寫的在寫入的同一個請求裡建立。
達到用量上限時從讀取整個重來，等待期間別人改過也會照新的內容寫，所以 plan 可能執行好幾次。

使用範例：
    from services.catalog_writer import IDS, WHOLE, CatalogBatch, CatalogWriter
    writer = CatalogWriter(sheets, call, new_id, look_up, drive_ids)

    def plan(batch: CatalogBatch) -> str:
        rows = batch.tables[SHEET_PIECES]                        # 剛讀到的，含標題列；第 i 個是第 i + 1 列
        batch.set(SHEET_PIECES, 2, "title", "春江花月夜")          # 改一格
        batch.delete(SHEET_EDITIONS, 5)                          # 刪一列
        return batch.add(SHEET_COMPOSERS, {"name": "黃貽鈞"})     # 新增一列，交回抽好的 ID
    written = writer.write(plan, {SHEET_PIECES: WHOLE, SHEET_EDITIONS: IDS, SHEET_COMPOSERS: IDS})
    composer_id, report = written.value, written.report
"""
import threading
from dataclasses import dataclass, field, replace
from datetime import date
from types import MappingProxyType
from typing import Callable, Dict, Generic, List, Mapping, Optional, Sequence, Set, Tuple, TypeVar

from core.catalog_columns import Room, room_for_columns, with_room
from core.catalog_constants import (
    FILLED_COLUMNS, NUMBERED_SHEETS, SHEET_CLUB_SETTINGS, SHEET_DURATIONS, SHEET_HEADERS, SHEET_INSTRUMENTATION_LOG, SHEET_MENU,
    SHEET_PAGE_RECORD, SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_decisions import Decision, Pick, Retyped
from core.catalog_errors import CatalogError
from core.catalog_folder_todo import (
    FolderRename, NewFolder, pending_folders, pending_renames, record_folders, record_renames,
)
from core.catalog_headers import column_letter, header_locale, header_row, tables_locale
from core.catalog_layout import REPLACED_SHEETS, LayoutChange, SheetState, is_internal, layout_change, renamed_pages
from core.catalog_models import DriveFile
from core.catalog_numbering import require_numbered
from core.catalog_owners import require_owner
from core.catalog_page_compare import PageChanges, PageReading, PageRecord
from core.catalog_page_layout import LAYOUTS_PAGE, PageLayout, keys_content, layout_content, page_layout
from core.catalog_pages import CORE_SOURCES, PAGE_SOURCES, PAGES, CatalogContent, LinkedText, Page, PageRow
from core.catalog_take_in import settle_decisions, take_in_page
from core.catalog_take_in_report import BlockedPage, FailedPage, TakeInReport, UnreadCell
from core.catalog_take_in_turn import TakeIn
from core.constants import LOCALE_EN
from services.catalog_ports import (
    CellMark, CellWrite, ColumnMove, NewPage, NewSheet, PageMenus, RowDelete, RowInsert, SheetsPort, SheetWrite, sheet_range,
)

T = TypeVar("T")

# 要讀工作表的哪些欄：全部、只有 ID 欄（只要找列號或抽不撞號的 ID；紀錄表越來越長，不整張讀）、只有標題列。
# 也可以寫別的欄（從 A 欄起，例如 "A:B"）；只讀幾欄時標題列照樣整列讀
WHOLE = "A:ZZ"
IDS = "A:A"
HEADER = "1:1"

_ID_COLUMN = "id"

# 從讀到送出之間只有一個寫入在跑：在這之間別的執行緒也收進同一列時，兩邊都看不到對方登記的
_WRITING = threading.RLock()


@dataclass(frozen=True)
class Written(Generic[T]):
    """一次寫入的結果

    Attributes:
        value: plan 的回傳值
        report: 收進了什麼（沒有收進時為空的）
        renames: 還要跟著改名的資料夾，含之前沒改好的；記在頁面紀錄工作表裡，改好後要刪掉
        folders: 新版本還沒建立的資料夾，含之前沒建好的；同樣記在頁面紀錄工作表裡，建好後要刪掉
        tables: 有 renames 或 folders 時，寫入之後的各工作表（找資料夾與取名用）
        locale: 譜庫目錄的欄位語言
        left_pages: 這次給人看的頁沒有寫也沒有收（ByCore.leaves_pages），report 說不出什麼
    """
    value: T
    report: TakeInReport = TakeInReport()
    renames: Tuple[FolderRename, ...] = ()
    folders: Tuple[NewFolder, ...] = ()
    tables: Mapping[str, List[List[str]]] = field(default_factory=dict)
    locale: str = LOCALE_EN
    left_pages: bool = False


@dataclass(frozen=True)
class ByCore:
    """由譜庫核心（新視窗）收進時另外要的。有譜的聲部少了一列時也由人選，不直接放回

    Attributes:
        stamp: 收進的每一列另外要寫的欄與值（什麼時候、在哪裡改的）
        noting: 送出之前以收進的結果呼叫：寫進去了、回應卻沒收到時，頁上已經沒有的字只有這時說得出來；重來時會再呼叫一次
        leaves_pages: 看著讀到的各工作表與它們的 ID，說這次給人看的頁要不要先原樣放著（core/catalog_lost.py）
        follows_pages: 上一次原樣放著，這次沒有別的改動時頁也照譜庫現在的內容更新
        changed_since_seen: 看不懂的這幾格裡，人看到之後又在泠靈裡改過的是哪幾格（PageSpot.cell）：頁上才換成新的
    """
    stamp: Mapping[str, str]
    noting: Callable[[TakeInReport], None] = lambda _report: None
    leaves_pages: Callable[[Mapping[str, List[List[str]]], Mapping[str, str]], bool] = lambda _tables, _sheet_ids: False
    follows_pages: bool = False
    changed_since_seen: Callable[[Sequence[UnreadCell]], Set[Tuple[str, str, str]]] = lambda _cells: set()


class CatalogBatch:
    """一次寫入要送出的全部改動，連同寫入前一刻讀到的內容；由 CatalogWriter.write 建立後交給 plan

    第一次寫到一張工作表時，它的標題列缺的欄（工作表還沒建立，或舊的譜庫目錄還沒有後來加的欄）一起補上，
    沿用那張工作表已有標題的語言；還沒有標題列的用譜庫已有的語言，不混用。
    """

    def __init__(
        self, tables: Dict[str, List[List[str]]], absent: Set[str], locale: str, new_id: Callable[[], str],
        rooms: Optional[Mapping[str, Room]] = None, sheet_ids: Mapping[str, str] = MappingProxyType({}),
    ):
        """
        Args:
            tables: 寫入前一刻讀到的各工作表（含標題列），還沒建立的不在裡面；有 rooms 的已經空出那幾欄（with_room）
            absent: 可以寫、但還沒建立的工作表
            locale: 譜庫標題列的語言
            new_id: 抽一個 ID 的函式（可能撞號）
            rooms: 補上缺的欄之前要先插空欄的工作表：人自己加的欄在那裡
            sheet_ids: 工作表 → Google 給它的 ID；沒有列出過的不在裡面
        """
        self.tables = tables
        self.locale = locale
        self.sheet_ids = sheet_ids
        self._rooms = rooms or {}
        # 讀到的內容；tables 在 show_changes 之後連同已經放進來的改動
        self._read = tables
        self._absent = absent
        self._new_id = new_id
        self._taken: Dict[Tuple[str, str], Set[str]] = {}
        # 要改的格子：（工作表，從 1 起算的列號，從 0 起算的欄號，由它往右填的值）
        self._cells: List[Tuple[str, int, int, List[str]]] = []
        # 新增的列；放進來之後又刪掉的為 None
        self._adds: Dict[str, List[Optional[List[str]]]] = {}
        self._deletes: List[RowDelete] = []
        self._touched: Set[str] = set()

    def set(self, sheet: str, row: int, column: str, value: str) -> None:
        """改既有一列的一格

        Args:
            sheet: 工作表名稱
            row: 從 1 起算的列號（標題列是 1），以 tables 為準（show_changes 之後也可以是這次新增的列）
            column: 欄位名稱（見 SHEET_HEADERS）
            value: 新值，一律當成純文字
        """
        self._touch(sheet)
        require_numbered(str(value))
        index, added = SHEET_HEADERS[sheet].index(column), self._added_index(sheet, row)
        if added is None:
            self._cells.append((sheet, row, index, [str(value)]))
        else:
            self._adds[sheet][added][index] = str(value)

    def clear(self, sheet: str, row: int, whole: bool = False) -> None:
        """清空既有的一列（刪掉這筆紀錄但不刪列，其他列的列號不變）

        Args:
            sheet: 工作表名稱
            row: 列號
            whole: 連同人自己加在右邊的欄：留著的話，那一列看起來還有內容，打開譜庫時會當成人新增的、補上編號
        """
        self._touch(sheet)
        if self._added_index(sheet, row) is None:
            width = len(self._read[sheet][row - 1]) if whole and row <= len(self._read.get(sheet, [])) else 0
            self._cells.append((sheet, row, 0, [""] * max(len(SHEET_HEADERS[sheet]), width)))
        else:
            self.delete(sheet, row)

    def delete(self, sheet: str, row: int) -> None:
        """刪掉既有的一列；同一次寫入的其他列號仍以讀到的為準，不必自己往上移"""
        self._check_read(sheet)
        added = self._added_index(sheet, row)
        if added is None:
            self._deletes.append((sheet, row))
        else:
            self._adds[sheet][added] = None

    def add(self, sheet: str, record: Mapping[str, str]) -> str:
        """新增一列，由 Google 接在寫入那一刻的最後一列之後（讀與寫之間別人新增的列不會被蓋掉）

        Args:
            sheet: 工作表名稱
            record: 欄位名稱對值，沒給的欄空白；id 沒給時新抽一個（先以 new_id 抽好的在這裡給）

        Returns:
            這一列的 ID；沒有 id 欄的工作表為空字串

        Raises:
            ValueError: 這一列不屬於任何一列（core/catalog_owners.py 的 require_owner）
        """
        require_owner(sheet, {header: str(record.get(header, "")) for header in SHEET_HEADERS[sheet]})
        return self.add_known(sheet, record)

    def add_known(self, sheet: str, record: Mapping[str, str]) -> str:
        """把已經在譜庫裡的一列寫上去，回傳它的 ID：這台電腦有、要送到 Google 的。主人空著的（人貼在隱藏工作表上的）也照寫，
        擋下來的話後面的全都送不出去；其他同 add"""
        headers = SHEET_HEADERS[sheet]
        values = {header: str(record.get(header, "")) for header in headers}
        self._touch(sheet)
        if _ID_COLUMN in headers and not values[_ID_COLUMN]:
            values[_ID_COLUMN] = self.new_id(sheet)
        require_numbered(*values.values())
        self._adds.setdefault(sheet, []).append([values[header] for header in headers])
        return values.get(_ID_COLUMN, "")

    def new_id(self, sheet: str, column: str = _ID_COLUMN) -> str:
        """抽一個在 sheet 的 column 欄沒用過、這次也沒抽過的 ID（column 要在讀到的欄裡）

        互相參照的新列先抽好 ID，再各自以 add 新增。
        """
        self._check_read(sheet)
        if (sheet, column) not in self._taken:
            index = SHEET_HEADERS[sheet].index(column)
            self._taken[(sheet, column)] = {row[index] for row in self.tables.get(sheet, [])[1:] if len(row) > index}
        taken = self._taken[(sheet, column)]
        candidate = self._new_id()
        while candidate in taken:
            candidate = self._new_id()
        taken.add(candidate)
        return candidate

    def rewrite_headers(self, sheets: Sequence[str], locale: str) -> None:
        """把 sheets 的標題列整列改寫成 locale 的語言，缺的欄一併補上；這次寫入之後譜庫的語言就是它"""
        self.locale = locale
        for sheet in sheets:
            self._check_read(sheet)
            self._touched.add(sheet)
            self._cells.append((sheet, 1, 0, header_row(sheet, locale)))

    @property
    def rooms(self) -> List[Tuple[str, int, int]]:
        """寫到了的工作表裡，補上缺的欄之前要插的空欄：（工作表，插在第幾欄之前，插幾欄）"""
        return [(sheet, *room) for sheet, room in self._rooms.items() if sheet in self._touched]

    def lacks_columns(self, sheet: str) -> bool:
        """讀到的這張工作表還沒有後來加的欄"""
        return sheet in self.tables and (
            sheet in self._rooms or len(next(iter(self.tables[sheet]), ())) < len(SHEET_HEADERS[sheet])
        )

    @property
    def created(self) -> List[str]:
        """這次寫到、還沒有而要一起建立的工作表，依建立的先後"""
        return sorted(self._touched & self._absent, key=list(SHEET_HEADERS).index)

    @property
    def changed(self) -> bool:
        """放進了要送出的改動沒有"""
        return bool(self._cells or self._deletes or any(self.new_rows().values()))

    def new_rows(self) -> Dict[str, List[List[str]]]:
        """各工作表要新增的列"""
        return {sheet: [row for row in rows if row is not None] for sheet, rows in self._adds.items()}

    def show_changes(self) -> None:
        """讓 tables 反映已經放進來的改動：改過的格子換成新的值，新增的列接在後面，之後照樣可以以列號改；
        要刪的列換成空的一列（列號才不會變）"""
        deleted = set(self._deletes)
        self.tables = {**self.tables, **{
            sheet: [
                [] if (sheet, number) in deleted else row for number, row in enumerate(self._changed_rows(sheet), start=1)
            ] + [list(row or ()) for row in self._adds.get(sheet, [])]
            for sheet in self._touched | {sheet for sheet, _ in deleted}
        }}

    def trial(self) -> "CatalogBatch":
        """內容是現在的 tables 的另一份，拿來試做：改它不影響這一份，也不送出"""
        return CatalogBatch(
            {sheet: [list(row) for row in rows] for sheet, rows in self.tables.items()}, set(self._absent), self.locale,
            self._new_id, self._rooms,
        )

    def checkpoint(self) -> Callable[[], None]:
        """記下現在放進了哪些改動，交回退回到這裡的函式：之後放進來的全部不算"""
        tables, cells, deletes, touched = self.tables, list(self._cells), list(self._deletes), set(self._touched)
        adds = {sheet: [row if row is None else list(row) for row in rows] for sheet, rows in self._adds.items()}

        def roll_back() -> None:
            """換回記下的"""
            self.tables, self._cells, self._deletes, self._touched, self._adds = tables, cells, deletes, touched, adds
        return roll_back

    def result(self, sheet: str) -> List[List[str]]:
        """這張工作表套用 batch 的改動之後的列（含標題列）；還沒建立、也沒寫到的為空，要讀到全部的欄才完整"""
        deleted = {number for target, number in self._deletes if target == sheet}
        rows = [row for number, row in enumerate(self._changed_rows(sheet), start=1) if number not in deleted]
        return rows + self.new_rows().get(sheet, [])

    def _changed_rows(self, sheet: str) -> List[List[str]]:
        """讀到的列套用要改的格子之後（含標題列，不含新增的列）"""
        rows = [list(row) for row in self._read.get(sheet, [])]
        for target, number, column, values in self._cells:
            if target == sheet:
                rows += [[] for _ in range(number - len(rows))]
                line = rows[number - 1]
                line += [""] * (column + len(values) - len(line))
                line[column:column + len(values)] = values
        return rows

    def _added_index(self, sheet: str, row: int) -> Optional[int]:
        """第 row 列是這次新增的第幾列（從 0 起算）；是讀到的列時為 None"""
        # 還沒有標題列的工作表，標題列也在這次寫入
        index = row - 1 - max(len(self._read.get(sheet, [])), 1)
        return index if 0 <= index < len(self._adds.get(sheet, [])) else None

    def _touch(self, sheet: str) -> None:
        """第一次寫到這張工作表時補上標題列缺的欄"""
        self._check_read(sheet)
        if sheet in self._touched:
            return
        self._touched.add(sheet)
        rows = self._read.get(sheet, [])
        present = rows[0] if rows else []
        headers = header_row(sheet, header_locale(sheet, present) or self.locale)
        room = self._rooms.get(sheet)
        start = room.at if room else len(present)
        if start < len(headers):
            self._cells.append((sheet, 1, start, headers[start:]))

    def _check_read(self, sheet: str) -> None:
        """只能寫這次讀過的工作表：沒讀就不知道列號、標題與用過的 ID"""
        if sheet not in self.tables and sheet not in self._absent:
            raise ValueError(f"sheet {sheet} was not read before writing")


class _PageUpdates:
    """一次寫入裡給人看的頁：讀到的頁，從頁上收進的，與要送出的格子、底色、列與新的頁；打開譜庫時連同工作表的排法"""

    def __init__(
        self, batch: CatalogBatch, grids: Dict[str, List[List[LinkedText]]], missing: Sequence[Page],
        sheets: Optional[Sequence[SheetState]] = None,
    ):
        """
        Args:
            batch: 這次寫入（讀到的內容裡有頁面紀錄）
            grids: 已經有的頁讀到的列（工作表名稱 → 含欄名列）
            missing: 這次要建立的頁
            sheets: 打開譜庫時，現在的全部工作表；其他寫入為 None，不動工作表的排法，也不建立選單
        """
        self._missing = missing
        self._sheets = sheets
        record_rows = [row for _, row in self._record_rows(batch)]
        layouts = {
            page.title: page_layout(page, grids[page.title], record_rows, batch.locale) for page in PAGES if page.title in grids
        }
        # 收得了也寫得了的頁：換好之後的版面，與照它排好的列
        self._layouts: Dict[str, PageLayout] = {title: layout for title, layout in layouts.items() if layout.blocked is None}
        self._grids = {title: layout.moved(grids[title]) for title, layout in self._layouts.items()}
        self._readings = {
            title: PageReading(layout.page, self._grids[title], layout.records) for title, layout in self._layouts.items()
        }
        self._blocked: List[BlockedPage] = [layout.blocked for layout in layouts.values() if layout.blocked is not None]
        self._took_in = False
        self._by_core: Optional[ByCore] = None
        # 收進時程式出錯而退回的頁：這次不寫
        self._skipped: Set[str] = set()
        # 收進的結果；沒有收進時是空的
        self.found = TakeIn()
        # 收進之後、plan 之前的譜庫內容；有看不懂的格子時才有，看得出這次寫入有沒有改掉它
        self._before_plan: Optional[CatalogContent] = None
        # 人選了、寫入前又變了而沒有照做的
        self.stale: List[Pick] = []
        self.marks: List[CellMark] = []
        self.cells: List[CellWrite] = []
        self.inserts: List[RowInsert] = []
        self.deletes: List[RowDelete] = []
        self.appends: List[Tuple[str, List[list]]] = []
        self.new_pages: List[NewPage] = []
        # 頁的名稱 → 要重設的選單
        self.menus: Dict[str, PageMenus] = {}
        self.layout = LayoutChange()
        self.columns: List[ColumnMove] = []
        # 被人改了名稱、要改回來的頁：現在的名稱 → 原本的名稱
        self.renames: Mapping[str, str] = {}

    def take_in(
        self, batch: CatalogBatch, look_up: Callable[[str], Optional[DriveFile]], drive_ids: Callable[[int], List[str]],
        decisions: Sequence[Decision] = (), asks: bool = False, by_core: Optional[ByCore] = None,
    ) -> None:
        """把人在各頁上改的收進 batch，之後 batch.tables 就是收進之後的內容；要跟著改名與建立的資料夾記進頁面紀錄工作表

        有人選的時，先在另一份上試收一次，看現在判斷不了的是哪些；跟選的時候相同的照選的改好讀到的頁，再收。

        Args:
            batch: 這次寫入
            look_up: 一個 Drive ID 是哪個檔案或資料夾，讀不到或在垃圾桶裡時為 None
            drive_ids: 向 Drive 預先要幾個檔案 ID（有新版本要建資料夾時才要，一次要齊）
            decisions: 判斷不了的改動，人選的；看不懂的格子，人重打的
            asks: 判斷不了的要寫出來讓人選：每一筆都有編號了才行
            by_core: 由譜庫核心收進時另外要的；舊視窗的寫入是 None
        """
        self._took_in, self._by_core = True, by_core
        picked = [each for each in decisions if not isinstance(each, Retyped)]
        if picked:
            undecided = self._take_pages(batch.trial(), look_up, asks).undecided
            self.stale = settle_decisions(self._readings, batch, undecided, picked)
        self._type_over(batch, [each for each in decisions if isinstance(each, Retyped) and each.spot.page in self._readings])
        self.found = self._take_pages(batch, look_up, asks)
        if asks and self._sheets is None and self.found.unread:
            self._before_plan = CatalogContent(batch.tables, batch.locale)
        record_renames(batch, self.found.renames)
        record_folders(batch, self.found.folders, drive_ids)

    def _type_over(self, batch: CatalogBatch, retyped: Sequence[Retyped]) -> None:
        """看不懂的格子換成人重打的；人重打時看到的還是譜庫現在的，不算兩邊都改過"""
        content = CatalogContent(batch.tables, batch.locale) if retyped else None
        for each in retyped:
            page = next(page for page in PAGES if page.title == each.spot.page)
            now = next((row.cells[each.spot.key] for row in page.rows(content) if row.id == each.spot.row_id), None)
            self._readings[page.title].type_over(
                each.spot.row_id, each.spot.key, each.typed, LinkedText(each.text), now if now and now.displayed == each.kept else None,
            )

    def _take_pages(self, batch: CatalogBatch, look_up: Callable[[str], Optional[DriveFile]], asks: bool) -> TakeIn:
        """把每一頁收進 batch；asks 時連同判斷不了的寫出來，其他寫入不問人，也不必寫

        收一頁時程式出錯（不是讀寫失敗）的，退回到收這一頁之前，記下是哪一頁：一格有問題，整個譜庫不會跟著打不開。
        """
        found = TakeIn(blocked=self._blocked, by_core=self._by_core is not None)
        self._skipped = set()
        for page in (layout.page for layout in self._layouts.values()):
            before, roll_back = found.copy(), batch.checkpoint()
            try:
                take_in_page(page, self._readings[page.title], batch, look_up, found)
                batch.show_changes()
            except CatalogError:
                raise
            except Exception as error:
                roll_back()
                found = before
                self._skipped.add(page.title)
                found.failed.append(FailedPage.of(page.title, error))
        if found.waiting and asks:
            found.list_undecided(CatalogContent(batch.tables, batch.locale))
        return found

    def plan(self, batch: CatalogBatch, today: Optional[date] = None) -> None:
        """以 batch 改完之後的譜庫內容算出每一頁的改動，頁面紀錄的改動放進 batch；today 同 CatalogWriter"""
        tables = {sheet: batch.result(sheet) for sheet in PAGE_SOURCES}
        # 欄名混用兩種語言的舊譜庫也要每次都算出同一種，所以只看曲目工作表
        header = next(iter(tables[SHEET_PIECES]), [])
        locale = header_locale(SHEET_PIECES, header) or batch.locale
        content = CatalogContent(tables, locale, today)
        layout_rows = {row[0]: row[3] for _, row in self._record_rows(batch) if row[1] == LAYOUTS_PAGE}
        for index, page in enumerate(PAGES):
            layout = self._layouts.get(page.title)
            page = layout.page if layout else page
            header, wanted = page.header(locale), page.rows(content)
            self._drop_replaced(page, wanted)
            if page in self._missing:
                # 還沒有曲目時頁面紀錄也跟著頁一起建立
                batch._touch(SHEET_PAGE_RECORD)
                changes = PageReading(page, [], []).changes(wanted)
                self.new_pages.append(NewPage(page, index, header, changes.appends))
            elif page.title in self._readings and page.title not in self._skipped:
                grid = self._grids[page.title]
                changes = self._readings[page.title].changes(
                    wanted, self.found.accepted_on(page), self.found.unread_on(page) if self._took_in else None,
                    self.found.registered_on(page), self.found.restored_on(page),
                )
                self.found.settle(page, changes.settled, {row.id for row in wanted})
                self.found.discard(page, changes.discarded, wanted, locale)
                if layout.changes:
                    self.columns.append(ColumnMove(page, layout.removed, layout.added))
                    self.menus[page.title] = PageMenus(page, header)
                self._add(page, changes)
                shown = [cell.text for cell in grid[0]] if grid else []
                if shown[:len(header)] != [name.text for name in header]:
                    self.cells.append((sheet_range(page.title, "A1"), [header]))
                    if any(name.choices for name in header):
                        self.menus[page.title] = PageMenus(page, header)
            else:
                continue
            self._keep_records(batch, page, changes.records)
            layout_rows[page.title] = layout_content(page)
        # 寫好之後，補過欄的與剛建的程式用的工作表也有全部的欄了：記著，之後少了才看得出來（core/catalog_columns.py）
        layout_rows.update({
            sheet: keys_content(SHEET_HEADERS[sheet]) for sheet in NUMBERED_SHEETS
            if self._sheets is not None or sheet in batch._touched or sheet in batch.tables and not batch.lacks_columns(sheet)
        })
        self._keep_rows(batch, SHEET_PAGE_RECORD, self._record_rows(batch, LAYOUTS_PAGE), [
            {"id": title, "page": LAYOUTS_PAGE, "piece_id": "", "content": keys} for title, keys in layout_rows.items()
        ])
        if self._sheets is not None or SHEET_MENU in batch.tables:
            batch._touch(SHEET_MENU)
            menu = list(enumerate(batch.tables.get(SHEET_MENU, []), start=1))[1:]
            texts = dict(content.piece_texts)
            for _, row in menu:
                # 頁上照原本的寫法填了曲名、還分不出是哪一首的先不改寫；這次沒有收進、不知道有沒有這種列時，只跟著換語言
                if len(row) > 1 and row[0] in texts and (
                    row[0] in self.found.menu_kept or not self._took_in and row[1] != content.translated_texts[row[0]]
                ):
                    texts[row[0]] = row[1]
            self._keep_rows(batch, SHEET_MENU, menu, [
                {"id": piece_id, "piece": text} for piece_id, text in texts.items() if text
            ])
        if self._sheets is not None:
            self._open_layout(batch, self._sheets, locale)

    def _drop_replaced(self, page: Page, wanted: Sequence[PageRow]) -> None:
        """看不懂的格子，人看到之後在泠靈裡改了、這次寫入譜庫的那一格：頁上換成新的，不再算看不懂的。改的時候還沒看到的，
        頁上留著人打的，譜庫照改

        改成跟上次寫進頁的一樣時不算：整張工作表不見了再放回去的，人沒有改過那一格。
        """
        unread = self.found.unread_on(page) if self._before_plan is not None else set()
        if not unread:
            return
        before, now = ({row.id: row for row in rows} for rows in (page.rows(self._before_plan), wanted))
        records = {row_id: self._readings[page.title].record_of(row_id) for row_id, _key in unread}
        changed = {
            (page.title, row_id, key) for row_id, key in unread if row_id in before and row_id in now
            and now[row_id].cells[key] not in (before[row_id].cells[key], records[row_id].cells.get(key) if records[row_id] else None)
        }
        if not changed:
            return
        cells = [cell for cell in self.found.unread if cell.spot.cell in changed]
        replaced = changed & self._by_core.changed_since_seen(cells) if self._by_core is not None else set()
        self.found.accepted_on(page).update({(row_id, key): now[row_id].cells[key] for _page, row_id, key in replaced})
        self.found.unread = [
            replace(cell, kept=now[cell.spot.row_id].cells[cell.spot.key].displayed) if cell.spot.cell in changed else cell
            for cell in self.found.unread if cell.spot.cell not in replaced
        ]

    def _open_layout(self, batch: CatalogBatch, sheets: Sequence[SheetState], locale: str) -> None:
        """打開譜庫時：建立還沒有的工作表、補上缺的欄，隱藏程式用的，並把看得到的排好；選單重新建立時，原有的頁再取自它"""
        for sheet in (*NUMBERED_SHEETS, SHEET_CLUB_SETTINGS):
            if sheet in batch._absent or batch.lacks_columns(sheet):
                batch._touch(sheet)
        after = [*sheets, *(SheetState(sheet, is_internal(sheet), is_internal(sheet)) for sheet in batch.created)]
        for new_page in self.new_pages:
            after.insert(new_page.index, SheetState(new_page.page.title))
        self.layout = layout_change(after, REPLACED_SHEETS if self._by_core else ())
        if SHEET_MENU in batch.created:
            for title, layout in self._layouts.items():
                if any(column.menu and column.menu[0] == SHEET_MENU for column in layout.page.columns):
                    self.menus.setdefault(title, PageMenus(layout.page, layout.page.header(locale)))

    def _add(self, page: Page, changes: PageChanges) -> None:
        """一頁的改動寫成要送出的格子與列"""
        self.cells += [
            (sheet_range(page.title, f"{column_letter(column)}{row}"), [[cell]]) for row, column, cell in changes.cells
        ]
        self.marks += [(page.title, row, column, wrong) for row, column, wrong in changes.marks]
        self.inserts += [(page.title, after, rows) for after, rows in changes.inserts]
        self.deletes += [(page.title, row) for row in changes.deletes]
        if changes.appends:
            self.appends.append((page.title, changes.appends))

    @staticmethod
    def _record_rows(batch: CatalogBatch, name: str = "") -> List[Tuple[int, List[str]]]:
        """頁面紀錄裡「頁」欄是 name 的列號與列（編號、頁、曲目編號、內容）；省略時全部"""
        width = len(SHEET_HEADERS[SHEET_PAGE_RECORD])
        rows = [row + [""] * (width - len(row)) for row in batch.tables.get(SHEET_PAGE_RECORD, [])]
        return [(number, row) for number, row in enumerate(rows, start=1) if number > 1 and (not name or row[1] == name)]

    def _keep_records(self, batch: CatalogBatch, page: Page, records: Sequence[PageRecord]) -> None:
        """把這一頁的頁面紀錄改成 records"""
        self._keep_rows(batch, SHEET_PAGE_RECORD, self._record_rows(batch, page.title), [
            {"id": record.id, "page": page.title, "piece_id": record.piece_id, "content": record.content()}
            for record in records
        ])

    @staticmethod
    def _keep_rows(
        batch: CatalogBatch, sheet: str, existing: Sequence[Tuple[int, List[str]]], wanted: Sequence[Dict[str, str]],
    ) -> None:
        """把工作表的 existing 這幾列（連同列號）改成 wanted，以編號認，只寫變了的格子；多出來的與重複的刪掉"""
        rows: Dict[str, Tuple[int, List[str]]] = {}
        for number, row in existing:
            if rows.setdefault(row[0] if row else "", (number, row))[0] != number:
                batch.delete(sheet, number)
        for record in wanted:
            number, row = rows.pop(record["id"], (0, []))
            if not number:
                batch.add(sheet, record)
                continue
            for index, column in enumerate(SHEET_HEADERS[sheet]):
                if (row[index] if index < len(row) else "") != record[column]:
                    batch.set(sheet, number, column, record[column])
        for number, _ in rows.values():
            batch.delete(sheet, number)


def _stamp_changed(batch: CatalogBatch, before: Mapping[str, List[List[str]]], stamp: Mapping[str, str]) -> None:
    """收進改到的每一列寫上 stamp；只有泠靈填的欄（資料夾）不同的不算

    Args:
        batch: 這次寫入，剛收進
        before: 收進之前的各工作表
        stamp: 欄 → 值；沒有這幾欄的工作表不寫
    """
    batch.show_changes()
    now = batch.tables
    for sheet, rows in now.items():
        old, headers = before.get(sheet, []), SHEET_HEADERS.get(sheet, ())
        if rows is old or not set(stamp) <= set(headers):
            continue
        typed = [index for index, key in enumerate(headers) if key not in FILLED_COLUMNS[sheet]]
        for number, row in enumerate(rows[1:], start=2):
            was = old[number - 1] if number <= len(old) else []
            if row and row != was and _cells_at(row, typed) != _cells_at(was, typed):
                for key, value in stamp.items():
                    batch.set(sheet, number, key, value)
    batch.show_changes()


def _cells_at(row: Sequence[str], indexes: Sequence[int]) -> List[str]:
    """一列的這幾欄；結尾沒讀到的是空白"""
    return [row[index] if index < len(row) else "" for index in indexes]


def _remembered(look_up: Callable[[str], Optional[DriveFile]]) -> Callable[[str], Optional[DriveFile]]:
    """同一個連結在一次寫入裡只向 Drive 問一次"""
    known: Dict[str, Optional[DriveFile]] = {}

    def ask(file_id: str) -> Optional[DriveFile]:
        """問過的直接回答"""
        if file_id not in known:
            known[file_id] = look_up(file_id)
        return known[file_id]
    return ask


class CatalogWriter:
    """譜庫資料的寫入出口：讀、規劃、一個請求送出"""

    def __init__(
        self, sheets: SheetsPort, call: Callable[[Callable[[], object]], object], new_id: Callable[[], str],
        look_up: Callable[[str], Optional[DriveFile]], drive_ids: Callable[[int], List[str]], guarded: bool = False,
        today: Callable[[], Optional[date]] = lambda: None,
    ):
        """
        Args:
            sheets: 試算表關口
            call: 執行一次寫入，達到用量上限、或讀與寫之間別台先寫了時整個重來（CatalogService._call）
            new_id: 抽一個 ID 的函式（可能撞號）
            look_up: 一個 Drive ID 是哪個檔案或資料夾，譜庫帳號讀不到或在垃圾桶裡時為 None（收進人貼上的連結時才問）；
                連不上 Drive 時丟出 CatalogError
            drive_ids: 向 Drive 預先要幾個檔案 ID（收進新版本、要建資料夾時才要）；要不到時丟出 CatalogError
            guarded: 每次寫入都帶寫入記號（SheetWrite.guarded）；讀內容之前先列出工作表，記號才不會比內容新
            today: 今天，曲目總覽的「上次演出」照日期算（core/catalog_list.py 的 last_performed）；None 時照狀態
        """
        self._today = today
        self._sheets, self._guarded = sheets, guarded
        self._call = call
        self._new_id = new_id
        self._look_up = look_up
        self._drive_ids = drive_ids
        # 上次列出工作表時每一張的格線有幾欄；沒有列出過的不知道
        self._widths: Dict[str, int] = {}

    def write(
        self, plan: Callable[[CatalogBatch], T], reads: Mapping[str, str], optional: Optional[Mapping[str, str]] = None,
        open_pages: bool = False, take_in: bool = True, decisions: Sequence[Decision] = (),
        check: Callable[[CatalogBatch], None] = lambda _batch: None, tidy: Optional[Callable[[CatalogBatch], None]] = None,
        by_core: Optional[ByCore] = None,
    ) -> Written[T]:
        """寫入前一刻讀 reads 與 optional，收進人在頁上改的、執行 plan，把放進 batch 的改動連同給人看的頁要改的以一個請求送出；
        沒有改動時不送

        Args:
            plan: 看著 batch.tables 決定要改什麼；達到用量上限時會重新執行，丟出例外時什麼都不寫
            reads: 要讀的工作表 → 要讀的欄（WHOLE、IDS、HEADER 或例如 "A:B"）；不存在時讀取失敗
            optional: 同上，但舊的譜庫目錄可能還沒有的工作表：不存在時不在 batch.tables 裡，寫到時才建立
            open_pages: 打開譜庫時：還沒有的頁一起建立，plan 沒有改動時頁也照譜庫現在的內容更新（舊版泠靈改過的），
                並隱藏與排列工作表（core/catalog_layout.py）；程式用的工作表不齊時都不做。這時先執行 plan（整理）再收進
            take_in: 要不要先收進人在頁上改的；不收時人改的原樣留在頁上，下次再收
            decisions: 判斷不了的改動人選的；跟這次讀到的不是同一回事的不照做，重新列出
            check: 收進與 plan 之前先看讀到的內容（收進時會補上缺的欄名，之後就看不出少了什麼）；丟出例外時什麼都不寫
            tidy: 收進之前先整理（補上編號），plan 照樣在收進之後；給了就跟打開譜庫時一樣，列出判斷不了的改動
            by_core: 由譜庫核心收進時另外要的；舊視窗的寫入省略

        Returns:
            plan 的回傳值與收進的結果

        Raises:
            CatalogError: 讀不到或寫不進去，什麼都沒改（也沒有收進）
        """
        def attempt() -> Written[T]:
            """讀、收進、規劃、送出各一次"""
            batch, pages = self._read(reads, optional or {}, open_pages)
            check(batch)
            if tidy is not None:
                tidy(batch)
            result = plan(batch) if open_pages else None
            if tidy is not None or pages is not None and take_in:
                batch.show_changes()
            left_pages = pages is not None and by_core is not None and by_core.leaves_pages(batch.tables, batch.sheet_ids)
            if left_pages:
                pages = None
            if pages is not None and take_in:
                before = batch.tables
                pages.take_in(
                    batch, _remembered(self._look_up), self._drive_ids, decisions, open_pages or tidy is not None, by_core,
                )
                if by_core is not None:
                    _stamp_changed(batch, before, by_core.stamp)
            if not open_pages:
                result = plan(batch)
            follows = by_core is not None and by_core.follows_pages
            if pages is not None and (open_pages or decisions or follows or batch.changed or pages.found.changes_page):
                pages.plan(batch, self._today())
            if by_core is not None and pages is not None:
                by_core.noting(pages.found.report(pages.stale))
            self._send(batch, pages)
            if pages is None:
                return Written(result, left_pages=left_pages)
            records = batch.result(SHEET_PAGE_RECORD)
            renames, folders = pending_renames(records), pending_folders(records)
            return Written(
                result, pages.found.report(pages.stale), tuple(renames), tuple(folders),
                {sheet: batch.result(sheet) for sheet in CORE_SOURCES} if renames or folders else {}, batch.locale,
            )

        def alone() -> Written[T]:
            """一次只有一個寫入在跑；等用量上限時不佔著"""
            with _WRITING:
                return attempt()
        return self._call(alone)

    def _read(
        self, reads: Mapping[str, str], optional: Mapping[str, str], open_pages: bool,
    ) -> Tuple[CatalogBatch, Optional[_PageUpdates]]:
        """以一個請求讀要用的工作表；有 optional 或會動到頁的內容時先列出工作表名稱（讀不存在的工作表會讓整個請求失敗），
        並多讀曲目工作表的標題列，新建的工作表才沿用得到譜庫的語言

        Returns:
            讀到的內容，與給人看的頁（不必更新時為 None）
        """
        wanted = {**reads, **optional}
        feeds_pages = open_pages or not set(PAGE_SOURCES).isdisjoint(wanted)
        sheets = self._sheets.sheet_states() if optional or feeds_pages or self._guarded else []
        # 頁的名稱被改掉時照現在的名稱讀，寫入時一起改回來；之後都當成已經改好了
        renames = renamed_pages(sheets) if feeds_pages else {}
        sheets = [replace(sheet, title=renames.get(sheet.title, sheet.title)) for sheet in sheets]
        titles = {sheet.title for sheet in sheets} if optional or feeds_pages else set(wanted)
        absent = set(optional) - titles
        shown: List[Page] = []
        missing: List[Page] = []
        if feeds_pages and set(CORE_SOURCES) <= titles:
            shown = [page for page in PAGES if page.title in titles]
            missing = [page for page in PAGES if open_pages and page.title not in titles]
        if shown or missing:
            # 頁要看著全部的內容算，只讀編號的也改讀整張
            wanted.update({sheet: WHOLE for sheet in (*PAGE_SOURCES, SHEET_PAGE_RECORD, SHEET_MENU) if sheet in titles})
            # 收進時可能要寫的：演出、時長與它的編制寫入紀錄（紀錄只要抽不撞號的 ID）
            if SHEET_INSTRUMENTATION_LOG in titles:
                wanted.setdefault(SHEET_INSTRUMENTATION_LOG, IDS)
            absent |= {
                SHEET_PAGE_RECORD, SHEET_MENU, SHEET_PERFORMANCES, SHEET_DURATIONS, SHEET_INSTRUMENTATION_LOG,
                *((SHEET_CLUB_SETTINGS, *NUMBERED_SHEETS) if open_pages else ()),
            } - titles
        present = {sheet: columns for sheet, columns in wanted.items() if sheet not in absent}
        reference = {SHEET_PIECES: HEADER} if SHEET_PIECES in titles and SHEET_PIECES not in wanted else {}
        if shown:
            # 頁跟程式用的工作表在同一個請求裡讀，比對的才是同一刻的內容
            now = {title: old for old, title in renames.items()}
            read = self._read_linked({**present, **{now.get(page.title, page.title): WHOLE for page in shown}})
            grids = {page.title: read.pop(now.get(page.title, page.title)) for page in shown}
            tables = {sheet: [[cell.text for cell in row] for row in rows] for sheet, rows in read.items()}
        else:
            grids = {}
            tables = self._read_tables({**present, **reference}, self._sheets.read_ranges)
        locale = tables_locale(tables) or LOCALE_EN
        # 人自己加的欄從讀到就往右移：之後照位置讀的，才不會把它當成後來加的欄
        rooms = {sheet: room for sheet, room in ((sheet, room_for_columns(sheet, tables[sheet])) for sheet in present) if room}
        batch = CatalogBatch(
            {sheet: with_room(tables[sheet], rooms.get(sheet)) for sheet in present}, absent, locale, self._new_id, rooms,
            {sheet.title: sheet.sheet_id for sheet in sheets},
        )
        self._widths = {sheet.title: sheet.columns for sheet in sheets if sheet.columns}
        if not (shown or missing):
            return batch, None
        pages = _PageUpdates(batch, grids, missing, sheets if open_pages else None)
        pages.renames = renames
        return batch, pages

    def _read_linked(self, columns: Mapping[str, str]) -> Dict[str, List[List[LinkedText]]]:
        """同 _read_tables，連同每一格的連結"""
        # 整張工作表只寫名稱：以這種方式讀時，超出工作表欄數的範圍不保證讀得到
        named = {sheet: "" if cells == WHOLE else cells for sheet, cells in columns.items()}
        return self._read_tables(named, self._sheets.read_linked)

    @staticmethod
    def _read_tables(columns: Mapping[str, str], read: Callable[[Sequence[str]], list]) -> Dict[str, list]:
        """以一個請求讀各工作表；只讀幾欄的也讀整列標題，第 i 個一律是第 i + 1 列

        Args:
            columns: 工作表 → 要讀的欄（空字串也是全部）
            read: 關口的 read_ranges 或 read_linked
        """
        single = (WHOLE, "", HEADER)
        ranges: List[str] = []
        for sheet, cells in columns.items():
            ranges += [sheet_range(sheet, c) for c in ([cells] if cells in single else [HEADER, cells])]
        if not ranges:
            return {}
        values = iter(read(ranges))
        tables = {}
        for sheet, cells in columns.items():
            rows = next(values)
            if cells not in single:
                below = next(values)[1:]
                rows = (rows or [[]]) + below if below else rows
            tables[sheet] = rows
        return tables

    def _send(self, batch: CatalogBatch, pages: Optional[_PageUpdates]) -> None:
        """送出 batch 與頁的全部改動（一個請求），連同建立寫到而還沒有的工作表"""
        pages = pages or _PageUpdates(batch, {}, ())
        cells = [
            (sheet_range(sheet, f"{column_letter(column)}{row}"), [values]) for sheet, row, column, values in batch._cells
        ] + pages.cells
        rooms = batch.rooms
        write = SheetWrite(
            cells, [(sheet, rows) for sheet, rows in batch.new_rows().items() if rows] + pages.appends,
            batch._deletes + pages.deletes,
            # 程式用的一建立就隱藏
            [NewSheet(sheet, hidden=is_internal(sheet)) for sheet in batch.created], pages.inserts, pages.new_pages,
            list(pages.menus.values()), pages.layout, pages.marks, pages.renames, pages.columns,
            rooms, self._wider(batch, rooms), self._guarded,
        )
        if write.changed:
            self._sheets.write_cells(write)

    def _wider(self, batch: CatalogBatch, rooms: Sequence[Tuple[str, int, int]]) -> List[Tuple[str, int]]:
        """格線不夠寬、寫之前要先加欄的程式用的工作表，與加幾欄；人刪掉過右邊空白的欄時才有"""
        widths = dict(self._widths)
        for sheet, _at, count in rooms:
            widths[sheet] = widths.get(sheet, 0) and widths[sheet] + count
        needed: Dict[str, int] = {}
        for sheet, _row, column, values in batch._cells:
            needed[sheet] = max(needed.get(sheet, 0), column + len(values))
        for sheet, rows in batch.new_rows().items():
            needed[sheet] = max(needed.get(sheet, 0), *(len(row) for row in rows), 0)
        return [(sheet, count - widths[sheet]) for sheet, count in needed.items() if widths.get(sheet) and count > widths[sheet]]
