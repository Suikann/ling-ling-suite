# -*- coding: utf-8 -*-
"""
收進：把人直接在給人看的頁上改的格子與新增的列讀進譜庫（GLOSSARY.md 的「收進」、ADR 0007）

寫入出口（services/catalog_writer.py）每次寫入前對每一頁呼叫 take_in_page：以三方比對（core/catalog_page_compare.py）
找出人改過的格子，走跟泠靈裡編輯相同的規則，把改動放進同一次寫入（SheetEdits），所以收進與頁的更新全成或全不成。
這裡只吃資料、回傳資料；貼上的連結是不是讀得到的資料夾由呼叫端查（is_folder）。

一次收進的結果是 TakeIn：

- report：要讓人看到的（TakeInReport）。收進的修改、新增的列、看不懂的值、判斷不了的改動、欄位被移動過而整頁不收的頁。
  每一種都只寫頁、哪一筆與欄，不管是哪一頁
- accepted：收進了的格子與收進之後譜庫的內容，交給 PageReading.changes 更新頁與頁面紀錄
- registered：登記成一筆的、人新增的列，之後就是那一筆在頁上的列
- renames、folders：名稱要跟著改的資料夾，與新版本還沒建立的資料夾；Drive 不在試算表的請求裡，先跟著收進一起記在頁面紀錄
  工作表（RENAMES_PAGE、FOLDERS_PAGE），做好才刪掉那筆，回應沒收到或中途斷線時下次接著做。要建立的連同預先要到的
  Drive ID 一起記，重做時建不出第二個

每一頁怎麼收在 _TAKERS：頁的名稱 → 收這一頁的函式；沒有的頁照樣比對、更新，人改的原樣留在頁上。
收不收得進看的是全部的改動放在一起之後的樣子，依譜庫的順序，不看列在頁上的順序，排序過的頁結果相同。
新增的列在既有的格子都改好之後才看：跟既有的（或同一次前面的列）是同一首的是新版本，其餘是新曲目；整列收或整列不收，
不收的原樣留在頁上、編號仍空白，下次再看。

使用範例：
    from core.catalog_take_in import TakeIn, misplaced_column, take_in_page
    found = TakeIn()
    blocked = misplaced_column(OVERVIEW, grid, records, locale)   # 欄位被移動過時不收也不寫這一頁
    take_in_page(OVERVIEW, reading, batch, is_folder, found)
    changes = reading.changes(OVERVIEW.rows(content), found.accepted_on(OVERVIEW), found.unread_on(OVERVIEW))
"""
import json
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Callable, Collection, Dict, Hashable, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_INSTRUMENTATION_LOG, SHEET_OVERVIEW, SHEET_PAGE_RECORD, SHEET_PIECES,
)
from core.catalog_display import (
    NEW_EDITION, composer_name, composer_named, edition_folder_name, edition_names, indistinct_piece, link_edition_text,
    piece_folder_name, text_key,
)
from core.catalog_durations import PieceDurations, write_duration
from core.catalog_edits import SheetEdits
from core.catalog_models import Composer, Edition, Piece, active_edition
from core.catalog_numbering import is_numbered
from core.catalog_page_compare import (
    CellChange, CellKey, PageReading, PageRecord, RegisteredRow, ShownRow, as_added, cell_identity, compare_cell,
    editable_columns,
)
from core.catalog_pages import CatalogContent, LinkedText, Page, PageColumn, PageRow, drive_id_of
from core.catalog_register import add_editions
from core.catalog_rows import numbered_models, read_models
from core.catalog_sync import WriteSource, duration_log_record
from core.constants import LOCALE_EN
from core.locale import t
from core.log_entry import now_text
from core.models import parse_duration

# 頁面紀錄工作表的「頁」欄裡，記著還沒跟著改名的資料夾的列（不是頁的名稱）
RENAMES_PAGE = "資料夾改名"
# 同上，記著新版本還沒建立的資料夾的列
FOLDERS_PAGE = "建立資料夾"


# --- 要讓人看到的 ---


@dataclass(frozen=True)
class PageSpot:
    """頁上的一處：「查看」的頁、哪一筆與欄

    Attributes:
        page: 頁的名稱
        row_id: 頁上那一列的編號；人新增、還沒登記的列是暫時的編號（added_row_id）
        key: 欄的鍵；整列時為空字串
        piece_id: 屬於哪首曲目；還沒登記的列為空字串
        title: 曲目的顯示文字；還沒登記的列是填的曲名，沒填時寫第幾列
        record: 曲目裡的哪一筆（例如版本）；不必分時為空字串
        column: 欄名，照譜庫目錄的欄位語言（跟試算表上看到的一樣）；整列時為空字串
    """
    page: str
    row_id: str
    key: str
    piece_id: str
    title: str
    record: str = ""
    column: str = ""

    @property
    def cell(self) -> Tuple[str, str, str]:
        """哪一頁的哪一格（曲目改了名稱也認得）"""
        return self.page, self.row_id, self.key


class TakenNote(Enum):
    """收進一處修改或一列時連帶做的事"""
    FOLDER_RENAMED = "folder_renamed"    # Drive 資料夾一起改名
    COMPOSER_ADDED = "composer_added"    # 新增作曲家
    FOLDER_LINKED = "folder_linked"      # 沿用貼上的資料夾
    FOLDER_CREATED = "folder_created"    # 資料夾由泠靈建立
    FOLDER_PENDING = "folder_pending"    # 資料夾還沒建好，下次接著建


@dataclass(frozen=True)
class TakenCell:
    """收進的一處修改

    Attributes:
        spot: 哪一處
        old: 原值
        new: 新值（譜庫的寫法）
        notes: 連帶做的事
        folder_of: 資料夾名稱可能因此改變的曲目或版本的編號；不會時為空字串
    """
    spot: PageSpot
    old: str
    new: str
    notes: Tuple[TakenNote, ...] = ()
    folder_of: str = ""


class AddedKind(Enum):
    """收進的一列是什麼"""
    PIECE = "piece"        # 新曲目
    EDITION = "edition"    # 既有曲目的新版本


@dataclass(frozen=True)
class AddedRow:
    """收進的一列

    Attributes:
        spot: 哪一列；編號是登記好的那一筆的
        kind: 新曲目還是新版本
        fields: 填了哪些欄：（欄名，譜庫的寫法），曲名與樂譜除外；新版本只列版本的欄
        notes: 連帶做的事，包含資料夾怎麼來的
        read_as: 登記之前暫時的編號（之前列過這一列看不懂的格子時，用來認出是同一列）
    """
    spot: PageSpot
    kind: AddedKind
    fields: Tuple[Tuple[str, str], ...] = ()
    notes: Tuple[TakenNote, ...] = ()
    read_as: str = ""


@dataclass(frozen=True)
class UnreadCell:
    """看不懂、沒有收的一格

    Attributes:
        spot: 哪一處
        typed: 人打的字
        kept: 譜庫沿用的值
        hint: 該怎麼寫（欄名的說明，照譜庫目錄的欄位語言）；沒有說明時為空字串
        formula: 這一格是公式
        new: 這次才看到（還沒標過紅底）；整列不收的不標紅底，一律當成看過了，打開譜庫時才列出
    """
    spot: PageSpot
    typed: str
    kept: str
    hint: str = ""
    formula: bool = False
    new: bool = True


class UndecidedKind(Enum):
    """判斷不了的種類"""
    INDISTINCT = "indistinct"        # 改完跟另一首曲目分不出來；新增的列跟既有曲目完全相同、又沒有版本名稱
    EDITION_NAME = "edition_name"    # 曲目有兩個以上版本，改完沒有名稱或同名；新增的版本跟既有的同名
    UNNAMED_EDITION = "unnamed_edition"    # 曲目要有第二個版本，原本的版本還沒有名稱
    FOLDER = "folder"                # 資料夾連結讀不到，或已經是別的版本的資料夾
    BOTH_CHANGED = "both_changed"    # 同一格在頁上與譜庫改成不同的值（或不知道上次寫的是什麼）
    ROWS_DIFFER = "rows_differ"      # 同一首曲目的幾列改成不同的值
    EMPTIED = "emptied"              # 整列的內容都清掉了


@dataclass(frozen=True)
class UndecidedChange:
    """判斷不了的一處改動：不收，原樣留在頁上，下次再列出"""
    spot: PageSpot
    kind: UndecidedKind


@dataclass(frozen=True)
class BlockedPage:
    """欄位被移動過的一頁：不收也不寫

    Attributes:
        page: 頁的名稱
        column: 不在自己位置上的欄名（試算表上看到的）
        found: 它現在在哪一欄（欄位字母）；整欄不見時為空字串
        expected: 它應該在哪一欄
    """
    page: str
    column: str
    found: str
    expected: str


@dataclass(frozen=True)
class TakeInReport:
    """一次收進要讓人看到的，不分是哪一頁"""
    taken: Tuple[TakenCell, ...] = ()
    added: Tuple[AddedRow, ...] = ()
    unread: Tuple[UnreadCell, ...] = ()
    undecided: Tuple[UndecidedChange, ...] = ()
    blocked: Tuple[BlockedPage, ...] = ()

    def __bool__(self) -> bool:
        """有沒有要讓人看到的"""
        return bool(self.taken or self.added or self.unread or self.undecided or self.blocked)

    def only_new(self) -> "TakeInReport":
        """拿掉之前就看過的：已經標過紅底的看不懂的值，與還沒決定的改動（打開譜庫時才再列出）"""
        return replace(self, unread=tuple(cell for cell in self.unread if cell.new), undecided=())

    def followed_by(self, later: "TakeInReport") -> "TakeInReport":
        """接著又收進了 later：收進的接在後面，其餘以 later 看到的為準（同一處不列兩次）"""
        seen = {cell.spot.cell for cell in later.unread} | {cell.spot.cell for cell in later.taken}
        registered = {(row.spot.page, row.read_as) for row in later.added}
        unread = tuple(
            cell for cell in self.unread
            if cell.spot.cell not in seen and (cell.spot.page, cell.spot.row_id) not in registered
        )
        return TakeInReport(
            self.taken + later.taken, self.added + later.added, unread + later.unread, later.undecided, later.blocked,
        )


# --- 一次收進 ---


@dataclass(frozen=True)
class FolderRename:
    """名稱要跟著改的資料夾：改名前先記下，改好才刪掉

    Attributes:
        target_id: 曲目或版本的編號
        piece_id: 屬於哪首曲目；跟 target_id 相同時改的是曲目資料夾，否則是版本資料夾
        names: 照收進之前的資料取的名稱；資料夾還叫其中一個時才改成現在的資料取的名稱（人取的名稱不動）
    """
    target_id: str
    piece_id: str
    names: Tuple[str, ...]

    def content(self) -> str:
        """寫進頁面紀錄內容欄的 JSON"""
        return json.dumps(list(self.names), ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class NewFolder:
    """新版本還沒建立的資料夾；ID 都是預先向 Drive 要到的，重做時取已經建好的那個

    Attributes:
        edition_id: 版本的編號
        piece_id: 屬於哪首曲目
        folder_id: 版本資料夾要用的 ID
        piece_folder_id: 要建曲目資料夾時用的 ID（曲目有兩個以上版本）
        scores_id: 還沒有「樂譜」時建立它用的 ID
    """
    edition_id: str
    piece_id: str
    folder_id: str = ""
    piece_folder_id: str = ""
    scores_id: str = ""

    def content(self) -> str:
        """寫進頁面紀錄內容欄的 JSON"""
        return json.dumps([self.folder_id, self.piece_folder_id, self.scores_id])


@dataclass
class TakeIn:
    """一次寫入裡收進的全部，各頁依序加進來（見模組說明）"""
    taken: List[TakenCell] = field(default_factory=list)
    added: List[AddedRow] = field(default_factory=list)
    unread: List[UnreadCell] = field(default_factory=list)
    undecided: List[UndecidedChange] = field(default_factory=list)
    blocked: List[BlockedPage] = field(default_factory=list)
    accepted: Dict[str, Dict[CellKey, LinkedText]] = field(default_factory=dict)
    registered: Dict[str, Dict[str, RegisteredRow]] = field(default_factory=dict)
    renames: List[FolderRename] = field(default_factory=list)
    folders: List[NewFolder] = field(default_factory=list)

    @property
    def changes_page(self) -> bool:
        """頁要不要跟著改：有收進的，或有還沒標紅底的看不懂的值"""
        return any(self.accepted.values()) or any(cell.new for cell in self.unread)

    def accepted_on(self, page: Page) -> Dict[CellKey, LinkedText]:
        """一頁裡收進的格子（編號是頁上讀到的）與收進之後譜庫的內容"""
        return self.accepted.setdefault(page.title, {})

    def registered_on(self, page: Page) -> Dict[str, RegisteredRow]:
        """一頁裡登記了的、人新增的列：登記好的編號 → 哪一列"""
        return self.registered.setdefault(page.title, {})

    def unread_on(self, page: Page) -> Set[CellKey]:
        """一頁裡看不懂的格子"""
        return {(cell.spot.row_id, cell.spot.key) for cell in self.unread if cell.spot.page == page.title}

    def settle(self, page: Page, settled: Set[CellKey], row_ids: Set[str]) -> None:
        """只留下真的收進了的：同一次寫入裡又被泠靈改成別的值的（不在 settled 裡）或刪掉的（不在 row_ids 裡），不說收進了"""
        self.added = [row for row in self.added if row.spot.page != page.title or row.spot.row_id in row_ids]
        self.taken = [
            cell for cell in self.taken
            if cell.spot.page != page.title or (cell.spot.row_id, cell.spot.key) in settled
        ]

    def report(self) -> TakeInReport:
        """要讓人看到的"""
        return TakeInReport(
            tuple(self.taken), tuple(self.added), tuple(self.unread), tuple(self.undecided), tuple(self.blocked),
        )


def pending_renames(rows: Iterable[Sequence[str]]) -> List[FolderRename]:
    """頁面紀錄工作表的列（編號、頁、曲目編號、內容）裡，還沒跟著改名的資料夾；內容看不懂的不要"""
    found = []
    for row in rows:
        if len(row) < 4 or row[1] != RENAMES_PAGE:
            continue
        try:
            names = tuple(str(name) for name in json.loads(row[3]))
        except (ValueError, TypeError):
            names = ()
        found.append(FolderRename(row[0], row[2], names))
    return found


def record_renames(edits: SheetEdits, renames: Sequence[FolderRename]) -> None:
    """把要跟著改名的資料夾記進頁面紀錄工作表；上次還沒改好的同一個資料夾，兩次的舊名稱都留著"""
    rows = edits.tables.get(SHEET_PAGE_RECORD, [])
    numbers = {row[0]: number for number, row in enumerate(rows, start=1) if len(row) > 1 and row[1] == RENAMES_PAGE}
    earlier = {rename.target_id: rename.names for rename in pending_renames(rows)}
    for rename in renames:
        merged = replace(rename, names=tuple(dict.fromkeys(earlier.get(rename.target_id, ()) + rename.names)))
        if rename.target_id in numbers:
            edits.set(SHEET_PAGE_RECORD, numbers[rename.target_id], "content", merged.content())
        else:
            edits.add(SHEET_PAGE_RECORD, {
                "id": rename.target_id, "page": RENAMES_PAGE, "piece_id": rename.piece_id, "content": merged.content(),
            })


def pending_folders(rows: Iterable[Sequence[str]]) -> List[NewFolder]:
    """頁面紀錄工作表的列裡，新版本還沒建立的資料夾；內容看不懂的重新要 ID"""
    found = []
    for row in rows:
        if len(row) < 4 or row[1] != FOLDERS_PAGE:
            continue
        try:
            folder_id, piece_folder_id, scores_id = (str(value) for value in json.loads(row[3]))
        except (ValueError, TypeError):
            folder_id = piece_folder_id = scores_id = ""
        found.append(NewFolder(row[0], row[2], folder_id, piece_folder_id, scores_id))
    return found


def record_folders(edits: SheetEdits, folders: Sequence[NewFolder], drive_ids: Callable[[int], List[str]]) -> None:
    """把新版本要建立的資料夾連同預先要到的 Drive ID 記進頁面紀錄工作表；沒有時不要 ID

    Args:
        edits: 這次寫入
        folders: 要建立的，還沒有 ID
        drive_ids: 向 Drive 要幾個 ID
    """
    if not folders:
        return
    scores_id, *ids = drive_ids(1 + 2 * len(folders))
    for index, folder in enumerate(folders):
        reserved = replace(folder, folder_id=ids[2 * index], piece_folder_id=ids[2 * index + 1], scores_id=scores_id)
        edits.add(SHEET_PAGE_RECORD, {
            "id": folder.edition_id, "page": FOLDERS_PAGE, "piece_id": folder.piece_id, "content": reserved.content(),
        })


def misplaced_column(
    page: Page, grid: Sequence[Sequence[LinkedText]], records: Sequence[PageRecord], locale: str,
) -> Optional[BlockedPage]:
    """頁上的欄被移動、插入或刪掉了沒有：照位置讀會讀成別的欄，整頁不收也不寫

    認得的欄名（中文或英文）出現在別的欄的位置就是移動過；改成不認得的字照舊依位置讀寫。一欄的欄名與內容都空了、
    上次卻寫過內容，是那一欄（通常是最後一欄）被刪掉，照空白收進會把那一欄全部清掉。

    Args:
        page: 哪一頁
        grid: 頁上讀到的列（含欄名列）
        records: 這一頁的頁面紀錄
        locale: 譜庫目錄的欄位語言

    Returns:
        哪一欄不在自己的位置；都在時為 None
    """
    places = {name: index for index, column in enumerate(page.columns) for name in column.names}
    header = [cell.text.strip() for cell in grid[0]] if grid else []
    for index, name in enumerate(header):
        if places.get(name, index) != index:
            return BlockedPage(page.title, name, column_letter(index), column_letter(places[name]))
    if not any(header):
        return None
    for index, column in enumerate(page.columns):
        if any(index < len(row) and row[index] != LinkedText() for row in grid):
            continue
        if any(record.cells.get(column.key) not in (None, LinkedText()) for record in records):
            return BlockedPage(page.title, column.names[_language(locale)], "", column_letter(index))
    return None


def column_letter(index: int) -> str:
    """從 0 起算的欄號轉成欄位字母（0 → A、26 → AA）"""
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def take_in_page(
    page: Page, reading: PageReading, edits: SheetEdits, is_folder: Callable[[str], bool], found: TakeIn,
) -> None:
    """收進一頁上人改過的格子與新增的列：改動放進 edits（之後 edits.tables 就是收進之後的內容），結果加進 found

    Args:
        page: 哪一頁
        reading: 讀到的這一頁
        edits: 這次寫入；頁的內容要的工作表都讀了全部的欄
        is_folder: 一個 Drive ID 是不是譜庫帳號讀得到、不在垃圾桶裡的資料夾
        found: 結果
    """
    taker = _TAKERS.get(page.title)
    if taker is not None:
        taker(_Turn(page, reading, edits, is_folder, found))


@dataclass(frozen=True)
class _Edit:
    """人改過、看得懂的一格：頁上應該有的那一列、頁上讀到的那一列、哪一欄、讀出的值，與譜庫是不是也改過"""
    row: PageRow
    shown: ShownRow
    column: PageColumn
    value: object
    clash: bool


@dataclass(frozen=True)
class _NewRow:
    """人新增的一列

    Attributes:
        shown: 頁上讀到的那一列
        values: 欄的鍵 → 讀出的值；看不懂的欄不在裡面
        unread: 看不懂的欄
    """
    shown: ShownRow
    values: Mapping[str, object]
    unread: Tuple[PageColumn, ...] = ()


class _Turn:
    """收進一頁時共用的部分：讀出人改過的格子與新增的列、同一筆在幾列的改動合成一個，與記下結果"""

    def __init__(
        self, page: Page, reading: PageReading, edits: SheetEdits, is_folder: Callable[[str], bool], found: TakeIn,
    ):
        self.page = page
        self.edits = edits
        self.is_folder = is_folder
        self.found = found
        self.content = CatalogContent(edits.tables, edits.locale)
        # 收進之前頁上應該有的每一列，依譜庫的順序
        self.before: List[PageRow] = page.rows(self.content)
        self._reading = reading
        self._shown = reading.shown_for(self.before)
        # 收進之後的內容與它的每一列（accept 用；每一處修改都是同一份內容，只算一次）
        self._after: Optional[Tuple[CatalogContent, Dict[str, PageRow]]] = None

    def edited(self, readers: Mapping[str, Callable[[LinkedText], object]]) -> List[_Edit]:
        """人改過、看得懂的格子，依譜庫的順序；看不懂的記進結果，整列的內容都清掉的那一列不收

        Args:
            readers: 欄的鍵 → 把一格讀成值的函式，看不懂時丟出 ValueError；沒給的欄是去掉前後空白的文字
        """
        found: List[_Edit] = []
        columns = editable_columns(self.page)
        for row in self.before:
            shown = self._shown[row.id]
            if shown is None:
                continue
            if all(shown.cells[column.key] == LinkedText() for column in columns):
                self.undecided(UndecidedKind.EMPTIED, row, shown)
                continue
            record = self.record_of(shown.id)
            for column in columns:
                cell = shown.cells[column.key]
                last = record.cells.get(column.key) if record else None
                change = compare_cell(column, cell, last, row.cells[column.key])
                if change in (CellChange.NONE, CellChange.CATALOG):
                    continue
                try:
                    value = _read(cell, readers.get(column.key, _text))
                except ValueError:
                    self.unreadable(
                        self.spot(row, shown, column), cell, _displayed(row.cells[column.key]), column,
                        new=record is None or column.key not in record.marked,
                    )
                    continue
                found.append(_Edit(row, shown, column, value, change is CellChange.BOTH))
        return found

    def added(
        self, readers: Mapping[str, Callable[[LinkedText], object]], deciding: Collection[str], title_key: str,
    ) -> List[_NewRow]:
        """人新增的列，依頁上的順序；決定它是哪一筆的欄看不懂時整列不收，記進結果

        編號空白或跟原本那列重複的是新增的；編號不在譜庫、泠靈也沒寫過的（人自己編的）也是。

        Args:
            readers: 同 edited
            deciding: 看不懂時整列不收的欄（鍵）
            title_key: 曲名在哪一欄（鍵）
        """
        placed = {shown.number for shown in self._shown.values() if shown is not None}
        invented = [
            as_added(row) for row in self._reading.rows.values()
            if row.number not in placed and self.record_of(row.id) is None
        ]
        columns = editable_columns(self.page)
        rows = []
        for shown in sorted((*self._reading.added, *invented), key=lambda row: row.number):
            if all(shown.cells[column.key] == LinkedText() for column in columns):
                continue
            values, wrong = {}, []
            for column in columns:
                try:
                    values[column.key] = _read(shown.cells[column.key], readers.get(column.key, _text))
                except ValueError:
                    wrong.append(column)
            if any(column.key in deciding for column in wrong):
                for column in wrong:
                    self.unreadable(self.added_spot(shown, title_key, column), shown.cells[column.key], "", column, new=False)
                continue
            rows.append(_NewRow(shown, values, tuple(wrong)))
        return rows

    def original(self, row: ShownRow) -> Optional[ShownRow]:
        """人新增的列是複製哪一列來改的（頁上現在的樣子）；不是複製的為 None"""
        return self._reading.rows.get(row.copied) if row.copied else None

    def record_of(self, row_id: str) -> Optional[PageRecord]:
        """頁上一列的頁面紀錄；沒有時為 None"""
        return self._reading.record_of(row_id)

    def unreadable(self, spot: PageSpot, cell: LinkedText, kept: str, column: PageColumn, new: bool) -> None:
        """記下看不懂的一格"""
        self.found.unread.append(UnreadCell(
            spot, _displayed(cell), kept, column.notes[_language(self.content.locale)] if column.notes else "",
            cell.formula, new,
        ))

    def agreed(self, edits: Iterable[_Edit], owner_of: Callable[[_Edit], str]) -> Dict[Tuple[str, str], List[_Edit]]:
        """同一筆的同一欄（在幾列都有）合成一個改動：（哪一筆，欄的鍵）→ 改了它的每一格，值都相同；
        譜庫也改過，或幾列改成不同的值時判斷不了"""
        groups: Dict[Tuple[str, str], List[_Edit]] = {}
        for edit in edits:
            groups.setdefault((owner_of(edit), edit.column.key), []).append(edit)
        agreed = {}
        for key, group in groups.items():
            if any(edit.clash for edit in group):
                self.undecide(UndecidedKind.BOTH_CHANGED, group)
            elif any(edit.value != group[0].value for edit in group):
                self.undecide(UndecidedKind.ROWS_DIFFER, group)
            else:
                agreed[key] = group
        return agreed

    def undecide(self, kind: UndecidedKind, group: Sequence[_Edit]) -> None:
        """這一個改動判斷不了：記進結果，頁上原樣留著"""
        self.undecided(kind, group[0].row, group[0].shown, group[0].column)

    def undecided(
        self, kind: UndecidedKind, row: PageRow, shown: ShownRow, column: Optional[PageColumn] = None,
        content: Optional[CatalogContent] = None,
    ) -> None:
        """記下判斷不了的一處；沒有給欄時是整列，content 同 spot"""
        self.found.undecided.append(UndecidedChange(self.spot(row, shown, column, content), kind))

    def accept(
        self, group: Sequence[_Edit], after: CatalogContent, now_ids: Mapping[str, str],
        notes: Tuple[TakenNote, ...] = (), folder_of: str = "",
    ) -> None:
        """這一個改動收進了：記下每一格收進之後的內容；譜庫的值真的變了才算一處修改（例如「4.5」寫成「4:30」不算）

        Args:
            group: 改了它的每一格
            after: 收進之後的譜庫內容
            now_ids: 收進之後編號換了的列（還沒有版本的曲目收進第一個版本時）：原本的編號 → 現在的
            notes: 連帶做的事
            folder_of: 見 TakenCell
        """
        rows = self.rows_of(after)
        accepted = self.found.accepted_on(self.page)
        for edit in group:
            accepted[(edit.shown.id, edit.column.key)] = rows[now_ids.get(edit.row.id, edit.row.id)].cells[edit.column.key]
        first = group[0]
        old, new = first.row.cells[first.column.key], accepted[(first.shown.id, first.column.key)]
        if cell_identity(first.column, old) != cell_identity(first.column, new):
            spot = self.spot(first.row, first.shown, first.column, after)
            self.found.taken.append(TakenCell(spot, _displayed(old), _displayed(new), notes, folder_of))

    def rows_of(self, after: CatalogContent) -> Dict[str, PageRow]:
        """收進之後頁上應該有的每一列（編號 → 列）"""
        if self._after is None or self._after[0] is not after:
            self._after = (after, {row.id: row for row in self.page.rows(after)})
        return self._after[1]

    def added_spot(self, shown: ShownRow, title_key: str, column: Optional[PageColumn] = None) -> PageSpot:
        """人新增、還沒登記的一列：哪一筆寫填的曲名，沒填時寫第幾列"""
        return PageSpot(
            self.page.title, shown.id, column.key if column else "", "",
            shown.cells[title_key].text.strip() or t("take_in.row", number=shown.number),
            column=column.names[_language(self.content.locale)] if column else "",
        )

    def spot(
        self, row: PageRow, shown: ShownRow, column: Optional[PageColumn] = None, content: Optional[CatalogContent] = None,
    ) -> PageSpot:
        """頁上的一處；曲目有兩個以上版本時寫出是哪個版本。content 是照哪一份譜庫內容寫，省略時是收進之前的"""
        content = content or self.content
        editions = content.editions_of.get(row.piece_id, [])
        edition = next((edition for edition in editions if edition.id == row.id), None)
        return PageSpot(
            self.page.title, shown.id, column.key if column else "", row.piece_id,
            content.piece_texts.get(row.piece_id, ""),
            link_edition_text(edition, editions) if edition else "", column.names[_language(content.locale)] if column else "",
        )


def _language(locale: str) -> int:
    """欄名與說明用哪一種語言寫的那一個"""
    return 1 if locale == LOCALE_EN else 0


def _read(cell: LinkedText, reader: Callable[[LinkedText], object]) -> object:
    """以 reader 讀一格；公式一律看不懂

    Raises:
        ValueError: 看不懂
    """
    if cell.formula:
        raise ValueError(f"a formula: {cell.text}")
    return reader(cell)


def _text(cell: LinkedText) -> str:
    """一般的欄：去掉前後空白的文字"""
    return cell.text.strip()


def _required(cell: LinkedText) -> str:
    """必填的欄：空白時看不懂"""
    if not cell.text.strip():
        raise ValueError("a required cell is blank")
    return cell.text.strip()


def _folder(cell: LinkedText) -> str:
    """連結欄：指到的 Drive ID，清空時為空字串；有字卻不是 Drive 的連結時看不懂"""
    folder_id = drive_id_of(cell)
    if not folder_id and (cell.text.strip() or cell.url):
        raise ValueError(f"not a Drive link: {cell.text}")
    return folder_id


def _displayed(cell: LinkedText) -> str:
    """「查看」裡一格的寫法：連結寫網址（泠靈寫的文字每一格都一樣，看不出差別），其餘是文字"""
    return cell.url or cell.text.strip()


# --- 曲目總覽 ---

# 欄的鍵 → 曲目工作表的欄；作曲家與時長不在曲目工作表裡，另外處理
_PIECE_FIELDS = {
    "title": "title", "composer": "composer_id", "arranger": "arranger", "distinction": "distinction", "genre": "genre",
    "level": "difficulty_level", "notes": "notes",
}
# 分不分得出來看的欄，改了曲目資料夾的名稱也跟著變
_IDENTITY = ("title", "composer", "arranger", "distinction")
# 欄的鍵 → 版本工作表的欄
_EDITION_FIELDS = {"label": "edition_label", "folder": "drive_folder_id", "edition_notes": "notes"}
# 新增的列裡，決定它是哪一首、哪個版本、用哪個資料夾的欄：看不懂時整列不收
_DECIDING = (*_IDENTITY, "label", "folder")
# 曲目其餘的欄：各版本的列都有，新增的版本填了不同的值時由人選
_SHARED = ("genre", "level", "duration", "notes")

# 合成一個之後的改動：（曲目或版本的編號，欄的鍵）→ 改了它的每一格
_Groups = Dict[Tuple[str, str], List[_Edit]]


class _Composers:
    """收進時的作曲家：人填的名稱對到既有的，沒有的先抽好編號，曲目真的收進了才新增"""

    def __init__(self, edits: SheetEdits):
        self._edits = edits
        self.known = read_models(edits.tables.get(SHEET_COMPOSERS, []), SHEET_COMPOSERS, Composer)
        self._new: Dict[str, Composer] = {}
        self._added: Set[str] = set()

    def read(self, cell: LinkedText) -> str:
        """人填的名稱是哪一位（編號）；空白時為空字串"""
        name = cell.text.strip()
        if not name:
            return ""
        composer = composer_named(name, self.everyone)
        if composer is None:
            composer = Composer(id=self._edits.new_id(SHEET_COMPOSERS), name=name)
            self._new[composer.id] = composer
        return composer.id

    @property
    def everyone(self) -> List[Composer]:
        """既有的與這次新填的"""
        return [*self.known, *self._new.values()]

    def is_new(self, composer_id: str) -> bool:
        """是不是這次新填的"""
        return composer_id in self._new

    def add(self, composer_ids: Iterable[str]) -> None:
        """新增這幾位裡這次新填的，各一列；加過的不再加"""
        for composer_id in dict.fromkeys(composer_ids):
            if composer_id in self._new and composer_id not in self._added:
                self._added.add(composer_id)
                self._edits.add(SHEET_COMPOSERS, {"id": composer_id, "name": self._new[composer_id].name})


def _take_overview(turn: _Turn) -> None:
    """收進曲目總覽：曲目的欄改了其中一列就整首都改，版本的欄只改那個版本；既有的都改好之後才看新增的列"""
    composers = _Composers(turn.edits)
    readers = {
        "title": _required, "composer": composers.read, "duration": lambda cell: parse_duration(cell.text), "folder": _folder,
    }
    cells = turn.edited(readers)
    # 填的是手動加、還沒有編號的作曲家：打開譜庫時補好編號才收
    cells = [edit for edit in cells if edit.column.key != "composer" or is_numbered(str(edit.value))]
    groups = turn.agreed(cells, lambda edit: edit.row.id if edit.column.key in _EDITION_FIELDS else edit.row.piece_id)
    pieces = _changed_pieces(turn, groups, composers)
    _check_edition_names(turn, groups)
    _check_folders(turn, groups)
    composers.add(piece.composer_id for piece in pieces.values())
    _write_pieces(turn, groups)
    first_editions = _write_editions(turn, groups)
    _write_durations(turn, groups)
    turn.edits.show_changes()
    renames = _folder_renames(turn, pieces, composers, groups)
    turn.found.renames += renames
    renamed = {rename.target_id for rename in renames}
    registered = _register_rows(turn, turn.added(readers, _DECIDING, "title"), composers)
    after = CatalogContent(turn.edits.tables, turn.edits.locale)
    for (owner, key), group in groups.items():
        notes = (TakenNote.COMPOSER_ADDED,) if key == "composer" and composers.is_new(str(group[0].value)) else ()
        follows = owner if owner in renamed and key in (*_IDENTITY, "label") else ""
        turn.accept(group, after, first_editions, notes, follows)
    for new in registered:
        _accept_row(turn, new, after, composers)


def _changed_pieces(turn: _Turn, groups: _Groups, composers: _Composers) -> Dict[str, Piece]:
    """收進之後的曲目（編號 → 曲目，只有分得出來的欄改了的）；跟另一首分不出來的從 groups 拿掉

    全部改好之後才比，兩首互換名稱也收得進；拿掉一首之後別首可能又分不出來，所以比到都分得出來為止。
    """
    everyone = read_models(turn.edits.tables[SHEET_PIECES], SHEET_PIECES, Piece)
    drafts: Dict[str, Piece] = {}
    for piece in everyone:
        changes = {_PIECE_FIELDS[key]: str(groups[(piece.id, key)][0].value) for key in _IDENTITY if (piece.id, key) in groups}
        if changes:
            drafts[piece.id] = replace(piece, **changes)

    def identity(piece: Piece) -> Tuple[Hashable, ...]:
        """分不分得出來看的值"""
        return text_key(piece.title), piece.composer_id, text_key(piece.arranger), text_key(piece.distinction)
    unchanged = {piece.id for piece in everyone if piece.id in drafts and identity(drafts[piece.id]) == identity(piece)}
    while True:
        after = [drafts.get(piece.id, piece) for piece in everyone]
        clashing = [
            piece_id for piece_id, piece in drafts.items() if piece_id not in unchanged and indistinct_piece(
                piece.title, composer_name(piece, composers.everyone), piece.arranger, piece.distinction, after,
                composers.everyone, exclude_id=piece_id,
            )
        ]
        if not clashing:
            return drafts
        for piece_id in clashing:
            del drafts[piece_id]
            removed = [groups.pop((piece_id, key)) for key in _IDENTITY if (piece_id, key) in groups]
            turn.undecide(UndecidedKind.INDISTINCT, removed[0])


def _check_edition_names(turn: _Turn, groups: _Groups) -> None:
    """版本的名稱改完之後，曲目有兩個以上版本時要有名稱、不同名（edition_names）；不合的從 groups 拿掉"""
    for editions in turn.content.editions_of.values():
        names = {edition.id: edition.edition_label for edition in editions}
        changed = {
            edition_id: str(groups[(edition_id, "label")][0].value) for edition_id in names if (edition_id, "label") in groups
        }
        while True:
            wrong = [edition_id for edition_id in changed if not edition_names({**names, **changed}, [edition_id]).ok]
            if not wrong:
                break
            for edition_id in wrong:
                del changed[edition_id]
                turn.undecide(UndecidedKind.EDITION_NAME, groups.pop((edition_id, "label")))


def _check_folders(turn: _Turn, groups: _Groups) -> None:
    """貼上的連結要是讀得到的資料夾，而且不是別的版本的；不合的從 groups 拿掉"""
    owners = {
        edition.drive_folder_id.strip(): edition.id for editions in turn.content.editions_of.values() for edition in editions
        if edition.drive_folder_id.strip()
    }
    for (owner, key), group in list(groups.items()):
        folder_id = str(group[0].value)
        if key != "folder" or not folder_id:
            continue
        if owners.get(folder_id, owner) != owner or not turn.is_folder(folder_id):
            turn.undecide(UndecidedKind.FOLDER, groups.pop((owner, key)))
        else:
            owners[folder_id] = owner


def _write_pieces(turn: _Turn, groups: _Groups) -> None:
    """曲目工作表：改過的欄"""
    for row, piece in numbered_models(turn.edits.tables[SHEET_PIECES], SHEET_PIECES, Piece):
        for key, column in _PIECE_FIELDS.items():
            if (piece.id, key) in groups and groups[(piece.id, key)][0].value != getattr(piece, column):
                turn.edits.set(SHEET_PIECES, row, column, str(groups[(piece.id, key)][0].value))


def _write_editions(turn: _Turn, groups: _Groups) -> Dict[str, str]:
    """版本工作表：改過的欄；還沒有版本的曲目填了版本的欄時，新增它的第一個版本並設成使用中

    Returns:
        新增的第一個版本：曲目編號 → 版本編號
    """
    for row, edition in numbered_models(turn.edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition):
        for key, column in _EDITION_FIELDS.items():
            if (edition.id, key) in groups and groups[(edition.id, key)][0].value != getattr(edition, column):
                turn.edits.set(SHEET_EDITIONS, row, column, str(groups[(edition.id, key)][0].value))
    added = {}
    records = []
    for piece in turn.content.pieces:
        values = {
            column: str(groups[(piece.id, key)][0].value) for key, column in _EDITION_FIELDS.items() if (piece.id, key) in groups
        }
        if any(values.values()):
            added[piece.id] = turn.edits.new_id(SHEET_EDITIONS)
            records.append({**values, "id": added[piece.id], "piece_id": piece.id})
    add_editions(turn.edits, records)
    return added


def _write_durations(turn: _Turn, groups: _Groups) -> None:
    """時長工作表與編制寫入紀錄：整首的時長；清空的是各樂章的加總時沒有值可清，不寫"""
    durations = turn.content.durations
    for piece in turn.content.pieces:
        if (piece.id, "duration") not in groups:
            continue
        old, new = durations.whole(piece.id), groups[(piece.id, "duration")][0].value
        if old == new or (new is None and old == durations.summed(piece.id)):
            continue
        edition = active_edition(piece, turn.content.editions_of.get(piece.id, []))
        _write_duration(turn, durations, piece.id, edition.id if edition else "", old, new)


def _write_duration(
    turn: _Turn, durations: PieceDurations, piece_id: str, edition_id: str, old: Optional[int], new: Optional[int],
) -> None:
    """一首曲目整首的時長與它的編制寫入紀錄；不知道是誰在試算表上改的，操作者留空"""
    write_duration(turn.edits, durations, durations.key(piece_id), piece_id, edition_id, new)
    turn.edits.add(SHEET_INSTRUMENTATION_LOG, duration_log_record(
        now_text(), "", WriteSource.SPREADSHEET, edition_id, old, new,
    ))


def _folder_renames(
    turn: _Turn, pieces: Mapping[str, Piece], composers: _Composers, groups: _Groups,
) -> List[FolderRename]:
    """名稱因為收進而改變的資料夾：曲目資料夾（曲名、作曲家、編曲、區別）與版本資料夾（版本名稱）"""
    locale = turn.edits.locale
    renames = []
    for piece in turn.content.pieces:
        editions = turn.content.editions_of.get(piece.id, [])
        if piece.id in pieces and any(edition.drive_folder_id.strip() for edition in editions):
            old = piece_folder_name(piece, composers.known, locale)
            if old != piece_folder_name(pieces[piece.id], composers.everyone, locale):
                renames.append(FolderRename(piece.id, piece.id, (old,)))
        for edition in editions:
            if (edition.id, "label") in groups and edition.drive_folder_id.strip():
                old = edition_folder_name(edition, locale)
                renamed = replace(edition, edition_label=str(groups[(edition.id, "label")][0].value))
                if old != edition_folder_name(renamed, locale):
                    renames.append(FolderRename(edition.id, piece.id, (old,)))
    return renames


# --- 曲目總覽上新增的列 ---


@dataclass
class _Registered:
    """登記成一個版本的一列

    Attributes:
        row: 人新增的那一列
        piece_id: 曲目的編號
        edition_id: 新版本的編號
        kind: 新曲目，或既有曲目（含同一次剛登記的）的新版本
        folder: 沿用的 Drive 資料夾；空字串時由泠靈建立
        left: 沒收的曲目的欄（鍵）與判斷不了的種類
        filled: 替曲目補上的欄（鍵）：既有的曲目原本空白，填在這一列
    """
    row: _NewRow
    piece_id: str
    edition_id: str
    kind: AddedKind
    folder: str
    left: Dict[str, UndecidedKind] = field(default_factory=dict)
    filled: Set[str] = field(default_factory=set)


def _register_rows(turn: _Turn, rows: Sequence[_NewRow], composers: _Composers) -> List[_Registered]:
    """把人新增的列登記成新曲目或新版本，跟泠靈裡新建走同一套檢查（indistinct_piece、edition_names）；不合的整列不收

    曲名、作曲家、編曲與區別都跟一首曲目（含同一次前面登記的）相同的是它的新版本，要有不同的版本名稱；其餘是新曲目。
    寫了版本名稱的先看，同一次加的兩列才不會因為先後不同而結果不同。

    Returns:
        登記了的列；曲目、版本、作曲家與時長都放進這次寫入，沒貼資料夾的記在 TakeIn.folders
    """
    # 填的是手動加、還沒有編號的作曲家：打開譜庫時補好編號才收
    rows = [row for row in rows if is_numbered(str(row.values["composer"]))]
    if not rows:
        return []
    content = CatalogContent(turn.edits.tables, turn.edits.locale)
    pieces = read_models(turn.edits.tables[SHEET_PIECES], SHEET_PIECES, Piece)
    existing = {piece.id for piece in pieces}
    names = {piece_id: {e.id: e.edition_label for e in editions} for piece_id, editions in content.editions_of.items()}
    owned = {e.drive_folder_id.strip() for editions in content.editions_of.values() for e in editions} - {""}
    registered: List[_Registered] = []
    for row in sorted(rows, key=lambda row: not row.values["label"]):
        draft = Piece(
            title=str(row.values["title"]), composer_id=str(row.values["composer"]), arranger=str(row.values["arranger"]),
            distinction=str(row.values["distinction"]),
        )
        piece = indistinct_piece(
            draft.title, composer_name(draft, composers.everyone), draft.arranger, draft.distinction, pieces, composers.everyone,
        )
        if piece is not None and not is_numbered(piece.id):
            # 跟手動加、還沒有編號的曲目是同一首：打開譜庫時補好編號才看
            continue
        label, folder = str(row.values["label"]), str(row.values["folder"])
        if folder in _original_folders(turn, row):
            folder = ""
        problem = _edition_problem(names.get(piece.id, {}), label) if piece is not None else None
        if problem is None and folder and (folder in owned or not turn.is_folder(folder)):
            problem = UndecidedKind.FOLDER
        if problem is not None:
            key = {UndecidedKind.EDITION_NAME: "label", UndecidedKind.FOLDER: "folder"}.get(problem)
            column = next((column for column in turn.page.columns if column.key == key), None)
            turn.found.undecided.append(UndecidedChange(turn.added_spot(row.shown, "title", column), problem))
            continue
        kind = AddedKind.PIECE if piece is None else AddedKind.EDITION
        if piece is None:
            piece = replace(draft, id=turn.edits.new_id(SHEET_PIECES))
            pieces.append(piece)
        new = _Registered(row, piece.id, turn.edits.new_id(SHEET_EDITIONS), kind, folder)
        names.setdefault(piece.id, {})[new.edition_id] = label
        owned |= {folder} - {""}
        registered.append(new)
    _write_new_rows(turn, content, {piece.id: piece for piece in pieces}, existing, registered)
    composers.add(str(new.row.values["composer"]) for new in registered)
    turn.edits.show_changes()
    return registered


def _original_folders(turn: _Turn, row: _NewRow) -> Set[str]:
    """複製一列來改時，跟著複製過來的、原本那個版本的資料夾：不當成人貼上的（同 catalog_numbering 的 copied_references）"""
    original = turn.original(row.shown)
    if original is None:
        return set()
    own = {
        edition.drive_folder_id.strip() for editions in turn.content.editions_of.values() for edition in editions
        if edition.id == original.id
    }
    return (own | {drive_id_of(original.cells["folder"])}) - {""}


def _edition_problem(names: Mapping[str, str], label: str) -> Optional[UndecidedKind]:
    """既有曲目加一個叫 label 的版本有什麼不行；可以時為 None

    Args:
        names: 曲目現有的版本 → 名稱
        label: 新版本的名稱
    """
    if not label:
        return UndecidedKind.INDISTINCT
    after = {**names, NEW_EDITION: label}
    if edition_names(after).ok:
        return None
    return UndecidedKind.UNNAMED_EDITION if edition_names(after, [NEW_EDITION]).ok else UndecidedKind.EDITION_NAME


def _write_new_rows(
    turn: _Turn, content: CatalogContent, pieces: Mapping[str, Piece], existing: Set[str], registered: Sequence[_Registered],
) -> None:
    """把登記了的列寫成曲目、版本與時長；曲目其餘的欄先跟同一首的列合成一個值（_shared_values）

    Args:
        turn: 這次收進
        content: 既有的格子改好之後的譜庫內容
        pieces: 曲目編號 → 曲目，含這次新登記的
        existing: 原本就有的曲目的編號
        registered: 登記了的列
    """
    of_piece: Dict[str, List[_Registered]] = {}
    for new in registered:
        of_piece.setdefault(new.piece_id, []).append(new)
    new_pieces = []
    durations: List[Tuple[str, str, int]] = []
    numbers = {piece.id: row for row, piece in numbered_models(turn.edits.tables[SHEET_PIECES], SHEET_PIECES, Piece)}
    for piece_id, rows in of_piece.items():
        piece = pieces[piece_id]
        values = _shared_values(turn, content, piece, piece_id in existing, rows)
        duration = values.pop("duration", None)
        columns = {_PIECE_FIELDS[key]: str(value) for key, value in values.items()}
        if piece_id in existing:
            for column, value in columns.items():
                turn.edits.set(SHEET_PIECES, numbers[piece_id], column, value)
        else:
            new_pieces.append({
                "id": piece_id, "title": piece.title, "composer_id": piece.composer_id, "arranger": piece.arranger,
                "distinction": piece.distinction, **columns,
            })
        if duration:
            edition = active_edition(piece, content.editions_of.get(piece_id, []))
            durations.append((piece_id, edition.id if edition else rows[0].edition_id, int(str(duration))))
    add_editions(turn.edits, [{
        "id": new.edition_id, "piece_id": new.piece_id, "edition_label": str(new.row.values["label"]),
        "drive_folder_id": new.folder, "notes": str(new.row.values.get("edition_notes", "")),
    } for new in registered], new_pieces)
    for piece_id, edition_id, seconds in durations:
        _write_duration(turn, content.durations, piece_id, edition_id, None, seconds)
    turn.found.folders += [NewFolder(new.edition_id, new.piece_id) for new in registered if not new.folder]


def _shared_values(
    turn: _Turn, content: CatalogContent, piece: Piece, exists: bool, rows: Sequence[_Registered],
) -> Dict[str, object]:
    """同一首新增的幾列在曲目其餘的欄（_SHARED）填的，合成要寫進曲目的值；判斷不了的記在那一列的 left

    空白的不看；加在既有曲目上的列，複製過來、沒改過的也不看。曲目原本有值的不改：填了不同的值時不知道是要改整首還是
    寫錯，由人選。幾列填了不同的值也一樣。

    Returns:
        欄的鍵 → 要寫的值
    """
    values: Dict[str, object] = {}
    for key in _SHARED:
        column = next(column for column in turn.page.columns if column.key == key)
        if key == "duration":
            current: object = content.durations.whole(piece.id)
        else:
            current = str(getattr(piece, _PIECE_FIELDS[key])).strip()
        typed = [
            new for new in rows if new.row.values.get(key) and not (exists and _as_copied(turn, new.row.shown, column))
        ]
        if current:
            for new in typed:
                if new.row.values[key] != current:
                    new.left[key] = UndecidedKind.BOTH_CHANGED
        elif len({new.row.values[key] for new in typed}) > 1:
            for new in typed:
                new.left[key] = UndecidedKind.ROWS_DIFFER
        elif typed:
            values[key] = typed[0].row.values[key]
            if exists:
                typed[0].filled.add(key)
    return values


def _as_copied(turn: _Turn, shown: ShownRow, column: PageColumn) -> bool:
    """這一格是不是從原本那列複製過來、沒改過的"""
    record = turn.record_of(shown.copied) if shown.copied else None
    last = record.cells.get(column.key) if record else None
    return last is not None and cell_identity(column, last) == cell_identity(column, shown.cells[column.key])


def _accept_row(turn: _Turn, new: _Registered, after: CatalogContent, composers: _Composers) -> None:
    """新增的一列登記好了：記下它的每一格收進之後的內容、看不懂與判斷不了的格子，與要讓人看到的"""
    row = turn.rows_of(after)[new.edition_id]
    shown = replace(new.row.shown, id=new.edition_id)
    # 跟既有的值不同的當成不知道上次寫的是什麼，下次才不會被當成人改的
    disputed = frozenset(key for key, kind in new.left.items() if kind is UndecidedKind.BOTH_CHANGED)
    turn.found.registered_on(turn.page)[new.edition_id] = RegisteredRow(shown, disputed)
    accepted = turn.found.accepted_on(turn.page)
    listed = _EDITION_FIELDS if new.kind is AddedKind.EDITION else (*_PIECE_FIELDS, "duration", *_EDITION_FIELDS)
    fields = []
    for column in editable_columns(turn.page):
        key, value = column.key, _displayed(row.cells[column.key])
        if column in new.row.unread:
            turn.unreadable(turn.spot(row, shown, column, after), shown.cells[key], value, column, new=True)
        elif key in new.left:
            turn.undecided(new.left[key], row, shown, column, after)
        else:
            accepted[(new.edition_id, key)] = row.cells[key]
            if key in new.filled:
                turn.found.taken.append(TakenCell(turn.spot(row, shown, column, after), "", value))
            elif key in listed and key not in ("title", "folder") and value:
                fields.append((column.names[_language(after.locale)], value))
    notes = [TakenNote.COMPOSER_ADDED] if composers.is_new(str(new.row.values["composer"])) else []
    if new.folder:
        notes.append(TakenNote.FOLDER_LINKED)
    turn.found.added.append(AddedRow(
        turn.spot(row, shown, content=after), new.kind, tuple(fields), tuple(notes), new.row.shown.id,
    ))


# 頁的名稱 → 收這一頁的函式；沒有的頁還收不進，人改的與新增的列原樣留著
_TAKERS: Dict[str, Callable[[_Turn], None]] = {SHEET_OVERVIEW: _take_overview}
