# -*- coding: utf-8 -*-
"""
收進：把人直接在給人看的頁上改的格子與新增的列讀進譜庫（GLOSSARY.md 的「收進」、ADR 0007）

寫入出口（services/catalog_writer.py）每次寫入前對每一頁呼叫 take_in_page：以三方比對（core/catalog_page_compare.py）
找出人改過的格子，走跟泠靈裡編輯相同的規則，把改動放進同一次寫入（SheetEdits），所以收進與頁的更新全成或全不成。
這裡只吃資料、回傳資料；貼上的連結是哪個檔案或資料夾由呼叫端查（look_up）。

一次收進的結果是 TakeIn：

- report：要讓人看到的（TakeInReport）。收進的修改、新增的列、看不懂的值、判斷不了的改動、欄位被移動過而整頁不收的頁。
  每一種都只寫頁、哪一筆與欄，不管是哪一頁。判斷不了的（少了一列也是）由人選，形狀在 core/catalog_decisions.py；人選了之後
  settle_decisions 照著改讀到的頁，再照平常收一次
- accepted：收進了的格子與收進之後譜庫的內容，交給 PageReading.changes 更新頁與頁面紀錄
- registered：登記成一筆的、人新增的列，之後就是那一筆在頁上的列
- renames、folders：名稱要跟著改的資料夾，與新版本還沒建立的資料夾；Drive 不在試算表的請求裡，先跟著收進一起記在頁面紀錄
  工作表（RENAMES_PAGE、FOLDERS_PAGE），做好才刪掉那筆，回應沒收到或中途斷線時下次接著做。要建立的連同預先要到的
  Drive ID 一起記，重做時建不出第二個

每一頁怎麼收在 _TAKERS：頁的名稱 → 收這一頁的函式；沒有的頁照樣比對、更新，人改的原樣留在頁上。
收不收得進看的是全部的改動放在一起之後的樣子，依譜庫的順序，不看列在頁上的順序，排序過的頁結果相同。
編制與分譜、演出在曲目總覽之後收，同一次新登記的曲目也對得到；曲名與版本怎麼對在 _Titles，兩頁相同，對不上的等人選。
曲目總覽新增的列在既有的格子都改好之後才看：跟既有的（或同一次前面的列）是同一首的是新版本，其餘是新曲目；整列收或整列不收，
不收的原樣留在頁上、編號仍空白，下次再看。

使用範例：
    from core.catalog_take_in import TakeIn, misplaced_column, take_in_page
    found = TakeIn()
    blocked = misplaced_column(OVERVIEW, grid, records, locale)   # 欄位被移動過時不收也不寫這一頁
    take_in_page(OVERVIEW, reading, batch, look_up, found)
    changes = reading.changes(OVERVIEW.rows(content), found.accepted_on(OVERVIEW), found.unread_on(OVERVIEW))
"""
import json
import os
import traceback
from copy import copy
from dataclasses import dataclass, field, fields, replace
from enum import Enum
from typing import Callable, Collection, Dict, Hashable, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_constants import (
    CATALOG_TRUE, DRIVE_FOLDER_MIME, DRIVE_PDF_MIME, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_INSTRUMENTATION_LOG, SHEET_MENU,
    SHEET_OVERVIEW, SHEET_PAGE_RECORD, SHEET_PARTS, SHEET_PARTS_PAGE, SHEET_PERFORMANCES, SHEET_PERFORMANCES_PAGE, SHEET_PIECES,
    PerformanceStatus,
)
from core.catalog_decisions import (
    Choice, ChoiceField, Comparison, Dropped, Original, PageSpot, Phrase, Picked, PutBack, Removed, Settled, Step, Typed,
    UndecidedChange, UndecidedKind, matched, phrase,
)
from core.catalog_display import (
    NEW_EDITION, composer_name, composer_named, edition_folder_name, edition_names, indistinct_piece, link_edition_text,
    movement_text, piece_folder_name, text_key,
)
from core.catalog_durations import PieceDurations, write_duration
from core.catalog_edits import SheetEdits
from core.catalog_errors import exception_message
from core.catalog_models import Composer, DriveFile, Edition, Part, Performance, Piece, active_edition, sort_order_key
from core.catalog_numbering import is_numbered
from core.catalog_page_compare import (
    CellChange, CellKey, LostCell, PageReading, PageRecord, RegisteredRow, ShownRow, as_added, cell_identity, compare_cell,
    editable_columns,
)
from core.catalog_pages import (
    CatalogContent, LinkedText, Page, PageColumn, PageRow, drive_id_of, is_score_row, score_row_id,
)
from core.catalog_performances import parse_performance_date, parse_performance_status
from core.catalog_register import add_editions, add_score, register_file
from core.catalog_removal import REMOVALS
from core.catalog_rows import numbered_models, read_models
from core.catalog_sync import SyncField, SyncItem, WriteSource, change_log_record, duration_log_record
from core.catalog_voices import headcount_cells, next_sort_order, part_headcount, parts_at, score_part, voice_parts
from core.constants import LOCALE_EN, LOCALE_ZH_TW
from core.locale import t, t_in
from core.log_entry import now_text
from core.models import Headcount, parse_duration
from core.voice_names import same_voice

# 頁面紀錄工作表的「頁」欄裡，記著還沒跟著改名的資料夾的列（不是頁的名稱）
RENAMES_PAGE = "資料夾改名"
# 同上，記著新版本還沒建立的資料夾的列
FOLDERS_PAGE = "建立資料夾"
# 按鈕上寫出一格的內容時，最多幾個字
_QUOTED = 24


# --- 要讓人看到的 ---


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
        moved_to: 那一筆改屬於的另一首曲目的編號（演出改了曲名）；沒有換時為空字串
    """
    spot: PageSpot
    old: str
    new: str
    notes: Tuple[TakenNote, ...] = ()
    folder_of: str = ""
    moved_to: str = ""


class AddedKind(Enum):
    """收進的一列是什麼"""
    PIECE = "piece"        # 新曲目
    EDITION = "edition"    # 既有曲目的新版本
    VOICE = "voice"        # 新聲部
    SCORE = "score"        # 還沒有聲部的一處的總譜
    PERFORMANCE = "performance"    # 一場演出


@dataclass(frozen=True)
class AddedRow:
    """收進的一列

    Attributes:
        spot: 哪一列；編號是登記好的那一筆的
        kind: 哪一種（新曲目、新版本、聲部、總譜或演出）
        fields: 填了哪些欄：（欄名，譜庫的寫法），曲名與樂譜除外；新版本只列版本的欄，新聲部只列人數、分譜（檔名）與備註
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
        hint: 該怎麼寫（欄名的說明或固定的選項，照譜庫目錄的欄位語言）；都沒有時為空字串
        formula: 這一格是公式
        new: 這次才看到（還沒標過紅底）；整列不收的不標紅底，一律當成看過了，打開譜庫時才列出
    """
    spot: PageSpot
    typed: str
    kept: str
    hint: str = ""
    formula: bool = False
    new: bool = True


@dataclass(frozen=True)
class RestoredRow:
    """人刪掉（或整列清空）、不能刪而直接放回的一列

    Attributes:
        spot: 哪一列
        reason: 為什麼不能刪
    """
    spot: PageSpot
    reason: Phrase


@dataclass(frozen=True)
class DiscardedCell:
    """人改過、沒有地方收的一格：那一筆已經不在譜庫（舊版泠靈刪掉了），頁上那一列也跟著刪掉

    Attributes:
        spot: 哪一處，照上次寫進頁的內容
        typed: 人打的字
        old: 上次寫的
    """
    spot: PageSpot
    typed: str
    old: str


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
class FailedPage:
    """收進時程式出錯的一頁：這次不收也不寫，其他頁與譜庫照常，下次再試

    Attributes:
        page: 頁的名稱
        message: 出了什麼錯、在程式的哪裡，寫進「查看」與紀錄檔
    """
    page: str
    message: str

    @classmethod
    def of(cls, page: str, error: Exception) -> "FailedPage":
        """以收這一頁時丟出的例外建立"""
        place = traceback.extract_tb(error.__traceback__)[-1]
        return cls(page, f"{exception_message(error)} ({os.path.basename(place.filename)}:{place.lineno})")


@dataclass(frozen=True)
class TakeInReport:
    """一次收進要讓人看到的，不分是哪一頁

    Attributes:
        taken: 收進的修改
        added: 登記了的列
        unread: 看不懂的值
        undecided: 判斷不了、等人選的
        blocked: 整頁不收的頁
        restored: 不能刪、直接放回的列
        failed: 收進時程式出錯、這次不收的頁
        discarded: 那一筆已經不在譜庫、沒有地方收的
        relisted: undecided 裡有幾處是人選好了、寫入前卻又變了，沒有照做的
    """
    taken: Tuple[TakenCell, ...] = ()
    added: Tuple[AddedRow, ...] = ()
    unread: Tuple[UnreadCell, ...] = ()
    undecided: Tuple[UndecidedChange, ...] = ()
    blocked: Tuple[BlockedPage, ...] = ()
    restored: Tuple[RestoredRow, ...] = ()
    failed: Tuple[FailedPage, ...] = ()
    discarded: Tuple[DiscardedCell, ...] = ()
    relisted: int = 0

    def __bool__(self) -> bool:
        """有沒有要讓人看到的"""
        return bool(
            self.taken or self.added or self.unread or self.undecided or self.blocked or self.restored or self.failed
            or self.discarded
        )

    def only_new(self) -> "TakeInReport":
        """拿掉之前就看過的：已經標過紅底的看不懂的值，與還沒決定的改動（打開譜庫時才再列出）"""
        return replace(self, unread=tuple(cell for cell in self.unread if cell.new), undecided=(), relisted=0)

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
            self.restored + later.restored, later.failed, self.discarded + later.discarded,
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
    restored: List[RestoredRow] = field(default_factory=list)
    failed: List[FailedPage] = field(default_factory=list)
    discarded: List[DiscardedCell] = field(default_factory=list)
    # 頁的名稱 → 收進時在譜庫裡的每一列（編號）
    known: Dict[str, Set[str]] = field(default_factory=dict)
    # 「選單」裡先不改寫的曲目：人照原本的寫法填了曲名，還分不出是哪一首
    menu_kept: Set[str] = field(default_factory=set)
    accepted: Dict[str, Dict[CellKey, LinkedText]] = field(default_factory=dict)
    registered: Dict[str, Dict[str, RegisteredRow]] = field(default_factory=dict)
    renames: List[FolderRename] = field(default_factory=list)
    folders: List[NewFolder] = field(default_factory=list)
    # 判斷不了的（哪一頁，怎麼寫），等全部的頁都收完才寫（照收進之後的譜庫內容）：下次比對時內容沒變，寫出來的才相同。
    # 只有打開譜庫時才寫，那時每一筆都有編號了
    waiting: List[Tuple[str, Callable[[CatalogContent], UndecidedChange]]] = field(default_factory=list)

    def copy(self) -> "TakeIn":
        """現在收進的這些的另一份：之後加進來的不影響它"""
        return replace(self, **{each.name: copy(getattr(self, each.name)) for each in fields(self)})

    @property
    def changes_page(self) -> bool:
        """頁要不要跟著改：有收進的、要放回的，或有還沒標紅底的看不懂的值"""
        return bool(any(self.accepted.values()) or self.restored or any(cell.new for cell in self.unread))

    def accepted_on(self, page: Page) -> Dict[CellKey, LinkedText]:
        """一頁裡收進的格子（編號是頁上讀到的）與收進之後譜庫的內容"""
        return self.accepted.setdefault(page.title, {})

    def registered_on(self, page: Page) -> Dict[str, RegisteredRow]:
        """一頁裡登記了的、人新增的列：登記好的編號 → 哪一列"""
        return self.registered.setdefault(page.title, {})

    def unread_on(self, page: Page) -> Set[CellKey]:
        """一頁裡看不懂的格子"""
        return {(cell.spot.row_id, cell.spot.key) for cell in self.unread if cell.spot.page == page.title}

    def restored_on(self, page: Page) -> Set[str]:
        """一頁裡直接放回的列（編號）"""
        return {row.spot.row_id for row in self.restored if row.spot.page == page.title}

    def settle(self, page: Page, settled: Set[CellKey], row_ids: Set[str]) -> None:
        """只留下真的收進了的：同一次寫入裡又被泠靈改成別的值的（不在 settled 裡）或刪掉的（不在 row_ids 裡），不說收進了"""
        self.restored = [row for row in self.restored if row.spot.page != page.title or row.spot.row_id in row_ids]
        self.added = [row for row in self.added if row.spot.page != page.title or row.spot.row_id in row_ids]
        self.taken = [
            cell for cell in self.taken
            if cell.spot.page != page.title or (cell.spot.row_id, cell.spot.key) in settled
        ]

    def discard(self, page: Page, lost: Sequence[LostCell], wanted: Sequence[PageRow], locale: str) -> None:
        """記下一頁裡沒有地方收的格子；那一筆已經不在譜庫，所以照上次寫進頁的內容寫是哪一筆

        收進時還在、在同一次寫入裡被泠靈刪掉的不算：人自己刪的。還沒有版本的曲目那一列換成第一個版本的那一列時，
        曲目還在，沒收進的照樣列。

        Args:
            page: 哪一頁
            lost: 要刪掉的列裡沒收進的格子
            wanted: 這次寫入之後頁上應該有的每一列
            locale: 譜庫目錄的欄位語言
        """
        pieces = {row.piece_id for row in wanted}
        lost = [
            cell for cell in lost
            if cell.record.id not in self.known.get(page.title, ()) or cell.record.id == cell.record.piece_id in pieces
        ]
        record_text = _RECORDS.get(page.title, lambda cells: _displayed(cells["label"]))
        for cell in lost:
            last = {column.key: cell.record.cells.get(column.key) or LinkedText() for column in page.columns}
            self.discarded.append(DiscardedCell(
                PageSpot(
                    page.title, cell.record.id, cell.column.key, cell.record.piece_id,
                    _displayed(last["title"] if "title" in last else last["piece"]), record_text(last),
                    cell.column.names[_language(locale)],
                ),
                _displayed(cell.typed), _displayed(last[cell.column.key]),
            ))

    def list_undecided(self, after: CatalogContent) -> None:
        """全部的頁都收完了：寫出判斷不了的每一處；after 是收進之後的譜庫內容"""
        for page, describe in self.waiting:
            try:
                self.undecided.append(describe(after))
            except Exception as error:
                self.failed.append(FailedPage.of(page, error))

    def report(self, stale: Sequence[Picked] = ()) -> TakeInReport:
        """要讓人看到的；stale 是人選了、沒有照做的"""
        places = {change.place for change in self.undecided}
        return TakeInReport(
            tuple(self.taken), tuple(self.added), tuple(self.unread), tuple(self.undecided), tuple(self.blocked),
            tuple(self.restored), tuple({page.page: page for page in self.failed}.values()),
            tuple(self.discarded),
            sum(decision.change.place in places for decision in stale),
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
    page: Page, reading: PageReading, edits: SheetEdits, look_up: Callable[[str], Optional[DriveFile]], found: TakeIn,
) -> None:
    """收進一頁上人改過的格子與新增的列：改動放進 edits（之後 edits.tables 就是收進之後的內容），結果加進 found

    Args:
        page: 哪一頁
        reading: 讀到的這一頁
        edits: 這次寫入；頁的內容要的工作表都讀了全部的欄
        look_up: 一個 Drive ID 是哪個檔案或資料夾；譜庫帳號讀不到或在垃圾桶裡時為 None
        found: 結果
    """
    taker = _TAKERS.get(page.title)
    if taker is not None:
        turn = _Turn(page, reading, edits, look_up, found)
        found.known[page.title] = {row.id for row in turn.before}
        turn.ask_about_originals()
        taker(turn)


def settle_decisions(
    readings: Mapping[str, PageReading], edits: SheetEdits, undecided: Iterable[UndecidedChange], decisions: Sequence[Picked],
) -> List[Picked]:
    """照人選的改讀到的頁（像是人本來就在頁上這樣改的）與譜庫，之後照平常收進；移除的先做，空出來的曲名才用得了

    Args:
        readings: 頁的名稱 → 讀到的那一頁
        edits: 這次寫入，還沒收進
        undecided: 以同一份內容試收一次，判斷不了的（core/catalog_decisions.py 的 matched）
        decisions: 人選的

    Returns:
        已經不是同一回事、沒有照做的
    """
    chosen, stale = matched(undecided, decisions)
    steps = [
        (change.spot.page, step, dict(decision.values)) for change, decision in chosen
        for step in change.choices[decision.choice].steps
    ]
    for page, step, _ in steps:
        if isinstance(step, Removed):
            REMOVALS[page].remove(edits, step.row_id)
            edits.show_changes()
    for page, step, values in steps:
        reading = readings[page]
        if isinstance(step, Typed):
            reading.type_in(step.row_id, step.key, LinkedText(values[step.field].strip()) if step.field else step.cell)
        elif isinstance(step, Settled):
            reading.settle(step.row_id, step.key, step.cell)
        elif isinstance(step, Dropped):
            reading.drop(step.row_id)
        elif isinstance(step, PutBack):
            reading.put_back(step.row_id)
        elif isinstance(step, Original):
            reading.choose_original(step.row_id, step.number)
    return stale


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
        self, page: Page, reading: PageReading, edits: SheetEdits, look_up: Callable[[str], Optional[DriveFile]],
        found: TakeIn,
    ):
        self.page = page
        self.edits = edits
        self._look_up = look_up
        self.found = found
        self.content = CatalogContent(edits.tables, edits.locale)
        # 收進之前頁上應該有的每一列，依譜庫的順序
        self.before: List[PageRow] = page.rows(self.content)
        self._reading = reading
        shown = reading.shown_for(self.before)
        self._shown = {row.id: shown[row.id] or reading.typed_missing(row) for row in self.before}
        # 頁上少了的與整列清空的，列的編號
        self._gone: List[str] = []
        # 收進之後的內容與它的每一列（accept 用；每一處修改都是同一份內容，只算一次）
        self._after: Optional[Tuple[CatalogContent, Dict[str, PageRow]]] = None

    def is_folder(self, file_id: str) -> bool:
        """一個 Drive ID 是不是讀得到的資料夾"""
        file = self._look_up(file_id)
        return file is not None and file.mime_type == DRIVE_FOLDER_MIME

    def pdf(self, file_id: str) -> Optional[DriveFile]:
        """一個 Drive ID 指到的 PDF；讀不到或不是 PDF 時為 None"""
        file = self._look_up(file_id)
        return file if file is not None and file.mime_type == DRIVE_PDF_MIME else None

    def edited(
        self, readers: Mapping[str, Callable[[LinkedText], object]],
        locked: Callable[[PageRow, PageColumn], str] = lambda row, column: "",
    ) -> List[_Edit]:
        """人改過、看得懂的格子，依譜庫的順序；看不懂的記進結果，整列的內容都清掉的那一列等人選

        Args:
            readers: 欄的鍵 → 把一格讀成值的函式，看不懂時丟出 ValueError；沒給的欄是去掉前後空白的文字
            locked: （哪一列，哪一欄）→ 不能在這一頁改的原因，可以改時為空字串；改了的當成看不懂的值
        """
        found: List[_Edit] = []
        columns = editable_columns(self.page)
        for row in self.before:
            shown = self._shown[row.id]
            if shown is None:
                continue
            if all(shown.cells[column.key] == LinkedText() for column in columns):
                self._ask_about_gone(UndecidedKind.EMPTIED, row)
                continue
            record = self.record_of(shown.id)
            for column in columns:
                cell = shown.cells[column.key]
                last = record.cells.get(column.key) if record else None
                change = compare_cell(column, cell, last, row)
                if change in (CellChange.NONE, CellChange.CATALOG):
                    continue
                reason = locked(row, column)
                reader = _same_as(row.cells[column.key]) if reason else readers.get(column.key, _text)
                try:
                    value = _read(cell, reader)
                except ValueError:
                    self.unreadable(
                        self.spot(row, shown.id, column), cell, _displayed(row.cells[column.key]), column,
                        new=record is None or column.key not in record.marked, hint=reason,
                    )
                    continue
                # 兩邊改成同一個值、只是寫法不同的（5 與 5:00）不必問
                clash = change is CellChange.BOTH and not _means(row.cells[column.key], reader, value)
                found.append(_Edit(row, shown, column, value, clash))
        return found

    def ask_about_originals(self) -> None:
        """編號重複、分不出哪一列是原本的（PageReading.contested）等人選，那幾列都不收；那一筆已經不在譜庫時沒有什麼好分的，
        取最前面的"""
        rows = {row.id: row for row in self.before}
        for row_id, contested in list(self._reading.contested.items()):
            if row_id in rows:
                self._ask_about_original(rows[row_id], contested)
            else:
                self._reading.choose_original(row_id, contested[0].number)

    def _ask_about_original(self, row: PageRow, contested: Sequence[ShownRow]) -> None:
        """編號重複的幾列等人選哪一列是原本的，並排寫出跟上次寫的不同的欄"""
        record = self.record_of(row.id)
        columns = [
            column for column in editable_columns(self.page)
            if len({cell_identity(column, shown.cells[column.key]) for shown in contested}) > 1
        ]
        last = {column.key: (record.cells.get(column.key) if record else None) or LinkedText() for column in columns}
        names = [phrase("take_in.row", number=shown.number) for shown in contested]

        def describe(content: CatalogContent) -> UndecidedChange:
            """每一列一個選擇"""
            now = self.now(content, row)
            return UndecidedChange(
                self.spot(now, row.id, content=content), UndecidedKind.ORIGINAL, phrase("decide.why.original"),
                tuple(
                    Choice(phrase("decide.is_original", row=name), (Original(row.id, shown.number),))
                    for name, shown in zip(names, contested)
                ),
                Comparison((phrase("decide.side.original"), *names), tuple(
                    (column.names[_language(content.locale)],
                     (_displayed(last[column.key]), *(_displayed(shown.cells[column.key]) for shown in contested)))
                    for column in columns
                )),
            )
        self.undecide(describe)

    def ask_about_missing(self) -> None:
        """頁上少了的列都等人選：放回或從譜庫移除；不能移除的直接放回"""
        for row in self._reading.missing_rows(self.before):
            self._ask_about_gone(UndecidedKind.MISSING, row)

    def _ask_about_gone(self, kind: UndecidedKind, row: PageRow) -> None:
        """少了或清空的一列等人選，放回時照譜庫現在的內容；不能移除的（Removal.kept）沒有選擇，直接放回"""
        reason = REMOVALS[self.page.title].kept(row)
        if reason is not None:
            self.found.restored.append(RestoredRow(self.spot(row, row.id), reason))
            if kind is UndecidedKind.EMPTIED:
                accepted = self.found.accepted_on(self.page)
                accepted.update({(row.id, column.key): row.cells[column.key] for column in editable_columns(self.page)})
            return
        self._gone.append(row.id)

        def describe(content: CatalogContent) -> UndecidedChange:
            """放回，或從譜庫移除"""
            now = self.now(content, row)
            emptied = kind is UndecidedKind.EMPTIED
            restored = [Typed(now.id, column.key, now.cells[column.key]) for column in editable_columns(self.page)]
            return UndecidedChange(
                self.spot(now, now.id, content=content), kind,
                phrase("decide.why.emptied") if emptied else phrase("decide.why.missing"),
                (
                    Choice(phrase("decide.put_back"), (*(restored if emptied else ()), PutBack(now.id))),
                    Choice(
                        phrase("decide.remove"), (Removed(now.id),),
                        note=REMOVALS[self.page.title].note(content, now.id, self._gone), danger=True,
                    ),
                ),
                basis=tuple(_displayed(now.cells[column.key]) for column in self.page.columns if column.key in now.cells),
            )
        self.undecide(describe)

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

    def unreadable(
        self, spot: PageSpot, cell: LinkedText, kept: str, column: PageColumn, new: bool, hint: str = "",
    ) -> None:
        """記下看不懂的一格；hint 是不能在這裡改的原因，省略時是該怎麼寫"""
        self.found.unread.append(UnreadCell(
            spot, _displayed(cell), kept, hint or _how_to_write(column, self.content.locale), cell.formula, new,
        ))

    def agreed(self, edits: Iterable[_Edit], owner_of: Callable[[_Edit], str]) -> Dict[Tuple[str, str], List[_Edit]]:
        """同一筆的同一欄（在幾列都有）合成一個改動：（哪一筆，欄的鍵）→ 改了它的每一格，值都相同；
        譜庫也改過，或幾列改成不同的值時判斷不了"""
        groups: Dict[Tuple[str, str], List[_Edit]] = {}
        for edit in edits:
            groups.setdefault((owner_of(edit), edit.column.key), []).append(edit)
        agreed = {}
        for key, group in groups.items():
            clash = any(edit.clash for edit in group)
            if clash or any(edit.value != group[0].value for edit in group):
                self.ask_which_value(
                    UndecidedKind.BOTH_CHANGED if clash else UndecidedKind.ROWS_DIFFER, group[0].column,
                    [(edit.row, edit.shown.cells[edit.column.key]) for edit in group], shared=key[0] != group[0].row.id,
                )
            else:
                agreed[key] = group
        return agreed

    def ask_which_value(
        self, kind: UndecidedKind, column: PageColumn, typed: Sequence[Tuple[PageRow, LinkedText]], shared: bool,
    ) -> None:
        """同一欄有幾個不同的值，等人選用哪一個

        Args:
            kind: BOTH_CHANGED（譜庫也改過，可以用譜庫的）或 ROWS_DIFFER（幾列改成不同的值）
            column: 哪一欄
            typed: 填了的每一列與填的內容
            shared: 這一欄是幾列共用的（例如曲目的欄，各版本的列都有）
        """
        last = self.record_of(typed[0][0].id)

        def describe(content: CatalogContent) -> UndecidedChange:
            """頁上每個不同的值一個選擇，譜庫也改過時加上譜庫的"""
            order = list(self.rows_of(content))
            rows = sorted(((self.now(content, row), cell) for row, cell in typed), key=lambda pair: order.index(pair[0].id))
            catalog = rows[0][0].cells[column.key]
            both = kind is UndecidedKind.BOTH_CHANGED
            original = (last.cells.get(column.key) if last else None) if both else catalog
            differing: Dict[str, Tuple[PageRow, LinkedText]] = {}
            for row, cell in rows:
                differing.setdefault(cell_identity(column, cell), (row, cell))
            names = [
                phrase("decide.side.page") if len(differing) == 1 else
                phrase("decide.text", text=self.spot(row, row.id, content=content).record or t("take_in.row", number=index))
                for index, (row, _) in enumerate(differing.values(), start=1)
            ]
            sides = [
                *([(phrase("decide.side.original"), original)] if original is not None else []),
                *zip(names, (cell for _, cell in differing.values())),
                *([(phrase("decide.side.catalog"), catalog)] if both else []),
            ]
            settled = [Settled(row.id, column.key, catalog) for row, _ in rows]
            choices = [
                Choice(
                    phrase("decide.use.page", value=_quoted(cell)) if len(differing) == 1 else phrase("decide.use.row", row=name),
                    (*(Typed(row.id, column.key, cell) for row, _ in rows), *settled),
                )
                for name, (_, cell) in zip(names, differing.values())
            ]
            if both:
                choices.append(Choice(
                    phrase("decide.use.catalog", value=_quoted(catalog)),
                    tuple(Typed(row.id, column.key, catalog) for row, _ in rows),
                ))
            spot = self.spot(rows[0][0], rows[0][0].id, column, content)
            return UndecidedChange(
                replace(spot, record="") if shared else spot, kind,
                phrase("decide.why.rows_differ") if not both else
                phrase("decide.why.both_changed") if original is not None else phrase("decide.why.not_the_same"),
                tuple(choices),
                Comparison(tuple(name for name, _ in sides), ((spot.column, tuple(_displayed(cell) for _, cell in sides)),)),
            )
        self.undecide(describe)

    def undecide(self, describe: Callable[[CatalogContent], UndecidedChange]) -> None:
        """判斷不了的一處，頁上原樣留著；describe 等全部的頁都收完，以收進之後的譜庫內容寫出怎麼了、有哪些選擇"""
        self.found.waiting.append((self.page.title, describe))

    def now(self, content: CatalogContent, row: PageRow) -> PageRow:
        """一列在 content 裡的樣子；還沒有版本的曲目有了第一個版本時是那個版本的列"""
        rows = self.rows_of(content)
        return rows.get(row.id) or next((other for other in rows.values() if other.piece_id == row.piece_id), row)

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
            spot = self.spot(first.row, first.shown.id, first.column, after)
            now = rows[now_ids.get(first.row.id, first.row.id)].piece_id
            self.found.taken.append(TakenCell(
                spot, _displayed(old), _displayed(new), notes, folder_of, now if now != first.row.piece_id else "",
            ))

    def rows_of(self, after: CatalogContent) -> Dict[str, PageRow]:
        """收進之後頁上應該有的每一列（編號 → 列）"""
        if self._after is None or self._after[0] is not after:
            self._after = (after, {row.id: row for row in self.page.rows(after)})
        return self._after[1]

    def added_spot(self, shown: ShownRow, title_key: str, column: Optional[PageColumn] = None) -> PageSpot:
        """人新增、還沒登記的一列：哪一筆寫填的曲名，沒填時寫第幾列"""
        record_text = _RECORDS.get(self.page.title)
        return PageSpot(
            self.page.title, shown.id, column.key if column else "", "",
            shown.cells[title_key].text.strip() or t("take_in.row", number=shown.number),
            record_text(shown.cells) if record_text else "",
            column=column.names[_language(self.content.locale)] if column else "",
        )

    def spot(
        self, row: PageRow, row_id: str, column: Optional[PageColumn] = None, content: Optional[CatalogContent] = None,
    ) -> PageSpot:
        """頁上的一處，row_id 是那一列在頁上的編號；曲目有兩個以上版本時寫出是哪個版本，_RECORDS 裡的頁寫它的那一種。
        content 是照哪一份譜庫內容寫，省略時是收進之前的"""
        record_text = _RECORDS.get(self.page.title)
        if record_text is not None:
            record = record_text((self.rows_of(content).get(row.id, row) if content else row).cells)
        else:
            editions = (content or self.content).editions_of.get(row.piece_id, [])
            edition = next((edition for edition in editions if edition.id == row.id), None)
            record = link_edition_text(edition, editions) if edition else ""
        content = content or self.content
        return PageSpot(
            self.page.title, row_id, column.key if column else "", row.piece_id,
            content.piece_texts.get(row.piece_id, ""), record, column.names[_language(content.locale)] if column else "",
        )


def _language(locale: str) -> int:
    """欄名與說明用哪一種語言寫的那一個"""
    return 1 if locale == LOCALE_EN else 0


def _how_to_write(column: PageColumn, locale: str) -> str:
    """一欄該怎麼寫：欄名的說明，沒有說明時是固定的選項；都沒有時為空字串"""
    language = _language(locale)
    return column.notes[language] if column.notes else t_in(locale, "take_in.separator").join(
        names[language] for names in column.choices
    )


def _read(cell: LinkedText, reader: Callable[[LinkedText], object]) -> object:
    """以 reader 讀一格；公式一律看不懂

    Raises:
        ValueError: 看不懂
    """
    if cell.formula:
        raise ValueError(f"a formula: {cell.text}")
    return reader(cell)


def _means(cell: LinkedText, reader: Callable[[LinkedText], object], value: object) -> bool:
    """譜庫的一格讀出來是不是 value；譜庫裡的也看不懂時（例如在泠靈裡填的日期）不是"""
    try:
        return _read(cell, reader) == value
    except ValueError:
        return False


def _same_as(kept: LinkedText) -> Callable[[LinkedText], str]:
    """不能在頁上改的欄：只有前後空白不同時算沒改，其餘看不懂"""
    def read(cell: LinkedText) -> str:
        """跟 kept 相同時交回文字"""
        if cell.text.strip() != kept.text:
            raise ValueError(f"not changed here: {cell.text}")
        return kept.text
    return read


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


def _quoted(cell: LinkedText) -> Phrase:
    """按鈕上寫出一格的內容：加引號，太長時只寫開頭"""
    text = _displayed(cell)
    if not text:
        return phrase("catalog.list.blank")
    return phrase("decide.quoted", text=text if len(text) <= _QUOTED else text[:_QUOTED] + "…")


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

# 兩列並排比較時寫出來的欄
_COMPARED = ("title", "composer", "arranger", "distinction", "label", "level", "duration")
# 跟另一首分不出來時填的區別
_DISTINCTION_FIELD = ChoiceField("distinction", phrase("decide.field.distinction"), phrase("decide.hint.distinction"))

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
    # 還沒有版本的曲目自己的那一列，換成第一個版本的
    for new in registered:
        if not turn.content.editions_of.get(new.piece_id):
            first_editions.setdefault(new.piece_id, new.edition_id)
    turn.ask_about_missing()
    _ask_about_left(turn, registered)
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
    typed = {piece_id: [edit for key in _IDENTITY for edit in groups.get((piece_id, key), ())] for piece_id in drafts}
    unchanged = {piece.id for piece in everyone if piece.id in drafts and identity(drafts[piece.id]) == identity(piece)}
    while True:
        after = [drafts.get(piece.id, piece) for piece in everyone]
        clashing = {
            piece_id: clash.id for piece_id, piece in drafts.items() if piece_id not in unchanged
            for clash in [indistinct_piece(
                piece.title, composer_name(piece, composers.everyone), piece.arranger, piece.distinction, after,
                composers.everyone, exclude_id=piece_id,
            )] if clash is not None
        }
        if not clashing:
            return drafts
        for piece_id, other_id in clashing.items():
            del drafts[piece_id]
            for key in _IDENTITY:
                groups.pop((piece_id, key), None)
            _ask_about_indistinct(turn, typed[piece_id], other_id, typed.get(other_id, ()))


def _ask_about_indistinct(turn: _Turn, typed: Sequence[_Edit], other_id: str, other_typed: Sequence[_Edit]) -> None:
    """改完跟另一首分不出來，等人選：改回原本的值，或改寫區別

    Args:
        turn: 這次收進
        typed: 人改的、分不分得出來看的格子
        other_id: 分不出來的另一首
        other_typed: 另一首也改了的（兩首改成一樣時）
    """
    def describe(content: CatalogContent) -> UndecidedChange:
        """並排寫出兩首"""
        now = turn.now(content, typed[0].row)
        rows = [row for row in turn.rows_of(content).values() if row.piece_id == now.piece_id]
        other = next(row for row in turn.rows_of(content).values() if row.piece_id == other_id)
        old = {
            (row.id, edit.column.key): row.cells[edit.column.key] for edit in typed for row in [turn.now(content, edit.row)]
        }
        changed = {edit.column.key for edit in typed}
        single = now.cells[typed[0].column.key] if len(changed) == 1 else LinkedText()
        return UndecidedChange(
            replace(turn.spot(now, now.id, content=content), record=""), UndecidedKind.INDISTINCT,
            phrase("decide.why.indistinct", title=content.piece_texts[other_id]),
            (
                Choice(
                    phrase("decide.revert_to", value=_quoted(single)) if _displayed(single) else phrase("decide.revert"),
                    tuple(Typed(row_id, key, cell) for (row_id, key), cell in old.items()),
                ),
                Choice(
                    phrase("decide.rewrite_distinction"), tuple(Typed(row.id, "distinction", field="distinction") for row in rows),
                    (_DISTINCTION_FIELD,),
                ),
            ),
            _compared(turn, phrase("decide.side.changed_row"), {**now.cells, **_typed_cells(typed)},
                      phrase("decide.side.other_piece"), {**other.cells, **_typed_cells(other_typed)}),
        )
    turn.undecide(describe)


def _typed_cells(edits: Sequence[_Edit]) -> Dict[str, LinkedText]:
    """人改的格子在頁上的內容：欄的鍵 → 內容"""
    return {edit.column.key: edit.shown.cells[edit.column.key] for edit in edits}


def _compared(
    turn: _Turn, one: Phrase, one_cells: Mapping[str, LinkedText], other: Phrase, other_cells: Mapping[str, LinkedText],
) -> Comparison:
    """並排比較兩列認得出是哪一首的欄（_COMPARED）"""
    return Comparison((one, other), tuple(
        (column.names[_language(turn.content.locale)], (_displayed(one_cells[column.key]), _displayed(other_cells[column.key])))
        for column in turn.page.columns if column.key in _COMPARED
    ))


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
                _ask_about_edition_name(turn, groups.pop((edition_id, "label")), changed.pop(edition_id))


def _ask_about_edition_name(turn: _Turn, typed: Sequence[_Edit], name: str) -> None:
    """既有版本的名稱清空了，或改成跟別的版本同名，等人選：改回原本的名稱，或改寫"""
    def describe(content: CatalogContent) -> UndecidedChange:
        """寫出原本與改過的名稱"""
        now = turn.now(content, typed[0].row)
        old, new, column = now.cells["label"], typed[0].shown.cells["label"], typed[0].column
        return UndecidedChange(
            turn.spot(now, now.id, column, content), UndecidedKind.EDITION_NAME,
            phrase("decide.why.edition_twice", name=name) if name else phrase("decide.why.edition_blank"),
            (
                Choice(
                    phrase("decide.revert_to", value=_quoted(old)) if _displayed(old) else phrase("decide.revert"),
                    (Typed(now.id, "label", old),),
                ),
                Choice(
                    phrase("decide.rewrite_edition"), (Typed(now.id, "label", field="label"),),
                    (_edition_field("label", phrase("decide.field.edition")),),
                ),
            ),
            basis=(_displayed(new),),
        )
    turn.undecide(describe)


def _edition_field(key: str, label: Phrase, hint: Phrase = phrase("decide.hint.edition")) -> ChoiceField:
    """填一個版本名稱的欄位"""
    return ChoiceField(key, label, hint)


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
        used_by = owners.get(folder_id, owner)
        if used_by != owner or not turn.is_folder(folder_id):
            _ask_about_folder(turn, groups.pop((owner, key))[0], used_by if used_by != owner else "")
        else:
            owners[folder_id] = owner


def _ask_about_folder(turn: _Turn, typed: _Edit, used_by: str) -> None:
    """既有版本貼的資料夾用不了，等人選：用原本的，或換一個連結

    Args:
        turn: 這次收進
        typed: 貼了連結的那一格
        used_by: 已經用這個資料夾的版本；讀不到時為空字串
    """
    def describe(content: CatalogContent) -> UndecidedChange:
        """寫出為什麼用不了"""
        now = turn.now(content, typed.row)
        original = now.cells["folder"]
        return UndecidedChange(
            turn.spot(now, now.id, typed.column, content), UndecidedKind.FOLDER, _folder_reason(turn, content, used_by),
            (
                Choice(
                    phrase("decide.keep_folder") if _displayed(original) else phrase("decide.no_folder"),
                    (Typed(now.id, "folder", original),),
                ),
                _relink(now.id),
            ),
            basis=(_displayed(original), _displayed(typed.shown.cells["folder"])),
        )
    turn.undecide(describe)


def _folder_reason(turn: _Turn, content: CatalogContent, used_by: str) -> Phrase:
    """貼上的資料夾為什麼用不了：讀不到，或已經是 used_by 這個版本的"""
    owner = turn.rows_of(content).get(used_by)
    if owner is None:
        return phrase("decide.why.folder_unreadable")
    spot = turn.spot(owner, owner.id, content=content)
    return phrase(
        "decide.why.folder_used",
        owner=phrase("take_in.record", title=spot.title, record=spot.record) if spot.record else spot.title,
    )


def _relink(row_id: str) -> Choice:
    """換一個連結"""
    return Choice(
        phrase("decide.relink"), (Typed(row_id, "folder", field="folder"),),
        (ChoiceField("folder", phrase("decide.field.link"), phrase("decide.hint.link"), link=True),),
    )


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
    owners = {e.drive_folder_id.strip(): e.id for editions in content.editions_of.values() for e in editions}
    owners.pop("", None)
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
        if problem is None and folder and (folder in owners or not turn.is_folder(folder)):
            problem = UndecidedKind.FOLDER
        if problem is not None:
            _ask_about_new_row(turn, row.shown, problem, piece.id if piece is not None else "", owners.get(folder, ""))
            continue
        kind = AddedKind.PIECE if piece is None else AddedKind.EDITION
        if piece is None:
            piece = replace(draft, id=turn.edits.new_id(SHEET_PIECES))
            pieces.append(piece)
        new = _Registered(row, piece.id, turn.edits.new_id(SHEET_EDITIONS), kind, folder)
        names.setdefault(piece.id, {})[new.edition_id] = label
        if folder:
            owners[folder] = new.edition_id
        registered.append(new)
    _write_new_rows(turn, content, {piece.id: piece for piece in pieces}, existing, registered)
    composers.add(str(new.row.values["composer"]) for new in registered)
    turn.edits.show_changes()
    return registered


def _ask_about_new_row(turn: _Turn, shown: ShownRow, kind: UndecidedKind, piece_id: str, used_by: str) -> None:
    """新增的一列登記不了，等人選：補上缺的，或不要這一列

    Args:
        turn: 這次收進
        shown: 頁上的那一列
        kind: 為什麼登記不了
        piece_id: 分不出來、或要加版本的既有曲目（含這次剛登記的）；資料夾用不了的新曲目為空字串
        used_by: 已經用貼上的資料夾的版本；讀不到時為空字串
    """
    label = shown.cells["label"].text.strip()
    basis = tuple(_displayed(shown.cells[column.key]) for column in editable_columns(turn.page))
    drop = Choice(phrase("decide.drop"), (Dropped(shown.id),))

    def rename_unnamed(content: CatalogContent) -> Tuple[List[Step], List[ChoiceField]]:
        """替原本沒有名稱的版本取名：補打的格子與要填的欄位"""
        unnamed = [edition.id for edition in content.editions_of.get(piece_id, []) if not edition.edition_label.strip()]
        names = [phrase("decide.field.original")] if len(unnamed) == 1 else [
            phrase("decide.field.original_of", number=number) for number in range(1, len(unnamed) + 1)
        ]
        return (
            [Typed(edition_id, "label", field=edition_id) for edition_id in unnamed],
            [_edition_field(edition_id, name) for edition_id, name in zip(unnamed, names)],
        )

    def column(key: str) -> PageColumn:
        """鍵是 key 的那一欄"""
        return next(column for column in turn.page.columns if column.key == key)

    def indistinct(content: CatalogContent) -> UndecidedChange:
        """跟既有曲目完全相同、又沒有版本名稱：是另一首、另一個版本，還是重複了"""
        existing = next(row for row in turn.rows_of(content).values() if row.piece_id == piece_id)
        steps, fields = rename_unnamed(content)
        return UndecidedChange(
            turn.added_spot(shown, "title"), kind, phrase("decide.why.indistinct_new"),
            (
                Choice(
                    phrase("decide.other_piece"), (Typed(shown.id, "distinction", field="distinction"),), (_DISTINCTION_FIELD,),
                ),
                Choice(
                    phrase("decide.other_edition"), (Typed(shown.id, "label", field="label"), *steps),
                    (_edition_field("label", phrase("decide.field.new_edition"), phrase("decide.hint.new_edition")), *fields),
                ),
                drop,
            ),
            _compared(turn, phrase("decide.side.new_row"), shown.cells, phrase("decide.side.existing"), existing.cells), basis,
        )

    def same_name(content: CatalogContent) -> UndecidedChange:
        """新增的版本跟既有的同名"""
        return UndecidedChange(
            turn.added_spot(shown, "title", column("label")), kind, phrase("decide.why.edition_twice_new", name=label),
            (
                Choice(
                    phrase("decide.rename_new"), (Typed(shown.id, "label", field="label"),),
                    (_edition_field("label", phrase("decide.field.edition")),),
                ),
                drop,
            ),
            basis=basis,
        )

    def unnamed(content: CatalogContent) -> UndecidedChange:
        """原本的版本還沒有名稱"""
        steps, fields = rename_unnamed(content)
        return UndecidedChange(
            turn.added_spot(shown, "title"), kind, phrase("decide.why.unnamed", name=label),
            (Choice(phrase("decide.name_original"), tuple(steps), tuple(fields)), drop), basis=basis,
        )

    def folder(content: CatalogContent) -> UndecidedChange:
        """貼的資料夾用不了"""
        return UndecidedChange(
            turn.added_spot(shown, "title", column("folder")), kind, _folder_reason(turn, content, used_by),
            (Choice(phrase("decide.create_folder"), (Typed(shown.id, "folder"),)), _relink(shown.id), drop), basis=basis,
        )
    turn.undecide({
        UndecidedKind.INDISTINCT: indistinct, UndecidedKind.EDITION_NAME: same_name, UndecidedKind.UNNAMED_EDITION: unnamed,
        UndecidedKind.FOLDER: folder,
    }[kind])


def _ask_about_left(turn: _Turn, registered: Sequence[_Registered]) -> None:
    """登記了的列裡，曲目的欄填的跟既有的值不同，或同一首的幾列填的不同：一首一欄一處，等人選"""
    left: Dict[Tuple[str, str], List[_Registered]] = {}
    for new in registered:
        for key in new.left:
            left.setdefault((new.piece_id, key), []).append(new)
    for (piece_id, key), rows in left.items():
        turn.ask_which_value(
            rows[0].left[key], next(column for column in turn.page.columns if column.key == key),
            [(PageRow(new.edition_id, piece_id), new.row.shown.cells[key]) for new in rows], shared=True,
        )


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
            turn.unreadable(turn.spot(row, shown.id, column, after), shown.cells[key], value, column, new=True)
        elif key not in new.left:
            accepted[(new.edition_id, key)] = row.cells[key]
            if key in new.filled:
                turn.found.taken.append(TakenCell(turn.spot(row, shown.id, column, after), "", value))
            elif key in listed and key not in ("title", "folder") and value:
                fields.append((column.names[_language(after.locale)], value))
    notes = [TakenNote.COMPOSER_ADDED] if composers.is_new(str(new.row.values["composer"])) else []
    if new.folder:
        notes.append(TakenNote.FOLDER_LINKED)
    turn.found.added.append(AddedRow(
        turn.spot(row, shown.id, content=after), new.kind, tuple(fields), tuple(notes), new.row.shown.id,
    ))


# --- 演出 ---

# 欄的鍵 → 演出紀錄工作表的欄；曲名與版本要先對到曲目，另外處理
_PERFORMANCE_FIELDS = {
    "date": "performance_date", "venue": "venue", "conductor": "conductor", "ensemble": "ensemble", "status": "status",
    "order": "program_order", "notes": "notes",
}


def _performance_record(cells: Mapping[str, LinkedText]) -> str:
    """一首曲目的哪一場演出：日期，沒有日期時寫場地"""
    return _displayed(cells["date"]) or _displayed(cells["venue"])


def _with_origin(piece: Piece, content: CatalogContent, locale: str) -> str:
    """一首曲目一定帶著編曲者、作曲家或區別的寫法；都沒有時寫明沒寫作曲家"""
    text = piece_folder_name(piece, list(content.composers.values()), locale)
    return t_in(locale, "take_in.no_composer", title=text) if text_key(text) == text_key(piece.title) else text


class _Titles:
    """把人在「曲名」「版本」欄打的字對到譜庫裡的曲目與版本，先照人打字時看到的寫法"""

    def __init__(self, turn: _Turn):
        """
        Args:
            turn: 這次收進；曲目總覽已經收好了
        """
        content = turn.content
        self._content = content
        self._editions_of = content.editions_of
        # 曲名；選單寫著的（上次寫的，人挑的時候看到的），與現在的顯示文字、等人選時的寫法（兩種欄位語言的都認）
        self._bare: Dict[str, List[str]] = {}
        self._seen: Dict[str, List[str]] = {}
        self._texts: Dict[str, List[str]] = {}
        pieces = {piece.id for piece in content.pieces}
        for row in turn.edits.tables.get(SHEET_MENU, [])[1:]:
            if len(row) > 1 and row[0] in pieces:
                self._seen.setdefault(text_key(row[1]), []).append(row[0])
        for piece in content.pieces:
            self._bare.setdefault(text_key(piece.title), []).append(piece.id)
            texts = {content.piece_texts[piece.id], content.translated_texts[piece.id]}
            texts |= {_with_origin(piece, content, locale) for locale in (LOCALE_ZH_TW, LOCALE_EN)}
            for text in {text_key(text) for text in texts}:
                self._texts.setdefault(text, []).append(piece.id)
        # 同一次在曲目總覽改了名稱的版本，改之前的名稱
        self._former_labels = {
            cell.spot.row_id: cell.old for cell in turn.found.taken if cell.spot.page == SHEET_OVERVIEW and cell.spot.key == "label"
        }

    def pieces(self, text: str) -> List[str]:
        """叫 text 的曲目（編號）；對不到時為空的，分不出是哪一首時有好幾首

        只寫曲名、而有兩首以上叫這個曲名的一律分不出來，選單上有一首剛好就這樣寫也一樣：人不一定是從選單挑的。選單上這樣寫的
        那首改了名稱、又有另一首叫這個曲名時也是。
        """
        key = text_key(text)
        bare, seen = self._bare.get(key, []), self._seen.get(key, [])
        return bare if len(bare) > 1 else list(dict.fromkeys(seen + bare)) or self._texts.get(key, [])

    def seen_as(self, text: str) -> List[str]:
        """選單上寫成 text 的曲目（編號）"""
        return self._seen.get(text_key(text), [])

    def option(self, piece: Piece) -> str:
        """等人選是哪一首時，選單列的一首曲目的寫法：顯示文字；只這樣寫還分不出來時寫明編曲者或作曲家，都沒有時寫明沒有"""
        text = self._content.piece_texts[piece.id]
        return text if self.pieces(text) in ([], [piece.id]) else _with_origin(piece, self._content, self._content.locale)

    def editions(self, piece_id: str, label: str) -> List[str]:
        """曲目的版本裡叫 label 的（編號）；沒填時是不寫版本（空字串）"""
        if not text_key(label):
            return [""]
        labels = {edition.id: edition.edition_label for edition in self._editions_of.get(piece_id, [])}
        for names in ({**labels, **{key: old for key, old in self._former_labels.items() if key in labels}}, labels):
            found = [edition_id for edition_id, name in names.items() if text_key(name) == text_key(label)]
            if found:
                return found
        return []

    def clash(self, edit: _Edit, performance: Performance, last: Optional[LinkedText]) -> bool:
        """一場演出的曲名或版本，譜庫是不是真的也改成別的了；只是那首曲目或那個版本改了名稱、寫法跟著變的不算

        Args:
            edit: 人改的那一格
            performance: 譜庫裡的那一場
            last: 上次寫進頁的內容；不知道時為 None
        """
        if not edit.clash:
            return False
        if edit.column.key == "piece":
            now, named = performance.piece_id, self.pieces
        else:
            now, named = performance.edition_id, lambda text: self.editions(performance.piece_id, text)
        return named(str(edit.value)) != [now] and (last is None or now not in named(last.text))


@dataclass(frozen=True)
class _Placed:
    """一場演出改成哪首曲目的哪個版本，與改了的格子"""
    piece_id: str
    edition_id: str
    edits: Tuple[_Edit, ...]


def _take_performances(turn: _Turn) -> None:
    """收進演出；曲目總覽先收，同一次新增的曲目這裡就對得到"""
    readers = {
        "piece": _required, "date": lambda cell: parse_performance_date(cell.text),
        "status": lambda cell: parse_performance_status(cell.text),
    }
    titles = _Titles(turn)
    cells = turn.edited(readers)
    groups = turn.agreed([edit for edit in cells if edit.column.key in _PERFORMANCE_FIELDS], lambda edit: edit.row.id)
    placed = _placed_performances(turn, titles, [edit for edit in cells if edit.column.key not in _PERFORMANCE_FIELDS])
    for row, performance in numbered_models(turn.edits.tables.get(SHEET_PERFORMANCES, []), SHEET_PERFORMANCES, Performance):
        values = {
            column: str(groups[(performance.id, key)][0].value) for key, column in _PERFORMANCE_FIELDS.items()
            if (performance.id, key) in groups
        }
        if performance.id in placed:
            values.update(piece_id=placed[performance.id].piece_id, edition_id=placed[performance.id].edition_id)
        for column, value in values.items():
            if value != getattr(performance, column):
                turn.edits.set(SHEET_PERFORMANCES, row, column, value)
    registered = _register_performances(turn, titles, turn.added(readers, ("piece",), "piece"))
    turn.edits.show_changes()
    turn.ask_about_missing()
    after = CatalogContent(turn.edits.tables, turn.edits.locale)
    for group in (*groups.values(), *([edit] for each in placed.values() for edit in each.edits)):
        turn.accept(group, after, {})
    for performance_id, row in registered.items():
        _accept_performance(turn, performance_id, row, after)


def _placed_performances(turn: _Turn, titles: _Titles, edits: Sequence[_Edit]) -> Dict[str, _Placed]:
    """改了曲名或版本的演出（編號）改成哪首的哪個版本；對不上的等人選，曲名與版本都先不收

    改了曲名、沒改版本時，版本照頁上寫的在新的曲目裡找。
    """
    performances = {performance.id: performance for performance in turn.content.performances}
    of_row: Dict[str, Dict[str, _Edit]] = {}
    for edit in edits:
        of_row.setdefault(edit.row.id, {})[edit.column.key] = edit
    placed = {}
    for row_id, typed in of_row.items():
        performance, first = performances[row_id], next(iter(typed.values()))
        record = turn.record_of(first.shown.id)
        clashing = [
            edit for edit in typed.values() if titles.clash(edit, performance, record.cells.get(edit.column.key) if record else None)
        ]
        for edit in clashing:
            turn.ask_which_value(
                UndecidedKind.BOTH_CHANGED, edit.column, [(edit.row, edit.shown.cells[edit.column.key])], shared=False,
            )
        if clashing:
            continue
        pieces = titles.pieces(str(typed["piece"].value)) if "piece" in typed else [performance.piece_id]
        if len(pieces) != 1:
            _ask_about_title(turn, titles, first.shown, pieces, first.row)
            continue
        editions = [performance.edition_id]
        if "label" in typed or pieces[0] != performance.piece_id:
            label = first.shown.cells["label"]
            editions = titles.editions(pieces[0], "" if label.formula else label.text)
        if len(editions) != 1:
            _ask_about_edition(turn, first.shown, pieces[0], len(editions), first.row)
            continue
        placed[row_id] = _Placed(pieces[0], editions[0], tuple(typed.values()))
    return placed


def _register_performances(turn: _Turn, titles: _Titles, rows: Sequence[_NewRow]) -> Dict[str, _NewRow]:
    """把人新增的列登記成演出，交回登記好的編號 → 哪一列；曲名或版本對不上的整列不收，等人選

    狀態沒填（或看不懂）的是已規劃。
    """
    registered = {}
    for row in rows:
        pieces = titles.pieces(str(row.values["piece"]))
        if len(pieces) != 1:
            _ask_about_title(turn, titles, row.shown, pieces)
            continue
        editions = titles.editions(pieces[0], str(row.values.get("label", "")))
        if len(editions) != 1:
            _ask_about_edition(turn, row.shown, pieces[0], len(editions))
            continue
        values = {column: str(row.values.get(key, "")) for key, column in _PERFORMANCE_FIELDS.items()}
        performance_id = turn.edits.add(SHEET_PERFORMANCES, {
            **values, "status": values["status"] or PerformanceStatus.PLANNED.value, "piece_id": pieces[0], "edition_id": editions[0],
        })
        registered[performance_id] = row
    return registered


def _accept_performance(turn: _Turn, performance_id: str, new: _NewRow, after: CatalogContent) -> None:
    """新增的一列登記好了：記下它的每一格收進之後的內容、看不懂的格子，與要讓人看到的"""
    row, shown = turn.rows_of(after)[performance_id], replace(new.shown, id=performance_id)
    turn.found.registered_on(turn.page)[performance_id] = RegisteredRow(shown)
    fields = []
    for column in editable_columns(turn.page):
        typed, value = shown.cells[column.key], row.cells[column.key]
        if column in new.unread:
            turn.unreadable(turn.spot(row, shown.id, column, after), typed, _displayed(value), column, new=True)
            continue
        turn.found.accepted_on(turn.page)[(performance_id, column.key)] = value
        if column.key != "piece" and _displayed(typed):
            fields.append((column.names[_language(after.locale)], _displayed(value)))
    turn.found.added.append(AddedRow(
        turn.spot(row, shown.id, content=after), AddedKind.PERFORMANCE, tuple(fields), read_as=new.shown.id,
    ))


def _ask_about_title(
    turn: _Turn, titles: _Titles, shown: ShownRow, pieces: Sequence[str], row: Optional[PageRow] = None,
) -> None:
    """曲名對不到，或對到兩首以上，等人選：是哪一首，或不要這一列（既有的改回原本的）

    Args:
        turn: 這次收進
        titles: 曲名怎麼對
        shown: 頁上的那一列
        pieces: 對到的曲目；對不到時為空的
        row: 既有的那一列；新增的為 None
    """
    typed = shown.cells["piece"].text.strip()
    # 選單上這樣寫的先不改寫：選之前再打開，這樣寫仍是同一個意思
    turn.found.menu_kept.update(titles.seen_as(typed))

    def describe(content: CatalogContent) -> UndecidedChange:
        """選單列對到的那幾首，對不到時列全部；寫法完全相同、挑了也分不出來的不列"""
        texts = [titles.option(piece) for piece in content.pieces]
        keys = [text_key(text) for text in texts]
        options = tuple(
            text for piece, text, key in zip(content.pieces, texts, keys)
            if key and keys.count(key) == 1 and (piece.id in pieces or not pieces)
        )
        same = all(text_key(piece.title) == text_key(typed) for piece in content.pieces if piece.id in pieces)
        reason = phrase(
            "decide.why.title_shared" if same else "decide.why.title_moved", count=len(pieces), title=typed,
        ) if pieces else phrase(
            "decide.why.title_unknown", title=typed,
        )
        return _unplaced(
            turn, shown, row, content, UndecidedKind.UNKNOWN_PIECE, "piece", reason,
            _pick_one(shown.id, "piece", phrase("decide.this_piece"), phrase("decide.field.piece"), options), ("piece",),
        )
    turn.undecide(describe)


def _ask_about_edition(
    turn: _Turn, shown: ShownRow, piece_id: str, count: int, row: Optional[PageRow] = None, needed: bool = False,
) -> None:
    """版本對不到，或那首有幾個同名的，等人選：是哪個版本、留空，或不要這一列（既有的改回原本的）

    Args:
        turn: 這次收進
        shown: 頁上的那一列
        piece_id: 對到的曲目
        count: 對到幾個版本
        row: 既有的那一列；新增的為 None
        needed: 一定要知道是哪個版本（編制與分譜）：有兩個以上版本時不能留空，沒寫的也在這裡問
    """
    typed = shown.cells["label"].text.strip()

    def describe(content: CatalogContent) -> UndecidedChange:
        """選單列那首有名稱的版本"""
        labels = [edition.edition_label.strip() for edition in content.editions_of.get(piece_id, [])]
        keys = [text_key(label) for label in labels]
        blank = [] if needed and len(labels) > 1 else [Choice(phrase("decide.no_edition"), (Typed(shown.id, "label"),))]
        options = tuple(label for label, key in zip(labels, keys) if key and keys.count(key) == 1)
        return _unplaced(
            turn, shown, row, content, UndecidedKind.UNKNOWN_EDITION, "label",
            phrase("decide.why.edition_shared" if count else "decide.why.edition_unknown",
                   title=content.piece_texts.get(piece_id, ""), name=typed) if typed else phrase("decide.why.edition_unsaid"),
            [*_pick_one(shown.id, "label", phrase("decide.this_edition"), phrase("decide.field.this_edition"), options), *blank],
            ("piece", "label"),
        )
    turn.undecide(describe)


def _pick_one(row_id: str, key: str, text: Phrase, label: Phrase, options: Tuple[str, ...]) -> List[Choice]:
    """從選單挑一個、補打在那一格的選擇；沒有可以挑的時沒有這個選擇"""
    if not options:
        return []
    return [Choice(text, (Typed(row_id, key, field=key),), (ChoiceField(key, label, phrase("decide.hint.pick"), options),))]


def _unplaced(
    turn: _Turn, shown: ShownRow, row: Optional[PageRow], content: CatalogContent, kind: UndecidedKind, key: str,
    reason: Phrase, choices: Sequence[Choice], undone: Sequence[str],
) -> UndecidedChange:
    """曲名或版本對不上的一列：choices 之外，新增的可以不要，既有的可以改回原本的

    Args:
        turn: 這次收進
        shown: 頁上的那一列
        row: 既有的那一列；新增的為 None
        content: 收進之後的譜庫內容
        kind: 種類
        key: 對不上的那一欄
        reason: 怎麼了
        choices: 是哪一個
        undone: 改回原本的時要改回的欄
    """
    column = next(column for column in turn.page.columns if column.key == key)
    basis = tuple(_displayed(shown.cells[column.key]) for column in editable_columns(turn.page))
    if row is None:
        last = Choice(phrase("decide.drop"), (Dropped(shown.id),))
        return UndecidedChange(turn.added_spot(shown, "piece", column), kind, reason, (*choices, last), basis=basis)
    now = turn.now(content, row)
    single = _displayed(now.cells[undone[0]]) if len(undone) == 1 else ""
    last = Choice(
        phrase("decide.revert_to", value=_quoted(now.cells[undone[0]])) if single else phrase("decide.revert"),
        tuple(Typed(shown.id, each, now.cells[each]) for each in undone),
    )
    return UndecidedChange(
        turn.spot(now, shown.id, column, content), kind, reason, (*choices, last),
        basis=(*basis, *(_displayed(now.cells[each]) for each in ("piece", "label"))),
    )


# --- 編制與分譜 ---

# 說明一列是哪一筆的欄：在這一頁改不了，改了哪一列是哪一筆就變了
_PLACE_KEYS = ("piece", "label", "movement")
# 總譜沒有的欄
_VOICE_ONLY = ("voice", "headcount")
# 欄的鍵 → 怎麼讀
_VOICE_READERS: Dict[str, Callable[[LinkedText], object]] = {
    "piece": _required, "voice": _required, "headcount": lambda cell: Headcount.parse(cell.text), "file": _folder,
}


def _voice_record(cells: Mapping[str, LinkedText]) -> str:
    """一首曲目的哪一個聲部：前面寫出頁上寫的版本與樂章"""
    return " › ".join(text for text in (cells[key].text.strip() for key in ("label", "movement", "voice")) if text)


class _Lineups:
    """分譜工作表裡的每一處（版本，樂章；整首為空字串）：頁上的每一列是哪一處、哪一筆"""

    def __init__(self, turn: _Turn):
        """
        Args:
            turn: 這次收進，既有的格子還沒改
        """
        self._parts = numbered_models(turn.edits.tables[SHEET_PARTS], SHEET_PARTS, Part)
        self._rows = {part.id: (row, part) for row, part in self._parts}
        # 頁上一列的編號 → 哪一處；總譜的編號是版本與樂章組成的
        self.place_of: Dict[str, Tuple[str, str]] = {}
        for editions in turn.content.editions_of.values():
            for edition in editions:
                for place in turn.content.voices.places(edition.id):
                    where = edition.id, place.movement_id
                    self.place_of[score_row_id(*where)] = where
                    self.place_of.update({part.id: where for part in place.voices})

    def parts(self, place: Tuple[str, str]) -> List[Tuple[int, Part]]:
        """一處的分譜列連同列號"""
        return parts_at(self._parts, *place)

    def part(self, row_id: str) -> Optional[Tuple[int, Part]]:
        """頁上一列的分譜列連同列號；還沒登記的總譜為 None"""
        if is_score_row(row_id):
            return score_part(self.parts(self.place_of[row_id]))
        return self._rows[row_id]


def _take_voices(turn: _Turn) -> None:
    """收進編制與分譜：既有的列只收聲部的名稱、人數、分譜與備註，樂器表的順序不從列的位置讀；都改好之後才看新增的列"""
    lineups = _Lineups(turn)

    def locked(row: PageRow, column: PageColumn) -> str:
        """不能在這裡改的原因：哪首、哪個版本、哪個樂章要在泠靈裡改；總譜沒有名稱與人數"""
        if column.key in _PLACE_KEYS:
            return t("take_in.elsewhere")
        return t("take_in.score_only") if is_score_row(row.id) and column.key in _VOICE_ONLY else ""
    groups = turn.agreed(turn.edited(_VOICE_READERS, locked), lambda edit: edit.row.id)
    _check_voice_names(turn, lineups, groups)
    _check_files(turn, groups)
    _write_voices(turn, lineups, groups)
    turn.edits.show_changes()
    registered = _register_voices(turn, lineups, turn.added(_VOICE_READERS, (*_PLACE_KEYS, "voice"), "piece"))
    turn.ask_about_missing()
    after = CatalogContent(turn.edits.tables, turn.edits.locale)
    for group in groups.values():
        turn.accept(group, after, {})
    for new in registered:
        _accept_voice(turn, new, after)


def _check_voice_names(turn: _Turn, lineups: _Lineups, groups: _Groups) -> None:
    """改名之後同一處不能有兩個同一聲部，也不能叫總譜；不合的從 groups 拿掉。全部改好之後才比，兩個聲部可以互換名稱"""
    names: Dict[Tuple[str, str], Dict[str, str]] = {}
    for row_id, place in lineups.place_of.items():
        if not is_score_row(row_id):
            names.setdefault(place, {})[row_id] = lineups.part(row_id)[1].instrument_name
    for here in names.values():
        changed = {row_id: str(groups[(row_id, "voice")][0].value) for row_id in here if (row_id, "voice") in groups}
        while True:
            after = {**here, **changed}
            wrong = {}
            for row_id, name in changed.items():
                there = next((other for other_id, other in after.items() if other_id != row_id and same_voice(other, name)), "")
                if there or _names_score(name):
                    wrong[row_id] = there or name
            if not wrong:
                break
            for row_id, there in wrong.items():
                del changed[row_id]
                _ask_about_voice_name(turn, groups.pop((row_id, "voice"))[0], there)


def _names_score(name: str) -> bool:
    """聲部欄寫的是不是總譜（兩種欄位語言的寫法都認）"""
    return text_key(name) in {text_key(t_in(locale, "catalog_page.missing.score")) for locale in (LOCALE_ZH_TW, LOCALE_EN)}


def _ask_about_voice_name(turn: _Turn, typed: _Edit, there: str) -> None:
    """既有的聲部改成那一處已經有的，等人選：改回原本的名稱，或改寫；there 是已經有的那個"""
    def describe(content: CatalogContent) -> UndecidedChange:
        """寫出原本的名稱"""
        now = turn.now(content, typed.row)
        return UndecidedChange(
            turn.spot(now, now.id, typed.column, content), UndecidedKind.VOICE, phrase("decide.why.voice_there", name=there),
            (
                Choice(phrase("decide.revert_to", value=_quoted(now.cells["voice"])), (Typed(now.id, "voice", now.cells["voice"]),)),
                _rename_voice(now.id),
            ),
            basis=(_displayed(typed.shown.cells["voice"]),),
        )
    turn.undecide(describe)


def _rename_voice(row_id: str) -> Choice:
    """改寫聲部名稱"""
    return Choice(
        phrase("decide.rewrite_voice"), (Typed(row_id, "voice", field="voice"),),
        (ChoiceField("voice", phrase("decide.field.voice"), phrase("decide.hint.voice")),),
    )


def _check_files(turn: _Turn, groups: _Groups) -> None:
    """貼上的分譜連結要是讀得到的 PDF；不合的從 groups 拿掉。同一份檔可以登記給好幾個聲部"""
    for (row_id, key), group in list(groups.items()):
        if key == "file" and group[0].value and turn.pdf(str(group[0].value)) is None:
            _ask_about_file(turn, groups.pop((row_id, key))[0])


def _ask_about_file(turn: _Turn, typed: _Edit) -> None:
    """既有的列貼的檔案用不了，等人選：用原本的，或換一個連結"""
    def describe(content: CatalogContent) -> UndecidedChange:
        """寫出原本有沒有登記"""
        now = turn.now(content, typed.row)
        original = now.cells["file"]
        return UndecidedChange(
            turn.spot(now, now.id, typed.column, content), UndecidedKind.FILE, phrase("decide.why.file_unreadable"),
            (
                Choice(
                    phrase("decide.keep_file") if _displayed(original) else phrase("decide.no_folder"),
                    (Typed(now.id, "file", original),),
                ),
                _relink_file(now.id),
            ),
            basis=(_displayed(original), _displayed(typed.shown.cells["file"])),
        )
    turn.undecide(describe)


def _relink_file(row_id: str) -> Choice:
    """換一個分譜的連結"""
    return Choice(
        phrase("decide.relink"), (Typed(row_id, "file", field="file"),),
        (ChoiceField("file", phrase("decide.field.link"), phrase("decide.hint.file_link"), link=True),),
    )


def _write_voices(turn: _Turn, lineups: _Lineups, groups: _Groups) -> None:
    """分譜工作表：既有的列改過的格子，與編制寫入紀錄"""
    changes: Dict[str, Dict[str, object]] = {}
    for (row_id, key), group in groups.items():
        if key not in _PLACE_KEYS:
            changes.setdefault(row_id, {})[key] = group[0].value
    for row_id, values in changes.items():
        place, target = lineups.place_of[row_id], lineups.part(row_id)
        file_id = str(values.get("file", ""))
        file = turn.pdf(file_id) if file_id else None
        if target is None:
            registered = {"drive_file_id": file.id, "file_name": file.name} if file else {}
            add_score(turn.edits, *place, notes=str(values.get("notes", "")), **registered)
            continue
        row, part = target
        if "file" in values:
            register_file(turn.edits, target, file.id if file else "", file.name if file else "")
        if "notes" in values and values["notes"] != part.notes:
            turn.edits.set(SHEET_PARTS, row, "notes", str(values["notes"]))
        if is_score_row(row_id):
            continue
        name = str(values.get("voice", part.instrument_name))
        if name != part.instrument_name:
            turn.edits.set(SHEET_PARTS, row, "instrument_name", name)
            _log_voice(turn, place, part.instrument_name, name)
        old, new = part_headcount(part), values.get("headcount", part_headcount(part))
        if new != old:
            for column, value in headcount_cells(new).items():
                if getattr(part, column).strip() != value:
                    turn.edits.set(SHEET_PARTS, row, column, value)
            _log(turn, place, SyncField.HEADCOUNT, name, old, new)


def _log(turn: _Turn, place: Tuple[str, str], what: SyncField, voice: str, old: object, new: object) -> None:
    """編制寫入紀錄的一列；不知道是誰在試算表上改的，操作者留空"""
    turn.edits.add(SHEET_INSTRUMENTATION_LOG, change_log_record(
        now_text(), "", WriteSource.SPREADSHEET, *place, SyncItem(what, voice, old, new),
    ))


def _log_voice(turn: _Turn, place: Tuple[str, str], old: str, new: str) -> None:
    """聲部的增刪與改名（沒有的那一邊為空字串）：改名跟存檔時一樣記成刪掉舊的、新增新的，只是換一種寫法時一列"""
    if old and new and same_voice(old, new):
        _log(turn, place, SyncField.VOICE, new, old, new)
        return
    if old:
        _log(turn, place, SyncField.VOICE, old, old, "")
    if new:
        _log(turn, place, SyncField.VOICE, new, "", new)


# --- 編制與分譜上新增的列 ---


@dataclass
class _NewVoice:
    """登記成一個聲部（或還沒有聲部的一處的總譜）的一列

    Attributes:
        row: 人新增的那一列
        id: 登記好之後那一列的編號
        kind: 聲部或總譜
        file: 登記的檔；沒有時為 None
    """
    row: _NewRow
    id: str
    kind: AddedKind
    file: Optional[DriveFile]


def _register_voices(turn: _Turn, lineups: _Lineups, rows: Sequence[_NewRow]) -> List[_NewVoice]:
    """把人新增的列登記成聲部，接在那一處樂器表的最後；曲名、版本、樂章對不到，已有同一聲部或檔案用不了的整列不收

    聲部欄寫總譜的是總譜；曲目還沒有版本時新增它的第一個版本並設成使用中，跟曲目總覽填了版本的欄時相同。

    Returns:
        登記了的列；聲部、版本與編制寫入紀錄都放進這次寫入
    """
    content, titles = turn.content, _Titles(turn)
    editions_of = {piece.id: list(content.editions_of.get(piece.id, [])) for piece in content.pieces}
    # 手動加、還沒有編號的版本或樂章也是可能的對象：打開譜庫時補好編號才看這首的列
    waiting = {
        record.piece_id for record in (*read_models(turn.edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition), *content.movements)
        if not is_numbered(record.id)
    }
    parts = numbered_models(turn.edits.tables[SHEET_PARTS], SHEET_PARTS, Part)
    here_of: Dict[Tuple[str, str], List[Tuple[int, Part]]] = {}
    listed = set(lineups.place_of.values())
    first_editions: List[Dict[str, str]] = []
    registered: List[_NewVoice] = []
    for row in rows:
        pieces = titles.pieces(str(row.values["piece"]))
        if len(pieces) != 1:
            _ask_about_title(turn, titles, row.shown, pieces)
            continue
        piece_id = pieces[0]
        if piece_id in waiting:
            continue
        editions = editions_of[piece_id]
        edition = _edition_of(turn, titles, row, piece_id, editions) if editions else Edition(
            turn.edits.new_id(SHEET_EDITIONS), piece_id, edition_label=str(row.values["label"]),
        )
        movement_id = _movement_of(turn, row, edition) if edition is not None else None
        if edition is None or movement_id is None:
            continue
        place = edition.id, movement_id
        here = here_of.setdefault(place, parts_at(parts, *place))
        name = str(row.values["voice"])
        is_score = _names_score(name)
        there = name if is_score and (place in listed or score_part(here)) else next(
            (part.instrument_name for _, part in voice_parts(here) if same_voice(part.instrument_name, name)), "",
        )
        if there:
            _ask_about_new_voice(turn, row, UndecidedKind.VOICE, "voice", phrase("decide.why.voice_there", name=there),
                                 [_rename_voice(row.shown.id)])
            continue
        file_id = _typed_file(turn, row)
        file = turn.pdf(file_id) if file_id else None
        if file_id and file is None:
            _ask_about_new_voice(turn, row, UndecidedKind.FILE, "file", phrase("decide.why.file_unreadable"), [
                Choice(phrase("decide.skip_file"), (Typed(row.shown.id, "file"),)), _relink_file(row.shown.id),
            ])
            continue
        if not editions:
            editions.append(edition)
            first_editions.append({"id": edition.id, "piece_id": piece_id, "edition_label": edition.edition_label})
        part = Part(
            id=turn.edits.new_id(SHEET_PARTS), edition_id=edition.id, movement_id=movement_id,
            instrument_name="" if is_score else name, sort_order="" if is_score else next_sort_order(here),
            drive_file_id=file.id if file else "", file_name=file.name if file else "", notes=str(row.values["notes"]),
            is_score=CATALOG_TRUE if is_score else "",
        )
        here.append((0, part))
        _add_part(turn, part, Headcount() if is_score else row.values.get("headcount", Headcount()))
        registered.append(_NewVoice(
            row, score_row_id(*place) if is_score else part.id, AddedKind.SCORE if is_score else AddedKind.VOICE, file,
        ))
    add_editions(turn.edits, first_editions)
    turn.edits.show_changes()
    return registered


def _add_part(turn: _Turn, part: Part, headcount: Headcount) -> None:
    """分譜工作表新增一列，連同編制寫入紀錄"""
    place = part.edition_id, part.movement_id
    file = {"drive_file_id": part.drive_file_id, "file_name": part.file_name, "notes": part.notes}
    if part.is_score:
        add_score(turn.edits, *place, id=part.id, **file)
        return
    turn.edits.add(SHEET_PARTS, {
        "id": part.id, "edition_id": part.edition_id, "movement_id": part.movement_id, "instrument_name": part.instrument_name,
        "sort_order": part.sort_order, **file, **headcount_cells(headcount),
    })
    _log_voice(turn, place, "", part.instrument_name)
    if headcount != Headcount():
        _log(turn, place, SyncField.HEADCOUNT, part.instrument_name, Headcount(), headcount)


def _typed_file(turn: _Turn, row: _NewRow) -> str:
    """新增的一列貼的分譜的 Drive ID；複製一列來改時跟著複製過來的、原本那一列的檔案不當成人貼上的"""
    file_id = str(row.values.get("file", ""))
    original = turn.original(row.shown)
    if original is None:
        return file_id
    before = next((shown for shown in turn.before if shown.id == original.id), None)
    copied = {drive_id_of(row.cells["file"]) for row in (original, before) if row is not None}
    return "" if file_id in copied else file_id


def _ask_about_new_voice(
    turn: _Turn, row: _NewRow, kind: UndecidedKind, key: str, reason: Phrase, choices: Sequence[Choice],
) -> None:
    """新增的一列登記不了，等人選：choices，或不要這一列；key 是哪一欄"""
    turn.undecide(lambda content: _unplaced(turn, row.shown, None, content, kind, key, reason, choices, ()))


def _edition_of(turn: _Turn, titles: _Titles, row: _NewRow, piece_id: str, editions: Sequence[Edition]) -> Optional[Edition]:
    """新增的一列寫的是曲目的哪個版本：只有一個版本時可以留空。對不到時為 None，等人選

    Args:
        turn: 這次收進
        titles: 版本名稱怎麼對
        row: 新增的那一列
        piece_id: 哪首曲目
        editions: 它的版本（至少一個），含這次新增的第一個
    """
    label = str(row.values["label"])
    if not label and len(editions) == 1:
        return editions[0]
    found = titles.editions(piece_id, label) if label else []
    # 這次新增的第一個版本，titles 還不知道
    found = found or [edition.id for edition in editions if label and text_key(edition.edition_label) == text_key(label)]
    if len(found) == 1:
        return next(edition for edition in editions if edition.id == found[0])
    _ask_about_edition(turn, row.shown, piece_id, len(found), needed=True)
    return None


def _movement_of(turn: _Turn, row: _NewRow, edition: Edition) -> Optional[str]:
    """新增的一列寫的是哪個樂章（編號；整首為空字串）；對不到或對到兩個以上時為 None，等人選

    寫頁上的寫法、樂章名稱或編號都認。留空是整首，版本的編制只登記在各樂章時除外：不知道是漏寫還是整首，加進整首會讓
    編制只剩這一個聲部；真的是整首時寫「整首」。
    """
    typed, content = str(row.values["movement"]), turn.content
    key, locale = text_key(typed), content.locale
    movements = sorted(
        (movement for movement in content.movements if movement.piece_id == edition.piece_id),
        key=lambda movement: sort_order_key(movement.sort_order),
    )
    voiced = {
        place.movement_id for place in content.voices.places(edition.id)
        if place.voices and (place.movement or not place.movement_id)
    }
    if key in {text_key(t_in(each, "catalog.link.whole")) for each in (LOCALE_ZH_TW, LOCALE_EN)}:
        return ""
    if not key and ("" in voiced or not voiced):
        return ""
    found = next((matches for matches in (
        [movement.id for movement in movements if key and key == text_key(name(movement))]
        for name in (movement_text, lambda movement: movement.name, lambda movement: movement.movement_number)
    ) if matches), [])
    if len(found) == 1:
        return found[0]
    reason = phrase("decide.why.movement_unsaid") if not key else (
        phrase("decide.why.movement_many", count=len(found), name=typed) if found else
        phrase("decide.why.movement_unknown", name=typed)
    )
    names = [t_in(locale, "catalog.link.whole"), *(movement_text(movement) for movement in movements)]
    keys = [text_key(name) for name in names]
    _ask_about_new_voice(turn, row, UndecidedKind.MOVEMENT, "movement", reason, _pick_one(
        row.shown.id, "movement", phrase("decide.this_movement"), phrase("decide.field.movement"),
        tuple(name for name, each in zip(names, keys) if keys.count(each) == 1),
    ))
    return None


def _accept_voice(turn: _Turn, new: _NewVoice, after: CatalogContent) -> None:
    """新增的一列登記好了：記下它的每一格收進之後的內容與看不懂的格子，與要讓人看到的"""
    row = turn.rows_of(after)[new.id]
    shown = replace(new.row.shown, id=new.id)
    turn.found.registered_on(turn.page)[new.id] = RegisteredRow(shown)
    accepted = turn.found.accepted_on(turn.page)
    fields = []
    for column in editable_columns(turn.page):
        key, cell = column.key, row.cells[column.key]
        ignored = new.kind is AddedKind.SCORE and key == "headcount" and shown.cells[key] != LinkedText()
        if ignored or column in new.row.unread:
            hint = t("take_in.score_only") if ignored else ""
            turn.unreadable(turn.spot(row, new.id, column, after), shown.cells[key], _displayed(cell), column, new=True, hint=hint)
            continue
        accepted[(new.id, key)] = cell
        value = new.file.name if key == "file" and new.file else _displayed(cell)
        if key in ("headcount", "file", "notes") and value:
            fields.append((column.names[_language(after.locale)], value))
    turn.found.added.append(AddedRow(turn.spot(row, new.id, content=after), new.kind, tuple(fields), read_as=new.row.shown.id))


# 頁的名稱 → 收這一頁的函式
_TAKERS: Dict[str, Callable[[_Turn], None]] = {
    SHEET_OVERVIEW: _take_overview, SHEET_PARTS_PAGE: _take_voices, SHEET_PERFORMANCES_PAGE: _take_performances,
}
# 頁的名稱 → 一列是曲目裡的哪一筆，從它的格子寫出來；沒有的頁寫版本
_RECORDS: Dict[str, Callable[[Mapping[str, LinkedText]], str]] = {
    SHEET_PARTS_PAGE: _voice_record, SHEET_PERFORMANCES_PAGE: _performance_record,
}
