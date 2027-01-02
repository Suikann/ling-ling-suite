# -*- coding: utf-8 -*-
"""
譜庫資料模型

定義譜庫系統的核心資料結構：試算表各工作表的一列、Drive 上的檔案與資料夾內容，以及群組連線時讀到的一處編制。
"""
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Dict, FrozenSet, Generic, List, Mapping, NamedTuple, Optional, Sequence, Tuple, TypeVar, Union

from core.catalog_constants import CATALOG_TRUE_VALUES, DEPOSIT_PENDING, DRIVE_FOLDER_MIME
from core.catalog_errors import CatalogError
from core.models import Headcount
from core.voice_names import voice_key

if TYPE_CHECKING:
    from core.catalog_columns import SheetTrouble
    from core.catalog_decisions import UndecidedChange
    from core.catalog_take_in_report import BlockedPage, FailedPage

T = TypeVar("T")


def _same_group(row_group_id: str, row_group: str, group_id: str, group_name: str) -> bool:
    """紀錄的一列是不是這個群組的：列有群組 ID 時比 ID（同名的群組分得開、改名後也認得），沒有時（舊的列）比群組名稱"""
    return row_group_id == group_id if row_group_id else row_group == group_name


def is_true(value: str) -> bool:
    """試算表是非欄的值是否為「是」（寫法見 CATALOG_TRUE_VALUES）"""
    return value.strip().upper() in CATALOG_TRUE_VALUES


def sort_order_key(value: str) -> Tuple[int, int]:
    """排序欄（sort_order）的排序鍵：數字依大小排，空白或不是數字的排在最後（排序穩定，同值時保留工作表的順序）"""
    value = value.strip()
    return (0, int(value)) if value.isdigit() else (1, 0)


@dataclass(frozen=True)
class Composer:
    """作曲家"""
    id: str = ""
    name: str = ""
    name_short: str = ""
    nationality: str = ""
    era: str = ""
    notes: str = ""


@dataclass(frozen=True)
class Piece:
    """曲目"""
    id: str = ""
    composer_id: str = ""
    title: str = ""
    title_short: str = ""
    opus: str = ""
    catalog_number: str = ""
    genre: str = ""
    instrumentation: str = ""
    duration_minutes: str = ""
    difficulty_level: str = ""
    notes: str = ""
    active_edition_id: str = ""
    # 編曲者（原創作品空白）與區別（同名、作曲家與編曲者都相同時的說明）；舊的譜庫目錄沒有這兩欄時空白
    arranger: str = ""
    distinction: str = ""
    # 組曲、套曲這些，寫在書名號外面
    form: str = ""


@dataclass(frozen=True)
class Edition:
    """版本"""
    id: str = ""
    piece_id: str = ""
    publisher: str = ""
    edition_label: str = ""
    catalog_number: str = ""
    year: str = ""
    drive_folder_id: str = ""
    notes: str = ""
    # 舊譜批次登記時複製來源的公演子資料夾（不是批次登記的、舊的譜庫目錄沒有這欄時空白）
    source_folder_id: str = ""
    # 不可外借（是非欄）
    not_for_loan: str = ""


def active_edition(piece: Piece, editions: Sequence[Edition]) -> Optional[Edition]:
    """曲目使用中的版本：沒設定或已不在時是第一個版本；沒有版本時為 None

    Args:
        piece: 曲目
        editions: 這首曲目的版本，依工作表的順序
    """
    return next((e for e in editions if e.id == piece.active_edition_id), editions[0] if editions else None)


def edition_played(edition_id: str, piece: Piece, editions: Sequence[Edition]) -> Optional[Edition]:
    """一筆演出演的是哪個版本：記的那一個，沒寫或已經不在時是使用中的版本；沒有版本時為 None

    Args:
        edition_id: 演出紀錄記的版本
        piece: 曲目
        editions: 這首曲目的版本，依工作表的順序
    """
    return next((each for each in editions if each.id == edition_id), None) or active_edition(piece, editions)


@dataclass(frozen=True)
class EditionFields:
    """新建版本時填的欄位，也是替原本沒有名稱的版本補上的：版本名稱（寫進版本標籤欄）、出版社、年份"""
    name: str = ""
    publisher: str = ""
    year: str = ""

    def values(self) -> Dict[str, str]:
        """寫進版本工作表的欄位與值（去掉前後空白）"""
        return {"edition_label": self.name.strip(), "publisher": self.publisher.strip(), "year": self.year.strip()}


@dataclass(frozen=True)
class Movement:
    """樂章"""
    id: str = ""
    piece_id: str = ""
    movement_number: str = ""
    name: str = ""
    tempo_marking: str = ""
    key_signature: str = ""
    sort_order: str = ""
    notes: str = ""


@dataclass(frozen=True)
class Duration:
    """時長工作表的一列：一首曲目的整首或一個樂章（樂章欄空白就是整首）的秒數；舊的列沒有曲目編號，只有版本"""
    id: str = ""
    edition_id: str = ""
    movement_id: str = ""
    seconds: str = ""
    piece_id: str = ""


@dataclass(frozen=True)
class Part:
    """分譜"""
    id: str = ""
    edition_id: str = ""
    movement_id: str = ""
    instrument_name: str = ""
    sort_order: str = ""
    status: str = "unknown"
    drive_file_id: str = ""
    file_name: str = ""
    notes: str = ""
    headcount_min: str = ""
    headcount_max: str = ""
    headcount_open_ended: str = ""
    is_score: str = ""
    md5: str = ""
    is_combined: str = ""


@dataclass(frozen=True)
class InstrumentationLogEntry:
    """編制寫入紀錄的一列：一次寫回裡一格的改動（欄位的寫法見 core/catalog_sync.py 的 WriteSource、SyncField）"""
    id: str = ""
    time: str = ""
    operator: str = ""
    source: str = ""
    edition_id: str = ""
    movement_id: str = ""
    voice: str = ""
    field: str = ""
    old_value: str = ""
    new_value: str = ""
    group: str = ""
    group_id: str = ""

    def written_by(self, group_id: str, group_name: str) -> bool:
        """這一列是不是這個群組寫的：有群組 ID 時比 ID，舊的列（沒有群組 ID）比群組名稱"""
        return _same_group(self.group_id, self.group, group_id, group_name)


@dataclass(frozen=True)
class DepositLogEntry:
    """存入紀錄的一列：一次存入（或撤銷存入）裡的一份檔（欄位見 core/catalog_constants.py 的 SHEET_DEPOSIT_LOG）

    存入時 action 是 core/deposit.py 的 DepositAction 的值、reverts 空白；撤銷存入時 action 是
    core/deposit_revert.py 的 RevertAction 的值、reverts 是被撤銷的那次存入編號。存入前先寫的「要做」列
    state 是 DEPOSIT_PENDING、revision_after 空白（新上傳的 drive_file_id 是預先要到的 ID）。
    """
    id: str = ""
    deposit_id: str = ""
    time: str = ""
    operator: str = ""
    edition_id: str = ""
    movement_id: str = ""
    group: str = ""
    voice: str = ""
    local_path: str = ""
    drive_file_id: str = ""
    action: str = ""
    revision_after: str = ""
    revision_before: str = ""
    reverts: str = ""
    group_id: str = ""
    state: str = ""
    part_id: str = ""

    @property
    def pending(self) -> bool:
        """是不是存入前先寫的「要做」列（DEPOSIT_PENDING）"""
        return self.state == DEPOSIT_PENDING

    @property
    def group_key(self) -> str:
        """認群組用的鍵：群組 ID；舊的列（沒有群組 ID）是群組名稱"""
        return self.group_id or self.group

    def written_by(self, group_id: str, group_name: str) -> bool:
        """這一列是不是這個群組存入的：有群組 ID 時比 ID，舊的列（沒有群組 ID）比群組名稱"""
        return _same_group(self.group_id, self.group, group_id, group_name)


@dataclass(frozen=True)
class Performance:
    """演出紀錄"""
    id: str = ""
    piece_id: str = ""
    edition_id: str = ""
    performance_date: str = ""
    venue: str = ""
    conductor: str = ""
    ensemble: str = ""
    status: str = "planned"
    program_order: str = ""
    notes: str = ""
    # 哪一場（場次的編號）、哪個樂章（整首的空白）
    concert_id: str = ""
    movement_id: str = ""
    soloist: str = ""
    # 曲目、樂章已經從譜庫刪掉時，那時叫什麼
    piece_title: str = ""
    movement_title: str = ""
    # 這一場在 HuaXia 的曲目；沒有發過、已經收回的空白
    huaxia_piece_id: str = ""
    # 分譜的編號 → HuaXia 上的聲部（JSON），與上次發的內容（core/publish_contents.py 的 LastPublished）
    huaxia_parts: str = ""
    published: str = ""


@dataclass(frozen=True)
class Concert:
    """場次：一場演出；日期存成「年-月-日」，舊的演出紀錄寫了別的字時照原樣"""
    id: str = ""
    name: str = ""
    date: str = ""
    venue: str = ""
    keep: str = ""
    notes: str = ""


@dataclass(frozen=True)
class ConcertHeadcount:
    """這場人數：一首在一場的一個聲部，跟樂譜不同時才寫；人數空白的是回到沿用樂譜的，最少 0 而沒有最多的是這場不用"""
    id: str = ""
    performance_id: str = ""
    part_id: str = ""
    headcount_min: str = ""
    headcount_max: str = ""
    headcount_open_ended: str = ""


@dataclass(frozen=True)
class Loan:
    """外借紀錄：一個版本借出一次"""
    id: str = ""
    edition_id: str = ""
    date: str = ""
    borrower: str = ""
    items: str = ""
    notes: str = ""
    # 版本已經從譜庫刪掉時，曲目、版本那時叫什麼，與是哪一首
    piece_title: str = ""
    edition_title: str = ""
    piece_id: str = ""


@dataclass(frozen=True)
class Instrument:
    """樂器對照：一種樂器"""
    id: str = ""
    name_zh: str = ""
    name_en: str = ""
    aliases: str = ""
    section_chinese: str = ""
    section_western: str = ""
    sort_order: str = ""


@dataclass
class PieceDetail:
    """曲目完整資訊（含關聯資料）"""
    piece: Piece = field(default_factory=Piece)
    composer: Optional[Composer] = None
    editions: List[Edition] = field(default_factory=list)
    movements: List[Movement] = field(default_factory=list)
    parts: List[Part] = field(default_factory=list)
    performances: List[Performance] = field(default_factory=list)
    # 整首的時長（秒；core/catalog_durations.py）；沒填為 None
    duration_seconds: Optional[int] = None


class LeftFile(NamedTuple):
    """譜庫不要了、裡面卻是人剛換上去的內容，問不了要哪一份，所以留在 Drive 上、不登記的一個檔（core/catalog_strange_files.py）

    Attributes:
        file_id: 檔案 ID
        name: Drive 上的檔名
        folder: 在「樂譜」底下的哪個資料夾：「春江花月夜/甲段」
    """
    file_id: str
    name: str
    folder: str


@dataclass(frozen=True)
class DriveFile:
    """Drive 上的一個檔案或資料夾

    Attributes:
        id: 檔案 ID
        name: 名稱
        mime_type: mimeType
        parents: 所在的資料夾
        md5: 內容的 MD5（md5Checksum）；資料夾與 Google 文件為空字串
        head_revision: 目前內容的版本 ID（headRevisionId）；資料夾與 Google 文件為空字串
        trashed: 是否在垃圾桶裡
        modified: 什麼時候改過（modifiedTime，RFC 3339 的 UTC 時間）
    """
    id: str
    name: str
    mime_type: str = ""
    parents: Tuple[str, ...] = ()
    md5: str = ""
    head_revision: str = ""
    trashed: bool = False
    modified: str = ""

    @property
    def is_folder(self) -> bool:
        """是資料夾"""
        return self.mime_type == DRIVE_FOLDER_MIME


@dataclass(frozen=True)
class FoundCatalog:
    """Google 上找到的一個譜庫

    Attributes:
        spreadsheet_id: 譜庫目錄的 Drive ID
        root_folder_id: 譜庫根資料夾的 Drive ID；看不到上一層時為空字串
        name: 根資料夾的名稱；譜庫目錄直接放在我的雲端硬碟時是它自己的名稱
        pieces: 有幾首曲目
        modified: 譜庫目錄什麼時候改過（DriveFile.modified）
        file_name: 譜庫目錄自己的名稱；同一個資料夾裡有兩份時才分得出來
    """
    spreadsheet_id: str
    root_folder_id: str
    name: str
    pieces: int = 0
    modified: str = ""
    file_name: str = ""


@dataclass(frozen=True)
class WholeCatalog:
    """一次讀出來的整個譜庫

    Attributes:
        locale: 譜庫目錄的欄位語言
        tables: 工作表（CORE_SHEETS）→ 全部的列，含標題列；還沒有的是空的
        files: 分譜登記的 Drive 檔 → 它現在的樣子；已經不在 Drive 上、或這個帳號看不到的不在裡面
        name: 譜庫叫什麼：根資料夾的名稱；沒有設定根資料夾時為空字串
        tidied: 打開時的整理都做完了；False 時人剛加的列可能還沒有編號、不在裡面，或資料夾還沒建好，過一會兒再讀一次就有
        unwritten: 打開時的整理、收進與補上新的欄寫不進去的錯誤；寫進去了，或沒有要寫的時為 None
        troubles: 譜庫目錄哪裡有問題，讀到的照樣能用：哪一頁停了、為什麼寫不進去
        report: 打開時從給人看的頁收進了什麼，連同看不懂的與判斷不了的；寫不進去、這次沒有動頁時為 None，不知道有沒有
        sheet_ids: 工作表 → Google 給它的 ID：刪掉再建一張同名的，ID 不同
        listed: 頁面紀錄列著的編號（core/catalog_lost.py 的 listed_on_pages）
    """
    locale: str
    tables: Dict[str, List[List[str]]]
    files: Dict[str, DriveFile]
    name: str = ""
    tidied: bool = True
    unwritten: Optional[CatalogError] = None
    troubles: Tuple["SheetTrouble", ...] = ()
    report: Optional["TakeInReport"] = None
    sheet_ids: Mapping[str, str] = field(default_factory=dict)
    listed: FrozenSet[str] = frozenset()


@dataclass(frozen=True)
class DriveRevision:
    """Drive 檔案留著的一個版本（舊內容約 30 天或最近 100 個版本之後會被 Drive 清掉，設了 keepForever 的除外）

    Attributes:
        id: 版本 ID
        md5: 這個版本內容的 MD5（md5Checksum）
        keep_forever: 是否設成永久保留
    """
    id: str
    md5: str = ""
    keep_forever: bool = False


@dataclass(frozen=True)
class DriveListing:
    """Drive 列出檔案的一頁結果；next_page_token 為空字串表示沒有下一頁"""
    files: List[DriveFile] = field(default_factory=list)
    next_page_token: str = ""


@dataclass(frozen=True)
class FolderContents:
    """一個 Drive 資料夾裡的子資料夾與 PDF（各依名稱排序）"""
    folders: List[DriveFile] = field(default_factory=list)
    pdfs: List[DriveFile] = field(default_factory=list)


@dataclass(frozen=True)
class EditionFiles:
    """版本資料夾裡的檔：直接放在資料夾裡的 PDF，以及每個子資料夾與其中的 PDF"""
    root_pdfs: List[DriveFile] = field(default_factory=list)
    subfolders: List[Tuple[DriveFile, List[DriveFile]]] = field(default_factory=list)


@dataclass(frozen=True)
class ListedVoice:
    """曲目清單一列的編制裡的一個聲部：名稱、人數與所屬的聲部組（社團對照有存值就用存的，否則依樂團類型偵測）"""
    name: str
    headcount: Headcount = Headcount()
    section: str = ""


@dataclass(frozen=True)
class PieceListing:
    """譜庫視窗曲目清單的一列（顯示與搜尋見 core/catalog_list.py）

    Attributes:
        piece: 曲目（曲名、編曲者、區別、難度照工作表的值，空白就是還沒填）
        text: 曲目的顯示文字（core/catalog_display.py 的 piece_text）
        composer: 作曲家顯示的名稱（簡稱優先）；沒有作曲家時為空字串
        composer_full: 作曲家的全名（搜尋也比對它）；沒有作曲家時為空字串
        voices: 使用中的版本的編制，依樂器表的順序；沒有樂器表時為空
        last_performed: 上次演出的日期（狀態為已演出的最晚一筆）；沒有時為空字串
        duration_seconds: 整首的時長（秒；core/catalog_durations.py）；沒填為 None
    """
    piece: Piece
    text: str = ""
    composer: str = ""
    composer_full: str = ""
    voices: Tuple[ListedVoice, ...] = ()
    last_performed: str = ""
    duration_seconds: Optional[int] = None


@dataclass(frozen=True)
class OpenedCatalog(Generic[T]):
    """打開譜庫的結果

    Attributes:
        value: 讀到的內容
        error: 讀取之前的整理與收進寫不進去的錯誤；沒有失敗時為 None
        folder_error: 收進了、Drive 資料夾沒建好或沒跟著改名的錯誤（下次打開或寫入時接著做）；沒有失敗時為 None
        undecided: 收進時判斷不了、等人選的全部；寫不進去、不知道時為 None
        stopped: 給人看的頁裡，這次不收也不寫的：欄被移動過的（BlockedPage）、收進時出錯的（FailedPage）
        report: 收進了什麼的全部；寫不進去、不知道時為 None
    """
    value: T
    error: Optional[CatalogError] = None
    folder_error: Optional[CatalogError] = None
    undecided: Optional[Tuple["UndecidedChange", ...]] = None
    stopped: Tuple[Union["BlockedPage", "FailedPage"], ...] = ()
    report: Optional["TakeInReport"] = None


@dataclass(frozen=True)
class CatalogOverview:
    """譜庫視窗開啟時要的全部：曲目、作曲家、曲目清單的每一列、「樂譜」裡還沒登記的資料夾（依名稱排序，不含「雜項」），
    各樂器表用過的聲部名稱（依使用次數排序，給自動完成），以及社團設定記的「樂譜」「雜項」的 Drive ID（還沒有時為空字串）"""
    pieces: List[Piece] = field(default_factory=list)
    composers: List[Composer] = field(default_factory=list)
    listings: List[PieceListing] = field(default_factory=list)
    unregistered: List[DriveFile] = field(default_factory=list)
    voice_names: List[str] = field(default_factory=list)
    scores_folder_id: str = ""
    misc_folder_id: str = ""


@dataclass(frozen=True)
class LinkTargets:
    """群組連線時可以挑的曲目、版本與樂章（連線對話框依序挑曲目 → 版本 → 樂章或整首），
    以及各樂器表用過的聲部名稱（依使用次數排序，給自動完成）與作曲家（曲目的顯示文字、分不分得出來用）"""
    pieces: List[Piece] = field(default_factory=list)
    editions: List[Edition] = field(default_factory=list)
    movements: List[Movement] = field(default_factory=list)
    voice_names: List[str] = field(default_factory=list)
    composers: List[Composer] = field(default_factory=list)

    def editions_of(self, piece_id: str) -> List[Edition]:
        """曲目的版本，依工作表的順序"""
        return [e for e in self.editions if e.piece_id == piece_id]

    def movements_of(self, piece_id: str) -> List[Movement]:
        """曲目的樂章，依排序欄（不是數字的排在最後，同值時依工作表的順序）"""
        return sorted(
            (m for m in self.movements if m.piece_id == piece_id), key=lambda m: sort_order_key(m.sort_order),
        )


@dataclass(frozen=True)
class CatalogPlace:
    """譜庫裡的一處（一個版本的整首或其中一個樂章）：編制、時長，連同社團的聲部組對照

    Attributes:
        edition_id: 版本 ID
        movement_id: 樂章 ID；整首為空字串
        piece_title: 曲目的顯示文字（core/catalog_display.py 的 piece_text：同名時加上區別）
        edition_label: 連線顯示的版本（core/catalog_display.py 的 link_edition_text）；曲目只有一個版本時為空字串
        movement_name: 樂章名稱（沒有名稱時為樂章編號）；整首為空字串
        voices: 聲部名稱與人數，依分譜工作表的順序；不含總譜列
        duration_seconds: 時長（秒）；未填為 None
        sections: 社團的聲部組對照裡這個樂團類型的部分：樂器（第一次寫入的寫法）→ 聲部組
        filed: 已有 Drive 檔案的聲部
        other_pieces: 譜庫裡每種樂器被這首曲目以外的幾首曲目用到（樂器名稱 → 曲目數）
    """
    edition_id: str
    movement_id: str = ""
    piece_title: str = ""
    edition_label: str = ""
    movement_name: str = ""
    voices: List[Tuple[str, Headcount]] = field(default_factory=list)
    duration_seconds: Optional[int] = None
    sections: Dict[str, str] = field(default_factory=dict)
    filed: List[str] = field(default_factory=list)
    other_pieces: Dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class SectionMapEntry:
    """聲部組對照裡的一種樂器（譜庫視窗編輯全社團的對照時的一項）

    Attributes:
        instrument: 樂器：社團對照裡的寫法（第一次寫入的），還沒歸類的是分譜工作表第一次出現時去掉編號的名稱
        section: 聲部組；還沒歸類為空字串
        pieces: 譜庫裡用到這種樂器的曲目數（總譜列不算）
    """
    instrument: str
    section: str = ""
    pieces: int = 0


@dataclass(frozen=True)
class Registration:
    """分譜列登記的 Drive 檔案"""
    file_id: str
    file_name: str = ""


@dataclass(frozen=True)
class FolderPdf:
    """版本資料夾（含子資料夾）裡的一份 PDF，連同它在版本資料夾裡的路徑（子資料夾以「/」分隔）"""
    file: DriveFile
    path: str


@dataclass(frozen=True)
class EditionPage:
    """譜庫視窗的版本頁要的全部：一處的編制、各聲部與總譜列登記的檔，以及版本資料夾裡的檔（全部與沒登記的）

    Attributes:
        place: 這一處（版本的整首或一個樂章）的編制、時長與社團的聲部組對照
        registrations: 登記了 Drive 檔案的聲部（譜庫的寫法）與登記的檔；沒登記的聲部不在裡面
        score: 總譜列登記的檔；沒有總譜列或沒登記時為 None
        unregistered: 版本資料夾（含子資料夾）裡沒被任何分譜列登記的 PDF，依路徑排序
        pdfs: 版本資料夾（含子資料夾）裡全部的 PDF，不分登記與否，依路徑排序（一般下載從這裡挑）
        part_ids: 聲部（譜庫的寫法）→ 分譜工作表的編號：之後登記時以它認，名稱可能改了
    """
    place: CatalogPlace
    registrations: Dict[str, Registration] = field(default_factory=dict)
    score: Optional[Registration] = None
    unregistered: List[FolderPdf] = field(default_factory=list)
    pdfs: List[FolderPdf] = field(default_factory=list)
    part_ids: Dict[str, str] = field(default_factory=dict)

    def registration(self, voice: str) -> Optional[Registration]:
        """聲部登記的檔（同一聲部的規則比對寫法）；沒登記時為 None，狀態就是缺"""
        key = voice_key(voice)
        return next((r for name, r in self.registrations.items() if voice_key(name) == key), None)
