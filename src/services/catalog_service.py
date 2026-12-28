# -*- coding: utf-8 -*-
"""
譜庫服務

讀寫譜庫的唯一入口：UI 與其他服務只呼叫它，它對下只經過試算表與 Drive 兩個關口（services/catalog_ports.py）。
失敗時丟出帶錯誤類別的 CatalogError（core/catalog_errors.py），不以空值或空清單代表失敗。

把譜庫資料寫進試算表一律經 services/catalog_writer.py 的 CatalogWriter：寫入前一刻讀、以一個請求送出，
缺後來加的欄的舊工作表一起補上標題。

其他讀寫共用的規則都在這裡：遇到 429（達到用量上限）以指數退避自動重試；以名稱搜尋 Drive 時先跳脫反斜線、
再跳脫單引號（drive_literal）；新增列時抽的 8 碼 ID 跟同一張工作表既有的撞號就重抽，同一批列重送前先以它們的 ID
檢查哪些已經寫進去，不產生重複列（new_rows、add_rows）；新建版本只有一個操作（create_edition），連線對話框、
譜庫視窗的新增版本與標記為曲目都經它，名稱檢查與建資料夾都在這裡；建譜庫目錄時建好就記下 ID，搬進資料夾失敗後重送不建第二份（PendingCatalog）。舊譜批次登記以複製（DrivePort.copy）把別人分享給譜庫帳號的公演資料夾收進譜庫，原檔不動；先寫登記再動 Drive，複本以預先要到的 ID 建立，版本記下複製來源資料夾，中斷後重算計畫接著補（PendingBulkRegister）。試算表的值一律以 RAW 寫入由通事負責。

譜庫根目錄固定三樣：譜庫目錄、「樂譜」（曲目資料夾平放在這裡，名稱照 core/catalog_display.py 的 piece_folder_name）
與「雜項」（泠靈不讀、不寫、不登記，列出資料夾時略過）。曲目只有一個版本時版本資料夾就是曲目資料夾；有第二個版本時
各版本是曲目資料夾裡以版本名稱命名的子資料夾，原本的資料夾改名搬進去、ID 不變（create_edition 與補建資料夾的
create_edition_folder、舊譜批次登記共用同一套規則 _place_edition_folder）。改了曲目或版本的資料而資料夾名稱因此改變時，名稱還是泠靈照改之前的資料取的資料夾跟著改名（update_piece、update_edition 存好後經 rename_folders），人取的名稱不動。兩個資料夾以社團設定記的 Drive ID 認，不靠名稱；
還沒有時在第一次需要時建立並記進社團設定（scores_folder、misc_folder），新建譜庫目錄時三樣一起建。
資料夾名稱照譜庫目錄標題列的語言取，不看介面語言，每台電腦取的名稱都一樣。
整理譜庫（reorganize_plan、reorganize）把舊資料夾整理成這個樣子：先只讀算出計畫（規則在 core/catalog_reorganize.py），
確認後才搬移、改名、把混在一起的樂章分進樂章資料夾（位置與建子資料夾跟存入共用）、登記或移到「雜項」，
檔案與資料夾的 ID 不變。

人直接在工作表上加的列在打開譜庫時補上編號（open_with，規則在 services/catalog_opening.py）；
還沒補上的列讀得到、不能編輯（core/catalog_numbering.py）。給人看的頁（曲目總覽、演出、編制與分譜，
core/catalog_pages.py）在打開時的同一個請求裡補上，程式用的工作表也在那時隱藏（core/catalog_layout.py）；之後每次寫入
由寫入出口一起更新，這裡的各個操作不必知道。人在給人看的頁上改的與新增的列在打開時與每次寫入之前收進
（core/catalog_take_in.py），資料夾接著改名、建立（中途失敗時下次接著做，services/catalog_folder_service.py），收進了什麼通知 watch_take_in 的一方。

網路請求會卡住呼叫的執行緒，UI 要在背景執行緒呼叫。

使用範例：
    from services.catalog_service import CatalogService
    catalog = CatalogService(sheets, drive)          # 兩個關口；真的 Google 見 services/google_catalog.py
    opened = catalog.open_with(lambda: catalog.overview(root_folder_id))  # 先補編號與給人看的頁、收進再讀；寫不進去時 opened.error 有值
    catalog.settle([Picked(opened.undecided[0], 0)])   # 收進時判斷不了的，照人選的處理；寫入前又變了的重新列出
    catalog.watch_take_in(show_taken)                # 每次收進人在給人看的頁上改的就以 TakeInReport 通知
    overview = catalog.overview(root_folder_id, OrchestraType.CHINESE)  # 曲目清單、作曲家、還沒登記的資料夾、聲部名稱
    detail = catalog.piece_detail(piece_id)
    platform = catalog.publishing_platform()         # 社團設定啟用的發譜平台，沒有時為 None
    shared = catalog.shared_folders()                # 別人分享給譜庫帳號的資料夾（「與我共用」）
    scores = catalog.scores_folder(root_folder_id)   # 「樂譜」的 Drive ID；還沒有時建立並記進社團設定
    misc = catalog.misc_folder(root_folder_id, pending)  # 「雜項」；失敗時以同一個 PendingRootFolder 重送
    place = catalog.read_place(edition_id, movement_id, OrchestraType.CHINESE)  # 群組要連的一處
    outcome = catalog.sync_instrumentation(place_writes(project), project.orchestra_type, email, WriteSource.SAVE, {})
    rows = catalog.revert_rows(edition_id, movement_id, group.id, group.name, OrchestraType.CHINESE)  # 改連時撤得掉的編制
    page = catalog.edition_page(edition_id, movement_id, OrchestraType.CHINESE)  # 版本頁：登記與沒登記的檔
    catalog.register_files(PendingRegistration(edition_id, movement_id, {"琵琶": pdf}))  # 失敗時以同一個物件重送
    places = catalog.place_files([("e1", "m1")])  # 存入前：那處的登記與版本資料夾裡的檔
    deposit_id = catalog.begin_deposit(planned, email)  # 存入前：每份要做的檔寫一列「要做」
    catalog.record_deposits(deposit_id, records, email)  # 存入後：登記分譜列並寫存入紀錄（一次寫入）
    content = catalog.download_file(drive_file)      # 從譜庫下載：一個檔的內容，呼叫端拿 md5 核對
    history = catalog.deposit_log()                  # 存入紀錄的全部列（撤銷存入挑一次存入）
    reading = catalog.revert_reading(deposit_id, OrchestraType.CHINESE)  # 撤銷存入前：那次每份檔與各處的現況
    catalog.record_revert(deposit_id, done, email)   # 撤銷存入後：移除登記並寫存入紀錄（一次寫入）
    rows = catalog.new_rows(SHEET_PIECES, [{"title": "春江花月夜"}])
    ids = catalog.add_rows(rows)                     # 失敗時以同一個 rows 重送，不會重複新增
    catalog.set_piece_duration(piece_id, 270, email)  # 改整首的時長（各版本共用）；None 為清空
    renames = catalog.update_piece(piece_id, {"arranger": "彭修文"})  # 改曲目；跟另一首分不出來時丟出分不出來
    plan = catalog.bulk_register_plan(concert_folder_id)  # 舊譜批次登記：公演資料夾每個子資料夾一首曲目（只讀）
    result = catalog.bulk_register(PendingBulkRegister(plan, root_folder_id))  # 複製進「樂譜」並登記；失敗時以同一個重送
    edition_id = catalog.create_edition(PendingEdition(piece_id, EditionFields("乙出版社版"), named, root_id))
    renames = catalog.update_edition(edition_id, {"edition_label": "乙版"})  # 多版本曲目的名稱不能清空、不能同名
    if renames.error is not None:                   # 存好了，泠靈取名的資料夾沒跟著改名
        catalog.rename_folders(renames)             # 以同一個物件再改一次
    plan = catalog.reorganize_plan(root_folder_id)    # 整理譜庫的計畫（只讀）
    catalog.reorganize(PendingReorganize(plan, plan.default_choices()))  # 照選擇整理；失敗時以同一個物件重送
"""
import hashlib
import re
import time
import uuid
from collections import deque
from dataclasses import replace
from datetime import date
from types import MappingProxyType
from typing import Callable, Collection, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, TypeVar, Union

from core.catalog_columns import SheetTrouble, SheetTroubleKind, room_for_columns, with_room
from core.catalog_constants import (
    CLUB_SETTING_MISC_FOLDER, CLUB_SETTING_PUBLISHING_PLATFORM, CLUB_SETTING_SCORES_FOLDER, CORE_SHEETS,
    DEPOSIT_PENDING, DRIVE_FOLDER_MIME, DRIVE_PDF_MIME, DRIVE_ROOT_ALIAS, DRIVE_SPREADSHEET_MIME, NUMBERED_SHEETS,
    PUBLISHING_PLATFORM_NAMES, SHEET_CLUB_SETTINGS, SHEET_COMPOSERS, SHEET_CONCERTS, SHEET_DURATIONS, SHEET_DEPOSIT_LOG, SHEET_EDITIONS,
    SHEET_HEADERS, SHEET_INSTRUMENTATION_LOG, SHEET_MENU, SHEET_MOVEMENTS, SHEET_PAGE_RECORD, SHEET_PARTS,
    SHEET_PERFORMANCES, SHEET_PIECES, SHEET_PUBLISH_LOG, SHEET_SECTIONS, PublishingPlatform,
)
from core.bulk_register import (
    BulkFile, BulkPlan, BulkResult, BulkSong, FileRole, alike_pieces, bulk_named_editions, folders_above, mark_twins,
    recognize_files, song_key, song_title, with_bowings,
)
from core.catalog_decisions import Decision, Picked
from core.catalog_display import (
    NEW_EDITION, composer_name, composer_named, current_edition_names, edition_folder_name, edition_names, indistinct_piece,
    link_edition_text, piece_folder_name, piece_text,
)
from core.catalog_durations import DurationKey, PieceDurations, write_duration
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_reorganize import (
    MAX_PATH_DEPTH, DriveState, FolderTarget, ReorganizeChoices, ReorganizePlan, piece_folder_of, reorganize_plan,
    same_named_folders, with_file_counts,
)
from core.catalog_list import last_performed
from core.catalog_removal import PIECE_SHEETS, belongings
from core.catalog_lost import listed_on_pages
from core.catalog_headers import catalog_header_locale, header_row, localized_sheets, tables_locale
from core.constants import CATALOG_ROOT_FOLDER_ID_KEY, DEFAULT_ORCHESTRA_TYPE, LOCALE_EN, OrchestraType
from core.locale import t_in
from core.voice_suggestions import ranked_by_usage
from core.catalog_numbering import is_numbered, require_numbered
from core.catalog_models import (
    CatalogOverview, CatalogPlace, Composer, Concert, DepositLogEntry, DriveFile, DriveRevision, Duration, Edition, EditionFields,
    EditionFiles, EditionPage, FolderContents, FolderPdf, FoundCatalog, InstrumentationLogEntry, LinkTargets, ListedVoice,
    Movement, OpenedCatalog, Part, Performance, Piece, PieceDetail, PieceListing, Registration, SectionMapEntry, WholeCatalog,
    active_edition, is_true,
)
from core.catalog_revert import RevertRow, revert_rows
from core.catalog_pages import CORE_SOURCES
from core.catalog_performances import dated
from core.catalog_register import add_editions, add_score, file_cells, register_file
from core.catalog_folder_todo import pending_folders
from core.catalog_take_in_report import BlockedPage, FailedPage, TakeInReport
from core.catalog_rows import numbered_models, numbered_records, read_models, read_records
from core.catalog_sync import (
    CurrentPlace, Decision, ItemReview, PlaceReview, PlaceWrite, SyncField, SyncItem, SyncOutcome, Verdict, WriteSource,
    duration_log_record, final_voices, log_record, review_items,
)
from core.catalog_voices import (
    EditionVoices, headcount_cells, next_sort_order, part_headcount, parts_at, score_part, voice_parts, voice_row,
)
from core.deposit import (
    SCORE_VOICE, DepositRecord, FolderSpot, PlaceFiles, folder_key, missing_folders, movement_folder_name, tree_by_key,
)
from core.deposit_revert import UNREGISTERING, RevertAction, RevertFile, RevertPlace, RevertReading, needs_revisions
from core.log_entry import now_text
from core.models import Headcount
from core.publish_log import PublishRecord
from core.sections import section_for, stored_section
from core.voice_names import instrument_key, instrument_name, voice_key
from services.catalog_folder_service import EditionFolderIds, FolderFollow, FolderTodos, PendingRootFolder
from services.catalog_ports import DrivePort, SheetsPort, sheet_range
from services.catalog_opening import check_columns, check_format, number_rows, tidy
from services.catalog_writer import HEADER, IDS, WHOLE, ByCore, CatalogBatch, CatalogWriter, Written
from services.library_files import LibraryFiles

T = TypeVar("T")

# Drive 的 files.generateIds 一次最多給幾個 ID
DRIVE_IDS_PER_REQUEST = 1000
# 遇到 429 時最多自動重試幾次，以及第一次等幾秒（之後每次加倍）
DEFAULT_RATE_LIMIT_RETRIES = 5
DEFAULT_FIRST_WAIT_SECONDS = 1.0
# 一次查詢最多列幾個資料夾的內容（contents_of；查詢字串不要太長）
_PARENTS_PER_QUERY = 40
# 寫的時候別台電腦先寫了（CatalogErrorKind.OUTRUN）：重讀再寫之前各等幾秒，都不行才算沒寫成
_OUTRUN_WAITS = (0, 1, 2, 4, 8)
# 找譜庫時達到用量上限：上限每分鐘重新計算，等一分鐘再接著找；一直不行時最多等幾次
_QUOTA_SECONDS = 60
# 這麼多個以下的 Drive 檔一個一個問，多的整批列出來
_FEW_FILES = 4
_QUOTA_WAITS = 5
# 建到一半的譜庫目錄的名稱（PendingCatalog）：還沒放好、沒取好名稱，不當成一個譜庫
_DRAFT_NAME = re.compile(r".* [0-9a-f]{32}")

# 看過的試算表：Drive ID →（那時是什麼時候改過的，有幾首曲目；不是譜庫目錄時為 None）
SeenSpreadsheets = Dict[str, Tuple[str, Optional[int]]]


def whole_content(content: bytes, md5: str, file_id: str) -> bytes:
    """從 Drive 抄到的內容，核對過是完整的

    Args:
        content: 抄到的
        md5: 應該是什麼內容
        file_id: 哪一個檔，寫進紀錄

    Raises:
        CatalogError: 其他：抄到一半、傳壞了；檔還在 Drive 上，再要一次就好
    """
    if hashlib.md5(content).hexdigest() != md5:
        raise CatalogError(CatalogErrorKind.OTHER, f"content of {file_id} does not match its MD5")
    return content


def drive_literal(value: str) -> str:
    """把字串寫成 Drive 查詢字串裡的字串值：先跳脫反斜線、再跳脫單引號，前後加單引號

    Args:
        value: 原本的字串（例如檔名）

    Returns:
        可以直接放進查詢字串的字串值
    """
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


# 社團設定工作表的兩欄（SHEET_HEADERS 的欄位鍵）
_CLUB_KEY, _CLUB_VALUE = SHEET_HEADERS[SHEET_CLUB_SETTINGS]
# 根目錄的「樂譜」「雜項」：社團設定的鍵對資料夾名稱的字串鍵（名稱照譜庫目錄的語言取），依建立的順序
_ROOT_FOLDER_NAMES = {
    CLUB_SETTING_SCORES_FOLDER: "catalog.folder.scores",
    CLUB_SETTING_MISC_FOLDER: "catalog.folder.misc",
}


# Drive 查詢的條件：是資料夾
_IS_FOLDER = f"mimeType = {drive_literal(DRIVE_FOLDER_MIME)}"


def _random_id() -> str:
    """抽一個 8 碼的 ID（十六進位）"""
    return uuid.uuid4().hex[:8]


def _registered_rows(parts: Sequence[Tuple[int, Part]], reverted: RevertFile) -> List[int]:
    """存入紀錄這一列登記的分譜列（列號）：登記著同一個 Drive 檔，而且分譜編號相同

    還沒記分譜編號的舊紀錄，以同一處的同一聲部（總譜列對總譜）認；存入之後改了名稱而對不到時，那一處只有一列登記著
    這個檔、檔也要丟進垃圾桶的就是它。
    """
    entry = reverted.entry
    rows = [(row, part) for row, part in parts if part.drive_file_id.strip() == entry.drive_file_id]
    if entry.part_id:
        return [row for row, part in rows if part.id == entry.part_id]
    here = parts_at(rows, entry.edition_id, entry.movement_id)
    named = [
        row for row, part in here if is_true(part.is_score) or voice_key(part.instrument_name) == voice_key(entry.voice)
    ]
    return named or ([here[0][0]] if len(here) == 1 and reverted.action is RevertAction.TRASH else [])


def _deposit_row(
    deposit_id: str, stamp: str, operator: str, record: DepositRecord, revision_after: str, state: str,
) -> Dict[str, str]:
    """存入紀錄的一列：一份檔的「要做」列（state 為 DEPOSIT_PENDING、沒有寫入後的版本）或做了的列"""
    return {
        "deposit_id": deposit_id, "time": stamp, "operator": operator, "edition_id": record.edition_id,
        "movement_id": record.movement_id, "group": record.group_name, "voice": record.voice or record.score_label,
        "local_path": record.local_path, "drive_file_id": record.drive_file.id, "action": record.action.value,
        "revision_after": revision_after, "revision_before": record.revision_before, "group_id": record.group_id,
        "state": state, "part_id": record.part_id,
    }


def _add_publish_rows(batch: CatalogBatch, publish_id: str, records: Sequence[PublishRecord], operator: str) -> None:
    """在發譜紀錄新增各群組的一列"""
    stamp = now_text()
    for record in records:
        batch.add(SHEET_PUBLISH_LOG, {
            **record.cells(), "publish_id": publish_id, "time": stamp, "operator": operator,
        })


def _relocation(file: DriveFile, folder_id: str) -> Tuple[str, List[str]]:
    """把檔搬進 folder_id 要加進的資料夾（已經在裡面時為空字串）與要離開的資料夾"""
    add = folder_id if folder_id not in file.parents else ""
    return add, [parent for parent in file.parents if parent != folder_id]


def _used_voice_names(part_rows: List[List[str]]) -> List[str]:
    """分譜工作表用過的聲部名稱，依使用次數排序（給自動完成）"""
    return ranked_by_usage(part.instrument_name for part in read_models(part_rows, SHEET_PARTS, Part))


def _performances(rows: Sequence[Sequence[str]], concert_rows: Sequence[Sequence[str]]) -> List[Performance]:
    """演出紀錄，日期與場地是那一場的"""
    return dated(read_models(rows, SHEET_PERFORMANCES, Performance), read_models(concert_rows, SHEET_CONCERTS, Concert))


def _piece_listings(
    pieces: List[Piece], composers: List[Composer], editions: List[Edition], movements: List[Movement],
    parts: List[Tuple[int, Part]], performances: List[Performance], sections: Mapping[str, str],
    orchestra_type: OrchestraType, durations: PieceDurations,
) -> List[PieceListing]:
    """譜庫視窗曲目清單的每一列，依曲目工作表的順序

    編制取自使用中的版本（沒設定或已不在時取曲目的第一個版本）：整首有樂器表就用它，否則依樂章的排序把各樂章的
    聲部合在一起（同一聲部只列一次，人數取各樂章最多的）；聲部組照社團對照，沒有存值的依樂團類型偵測。
    上次演出是狀態為已演出、有日期的演出紀錄裡最晚的日期。
    """
    editions_of: Dict[str, List[Edition]] = {}
    for edition in editions:
        editions_of.setdefault(edition.piece_id, []).append(edition)
    voices_of = EditionVoices(parts, movements)
    performed = last_performed(performances)
    listings = []
    for piece in pieces:
        edition = active_edition(piece, editions_of.get(piece.id, []))
        voices = voices_of.listed(edition.id) if edition else []
        composer = next((c for c in composers if c.id and c.id == piece.composer_id), None)
        listings.append(PieceListing(
            piece=piece,
            text=piece_text(piece, pieces, composers),
            composer=composer_name(piece, composers),
            composer_full=composer.name.strip() if composer else "",
            voices=tuple(ListedVoice(name, count, section_for(name, sections, orchestra_type)) for name, count in voices),
            last_performed=performed.get(piece.id, ""),
            duration_seconds=durations.whole(piece.id),
        ))
    return listings


def _club_sections(records: List[Dict[str, str]], orchestra_type: OrchestraType) -> Dict[str, str]:
    """社團聲部組對照裡這個樂團類型的部分：樂器 → 聲部組；同一樂器有幾列時只認排在前面那一列"""
    sections: Dict[str, str] = {}
    seen = set()
    for record in records:
        instrument, section = record["instrument"].strip(), record["section"].strip()
        if record["orchestra_type"].strip() != orchestra_type.value or not instrument or not section:
            continue
        if instrument_key(instrument) not in seen:
            seen.add(instrument_key(instrument))
            sections[instrument] = section
    return sections


# 讀一處或聲部組對照要讀的工作表：一定有的，與舊的譜庫目錄可能還沒有的（作曲家給同名曲目的顯示文字）
_PLACE_SHEETS = (SHEET_PIECES, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS)
_PLACE_OPTIONAL_SHEETS = (SHEET_DURATIONS, SHEET_SECTIONS, SHEET_COMPOSERS)


def _place_sheets(titles: Sequence[str]) -> List[str]:
    """讀一處或聲部組對照要讀、已經建立的工作表"""
    return [*_PLACE_SHEETS, *(sheet for sheet in _PLACE_OPTIONAL_SHEETS if sheet in titles)]


def _indistinct(clash: Piece) -> CatalogError:
    """要新建或改成的曲目跟 clash 分不出來時丟出的錯誤"""
    return CatalogError(CatalogErrorKind.INDISTINCT, f"piece {clash.id} has the same title, composer and arranger")


class _PlaceTables:
    """讀一處或寫回時讀到的各工作表：找出一處現在的編制與列號，把一處要寫的格子放進 CatalogBatch"""

    def __init__(self, tables: Dict[str, List[List[str]]], orchestra_type: OrchestraType):
        """
        Args:
            tables: 寫入前一刻讀到的各工作表（含標題列；還沒建立的工作表不在裡面）
            orchestra_type: 專案的樂團類型
        """
        self._orchestra_type = orchestra_type
        self.pieces = {p.id: p for p in read_models(tables[SHEET_PIECES], SHEET_PIECES, Piece)}
        self.composers = read_models(tables.get(SHEET_COMPOSERS, []), SHEET_COMPOSERS, Composer)
        self.editions = {e.id: e for e in read_models(tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)}
        self.movements = {m.id: m for m in read_models(tables[SHEET_MOVEMENTS], SHEET_MOVEMENTS, Movement)}
        self._parts = numbered_models(tables[SHEET_PARTS], SHEET_PARTS, Part)
        self.durations = PieceDurations(
            numbered_models(tables.get(SHEET_DURATIONS, []), SHEET_DURATIONS, Duration), self.pieces.values(),
            list(self.editions.values()), self.movements.values(),
        )
        # 這次要寫的時長：比對過、決定要寫的，最後各寫一次（幾個群組連到同一首的不同版本時是同一個時長）
        self._new_durations: Dict[DurationKey, Tuple[PlaceWrite, Optional[int]]] = {}
        self._sections = [
            (row, record) for row, record in numbered_records(tables.get(SHEET_SECTIONS, []), SHEET_SECTIONS)
            if record["orchestra_type"].strip() == orchestra_type.value and record["instrument"].strip()
        ]

    def current(self, edition_id: str, movement_id: str) -> CurrentPlace:
        """一處現在的編制、時長、社團對照與已有 Drive 檔案的聲部

        時長在同一次寫回裡已有別的群組要寫（plan_duration）時是要寫的新值：兩個群組改成不同的值才會列為衝突。

        Raises:
            CatalogError: 版本或樂章已不在譜庫，或還沒有編號
        """
        require_numbered(edition_id, movement_id)
        if edition_id not in self.editions:
            raise CatalogError(CatalogErrorKind.GONE, f"edition {edition_id} is no longer in the catalog")
        if movement_id and movement_id not in self.movements:
            raise CatalogError(CatalogErrorKind.GONE, f"movement {movement_id} is no longer in the catalog")
        parts = self._voice_rows(edition_id, movement_id)
        planned = self._new_durations.get(self.durations.key_at(edition_id, movement_id))
        return CurrentPlace(
            voices=[(part.instrument_name, part_headcount(part)) for _, part in parts],
            duration_seconds=planned[1] if planned else self.durations.at(edition_id, movement_id),
            sections=_club_sections([record for _, record in self._sections], self._orchestra_type),
            filed=[part.instrument_name for _, part in parts if part.drive_file_id.strip()],
        )

    def plan_duration(self, write: PlaceWrite, reviews: Sequence[ItemReview]) -> None:
        """記下一處比對後要寫的時長（沒有時不動），由 write_durations 寫入"""
        for review in reviews:
            if review.item.field is SyncField.DURATION and review.verdict is Verdict.WRITE:
                self._new_durations[self.durations.key_at(write.edition_id, write.movement_id)] = (write, review.item.new)

    def write_durations(self, batch: CatalogBatch) -> None:
        """把 plan_duration 記下的時長放進 batch，每首曲目（或樂章）一次，之後 durations 照新的值回答"""
        for key, (write, seconds) in self._new_durations.items():
            write_duration(batch, self.durations, key, self.durations.piece_id(write.edition_id), write.edition_id, seconds)
            self.durations.record(key, seconds)

    def club(self) -> CurrentPlace:
        """只有社團對照的「一處」：譜庫視窗編輯聲部組對照時，寫入前比對用"""
        return CurrentPlace(
            voices=[], duration_seconds=None,
            sections=_club_sections([record for _, record in self._sections], self._orchestra_type), filed=[],
        )

    def part_ids(self, edition_id: str, movement_id: str) -> Dict[str, str]:
        """一處的聲部 → 分譜編號"""
        return {part.instrument_name: part.id for _, part in self._voice_rows(edition_id, movement_id)}

    def registrations(self, edition_id: str, movement_id: str) -> Dict[str, Registration]:
        """一處登記了 Drive 檔案的聲部與登記的檔"""
        return {
            part.instrument_name: Registration(part.drive_file_id.strip(), part.file_name)
            for _, part in self._voice_rows(edition_id, movement_id) if part.drive_file_id.strip()
        }

    def registered_voices(self, edition_id: str, movement_id: str) -> Dict[str, str]:
        """一處的聲部列（不含總譜列）登記的 Drive 檔案 ID → 聲部"""
        return {
            registration.file_id: voice for voice, registration in self.registrations(edition_id, movement_id).items()
        }

    def score(self, edition_id: str, movement_id: str) -> Optional[Registration]:
        """一處的總譜列登記的檔；沒有總譜列或沒登記時為 None"""
        row = self._score_row(edition_id, movement_id)
        part = row[1] if row else None
        return Registration(part.drive_file_id.strip(), part.file_name) if part and part.drive_file_id.strip() else None

    def registered_file_ids(self) -> Set[str]:
        """所有分譜列（不分版本與樂章，含總譜列）登記的 Drive 檔案"""
        return {part.drive_file_id.strip() for _, part in self._parts if part.drive_file_id.strip()}

    def other_pieces(self, edition_id: str) -> Dict[str, int]:
        """譜庫裡每種樂器（第一次出現的寫法）被這個版本的曲目以外的幾首曲目用到（總譜列不算）"""
        piece_id = self.editions[edition_id].piece_id if edition_id in self.editions else ""
        names, pieces = self._instrument_pieces()
        return {names[key]: len(used - {piece_id}) for key, used in pieces.items()}

    def section_entries(self) -> List[SectionMapEntry]:
        """社團對照裡這個樂團類型的每種樂器，再接上分譜工作表用到、對照裡還沒有的樂器，各連同用到幾首

        對照裡的樂器依工作表的順序、寫法是第一次寫入的（同一樂器有幾列時認排在前面那一列），聲部組照讀取的規則
        （_club_sections：空白的不算）；還沒有的依分譜工作表第一次出現的順序，寫法去掉結尾編號，聲部組空白。
        """
        names, pieces = self._instrument_pieces()
        club = _club_sections([record for _, record in self._sections], self._orchestra_type)
        entries = []
        seen: Set[str] = set()
        for _, record in self._sections:
            instrument = record["instrument"].strip()
            key = instrument_key(instrument)
            if key not in seen:
                seen.add(key)
                entries.append(SectionMapEntry(instrument, stored_section(instrument, club), len(pieces.get(key, ()))))
        entries += [SectionMapEntry(names[key], "", len(used)) for key, used in pieces.items() if key not in seen]
        return entries

    def _instrument_pieces(self) -> Tuple[Dict[str, str], Dict[str, Set[str]]]:
        """分譜工作表用到的每種樂器（instrument_key）：第一次出現時去掉編號的寫法，與用到它的曲目 ID（總譜列不算）"""
        pieces: Dict[str, Set[str]] = {}
        names: Dict[str, str] = {}
        for _, part in self._parts:
            edition = self.editions.get(part.edition_id)
            if edition is None or is_true(part.is_score) or not part.instrument_name.strip():
                continue
            key = instrument_key(part.instrument_name)
            names.setdefault(key, instrument_name(part.instrument_name))
            pieces.setdefault(key, set()).add(edition.piece_id)
        return names, pieces

    def write_place(self, batch: CatalogBatch, place: PlaceReview, written_sections: Set[str]) -> List[ItemReview]:
        """把一處要寫的格子放進 batch，回傳真的寫了的格子（每格一列編制寫入紀錄）；時長另由 write_durations 放進去

        Args:
            batch: 要送出的格子
            place: 這處的比對結果（沒有待選邊的衝突）
            written_sections: 這次已經寫過的樂器（instrument_key）；同一樂器在別的群組又出現時不再寫
        """
        write = place.write
        written = []
        parts = {voice_key(part.instrument_name): (row, part) for row, part in
                 self._voice_rows(write.edition_id, write.movement_id)}
        headcounts = {
            voice_key(r.item.voice): r.item.new for r in place.items if r.item.field is SyncField.HEADCOUNT
        }
        writing = [r for r in place.items if r.verdict is Verdict.WRITE]
        created = []
        for review in writing:
            item = review.item
            key = voice_key(item.voice)
            if item.field is SyncField.VOICE and not item.new:
                batch.clear(SHEET_PARTS, parts[key][0])
            elif item.field in (SyncField.VOICE, SyncField.HEADCOUNT) and key not in parts:
                created.append(key)
            elif item.field is SyncField.HEADCOUNT:
                row, part = parts[key]
                for column, value in headcount_cells(item.new).items():
                    if getattr(part, column).strip() != value:
                        batch.set(SHEET_PARTS, row, column, value)
            elif item.field is SyncField.SECTION:
                if instrument_key(item.voice) in written_sections:
                    continue
                written_sections.add(instrument_key(item.voice))
                self._write_section(batch, item.voice, item.new)
            written.append(review)
        renumber = bool(created) or any(r.item.field is SyncField.ORDER for r in writing)
        if renumber:
            for order, name in enumerate(final_voices(write, place.items), start=1):
                key = voice_key(name)
                if key in created:
                    batch.add(SHEET_PARTS, {
                        "edition_id": write.edition_id, "movement_id": write.movement_id, "instrument_name": name,
                        "sort_order": str(order), **headcount_cells(headcounts.get(key, Headcount())),
                    })
                elif key in parts and parts[key][1].sort_order.strip() != str(order):
                    batch.set(SHEET_PARTS, parts[key][0], "sort_order", str(order))
        return written

    def _write_section(self, batch: CatalogBatch, voice: str, section: str) -> None:
        """聲部組：社團對照已有這種樂器（同一樂器）就改它的值（樂器的寫法不變），沒有就以去掉編號的樂器名稱新增"""
        key = instrument_key(voice)
        existing = next((row for row, record in self._sections if instrument_key(record["instrument"]) == key), None)
        if existing is not None:
            batch.set(SHEET_SECTIONS, existing, "section", section)
        else:
            batch.add(SHEET_SECTIONS, {
                "orchestra_type": self._orchestra_type.value, "instrument": instrument_name(voice), "section": section,
            })

    def _voice_rows(self, edition_id: str, movement_id: str) -> List[Tuple[int, Part]]:
        """一處認得的聲部列與列號"""
        return voice_parts(parts_at(self._parts, edition_id, movement_id))

    def _score_row(self, edition_id: str, movement_id: str) -> Optional[Tuple[int, Part]]:
        """一處的總譜列與列號；有幾列時只認排在前面那一列"""
        return score_part(parts_at(self._parts, edition_id, movement_id))


class PendingRows:
    """要新增到一張工作表的一批列

    ID 在第一次寫入前由 CatalogService.add_rows 抽好，之後不變：送出失敗時以同一個物件重送，
    已經寫進去的列就認得出來、不再新增。
    """

    def __init__(self, sheet: str, records: Sequence[Mapping[str, str]]):
        """
        Args:
            sheet: 工作表名稱
            records: 每一列的欄位值（欄位名稱見 SHEET_HEADERS），不含 id
        """
        self.sheet = sheet
        self._records: List[Dict[str, str]] = [dict(record) for record in records]
        self._ids: List[str] = []

    @property
    def ids(self) -> List[str]:
        """各列的 ID（還沒送出過時為空清單）"""
        return list(self._ids)

    def add_to(self, batch: CatalogBatch) -> None:
        """把還不在工作表裡的列加進這次寫入；第一次先抽好 ID，之後以 ID 認出已經寫進去的列

        已經有同名的作曲家時沿用那一位，不加第二位：畫面讀取之後，別人或這次收進也可能新增了同一位。
        """
        if not self._ids:
            self._ids = [batch.new_id(self.sheet) for _ in self._records]
        rows = batch.tables[self.sheet]
        existing = {row[0] for row in rows[1:] if row}
        composers = read_models(rows, SHEET_COMPOSERS, Composer) if self.sheet == SHEET_COMPOSERS else []
        for index, record in enumerate(self._records):
            if self._ids[index] in existing:
                continue
            known = composer_named(record.get("name", ""), composers)
            if known is not None and is_numbered(known.id):
                self._ids[index] = known.id
            else:
                batch.add(self.sheet, {**record, "id": self._ids[index]})


class PendingCatalog:
    """要建立的譜庫目錄連同「樂譜」「雜項」：建好一樣就記下，CatalogService.create_catalog 重送時沿用，不建第二份

    兩個資料夾以預先要到的 ID 建立，回應沒收到而重送時取已建好的那個。
    """

    def __init__(self, name: str, folder_id: str, locale: str):
        """
        Args:
            name: 試算表名稱
            folder_id: 譜庫資料夾的 Drive ID
            locale: 標題列的語言（建立時的介面語言）
        """
        self.name = name
        self.folder_id = folder_id
        self.locale = locale
        self.spreadsheet_id = ""
        # 「樂譜」「雜項」預先要到的 ID，與已經建好的
        self._folder_ids: List[str] = []
        self._made: Set[str] = set()
        # 試算表不能以預先要到的 ID 建：先取這個不會重複的名稱，回應沒收到時找得回已經建好的那份，放好之後才改成 name
        self._draft_name = f"{name} {uuid.uuid4().hex}"
        self._asked = False


class PendingLibrary:
    """要開的一個新譜庫：我的雲端硬碟裡的根資料夾，與裡面的譜庫目錄

    開到一半失敗時把同一個再交給 CatalogService.create_library，已經建好的不再建第二份。
    """

    def __init__(self, name: str, locale: str):
        """
        Args:
            name: 譜庫的名稱，就是根資料夾的名稱
            locale: 譜庫目錄的欄位語言，也是「樂譜」「雜項」與譜庫目錄的名稱的語言
        """
        self.name = name
        self.locale = locale
        self._root_id = ""
        self._catalog: Optional[PendingCatalog] = None


class PendingEdition:
    """要新建的一個版本（連同 Drive 資料夾），以及要一併補上名稱的原本的版本

    三個入口（連線對話框的新建版本、譜庫視窗的新增版本、標記為曲目）都經 CatalogService.create_edition。
    它第一次送出前檢查名稱，之後建好一步就記下來：中途失敗時以同一個物件重送，只補上缺的，不產生重複的列與資料夾
    （資料夾以預先要到的 ID 建立，回應沒收到而其實已建好時重送取那一個）。
    """

    def __init__(
        self, piece_id: str, fields: EditionFields, named: Optional[Mapping[str, EditionFields]] = None,
        root_folder_id: str = "", folder_id: str = "",
    ):
        """
        Args:
            piece_id: 曲目 ID
            fields: 新版本的名稱、出版社、年份；曲目已有版本時名稱必填
            named: 原本沒有名稱的版本（ID → 名稱、出版社、年份），曲目已有版本時要一併補上
            root_folder_id: 譜庫根資料夾的 Drive ID（新版本的資料夾建在它的「樂譜」裡）
            folder_id: 沿用的 Drive 資料夾（標記為曲目）；空字串時新建
        """
        self.piece_id = piece_id
        self.fields = fields
        self.named: Dict[str, EditionFields] = dict(named or {})
        self.root_folder_id = root_folder_id
        self.folder_id = folder_id
        self.edition_id = ""
        self._checked = False
        # 檢查時讀到的曲名：建資料夾前譜庫裡已經沒有這首曲目時用它取名
        self._title = ""
        self._folder_ids = EditionFolderIds()


class PendingEditionFolder:
    """沒有 Drive 資料夾的版本要補建的資料夾（「版本管理」頁籤的「建立資料夾」）

    CatalogService.create_edition_folder 照新建版本同一套規則決定資料夾建在哪裡；中途失敗時以同一個物件重送，
    只補上缺的，不多出資料夾。
    """

    def __init__(self, edition_id: str, root_folder_id: str):
        """
        Args:
            edition_id: 版本 ID
            root_folder_id: 譜庫根資料夾的 Drive ID
        """
        self.edition_id = edition_id
        self.root_folder_id = root_folder_id
        self.folder_id = ""
        self._folder_ids = EditionFolderIds()


class FolderRenames:
    """改了曲目或版本的資料之後，泠靈取名的資料夾跟著改名的結果（CatalogService.update_piece、update_edition 回傳）

    譜庫目錄先存好才改名；改名失敗時譜庫目錄照樣存好了，error 記著錯誤，以同一個物件呼叫
    CatalogService.rename_folders 再改一次（已經改好的資料夾名稱已不是改之前的，不會再改）。

    Attributes:
        error: 改名失敗的錯誤；都改好（或沒有要改的）時為 None
    """

    def __init__(self, follows: Sequence[FolderFollow] = ()):
        self.error: Optional[CatalogError] = None
        self._follows = [follow for follow in follows if follow.needed]


class PendingPlace:
    """要在譜庫新建的一處：還沒有的曲目（連同作曲家）、版本（連同 Drive 資料夾）與樂章

    已有的部分給 ID，其餘依曲名、作曲家、編曲者、區別、新版本的欄位、樂章編號與名稱新建。CatalogService.create_place
    建好一部分就記下來：之後中途失敗時以同一個物件重送，只補上缺的，不產生重複的列與資料夾。
    標記為曲目（CatalogService.tag_folder_as_piece）也用它：新建曲目，版本沿用 folder_id 那個資料夾。
    """

    def __init__(
        self, title: str, composer: str = "", root_folder_id: str = "", piece_id: str = "", edition_id: str = "",
        movement_id: str = "", new_movement: bool = False, movement_number: str = "", movement_name: str = "",
        arranger: str = "", distinction: str = "", edition: EditionFields = EditionFields(),
        named: Optional[Mapping[str, EditionFields]] = None, folder_id: str = "",
    ):
        """
        Args:
            title: 新建曲目的曲名
            composer: 作曲家（新建曲目時以名稱找已有的作曲家，沒有就新增）；空字串表示不填
            root_folder_id: 譜庫根資料夾的 Drive ID（新版本的資料夾建在它的「樂譜」裡）
            piece_id: 已有的曲目 ID；空字串表示新建
            edition_id: 已有的版本 ID；空字串表示新建
            movement_id: 已有的樂章 ID；空字串表示整首或新建（見 new_movement）
            new_movement: 是否新建樂章（否則 movement_id 空白就是整首）
            movement_number: 新樂章的編號；空字串時接在已有的樂章之後
            movement_name: 新樂章的名稱
            arranger: 新曲目的編曲者（可以是「不詳」）；原創作品為空字串
            distinction: 新曲目的區別：同名、作曲家與編曲者都跟已有的一首相同時必填
            edition: 新版本的名稱、出版社、年份（見 PendingEdition）
            named: 要一併補上名稱的原本的版本（見 PendingEdition）
            folder_id: 新版本沿用的 Drive 資料夾（標記為曲目）；空字串時新建
        """
        self.title = title
        self.composer = composer
        self.arranger = arranger.strip()
        self.distinction = distinction.strip()
        self.root_folder_id = root_folder_id
        self.piece_id = piece_id
        self.edition_id = edition_id
        self.movement_id = movement_id
        self.new_movement = new_movement and not movement_id
        self.movement_number = movement_number
        self.movement_name = movement_name
        self.edition = edition
        self.named: Dict[str, EditionFields] = dict(named or {})
        self.folder_id = folder_id
        self.composer_id = ""
        self._composer_rows: Optional[PendingRows] = None
        self._piece_rows: Optional[PendingRows] = None
        self._edition: Optional[PendingEdition] = None
        self._movement_rows: Optional[PendingRows] = None


class PendingRegistration:
    """要登記到一處的檔：聲部各一份，總譜列一份；版本頁按儲存時送出

    CatalogService.register_files 寫入登記時記下被換掉的舊檔，丟進垃圾桶一份就拿掉一份：之後中途失敗時以同一個物件
    重送，已寫好的登記不再寫，還沒丟的舊檔接著丟。
    """

    def __init__(
        self, edition_id: str, movement_id: str, voices: Mapping[str, DriveFile], score: Optional[DriveFile] = None,
        add_voices: bool = False, part_ids: Optional[Mapping[str, str]] = None,
    ):
        """
        Args:
            edition_id: 版本 ID
            movement_id: 樂章 ID；整首為空字串
            voices: 聲部（譜庫的寫法）與要登記給它的檔
            score: 要登記給總譜列的檔；不登記時為 None
            add_voices: 那處沒有的聲部新增一列登記（舊譜批次登記取代版本的譜）；False 時丟出已經不在譜庫
            part_ids: 聲部 → 讀到它時的分譜編號（EditionPage.part_ids）：這段期間改了名稱也登記得到；省略時以名稱認
        """
        self.edition_id = edition_id
        self.movement_id = movement_id
        self.voices: Dict[str, DriveFile] = dict(voices)
        self.score = score
        self.add_voices = add_voices
        self.part_ids: Dict[str, str] = dict(part_ids or {})
        # 被換掉、還沒丟進垃圾桶的舊檔
        self.replaced: List[str] = []


def _mark_copied(
    song: BulkSong, editions: Sequence[Edition], stored: Mapping[str, Sequence[Tuple[DriveFile, Set[str]]]],
    registered: Set[str],
) -> None:
    """記下每份檔在哪些版本資料夾（含子資料夾）裡有檔名與內容都相同、沒登記的檔（BulkFile.copied）"""
    folders = {e.drive_folder_id: e.id for e in editions if e.drive_folder_id}
    for file in song.files:
        for copy, above in stored.get(file.file.md5, ()) if file.file.md5 else ():
            if copy.id in registered or copy.name != file.file.name:
                continue
            for folder_id in sorted(above & folders.keys()):
                file.copied.setdefault(folders[folder_id], copy.id)


class PendingBulkRegister:
    """舊譜批次登記要做的：計畫裡勾選、還沒做完的曲目；CatalogService.bulk_register 做好一部分就記下來

    複本、曲目資料夾與子資料夾的 ID 第一次送出前一次要齊，記在計畫的檔與這裡：之後中途失敗或取消時以同一個物件
    再呼叫一次，已寫的登記不再寫、已複製的不再複製，回應沒收到而其實已建好的取那一份，不產生第二份。
    建立時依計畫目前的勾選重算一次要跳過的檔（mark_twins）。
    """

    def __init__(self, plan: BulkPlan, root_folder_id: str):
        """
        Args:
            plan: 譜務確認過的計畫（bulk_register_plan 讀出、畫面改過勾選與欄位）
            root_folder_id: 譜庫根資料夾的 Drive ID（曲目資料夾建在它的「樂譜」裡）
        """
        mark_twins(plan)
        self.songs: List[BulkSong] = plan.chosen
        self.root_folder_id = root_folder_id
        # 還沒有「樂譜」時建它用的 ID
        self._scores = PendingRootFolder()
        # 曲目資料夾裡還沒有的子資料夾預先要到的 ID：（來源資料夾 ID，路徑）→ ID
        self._folder_ids: Dict[Tuple[str, Tuple[str, ...]], str] = {}
        # 登記成另一個版本的曲目建版本資料夾（與還沒有的曲目資料夾）用的 ID：來源資料夾 ID → ID
        self._edition_folders: Dict[str, EditionFolderIds] = {}
        # 取代版本的譜的曲目複製好之後的登記（記著換掉、還沒丟進垃圾桶的舊檔）：來源資料夾 ID → 登記
        self._registrations: Dict[str, PendingRegistration] = {}


class PendingReorganize:
    """照整理譜庫的計畫與對照表上的選擇要做的搬移、改名、分開混在一起的樂章、登記與移到「雜項」

    CatalogService.reorganize 做好一個資料夾或一份檔就記下來：中途失敗時以同一個物件重送，只接著做還沒做的
    （新建的「樂譜」、「雜項」、曲目資料夾與樂章資料夾以預先要到的 ID 建立，回應沒收到而重送時取已建好的那個）。
    """

    def __init__(self, plan: ReorganizePlan, choices: ReorganizeChoices):
        """
        Args:
            plan: 整理的計畫（CatalogService.reorganize_plan）
            choices: 對照表上勾選與填寫的結果
        """
        self.plan = plan
        self.choices = choices
        # 做好的資料夾與搬好的檔（Drive ID）
        self._done: Set[str] = set()
        self._scores = PendingRootFolder()
        self._scores_id = plan.scores_folder_id
        self._misc = PendingRootFolder()
        self._misc_id = ""
        # 曲目 ID → 新建曲目資料夾預先要到的 ID
        self._piece_folder_ids: Dict[str, EditionFolderIds] = {}
        # 還沒登記的資料夾（Drive ID）→ 登記用的新建一處，與登記好之後照規則取的名稱
        self._places: Dict[str, PendingPlace] = {}
        self._names: Dict[str, str] = {}
        # 混在一起的樂章：版本資料夾下還沒有的子資料夾（樂章資料夾與它底下的）預先要到的 ID，與這次建好的
        self._subfolder_ids: Optional[Dict[FolderSpot, str]] = None
        self._made: Dict[FolderSpot, str] = {}


class CatalogService:
    """譜庫的讀寫：經試算表與 Drive 兩個關口，失敗時丟出 CatalogError"""

    def __init__(
        self,
        sheets: SheetsPort,
        drive: DrivePort,
        sleep: Callable[[float], None] = time.sleep,
        rate_limit_retries: int = DEFAULT_RATE_LIMIT_RETRIES,
        first_wait: float = DEFAULT_FIRST_WAIT_SECONDS,
        new_id: Callable[[], str] = _random_id,
        root_folder_id: str = "",
        guards_writes: bool = False,
    ):
        """
        Args:
            sheets: 試算表關口
            drive: Drive 關口
            sleep: 遇到 429 時等待的函式（秒）；測試傳入只記錄的替身
            rate_limit_retries: 遇到 429 時最多自動重試幾次
            first_wait: 第一次重試前等幾秒，之後每次加倍
            new_id: 抽新 ID 的函式；測試傳入會撞號的替身
            root_folder_id: 譜庫根資料夾的 Drive ID：收進新的曲目、還沒有「樂譜」時建在這裡；空字串時有「樂譜」才建得了資料夾
            guards_writes: 每次寫入試算表都帶寫入記號，讀與寫之間別台寫過就重讀再寫；新視窗用，舊視窗照舊不帶
        """
        self._sheets = sheets
        self._drive = drive
        self._sleep = sleep
        self._rate_limit_retries = rate_limit_retries
        self._first_wait = first_wait
        self._new_id = new_id
        self._guards_writes = guards_writes
        self._today: Optional[Callable[[], date]] = None
        self._writer = self._writer_of(sheets)
        self._root_folder_id = root_folder_id
        self._is_in_one_go = False
        self._folder_todos = FolderTodos(
            self._writer, self._follow, self._take_in_scores,
            lambda scores, *edition: self._place_edition_folder(scores, self._root_folder_id, *edition),
        )
        self._on_take_in: Callable[[TakeInReport], None] = lambda report: None
        # 讀到的社團設定記的「雜項」：列出資料夾時略過它（還沒讀過或還沒有時為空字串）
        self._misc_folder_id = ""

    def _writer_of(self, sheets: SheetsPort) -> CatalogWriter:
        """寫進 sheets 那份試算表的出口"""
        return CatalogWriter(
            sheets, self._call, self._new_id, self._pasted_file, self.drive_ids, self._guards_writes, lambda: self._today and self._today(),
        )

    def count_past_concerts(self, today: Callable[[], date]) -> "CatalogService":
        """「上次演出」改照日期：過了 today 的就是演過。新視窗用；舊視窗照演出的狀態"""
        self._today = today
        return self

    # --- 收進 ---

    def watch_take_in(self, listener: Callable[[TakeInReport], None]) -> None:
        """之後每次把人在給人看的頁上改的收進譜庫（core/catalog_take_in.py）就通知 listener，在寫入的那個執行緒呼叫

        打開譜庫時列出全部（連同之前就看過、還看不懂的值）；其他寫入之前順便收進的，只通知這次新看到的。

        Args:
            listener: 以收進的結果呼叫；換掉上一個
        """
        self._on_take_in = listener

    def _write(
        self, plan: Callable[[CatalogBatch], T], reads: Mapping[str, str], optional: Optional[Mapping[str, str]] = None,
    ) -> T:
        """寫進試算表（CatalogWriter.write）：寫入前收進人在頁上改的，寫好後建立與改名資料夾並通知；譜庫服務的寫入都經它

        資料夾建不起來或改名失敗時不影響這次寫入：頁面紀錄工作表記著，下次寫入或打開譜庫時接著做，打開時才說明。
        """
        written = self._writer.write(plan, reads, optional)
        self._follow_take_in(written, written.report.only_new())
        return written.value

    def _follow_take_in(self, written: Written, report: TakeInReport) -> Optional[CatalogError]:
        """寫好之後：做完收進時記下的資料夾（services/catalog_folder_service.py），並通知收進了什麼

        Returns:
            資料夾建立或改名的錯誤；都做好時為 None
        """
        done = self._folder_todos.finish(written)
        report = done.noted(report)
        if report:
            self._on_take_in(report)
        return done.error

    def _take_in_scores(self, pending: PendingRootFolder, locale: str) -> str:
        """收進的新版本的資料夾要建在哪個「樂譜」裡；還沒有時以 pending 的 ID 建在建立服務時給的根資料夾"""
        settings, _, _ = self._club_settings_with()
        return self._root_folder(CLUB_SETTING_SCORES_FOLDER, self._root_folder_id, pending, settings, locale)

    def _pasted_file(self, file_id: str) -> Optional[DriveFile]:
        """人貼上的連結指到的檔案或資料夾；譜庫帳號讀不到或在垃圾桶裡時為 None"""
        try:
            file = self._drive.get_file(file_id)
        except CatalogError as error:
            if error.kind in (CatalogErrorKind.NOT_FOUND, CatalogErrorKind.NO_PERMISSION):
                return None
            raise
        return None if file.trashed else file

    # --- 打開時的整理 ---

    def _open(
        self, check: Callable[[CatalogBatch], None] = lambda _batch: None, by_core: Optional[ByCore] = None,
    ) -> OpenedCatalog[None]:
        """打開譜庫時、讀取之前先整理（services/catalog_opening.py 的 tidy）：補上留空與重複的編號，作曲家的名稱換成編號，
        接著收進人在給人看的頁上改的，並在同一個請求裡補上還沒有的頁與社團設定、聲部組對照，已經有的頁照譜庫現在的內容更新，
        程式用的工作表隱藏起來

        列出工作表名稱與讀取各一次請求，有要整理的才以一個請求寫入（全成或全不成），請求數不隨列數增加。
        每次都照寫入前一刻讀到的決定，所以失敗或回應沒收到時再呼叫一次即可，已補好的不會再補。

        Args:
            check: 整理之前看讀到的內容；丟出 CatalogError 就什麼都不寫，錯誤記在結果裡
            by_core: 由譜庫核心收進時另外要的

        Returns:
            還沒有讀到的內容（value 為 None）的結果：讀得到、寫不進去時的錯誤（什麼都沒改），寫好了、資料夾沒建好或沒跟著改名時的
            錯誤（下次接著做），與判斷不了的改動

        Raises:
            CatalogError: 讀不到
        """
        planned = False

        def plan(batch: CatalogBatch) -> None:
            """記下讀到了，放進要整理的"""
            nonlocal planned
            planned = True
            check_format(batch)
            check(batch)
            tidy(batch)
        try:
            written = self._writer.write(
                plan, {}, dict.fromkeys((*NUMBERED_SHEETS, SHEET_CLUB_SETTINGS), WHOLE), open_pages=True, by_core=by_core,
            )
        except CatalogError as error:
            if not planned:
                raise
            return OpenedCatalog(None, error)
        report = written.report
        return OpenedCatalog(
            None, None, self._follow_take_in(written, report), report.undecided, (*report.blocked, *report.failed),
            None if written.left_pages else report,
        )

    def open_with(self, read: Callable[[], T]) -> OpenedCatalog[T]:
        """打開譜庫：先整理、收進人在給人看的頁上改的，再讀取；寫不進去時照樣讀取，錯誤記在結果裡

        譜庫視窗讀曲目清單、連線對話框讀可以挑的曲目、開啟連著譜庫的專案時都經它。

        Args:
            read: 讀取的函式（例如 overview、read_places）

        Returns:
            讀到的內容，整理與收進寫不進去的錯誤，資料夾沒建好或沒跟著改名的錯誤，與判斷不了、等人選的改動

        Raises:
            CatalogError: 讀不到
        """
        opened = self._open()
        return replace(opened, value=read())

    def settle(self, decisions: Sequence[Picked]) -> TakeInReport:
        """照人選的處理判斷不了的改動（core/catalog_decisions.py），連同這時頁上其他改動一起收進

        寫入前一刻重新讀取、比對：跟選的時候不是同一回事的不照做，留在結果的 undecided 裡重新列出（relisted 是幾處）。
        全部在一個請求裡，失敗或回應沒收到時以同樣的 decisions 再呼叫一次即可：已經做好的比對不到，不會再做一次。
        資料夾沒建好或沒跟著改名時不丟出，下次打開時說明、接著做。

        Args:
            decisions: 人選的；沒選的不必給

        Returns:
            收進的結果，連同還判斷不了的

        Raises:
            CatalogError: 讀不到或寫不進去，什麼都沒改
        """
        written = self._writer.write(
            tidy, {}, dict.fromkeys(NUMBERED_SHEETS, WHOLE), open_pages=True, decisions=decisions,
        )
        self._follow_take_in(written, written.report)
        return written.report

    # --- 整個讀進這台電腦 ---

    def read_whole(
        self, filled: Mapping[str, Collection[str]] = MappingProxyType({}), by_core: Optional[ByCore] = None,
    ) -> WholeCatalog:
        """打開譜庫（_open：整理、收進人改的、補上缺的欄與頁），讀出全部的內容與每份登記的譜現在的 MD5

        先核對每張工作表的欄都在自己的位置（core/catalog_columns.py）：少了的照讀會被當成人清空了，所以什麼都不寫、也不交出內容。
        寫不進去時照樣讀，原因在結果裡。譜的 MD5 以 Drive 的為準：舊版泠靈換檔時不改分譜工作表的那一欄，人也可能直接在 Drive 換掉檔案。
        請求數不隨曲目數增加：Drive 列出全部的 PDF（逐頁），不在裡面的（在垃圾桶裡或已經沒有）才各問一次。

        Args:
            filled: 這台電腦上次讀到時，每張工作表有內容的欄；不見了就是被人刪掉的。還沒讀過時省略
            by_core: 由譜庫核心收進時另外要的（services/catalog_writer.py）

        Raises:
            LackingColumns: 少了工作表或欄，什麼都不寫
            CatalogError: 讀不到；更新版的泠靈改過的譜庫為 NEWER，什麼都不寫
        """
        def check(batch: CatalogBatch) -> None:
            """打開之前看少了什麼"""
            check_columns(batch.tables, filled, batch.locale)
        opened = self._open(check, by_core)
        if opened.error is not None and opened.error.kind in (CatalogErrorKind.NEWER, CatalogErrorKind.LACKING):
            raise opened.error
        whole, locale, sheet_ids, listed = self._numbered_tables(filled)
        registered = {part.drive_file_id.strip() for part in read_models(whole[SHEET_PARTS], SHEET_PARTS, Part)} - {""}
        files = self.files_now(registered, one_by_one=0)
        root = self.visible_file(self._root_folder_id) if self._root_folder_id else None
        troubles = [_page_trouble(page) for page in opened.stopped]
        if opened.error is not None:
            read_only = opened.error.kind is CatalogErrorKind.NO_PERMISSION
            troubles.append(SheetTrouble(SheetTroubleKind.READ_ONLY if read_only else SheetTroubleKind.UNWRITTEN))
        return WholeCatalog(
            locale, whole, files, root.name if root else "", opened.error is None and opened.folder_error is None,
            opened.error or opened.folder_error, tuple(troubles), opened.report, sheet_ids, listed,
        )

    def files_now(self, file_ids: Collection[str], one_by_one: int = _FEW_FILES) -> Dict[str, DriveFile]:
        """幾個檔現在在 Drive 上的樣子；已經沒有、這個帳號看不到的不在裡面。多的時候整批列出來，請求數不隨幾個檔增加

        Args:
            file_ids: 檔的 ID
            one_by_one: 這麼多個以下的一個一個問

        Raises:
            CatalogError: 讀不到
        """
        files: Dict[str, DriveFile] = {}
        for trashed, most in (("false", one_by_one), ("true", max(one_by_one, _FEW_FILES))):  # 整首放回來的都在垃圾桶裡
            if len(set(file_ids) - files.keys()) > most:
                listed = self._list_files(f"mimeType = {drive_literal(DRIVE_PDF_MIME)} and trashed = {trashed}")
                files.update((pdf.id, pdf) for pdf in listed if pdf.id in file_ids)
        for file_id in sorted(set(file_ids) - files.keys()):
            file = self.visible_file(file_id)
            if file is not None:
                files[file_id] = file
        return files

    def send(
        self, plan: Callable[[CatalogBatch], T], filled: Mapping[str, Collection[str]] = MappingProxyType({}),
        by_core: Optional[ByCore] = None, decisions: Sequence[Decision] = (), log: Sequence[Mapping[str, str]] = (),
    ) -> Tuple[T, Optional[TakeInReport]]:
        """把這台電腦改的送出去：讀出 NUMBERED_SHEETS 全部的列，整理、收進人在頁上改的，執行 plan，以一個請求寫入（讀兩次、寫一次）

        先核對每張工作表的欄都在自己的位置，跟 read_whole 一樣；給人看的頁一起更新。

        Args:
            plan: 看著 batch.tables（Google 上現在的，連同剛收進的）放進改動；達到用量上限時會重新執行
            filled: 這台電腦上次讀到時，每張工作表有內容的欄
            by_core: 由譜庫核心收進時另外要的
            decisions: 判斷不了的改動人選的、看不懂的格子人重打的；跟這次讀到的不是同一回事的不照做，重新列出
            log: 要接在發譜紀錄後面的列，編號先抽好；上次回應沒收到、已經在的不重複寫

        Returns:
            plan 的回傳值，與從頁上收進了什麼（連同看不懂的與判斷不了的）；這次沒有動給人看的頁時為 None

        Raises:
            LackingColumns: 少了工作表或欄，什麼都不寫
            CatalogError: 讀不到或寫不進去；更新版的泠靈改過的譜庫為 NEWER
        """
        def check(batch: CatalogBatch) -> None:
            """格式比這一版新、少了欄的不寫"""
            check_format(batch)
            check_columns(batch.tables, filled, batch.locale)

        def with_log(batch: CatalogBatch) -> T:
            """plan，再接上發譜紀錄"""
            known = {row[0] for row in batch.tables.get(SHEET_PUBLISH_LOG, ())[1:] if row} if log else ()
            result = plan(batch)
            for record in log:
                if record["id"] not in known:
                    batch.add(SHEET_PUBLISH_LOG, record)
            return result
        optional = {**dict.fromkeys((*NUMBERED_SHEETS, SHEET_CLUB_SETTINGS), WHOLE), **({SHEET_PUBLISH_LOG: IDS} if log else {})}
        written = self._writer.write(with_log, {}, optional, decisions=decisions, check=check, tidy=tidy, by_core=by_core)
        self._follow_take_in(written, written.report.only_new())
        return written.value, None if written.left_pages else written.report

    def _numbered_tables(
        self, filled: Mapping[str, Collection[str]],
    ) -> Tuple[Dict[str, List[List[str]]], str, Dict[str, str], FrozenSet[str]]:
        """讀出 CORE_SHEETS 每一張全部的列，欄都在自己的位置；還沒有的工作表是空的

        整理與讀取之間也可能有人改，所以再核對一次；補欄沒有寫進去時，人自己加的欄先移到右邊，才不會讀成後來加的欄。

        Args:
            filled: 同 read_whole

        Returns:
            工作表 → 列（含標題列），譜庫目錄的語言，工作表 → Google 給它的 ID，與頁面紀錄列著的編號

        Raises:
            LackingColumns: 少了工作表或欄
            CatalogError: 讀不到
        """
        titles = {sheet.title: sheet.sheet_id for sheet in self._call(self._sheets.sheet_states)}
        wanted = [sheet for sheet in (*CORE_SHEETS, SHEET_PAGE_RECORD, SHEET_MENU) if sheet in titles]
        values = self._call(lambda: self._sheets.read_ranges([sheet_range(sheet, WHOLE) for sheet in wanted])) if wanted else []
        read = dict(zip(wanted, values))
        locale = tables_locale(read) or LOCALE_EN
        check_columns(read, filled, locale)
        return {
            sheet: with_room(read.get(sheet, []), room_for_columns(sheet, read.get(sheet, []))) for sheet in CORE_SHEETS
        }, locale, titles, listed_on_pages(read.get(SHEET_PAGE_RECORD, []))

    def visible_file(self, file_id: str) -> Optional[DriveFile]:
        """同 drive_file，這個帳號看不到的也是 None"""
        try:
            return self.drive_file(file_id)
        except CatalogError as error:
            if error.kind is CatalogErrorKind.NO_PERMISSION:
                return None
            raise

    def find_catalogs(
        self, report: Callable[[FoundCatalog], None], should_stop: Callable[[], bool] = lambda: False,
        seen: Optional[SeenSpreadsheets] = None,
    ) -> None:
        """找出這個帳號看得到的譜庫，最近改過的先：每份試算表看有沒有譜庫目錄該有的工作表，是的才數有幾首

        一份要一到兩次請求，試算表多的帳號會達到用量上限：等到重新計算，從停下的那一份接著看。

        Args:
            report: 找到一個就呼叫
            should_stop: 每看一份之前與等的時候每秒問一次，不必再找時為 True
            seen: 之前看過的，看完一份就記進去；之後沒有人改過的不重看。省略時每一份都看

        Raises:
            CatalogError: 讀不到；看不到的那幾份略過
        """
        my_drive = self.my_drive().id
        sheets = self._list_files(f"mimeType = {drive_literal(DRIVE_SPREADSHEET_MIME)} and trashed = false")
        names: Dict[str, str] = {}
        seen = {} if seen is None else seen
        waiting = deque(sorted(
            (sheet for sheet in sheets if not _DRAFT_NAME.fullmatch(sheet.name)), key=lambda sheet: sheet.modified, reverse=True,
        ))
        waits = 0
        while waiting and not should_stop():
            sheet = waiting[0]
            try:
                found = self._as_catalog(sheet, my_drive, names, seen)
            except CatalogError as error:
                if error.kind is not CatalogErrorKind.RATE_LIMITED or waits == _QUOTA_WAITS:
                    raise
                waits += 1
                for _second in range(_QUOTA_SECONDS):
                    if should_stop():
                        return
                    self._sleep(1)
                continue
            waits = 0
            waiting.popleft()
            if found is not None:
                report(found)

    def _as_catalog(
        self, sheet: DriveFile, my_drive: str, names: Dict[str, str], seen: SeenSpreadsheets,
    ) -> Optional[FoundCatalog]:
        """一份試算表當成譜庫的樣子；不是譜庫目錄時為 None

        Args:
            sheet: Drive 上的試算表
            my_drive: 我的雲端硬碟的 ID
            names: 問過的資料夾的名稱，問到的記進去
            seen: 看過的試算表，看完的記進去
        """
        modified, pieces = seen.get(sheet.id, ("", None))
        if not modified or modified != sheet.modified:
            pieces = self._count_pieces(sheet.id)
            seen[sheet.id] = (sheet.modified, pieces)
        if pieces is None:
            return None
        parent = sheet.parents[0] if sheet.parents else ""
        if parent and parent != my_drive and parent not in names:
            folder = self.visible_file(parent)
            names[parent] = folder.name if folder else ""
        return FoundCatalog(sheet.id, parent, names.get(parent) or sheet.name, pieces, sheet.modified, sheet.name)

    def _count_pieces(self, spreadsheet_id: str) -> Optional[int]:
        """一份試算表裡有幾首曲目；不是譜庫目錄，或看不到時為 None"""
        sheets = self._sheets.opened(spreadsheet_id)
        try:
            if not set(CORE_SOURCES) <= set(self._call(sheets.sheet_titles)):
                return None
            ids = self._call(lambda: sheets.read_ranges([sheet_range(SHEET_PIECES, IDS)]))[0]
        except CatalogError as error:
            if error.kind in (CatalogErrorKind.NOT_FOUND, CatalogErrorKind.NO_PERMISSION):
                return None
            raise
        return sum(1 for row in ids[1:] if row and row[0].strip())

    # --- 讀取 ---

    def overview(
        self, root_folder_id: str, orchestra_type: OrchestraType = DEFAULT_ORCHESTRA_TYPE,
    ) -> CatalogOverview:
        """讀譜庫視窗開啟時要的全部：曲目清單的每一列、作曲家、「樂譜」裡還沒登記的資料夾，與用過的聲部名稱

        試算表列出工作表名稱一次、讀一次（版本、樂章、分譜、演出紀錄、聲部組對照、時長與社團設定一起讀），
        Drive 列出「樂譜」一次；「樂譜」裡沒有版本指向的資料夾另以一次請求確認裡面沒有已登記的版本資料夾
        （有第二個版本的曲目資料夾），請求數不隨曲目數增加。還沒有「樂譜」時沒有還沒登記的資料夾。
        記下社團設定的「雜項」：還沒登記的資料夾與之後 folder_contents 列出的都不含它。

        Args:
            root_folder_id: 譜庫根資料夾的 Drive ID
            orchestra_type: 編制依哪個樂團類型歸聲部組（開著的專案的）

        Returns:
            譜庫總覽

        Raises:
            CatalogError: 讀不到；沒設定根資料夾時為找不到
        """
        if not root_folder_id:
            raise CatalogError(CatalogErrorKind.NOT_FOUND, f"{CATALOG_ROOT_FOLDER_ID_KEY} is empty")
        settings, tables, _ = self._club_settings_with(
            SHEET_PIECES, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS,
            optional=(SHEET_PERFORMANCES, SHEET_SECTIONS, SHEET_DURATIONS, SHEET_CONCERTS),
        )
        (piece_rows, composer_rows, edition_rows, movement_rows, part_rows, performance_rows, section_rows,
         duration_rows, concert_rows) = tables
        self._misc_folder_id = settings.get(CLUB_SETTING_MISC_FOLDER, "")
        pieces = read_models(piece_rows, SHEET_PIECES, Piece)
        composers = read_models(composer_rows, SHEET_COMPOSERS, Composer)
        editions = read_models(edition_rows, SHEET_EDITIONS, Edition)
        scores_folder_id = settings.get(CLUB_SETTING_SCORES_FOLDER, "")
        movements = read_models(movement_rows, SHEET_MOVEMENTS, Movement)
        listings = _piece_listings(
            pieces, composers, editions, movements,
            numbered_models(part_rows, SHEET_PARTS, Part), _performances(performance_rows, concert_rows),
            _club_sections(read_records(section_rows, SHEET_SECTIONS), orchestra_type), orchestra_type,
            PieceDurations(numbered_models(duration_rows, SHEET_DURATIONS, Duration), pieces, editions, movements),
        )
        return CatalogOverview(
            pieces=pieces,
            composers=composers,
            listings=listings,
            unregistered=self._unregistered_folders(
                scores_folder_id, {edition.drive_folder_id for edition in editions if edition.drive_folder_id},
            ),
            voice_names=_used_voice_names(part_rows),
            scores_folder_id=scores_folder_id,
            misc_folder_id=self._misc_folder_id,
        )

    def _unregistered_folders(self, scores_folder_id: str, edition_folders: Set[str]) -> List[DriveFile]:
        """「樂譜」裡還沒登記的資料夾：不是版本資料夾，裡面也沒有版本資料夾（有第二個版本的曲目資料夾）

        列出「樂譜」一次；有不是版本資料夾的、而且有版本資料夾不直接在「樂譜」裡時，再以一次請求
        （每 _PARENTS_PER_QUERY 個資料夾一次）列出它們裡面的資料夾。

        Args:
            scores_folder_id: 「樂譜」的 Drive ID；還沒有時為空字串
            edition_folders: 譜庫裡全部版本資料夾的 Drive ID
        """
        if not scores_folder_id:
            return []
        folders = self.folder_contents(scores_folder_id).folders
        candidates = [folder for folder in folders if folder.id not in edition_folders]
        if not candidates or edition_folders <= {folder.id for folder in folders}:
            return candidates
        inside = self.contents_of((folder.id for folder in candidates), _IS_FOLDER)
        return [folder for folder in candidates if not any(inner.id in edition_folders for inner in inside[folder.id])]

    def folder_contents(self, folder_id: str) -> FolderContents:
        """列出 Drive 資料夾裡的子資料夾與 PDF（各依名稱排序，不含垃圾桶裡的，也不含讀到過的「雜項」）

        Raises:
            CatalogError: 讀不到
        """
        children = [f for f in self._children(folder_id) if f.id != self._misc_folder_id]
        return FolderContents(
            folders=[f for f in children if f.mime_type == DRIVE_FOLDER_MIME],
            pdfs=[f for f in children if f.mime_type == DRIVE_PDF_MIME],
        )

    def piece_detail(self, piece_id: str) -> Optional[PieceDetail]:
        """讀一首曲目的完整資訊（作曲家、版本、樂章、分譜、演出紀錄、整首的時長），兩次請求

        先列出工作表名稱，時長工作表還沒建立時當成空的。

        Args:
            piece_id: 曲目 ID

        Returns:
            曲目的完整資訊；譜庫裡沒有這首曲目時為 None

        Raises:
            CatalogError: 讀不到
        """
        _, tables, _ = self._club_settings_with(
            SHEET_PIECES, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES,
            optional=(SHEET_DURATIONS, SHEET_CONCERTS),
        )
        piece_rows, composer_rows, edition_rows, movement_rows, part_rows, performance_rows, duration_rows, concert_rows = tables
        piece = next((p for p in read_models(piece_rows, SHEET_PIECES, Piece) if p.id == piece_id), None)
        if piece is None:
            return None
        composer = next(
            (c for c in read_models(composer_rows, SHEET_COMPOSERS, Composer) if c.id and c.id == piece.composer_id), None,
        )
        editions = [e for e in read_models(edition_rows, SHEET_EDITIONS, Edition) if e.piece_id == piece_id]
        edition_ids = {e.id for e in editions}
        movements = [m for m in read_models(movement_rows, SHEET_MOVEMENTS, Movement) if m.piece_id == piece_id]
        durations = PieceDurations(
            numbered_models(duration_rows, SHEET_DURATIONS, Duration), [piece], editions, movements,
        )
        return PieceDetail(
            piece=piece,
            composer=composer,
            editions=editions,
            movements=movements,
            parts=[p for p in read_models(part_rows, SHEET_PARTS, Part) if p.edition_id in edition_ids],
            performances=[p for p in _performances(performance_rows, concert_rows) if p.piece_id == piece_id],
            duration_seconds=durations.whole(piece_id),
        )

    def edition_files(self, folder_id: str) -> EditionFiles:
        """列出版本資料夾裡的 PDF：直接放在資料夾裡的，以及每個子資料夾裡的

        Args:
            folder_id: 版本資料夾的 Drive ID

        Returns:
            版本資料夾的檔

        Raises:
            CatalogError: 讀不到
        """
        top = self.folder_contents(folder_id)
        return EditionFiles(
            root_pdfs=top.pdfs,
            subfolders=[(folder, self.folder_contents(folder.id).pdfs) for folder in top.folders],
        )

    def find_by_name(self, folder_id: str, name: str) -> List[DriveFile]:
        """在 Drive 資料夾裡以名稱找檔案或資料夾（不含垃圾桶裡的）

        Args:
            folder_id: 資料夾的 Drive ID
            name: 完整的名稱

        Returns:
            名稱相同的檔案

        Raises:
            CatalogError: 讀不到
        """
        return self._children(folder_id, f"name = {drive_literal(name)}")

    def publishing_platform(self) -> Optional[PublishingPlatform]:
        """讀社團設定裡啟用的發譜平台

        先列出工作表名稱確認有社團設定（讀不存在的工作表會讓請求失敗），有才讀它，最多兩次請求。
        只決定發譜功能顯示與否，不是權限。

        Returns:
            「發譜平台」一列寫的平台；沒有這張工作表、沒有這一列或寫的是不認得的平台時為 None

        Raises:
            CatalogError: 讀不到
        """
        settings = self._club_settings_with()[0]
        if CLUB_SETTING_PUBLISHING_PLATFORM not in settings:
            return None
        return PUBLISHING_PLATFORM_NAMES.get(settings[CLUB_SETTING_PUBLISHING_PLATFORM])

    def _club_settings_with(
        self, *sheets: str, optional: Sequence[str] = (),
    ) -> Tuple[Dict[str, str], List[List[List[str]]], str]:
        """讀社團設定的鍵與值，連同 sheets 這幾張工作表的全部列與譜庫目錄的語言（列出工作表名稱一次、讀一次，共兩次請求）

        sheets 沒有曲目工作表時，同一個請求多讀它的標題列認語言。

        Args:
            sheets: 要讀全部列的工作表（不存在時讀取失敗）
            optional: 也要讀、但舊的譜庫目錄可能還沒有的工作表；不存在時讀成沒有列

        Returns:
            （社團設定的鍵對值，鍵與值都去掉前後空白，同一個鍵寫了幾列時取第一列；沒有這張工作表時為空。
            sheets 接著 optional 各工作表的全部列，依傳入的順序。
            譜庫目錄標題列的語言，認不出時同 CatalogWriter 寫標題時的英文）
        """
        titles = set(self._call(self._sheets.sheet_titles))
        wanted = list(sheets) + [sheet for sheet in optional if sheet in titles]
        extra = [sheet for sheet in (SHEET_CLUB_SETTINGS, SHEET_PIECES) if sheet in titles and sheet not in wanted]
        ranges = [sheet_range(sheet, WHOLE) for sheet in wanted] + [
            sheet_range(sheet, "A:B" if sheet == SHEET_CLUB_SETTINGS else HEADER) for sheet in extra
        ]
        values = self._call(lambda: self._sheets.read_ranges(ranges))
        read = dict(zip(wanted + extra, values))
        settings: Dict[str, str] = {}
        for row in read.get(SHEET_CLUB_SETTINGS, []):
            if row and row[0].strip():
                settings.setdefault(row[0].strip(), row[1].strip() if len(row) > 1 else "")
        tables = [read[sheet] for sheet in sheets] + [read.get(sheet, []) for sheet in optional]
        return settings, tables, tables_locale(read) or LOCALE_EN

    def link_targets(self) -> LinkTargets:
        """讀群組連線時可以挑的曲目、版本與樂章，連同用過的聲部名稱與作曲家（一次請求）

        Raises:
            CatalogError: 讀不到
        """
        piece_rows, edition_rows, movement_rows, part_rows, composer_rows = self._read_sheets(
            SHEET_PIECES, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_COMPOSERS,
        )
        return LinkTargets(
            pieces=read_models(piece_rows, SHEET_PIECES, Piece),
            editions=read_models(edition_rows, SHEET_EDITIONS, Edition),
            movements=read_models(movement_rows, SHEET_MOVEMENTS, Movement),
            voice_names=_used_voice_names(part_rows),
            composers=read_models(composer_rows, SHEET_COMPOSERS, Composer),
        )

    def read_place(self, edition_id: str, movement_id: str, orchestra_type: OrchestraType) -> CatalogPlace:
        """讀譜庫裡的一處（版本的整首或一個樂章）：編制、時長，連同社團的聲部組對照（兩次請求）

        先列出工作表名稱，時長與聲部組對照這兩張還沒建立時當成空的；分譜工作表沒有人數欄時人數未填。

        Args:
            edition_id: 版本 ID
            movement_id: 樂章 ID；整首為空字串
            orchestra_type: 專案的樂團類型（聲部組對照只取這一套）

        Returns:
            這一處

        Raises:
            CatalogError: 讀不到；版本或樂章已不在譜庫時為已經不在譜庫
        """
        return self._place(self._place_tables(orchestra_type), edition_id, movement_id)

    def read_places(
        self, places: Sequence[Tuple[str, str]], orchestra_type: OrchestraType,
    ) -> List[Optional[CatalogPlace]]:
        """讀譜庫裡的幾處（開啟專案時各群組連到的那處），內容同 read_place；請求數同樣是兩次，不隨處數增加

        一處已不在譜庫時只有那一處是 None，其他處照常讀出。

        Args:
            places: 每一處的（版本 ID、樂章 ID；整首為空字串）
            orchestra_type: 專案的樂團類型（聲部組對照只取這一套）

        Returns:
            依 places 順序的各處；版本或樂章已不在譜庫的那處為 None

        Raises:
            CatalogError: 讀不到
        """
        catalog = self._place_tables(orchestra_type)
        return [self._place_if_present(catalog, edition_id, movement_id) for edition_id, movement_id in places]

    def edition_page(self, edition_id: str, movement_id: str, orchestra_type: OrchestraType) -> EditionPage:
        """讀譜庫視窗的版本頁：一處的編制、各聲部與總譜列登記的檔，以及版本資料夾裡全部與沒登記的檔

        試算表兩次請求（同 read_place），再逐層列出版本資料夾與它的子資料夾。沒登記的檔是沒被任何分譜列
        （不分版本與樂章）登記的 PDF；版本沒有 Drive 資料夾時沒有。

        Args:
            edition_id: 版本 ID
            movement_id: 樂章 ID；整首為空字串
            orchestra_type: 樂團類型（聲部組對照只取這一套）

        Returns:
            版本頁

        Raises:
            CatalogError: 讀不到；版本或樂章已不在譜庫時為已經不在譜庫
        """
        catalog = self._place_tables(orchestra_type)
        place = self._place(catalog, edition_id, movement_id)
        registered = catalog.registered_file_ids()
        folder_id = catalog.editions[edition_id].drive_folder_id
        pdfs = self._pdfs_under(folder_id) if folder_id else []
        return EditionPage(
            place=place,
            registrations=catalog.registrations(edition_id, movement_id),
            score=catalog.score(edition_id, movement_id),
            unregistered=[pdf for pdf in pdfs if pdf.file.id not in registered],
            pdfs=pdfs,
            part_ids=catalog.part_ids(edition_id, movement_id),
        )

    def _place_tables(self, orchestra_type: OrchestraType) -> "_PlaceTables":
        """讀一處要的各工作表（列出工作表名稱、讀取各一次請求）；時長與聲部組對照還沒建立時當成空的"""
        return _PlaceTables(self._read_named(_place_sheets(self._call(self._sheets.sheet_titles))), orchestra_type)

    def _pdfs_under(self, folder_id: str) -> List[FolderPdf]:
        """資料夾與它所有子資料夾裡的 PDF，連同在資料夾裡的路徑，依路徑排序（每個資料夾一次列出）"""
        return sorted((
            FolderPdf(pdf, "/".join((*path, pdf.name))) for path, _, pdfs in self._folder_tree(folder_id) for pdf in pdfs
        ), key=lambda pdf: pdf.path)

    @staticmethod
    def _place(catalog: "_PlaceTables", edition_id: str, movement_id: str) -> CatalogPlace:
        """從讀到的各工作表組出一處"""
        current = catalog.current(edition_id, movement_id)
        edition = catalog.editions[edition_id]
        movement = catalog.movements.get(movement_id)
        piece = catalog.pieces.get(edition.piece_id, Piece())
        return CatalogPlace(
            edition_id=edition_id,
            movement_id=movement_id,
            piece_title=piece_text(piece, list(catalog.pieces.values()), catalog.composers),
            edition_label=link_edition_text(edition, list(catalog.editions.values())),
            movement_name=(movement.name or movement.movement_number) if movement else "",
            voices=current.voices,
            duration_seconds=current.duration_seconds,
            sections=current.sections,
            filed=current.filed,
            other_pieces=catalog.other_pieces(edition_id),
        )

    @classmethod
    def _place_if_present(cls, catalog: "_PlaceTables", edition_id: str, movement_id: str) -> Optional[CatalogPlace]:
        """從讀到的各工作表組出一處；版本或樂章已不在譜庫時為 None"""
        try:
            return cls._place(catalog, edition_id, movement_id)
        except CatalogError as error:
            if error.kind is not CatalogErrorKind.GONE:
                raise
            return None

    def revert_rows(
        self, edition_id: str, movement_id: str, group_id: str, group_name: str, orchestra_type: OrchestraType,
    ) -> List[RevertRow]:
        """讀出一個群組寫進一處的編制，分成撤掉後刪掉、改回原值與不動（改連時問要不要撤掉；兩次請求）

        判斷見 core/catalog_revert.py 的 revert_rows：依編制寫入紀錄，之後沒人改過的才撤得掉。

        Args:
            edition_id: 那處的版本 ID
            movement_id: 那處的樂章 ID；整首為空字串
            group_id: 群組 ID（編制寫入紀錄的群組 ID 欄）
            group_name: 群組名稱（編制寫入紀錄的「群組」欄；沒有群組 ID 的舊列以它認）
            orchestra_type: 專案的樂團類型

        Returns:
            每個這個群組寫過的聲部一列；還沒有編制寫入紀錄、或那處已不在譜庫時為空清單

        Raises:
            CatalogError: 讀不到
        """
        titles = self._call(self._sheets.sheet_titles)
        if SHEET_INSTRUMENTATION_LOG not in titles:
            return []
        tables = self._read_named(_place_sheets(titles) + [SHEET_INSTRUMENTATION_LOG])
        try:
            current = _PlaceTables(tables, orchestra_type).current(edition_id, movement_id)
        except CatalogError as error:
            if error.kind is CatalogErrorKind.GONE:
                return []
            raise
        entries = read_models(tables[SHEET_INSTRUMENTATION_LOG], SHEET_INSTRUMENTATION_LOG, InstrumentationLogEntry)
        return revert_rows(entries, edition_id, movement_id, current.voices, current.filed, group_id, group_name)

    def section_map(self) -> Dict[OrchestraType, List[SectionMapEntry]]:
        """讀全社團的聲部組對照，每個樂團類型一套，連同譜庫裡用到、還沒歸類的樂器與各樂器用到幾首（兩次請求）

        Returns:
            樂團類型 → 這一套的樂器（見 _PlaceTables.section_entries）

        Raises:
            CatalogError: 讀不到
        """
        tables = self._read_named(_place_sheets(self._call(self._sheets.sheet_titles)))
        return {orchestra: _PlaceTables(tables, orchestra).section_entries() for orchestra in OrchestraType}

    def sync_instrumentation(
        self, writes: Sequence[PlaceWrite], orchestra_type: OrchestraType, operator: str, source: WriteSource,
        decisions: Mapping[str, Mapping[Tuple[SyncField, object], Decision]], review_only: bool = False,
    ) -> SyncOutcome:
        """把群組的編制改動寫回譜庫：寫入前一刻重讀、逐格比對，沒有待選邊的衝突才以一個請求寫入

        每一格依譜庫現在的值處理（core/catalog_sync.py 的 review_items）：等於快照的原值就寫、等於要寫的新值就略過、
        兩者都不是就是衝突；有衝突（或選邊時看到的譜庫值之後又變了）時什麼都不寫，交回比對結果讓使用者選邊後再呼叫。
        要刪掉的聲部在譜庫已有 Drive 檔案時不寫（無法寫回），其餘照寫。
        改連後的撤掉（PlaceWrite.revert）一起寫：譜庫已不是那次寫的值的格子不動、不算衝突，那處已不在譜庫時整處不動，
        編制寫入紀錄的來源記撤銷。

        寫入的格子、新增的列、刪掉的聲部（清空那一列）、缺的標題與每一格一列的編制寫入紀錄，全部以同一個
        請求送出（全成或全不成）。請求數固定：列出工作表名稱、讀取、寫入各一次，
        還沒建立的時長、聲部組對照、編制寫入紀錄在寫入的同一個請求裡建立；不隨聲部數或群組數增加。

        Args:
            writes: 各群組要寫回的改動（core/catalog_sync.py 的 place_writes）
            orchestra_type: 專案的樂團類型（聲部組對照寫這一套）
            operator: 操作者（登入的 email），寫進編制寫入紀錄
            source: 來源，寫進編制寫入紀錄
            decisions: 衝突的選擇：群組 ID → （SyncItem.key → Decision）
            review_only: 只比對、不寫（寫入前先讓使用者在衝突畫面確認全部改動時）

        Returns:
            比對結果，與是否已寫入

        Raises:
            CatalogError: 讀不到或寫不進去（沒有任何一格被寫入，以同樣的參數再呼叫一次即可）；
                連到的版本或樂章已不在譜庫時為已經不在譜庫
        """
        return self._sync([(write, orchestra_type) for write in writes], operator, source, decisions, review_only)

    def sync_section_map(
        self, items: Mapping[OrchestraType, Sequence[SyncItem]], operator: str,
        decisions: Mapping[str, Mapping[Tuple[SyncField, object], Decision]],
    ) -> SyncOutcome:
        """把譜庫視窗改過的聲部組對照寫回譜庫：與存檔寫回同一套比對與寫入（見 sync_instrumentation）

        每個樂團類型是一處（PlaceWrite 的 group_id 為樂團類型的值、沒有版本），只比對社團對照；
        樂器已在對照裡就只改聲部組（寫法不變），沒有就新增一列。編制寫入紀錄的來源記譜庫視窗。

        Args:
            items: 樂團類型 → 改過的樂器（core/catalog_sync.py 的 section_map_items）
            operator: 操作者（登入的 email），寫進編制寫入紀錄
            decisions: 衝突的選擇：樂團類型的值 → （SyncItem.key → Decision）

        Returns:
            比對結果，與是否已寫入

        Raises:
            CatalogError: 讀不到或寫不進去（沒有任何一格被寫入，以同樣的參數再呼叫一次即可）
        """
        writes = [
            (PlaceWrite(orchestra.value, "", "", "", [], list(changed)), orchestra)
            for orchestra, changed in items.items() if changed
        ]
        return self._sync(writes, operator, WriteSource.CATALOG_WINDOW, decisions)

    def _sync(
        self, writes: Sequence[Tuple[PlaceWrite, OrchestraType]], operator: str, source: WriteSource,
        decisions: Mapping[str, Mapping[Tuple[SyncField, object], Decision]], review_only: bool = False,
    ) -> SyncOutcome:
        """寫入前一刻重讀、逐格比對，沒有待選邊的衝突才以一個請求寫入（sync_instrumentation、sync_section_map 共用）

        Args:
            writes: 各處要寫的改動與它的樂團類型；沒有版本 ID 的只比對、寫入社團對照
            operator: 操作者，寫進編制寫入紀錄
            source: 來源，寫進編制寫入紀錄
            decisions: 衝突的選擇：PlaceWrite.group_id → （SyncItem.key → Decision）
            review_only: 只比對、不寫
        """
        def plan(batch: CatalogBatch) -> SyncOutcome:
            """逐格比對，沒有待選邊的衝突時放進要寫的格子與編制寫入紀錄"""
            catalogs = {orchestra: _PlaceTables(batch.tables, orchestra) for orchestra in {o for _, o in writes}}
            places = []
            for write, orchestra in writes:
                catalog = catalogs[orchestra]
                try:
                    current = catalog.current(write.edition_id, write.movement_id) if write.edition_id else catalog.club()
                except CatalogError as error:
                    if not (write.revert and error.kind is CatalogErrorKind.GONE):
                        raise
                    # 要撤掉的那處已不在譜庫：沒有可撤的，整處不動
                    places.append(PlaceReview(write, [ItemReview(item, None, Verdict.KEPT) for item in write.items]))
                    continue
                reviews = review_items(write, current, dict(decisions.get(write.group_id, {})))
                catalog.plan_duration(write, reviews)
                places.append(PlaceReview(write, reviews, list(current.filed), catalog.other_pieces(write.edition_id)))
            outcome = SyncOutcome(places, written=False)
            if outcome.conflicts or review_only:
                return outcome
            stamp = now_text()
            written_sections: Dict[OrchestraType, Set[str]] = {orchestra: set() for orchestra in catalogs}
            for place, (_, orchestra) in zip(places, writes):
                logged = WriteSource.UNDO if place.write.revert else source
                for review in catalogs[orchestra].write_place(batch, place, written_sections[orchestra]):
                    batch.add(SHEET_INSTRUMENTATION_LOG, log_record(stamp, operator, logged, place.write, review))
            for catalog in catalogs.values():
                catalog.write_durations(batch)
                outcome.durations.update(catalog.durations.places())
            # 寫不進去時 write 丟出例外，這個結果不會交出去
            outcome.written = True
            return outcome
        return self._write_place(plan)

    def _write_place(self, plan: Callable[[CatalogBatch], T]) -> T:
        """讀一處要的各工作表與編制寫入紀錄後執行 plan 並送出（寫回編制與曲目資訊的時長共用）"""
        return self._write(
            plan, dict.fromkeys(_PLACE_SHEETS, WHOLE),
            {**dict.fromkeys(_PLACE_OPTIONAL_SHEETS, WHOLE), SHEET_INSTRUMENTATION_LOG: IDS},
        )

    def place_files(self, places: Sequence[Tuple[str, str]]) -> Dict[Tuple[str, str], PlaceFiles]:
        """讀各處（版本、樂章）的聲部與已登記的檔、樂章資料夾的名稱，以及版本資料夾裡的子資料夾與 PDF（存入、清除本機檔案、下載回原位共用）

        試算表只讀一次，請求數不隨聲部數增加；Drive 每個版本資料夾與底下的每個子資料夾各列一次，
        登記的檔不在版本資料夾裡時另取一次中繼資料。登記的檔已不在 Drive 或在垃圾桶裡時當成沒登記。

        Args:
            places: （版本 ID，樂章 ID；整首為空字串）

        Returns:
            每一處的樣子；版本或樂章已不在譜庫的那處不在裡面（其他處照常）

        Raises:
            CatalogError: 讀不到
        """
        edition_rows, movement_rows, part_rows = self._read_sheets(SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS)
        editions = {edition.id: edition for edition in read_models(edition_rows, SHEET_EDITIONS, Edition)}
        movements = {movement.id: movement for movement in read_models(movement_rows, SHEET_MOVEMENTS, Movement)}
        parts = numbered_models(part_rows, SHEET_PARTS, Part)
        claimed = frozenset(part.drive_file_id.strip() for _, part in parts if part.drive_file_id.strip())
        # 版本資料夾的樹：子資料夾以比對鍵認，同名（不分大小寫）的只認先列到的那個（tree_by_key）
        trees: Dict[str, Tuple[Dict[Tuple[str, ...], str], Dict[Tuple[str, ...], List[DriveFile]]]] = {}
        result = {}
        for edition_id, movement_id in places:
            if edition_id not in editions or (movement_id and movement_id not in movements):
                continue
            folder_id = editions[edition_id].drive_folder_id.strip()
            if folder_id and folder_id not in trees:
                trees[folder_id] = tree_by_key(self._folder_tree(folder_id))
            folders, files = trees.get(folder_id, ({}, {}))
            here = parts_at(parts, edition_id, movement_id)
            voices = voice_parts(here)
            score = score_part(here)
            listed = [(part.instrument_name, part) for _, part in voices] + ([(SCORE_VOICE, score[1])] if score else [])
            in_tree = {file.id: file for pdfs in files.values() for file in pdfs}
            registered = []
            for voice, part in listed:
                file_id = part.drive_file_id.strip()
                file = in_tree.get(file_id) or (self._live_file(file_id) if file_id else None)
                if file is not None:
                    registered.append((voice, file))
            result[(edition_id, movement_id)] = PlaceFiles(
                edition_id, movement_id, folder_id, [part.instrument_name for _, part in voices], registered,
                folders, files, claimed, movement_folder_name(movements[movement_id]) if movement_id else "",
                {part.instrument_name: part.id for _, part in voices},
            )
        return result

    def begin_deposit(self, planned: Sequence[DepositRecord], operator: str) -> str:
        """存入動 Drive 之前先寫存入紀錄：每份要做的檔一列「要做」（DEPOSIT_PENDING），一個請求寫入，回傳這次的存入編號

        之後登記寫不進去（例如斷網）時，蓋掉的內容照樣有紀錄可撤銷：撤銷時只有「要做」列的檔照 Drive 現況判斷
        那次做到了沒有（core/deposit_revert.py）。請求數固定：列出工作表名稱、讀取、寫入各一次。

        Args:
            planned: 要做的每份檔（drive_file 是要動的那份；新上傳是預先要到的 ID，revision_before 是被蓋掉的版本）
            operator: 操作者（登入的 email），寫進存入紀錄

        Returns:
            新抽的存入編號；做完以它呼叫 record_deposits

        Raises:
            CatalogError: 讀不到或寫不進去（沒有任何一列被寫入）；這時還沒動 Drive
        """
        def plan(batch: CatalogBatch) -> str:
            """抽存入編號，每份檔一列「要做」"""
            deposit_id = batch.new_id(SHEET_DEPOSIT_LOG, "deposit_id")
            stamp = now_text()
            for record in planned:
                batch.add(SHEET_DEPOSIT_LOG, _deposit_row(deposit_id, stamp, operator, record, "", DEPOSIT_PENDING))
            return deposit_id
        return self._write(plan, {}, {SHEET_DEPOSIT_LOG: "A:B"})

    def record_deposits(self, deposit_id: str, records: Sequence[DepositRecord], operator: str) -> None:
        """存入後登記分譜列並寫存入紀錄：寫入前一刻才讀分譜工作表找列號，全部以一個請求寫入

        每份檔的分譜列（總譜為那處的總譜列，還沒有就新增一列，與 register_files 相同）改登記成存入後的 Drive 檔案與檔名，
        只送值變了的格子，被換掉的舊檔不動（新上傳只在原本登記的檔已不在 Drive 或在垃圾桶裡時發生）；
        聲部以預覽時的分譜編號認（voice_row），這段期間在譜庫目錄上改了名稱也登記得到；聲部的列已被刪掉時不登記。每份檔一列做了的存入紀錄，存入編號是 begin_deposit 抽的。請求數固定：
        列出工作表名稱、讀取、寫入各一次。

        Args:
            deposit_id: begin_deposit 交回的存入編號
            records: 存入了的每份檔
            operator: 操作者（登入的 email），寫進存入紀錄

        Raises:
            CatalogError: 讀不到或寫不進去（沒有任何一格被寫入）
        """
        def plan(batch: CatalogBatch) -> None:
            """登記分譜列，每份檔一列做了的存入紀錄"""
            parts = numbered_models(batch.tables[SHEET_PARTS], SHEET_PARTS, Part)
            stamp = now_text()
            added_scores: Set[Tuple[str, str]] = set()
            for record in records:
                file = record.drive_file
                here = parts_at(parts, record.edition_id, record.movement_id)
                if record.voice == SCORE_VOICE:
                    target = score_part(here)
                else:
                    target = voice_row(here, record.voice, record.part_id)
                part_id = target[1].id if target is not None else record.part_id
                if target is not None:
                    register_file(batch, target, file)
                elif record.voice == SCORE_VOICE and (record.edition_id, record.movement_id) not in added_scores:
                    added_scores.add((record.edition_id, record.movement_id))
                    part_id = add_score(batch, record.edition_id, record.movement_id, **file_cells(file))
                batch.add(SHEET_DEPOSIT_LOG, _deposit_row(
                    deposit_id, stamp, operator, replace(record, part_id=part_id), file.head_revision, "",
                ))
        self._write(plan, {SHEET_PARTS: WHOLE}, {SHEET_DEPOSIT_LOG: IDS})

    def drive_ids(self, count: int) -> List[str]:
        """預先向 Drive 要 count 個檔案 ID；以它們建檔，重送時不會建出第二份

        Drive 一次最多給 DRIVE_IDS_PER_REQUEST 個，多的分幾次要（每次一個請求）。

        Raises:
            CatalogError: 要不到
        """
        ids: List[str] = []
        while len(ids) < count:
            wanted = min(DRIVE_IDS_PER_REQUEST, count - len(ids))
            ids += self._call(lambda: self._drive.generate_ids(wanted))
        return ids

    def upload_file(self, file_id: str, name: str, folder_id: str, content: bytes) -> DriveFile:
        """以預先要到的 ID 把 PDF 上傳到 Drive 資料夾；上一次其實已經上傳了（Drive 回已經存在）時取那一份

        Args:
            file_id: drive_ids 要到的 ID
            name: 檔名
            folder_id: 資料夾的 Drive ID
            content: 內容

        Returns:
            上傳後的檔案

        Raises:
            CatalogError: 上傳失敗；以同一個 ID 再呼叫一次不會產生第二份
        """
        try:
            return self._call(lambda: self._drive.upload(file_id, name, folder_id, content))
        except CatalogError as error:
            if error.kind is not CatalogErrorKind.EXISTS:
                raise
            return self._call(lambda: self._drive.get_file(file_id))

    def update_file(self, file: DriveFile, content: bytes, name: str, folder_id: str) -> DriveFile:
        """換掉 Drive 上一個檔的內容（檔案 ID 不變，舊內容成為版本），檔名與所在資料夾改成 name、folder_id（一次請求）

        Args:
            file: 列出或取得時拿到的檔案（以它的名稱與 parents 決定要不要改名、搬移）
            content: 新內容
            name: 檔名
            folder_id: 要放的資料夾

        Returns:
            更新後的檔案

        Raises:
            CatalogError: 更新失敗
        """
        add, remove = _relocation(file, folder_id)
        return self._call(lambda: self._drive.update_content(
            file.id, content, name if name != file.name else "", add, remove,
        ))

    def place_file(self, file: DriveFile, name: str, folder_id: str) -> DriveFile:
        """把 Drive 上的檔改名成 name、搬進 folder_id（一次請求；都已經是了時不送請求）

        Args:
            file: 列出或取得時拿到的檔案
            name: 檔名
            folder_id: 要放的資料夾

        Returns:
            改名與搬移後的檔案（內容與版本不變）

        Raises:
            CatalogError: 改不了
        """
        add, remove = _relocation(file, folder_id)
        if name == file.name and not add and not remove:
            return file
        self._call(lambda: self._drive.rename_or_move(file.id, name if name != file.name else "", add, remove))
        return replace(file, name=name, parents=(folder_id,))

    def download_file(self, file: DriveFile) -> bytes:
        """下載 Drive 上一個檔目前的內容（一次請求）；呼叫端拿 file.md5 核對

        Args:
            file: 列出或取得時拿到的檔案

        Returns:
            內容的原始位元組

        Raises:
            CatalogError: 下載失敗；檔案已不在 Drive 時為找不到
        """
        return self._call(lambda: self._drive.download(file.id))

    def deposit_log(self) -> List[DepositLogEntry]:
        """讀存入紀錄的全部列，依紀錄的順序（列出工作表名稱、讀取各一次請求）

        Returns:
            每一列；還沒有存入紀錄時為空清單

        Raises:
            CatalogError: 讀不到
        """
        if SHEET_DEPOSIT_LOG not in self._call(self._sheets.sheet_titles):
            return []
        return read_models(self._read_sheets(SHEET_DEPOSIT_LOG)[0], SHEET_DEPOSIT_LOG, DepositLogEntry)

    def begin_publish(self, records: Sequence[PublishRecord], operator: str) -> str:
        """以新抽的發譜編號寫幾列發譜紀錄，一個請求寫入，回傳這個發譜編號

        發譜動 HuaXia 之前先以它寫每個群組一列「開始發譜」，寫不進去就不發譜（不會有沒留紀錄的發譜）；
        收回與不收回也以它寫，每次一個新的發譜編號。請求數固定：列出工作表名稱、讀取、寫入各一次。

        Args:
            records: 要寫的列（發譜是各群組的 PublishAction.START）
            operator: 操作者（登入 HuaXia 的 Discord 名稱）

        Returns:
            新抽的發譜編號；結束後以它呼叫 record_publish

        Raises:
            CatalogError: 讀不到或寫不進去（沒有任何一列被寫入）
        """
        def plan(batch: CatalogBatch) -> str:
            """抽發譜編號，寫各群組的一列"""
            publish_id = batch.new_id(SHEET_PUBLISH_LOG, "publish_id")
            _add_publish_rows(batch, publish_id, records, operator)
            return publish_id
        return self._write(plan, {}, {SHEET_PUBLISH_LOG: "A:B"})

    def record_publish(self, publish_id: str, records: Sequence[PublishRecord], operator: str) -> None:
        """發譜結束後補上結果：每個群組一列「發譜結果」（連同開始前清孤兒檔的列），發譜編號是 begin_publish 抽的；
        請求數固定（同 begin_publish）

        Raises:
            CatalogError: 讀不到或寫不進去（沒有任何一列被寫入）
        """
        self._write(
            lambda batch: _add_publish_rows(batch, publish_id, records, operator), {}, {SHEET_PUBLISH_LOG: IDS},
        )

    def publish_log(self) -> List[PublishRecord]:
        """讀發譜紀錄的全部列，依紀錄的順序（列出工作表名稱、讀取各一次請求）；動作不認得的列略過

        Returns:
            每一列（帶發譜編號、時間與操作者）；還沒有發譜紀錄時為空清單

        Raises:
            CatalogError: 讀不到
        """
        if SHEET_PUBLISH_LOG not in self._call(self._sheets.sheet_titles):
            return []
        rows = self._read_sheets(SHEET_PUBLISH_LOG)[0]
        records = (PublishRecord.from_cells(cells) for cells in read_records(rows, SHEET_PUBLISH_LOG))
        return [record for record in records if record is not None]

    def revert_reading(self, deposit_id: str, orchestra_type: OrchestraType) -> RevertReading:
        """讀撤銷一次存入要的譜庫現況：存入紀錄、那次各處的編制與登記、編制寫入紀錄，以及那次每份檔在 Drive 上的樣子

        試算表列出工作表名稱、讀取各一次請求；Drive 每份檔取一次中繼資料，那次更新了內容、內容沒再變過的檔
        另列一次版本（下場怎麼決定見 core/deposit_revert.py）。

        Args:
            deposit_id: 要撤銷的存入編號
            orchestra_type: 專案的樂團類型（讀那處的編制用）

        Returns:
            讀到的現況；存入紀錄裡沒有這個存入編號時沒有檔與處

        Raises:
            CatalogError: 讀不到
        """
        titles = self._call(self._sheets.sheet_titles)
        logs = [sheet for sheet in (SHEET_DEPOSIT_LOG, SHEET_INSTRUMENTATION_LOG) if sheet in titles]
        tables = self._read_named(_place_sheets(titles) + logs)
        entries = read_models(tables.get(SHEET_DEPOSIT_LOG, []), SHEET_DEPOSIT_LOG, DepositLogEntry)
        ours = [entry for entry in entries if entry.deposit_id == deposit_id]
        catalog = _PlaceTables(tables, orchestra_type)
        places = {}
        for key in dict.fromkeys((entry.edition_id, entry.movement_id) for entry in ours):
            places[key] = self._revert_place(catalog, *key)
        file_ids = dict.fromkeys(entry.drive_file_id for entry in ours if entry.drive_file_id)
        files = {file_id: self.drive_file(file_id) for file_id in file_ids}
        revisions: Dict[str, List[DriveRevision]] = {}
        for entry in ours:
            if entry.drive_file_id not in revisions and needs_revisions(entry, files.get(entry.drive_file_id)):
                revisions[entry.drive_file_id] = self._call(lambda: self._drive.list_revisions(entry.drive_file_id))
        instrumentation = read_models(
            tables.get(SHEET_INSTRUMENTATION_LOG, []), SHEET_INSTRUMENTATION_LOG, InstrumentationLogEntry,
        )
        return RevertReading(entries, files, revisions, places, instrumentation)

    def _revert_place(self, catalog: "_PlaceTables", edition_id: str, movement_id: str) -> RevertPlace:
        """撤銷時的一處：曲名、版本、樂章、編制，與分譜列登記的檔；已不在譜庫時沒有內容"""
        try:
            place = self._place(catalog, edition_id, movement_id)
        except CatalogError as error:
            if error.kind is not CatalogErrorKind.GONE:
                raise
            return RevertPlace(None)
        return RevertPlace(place, catalog.registered_voices(edition_id, movement_id))

    def trash_file(self, file_id: str) -> None:
        """把 Drive 上的檔丟進垃圾桶（一次請求），約 30 天內可從垃圾桶救回

        Raises:
            CatalogError: 丟不進去
        """
        self._call(lambda: self._drive.move_to_trash(file_id))

    def take_out_of_trash(self, file_id: str) -> None:
        """把 Drive 上的檔或資料夾從垃圾桶拿回來（一次請求）；跟著上層的資料夾在垃圾桶裡的還會在，見 LibraryFiles.revive

        Raises:
            CatalogError: 拿不回來
        """
        self._call(lambda: self._drive.take_out_of_trash(file_id))

    def old_content(self, file_id: str, md5: str) -> Optional[bytes]:
        """Drive 上一個檔的舊版本裡，內容是 md5 的那一個；沒有、已經被 Drive 清掉時為 None（兩次請求）

        Raises:
            CatalogError: 讀不到；抄到的內容不對時為其他，再要一次就好
        """
        try:
            for revision in self._call(lambda: self._drive.list_revisions(file_id)):
                if revision.md5 == md5:
                    return whole_content(self._call(lambda: self._drive.download_revision(file_id, revision.id)), md5, file_id)
        except CatalogError as error:
            if error.kind is not CatalogErrorKind.NOT_FOUND:
                raise
        return None

    def restore_revision(self, file: DriveFile, revision: DriveRevision) -> DriveFile:
        """把 Drive 上的檔的內容還原成一個舊版本：先把那個版本設成永久保留，下載並核對 MD5，再傳回同一個檔（檔案 ID 不變）

        傳回之後舊版本的內容已是目前的內容，再把它的永久保留拿掉（不然它會一直佔著 Drive 的空間與每個檔 200 個的上限）；
        這一步失敗不影響還原，舊版本只是多留著。請求數固定四次。

        Args:
            file: 要還原的檔
            revision: 要還原成的版本（Drive 還留著的）

        Returns:
            還原後的檔（新的 headRevisionId）

        Raises:
            CatalogError: 還原不了，內容沒變；版本已被 Drive 清掉時為找不到，下載的內容跟版本的 MD5 不符時為其他
        """
        self._call(lambda: self._drive.keep_revision(file.id, revision.id, True))
        content = self._call(lambda: self._drive.download_revision(file.id, revision.id))
        if revision.md5 and hashlib.md5(content).hexdigest() != revision.md5:
            raise CatalogError(CatalogErrorKind.OTHER, f"revision {revision.id} of {file.id} does not match its MD5")
        restored = self._call(lambda: self._drive.update_content(file.id, content))
        try:
            self._call(lambda: self._drive.keep_revision(file.id, revision.id, False))
        except CatalogError:
            pass
        return restored

    def record_revert(self, deposit_id: str, done: Sequence[Tuple[RevertFile, str]], operator: str) -> None:
        """撤銷存入後移除登記並寫存入紀錄：寫入前一刻才讀分譜工作表找列號，全部以一個請求寫入

        丟進垃圾桶與只移除登記的檔，那次存入登記的分譜列（以存入紀錄的分譜編號認，見 _registered_rows）清空登記的三欄（file_cells），
        還原成舊版本的改記舊版本的內容，同一個檔另外登記在別處的列不動；每份撤掉的檔一列存入紀錄，這一批共用一個新抽的
        存入編號，reverts 記被撤銷的存入編號，local_path 記本機那份現在的位置（RevertFile.local_path，存入之後重新命名過的是新的路徑）。
        只新增、不修改存入紀錄。請求數固定：列出工作表名稱、讀取、寫入各一次。

        Args:
            deposit_id: 被撤銷的存入編號
            done: 撤掉了的每份檔與撤銷後 Drive 上那份的版本 ID
            operator: 操作者（登入的 email），寫進存入紀錄

        Raises:
            CatalogError: 讀不到或寫不進去（沒有任何一格被寫入）
        """
        def plan(batch: CatalogBatch) -> None:
            """清空撤掉的登記，每份檔一列存入紀錄"""
            parts = numbered_models(batch.tables[SHEET_PARTS], SHEET_PARTS, Part)
            revert_id = batch.new_id(SHEET_DEPOSIT_LOG, "deposit_id")
            stamp = now_text()
            for reverted, head in done:
                entry = reverted.entry
                if reverted.action in UNREGISTERING:
                    for row in _registered_rows(parts, reverted):
                        for column, value in file_cells(None).items():
                            batch.set(SHEET_PARTS, row, column, value)
                elif reverted.restore_to is not None:
                    for row in _registered_rows(parts, reverted):
                        batch.set(SHEET_PARTS, row, "md5", reverted.restore_to.md5)
                batch.add(SHEET_DEPOSIT_LOG, {
                    "deposit_id": revert_id, "time": stamp, "operator": operator, "edition_id": entry.edition_id,
                    "movement_id": entry.movement_id, "group": entry.group, "voice": entry.voice,
                    "local_path": reverted.local_path or entry.local_path, "drive_file_id": entry.drive_file_id,
                    "action": reverted.action.value,
                    "revision_after": head, "revision_before": reverted.file.head_revision if reverted.file else "",
                    "reverts": deposit_id, "group_id": entry.group_id, "part_id": entry.part_id,
                })
        self._write(plan, {SHEET_PARTS: WHOLE}, {SHEET_DEPOSIT_LOG: "A:B"})

    def my_drive(self) -> DriveFile:
        """我的雲端硬碟的根資料夾，帶它真正的 ID（存成譜庫根資料夾時用這個 ID，才比對得到檔案的 parents）

        Raises:
            CatalogError: 讀不到
        """
        return self._call(lambda: self._drive.get_file(DRIVE_ROOT_ALIAS))

    def subfolders(self, folder_id: str) -> List[DriveFile]:
        """列出 Drive 資料夾裡的子資料夾（依名稱排序，不含垃圾桶裡的）

        Raises:
            CatalogError: 讀不到
        """
        return self._children(folder_id, _IS_FOLDER)

    def contents_of(self, folder_ids: Iterable[str], *conditions: str, with_trashed: bool = False) -> Dict[str, List[DriveFile]]:
        """幾個 Drive 資料夾裡各有什麼，每 _PARENTS_PER_QUERY 個資料夾一次查詢；沒有給資料夾時不問

        Args:
            folder_ids: 哪幾個資料夾
            conditions: 另外要符合的查詢條件
            with_trashed: 連同在垃圾桶裡、原本放在這裡的

        Raises:
            CatalogError: 讀不到
        """
        wanted = list(dict.fromkeys(folder_ids))
        found: Dict[str, List[DriveFile]] = {folder_id: [] for folder_id in wanted}
        for start in range(0, len(wanted), _PARENTS_PER_QUERY):
            listed = " or ".join(f"{drive_literal(each)} in parents" for each in wanted[start:start + _PARENTS_PER_QUERY])
            for file in self._list_files(" and ".join((f"({listed})", *conditions, *(() if with_trashed else ("trashed = false",))))):
                for parent in file.parents:
                    if parent in found:
                        found[parent].append(file)
        return found

    def shared_folders(self) -> List[DriveFile]:
        """列出別人分享給譜庫帳號的資料夾（Drive 的「與我共用」，依名稱排序，不含垃圾桶裡的；共用雲端硬碟不算）

        Raises:
            CatalogError: 讀不到
        """
        return self._list_files(
            f"sharedWithMe = true and mimeType = {drive_literal(DRIVE_FOLDER_MIME)} and trashed = false",
        )

    def spreadsheets_in(self, folder_id: str) -> List[DriveFile]:
        """列出 Drive 資料夾裡的 Google 試算表（依名稱排序，不含垃圾桶裡的），譜庫設定以此找譜庫目錄

        Raises:
            CatalogError: 讀不到
        """
        return self._children(folder_id, f"mimeType = {drive_literal(DRIVE_SPREADSHEET_MIME)}")

    # --- 寫入 ---

    def new_rows(self, sheet: str, records: Sequence[Mapping[str, str]]) -> PendingRows:
        """準備要新增到 sheet 的一批列；交給 add_rows 送出，失敗時以同一個物件重送

        Args:
            sheet: 工作表名稱
            records: 每一列的欄位值（欄位名稱見 SHEET_HEADERS），不含 id

        Returns:
            待新增的列
        """
        return PendingRows(sheet, records)

    def new_movement(self, piece_id: str, number: str = "", name: str = "") -> PendingRows:
        """準備一首曲目的新樂章：寫入前一刻才讀這首曲目已有的樂章，編號與排序接在它們之後（一次請求）

        Args:
            piece_id: 曲目 ID
            number: 樂章編號；空字串時接在已有的樂章之後
            name: 樂章名稱

        Returns:
            待新增的一列；交給 add_rows 送出，失敗時以同一個物件重送

        Raises:
            CatalogError: 讀不到
        """
        rows = self._read_sheets(SHEET_MOVEMENTS)[0]
        count = sum(1 for movement in read_models(rows, SHEET_MOVEMENTS, Movement) if movement.piece_id == piece_id)
        order = str(count + 1)
        return self.new_rows(SHEET_MOVEMENTS, [{
            "piece_id": piece_id, "movement_number": number or order, "name": name, "sort_order": order,
        }])

    def add_rows(self, rows: PendingRows) -> List[str]:
        """新增一批列：先讀這張工作表的 ID 欄，再以一次請求新增

        已經有同名的作曲家時沿用那一位（PendingRows.add_to）。第一次送出前抽 ID，跟既有的或同一批的撞號就重抽；重送時（上一次送出失敗）略過 ID 已經在工作表裡的列。
        遇到 429 時整個步驟（讀 ID、新增）照退避重來，所以也不會重複。標題列缺後來加的欄時（舊的譜庫目錄），
        同一個請求一起補上。

        Args:
            rows: new_rows 準備的列

        Returns:
            各列的 ID

        Raises:
            CatalogError: 寫不進去；以同一個 rows 再呼叫一次即可補齊
        """
        self._write(rows.add_to, {rows.sheet: WHOLE if rows.sheet == SHEET_COMPOSERS else IDS})
        return rows.ids

    def register_files(self, pending: PendingRegistration) -> None:
        """把檔登記到一處的聲部與總譜列，換掉的舊檔丟進 Drive 垃圾桶

        寫入前一刻讀分譜工作表找列號，所有登記以一個請求寫入（已經登記同一份的不再寫）；這處還沒有總譜列時新增一列，
        add_voices 時沒有的聲部也新增一列（排在最後；重送時列已經在了就登記到那列，不新增第二列）。
        換掉的舊檔還登記在分譜工作表別的列（不分版本與樂章）時不丟，留在原處。
        登記寫好之後才丟舊檔，所以中途失敗時舊檔還在：登記還沒改，或登記已改、舊檔還沒丟，以同一個 pending 重送即補齊
        （回應沒收到而其實已寫入時，重送不再寫，照樣丟掉記下的舊檔）。

        Args:
            pending: 要登記的檔；上一次失敗時傳入同一個

        Raises:
            CatalogError: 讀不到或寫不進去；要登記的聲部已不在譜庫時為已經不在譜庫
        """
        require_numbered(pending.edition_id, pending.movement_id)

        def plan(batch: CatalogBatch) -> None:
            """找列號，放進登記"""
            parts = numbered_models(batch.tables[SHEET_PARTS], SHEET_PARTS, Part)
            here = parts_at(parts, pending.edition_id, pending.movement_id)
            score = score_part(here)
            targets = []
            for voice, file in pending.voices.items():
                target = voice_row(here, voice, pending.part_ids.get(voice, ""))
                if target is not None:
                    targets.append((target, file))
                elif pending.add_voices:
                    order = next_sort_order(here)
                    here.append((0, Part(sort_order=order)))
                    batch.add(SHEET_PARTS, {
                        "edition_id": pending.edition_id, "movement_id": pending.movement_id, "instrument_name": voice,
                        "sort_order": order, **file_cells(file),
                    })
                else:
                    raise CatalogError(CatalogErrorKind.GONE, f"voice {voice} is no longer in the catalog")
            if pending.score is not None and score is None:
                add_score(batch, pending.edition_id, pending.movement_id, **file_cells(pending.score))
            elif pending.score is not None:
                targets.append((score, pending.score))
            replaced = [old for old in (register_file(batch, target, file) for target, file in targets) if old]
            # 舊檔還登記在別的列（不分版本與樂章）就不丟，那列的登記才不會指向垃圾桶裡的檔
            moved = {row for (row, _), _ in targets}
            still = {part.drive_file_id.strip() for row, part in parts if row not in moved}
            replaced = [old for old in replaced if old not in still]
            # 寫入前就記下：回應沒收到而其實已寫入時，重送讀到的已是新登記，舊檔只能從這裡知道
            pending.replaced += [file_id for file_id in replaced if file_id not in pending.replaced]
        self._write(plan, {SHEET_PARTS: WHOLE})
        while pending.replaced:
            self._call(lambda: self._drive.move_to_trash(pending.replaced[0]))
            pending.replaced.pop(0)

    def update_record(self, sheet: str, record_id: str, values: Mapping[str, str]) -> None:
        """改一筆紀錄的幾個欄位：寫入前一刻才讀 ID 欄找列號，只寫給的欄位（一次寫入）

        標題列缺後來加的欄時（舊的譜庫目錄），同一次寫入一起補上。

        Args:
            sheet: 工作表名稱
            record_id: 紀錄的 ID
            values: 要改的欄位與新值（欄位名稱見 SHEET_HEADERS）

        Raises:
            CatalogError: 寫不進去；工作表裡已經沒有這筆紀錄時為已經不在譜庫（重送不會成功）
        """
        require_numbered(record_id)

        def plan(batch: CatalogBatch) -> None:
            """找列號，放進要改的格子"""
            rows = batch.tables[sheet]
            row = next((i + 1 for i, line in enumerate(rows) if i > 0 and line and line[0] == record_id), None)
            if row is None:
                raise CatalogError(CatalogErrorKind.GONE, f"{record_id} is no longer in sheet {sheet}")
            for name, value in values.items():
                batch.set(sheet, row, name, value)
        self._write(plan, {sheet: IDS})

    def update_performance(self, performance_id: str, values: Mapping[str, str]) -> None:
        """改一筆演出紀錄（譜庫視窗的）：換了日期或場地時，那一場只有它就改那一場，還有別首的就離開，下次打開譜庫時再併
        （core/concerts.py 的 place_in_concerts）

        Args:
            performance_id: 演出紀錄的 ID
            values: 要改的欄位與新值

        Raises:
            CatalogError: 同 update_record
        """
        require_numbered(performance_id)

        def plan(batch: CatalogBatch) -> None:
            """看著現在的那一場放進要改的格子"""
            found = numbered_models(batch.tables[SHEET_PERFORMANCES], SHEET_PERFORMANCES, Performance)
            row, now = next((pair for pair in found if pair[1].id == performance_id), (None, None))
            if row is None:
                raise CatalogError(CatalogErrorKind.GONE, f"{performance_id} is no longer in sheet {SHEET_PERFORMANCES}")
            where = {key: values[key] for key in ("performance_date", "venue") if key in values}
            concerts = numbered_models(batch.tables.get(SHEET_CONCERTS, []), SHEET_CONCERTS, Concert)
            place, concert = next((pair for pair in concerts if pair[1].id == now.concert_id), (None, None))
            changed = dict(values)
            if where and concert is not None:
                changed = {"performance_date": concert.date, "venue": concert.venue, **values}
                if any(each.concert_id == concert.id and each.id != now.id for _row, each in found):
                    changed["concert_id"] = ""
                else:
                    for name, value in where.items():
                        batch.set(SHEET_CONCERTS, place, {"performance_date": "date"}.get(name, name), value)
            for name, value in changed.items():
                batch.set(SHEET_PERFORMANCES, row, name, value)
        self._write(plan, {SHEET_PERFORMANCES: WHOLE}, {SHEET_CONCERTS: WHOLE})

    def update_piece(self, piece_id: str, values: Mapping[str, str]) -> FolderRenames:
        """改一首曲目的幾個欄位（譜庫視窗的曲目資訊）；改完會跟另一首分不出來時不寫

        寫入前一刻讀曲目、作曲家與版本（一次請求）找列號並檢查，再以一次寫入改給的欄位（標題列缺的欄一起補上）。
        存好之後，曲目資料夾的名稱（core/catalog_display.py 的 piece_folder_name，照譜庫目錄的語言）因此改變時，
        名稱還是照改之前的資料取的曲目資料夾跟著改名（rename_folders），人取的名稱不動。

        Args:
            piece_id: 曲目 ID
            values: 要改的欄位與新值（欄位名稱見 SHEET_HEADERS 的曲目；作曲家寫 composer_id）

        Returns:
            資料夾跟著改名的結果；改名失敗時譜庫目錄照樣存好了，error 記著錯誤

        Raises:
            CatalogError: 寫不進去；曲目已經不在譜庫時為已經不在譜庫；改完跟另一首曲目的曲名、作曲家、編曲者與區別
                都相同時為分不出來（core/catalog_display.py 的 indistinct_piece）
        """
        require_numbered(piece_id)

        def plan(batch: CatalogBatch) -> FolderFollow:
            """檢查分得出來後放進要改的格子；回傳曲目資料夾要怎麼跟著改名"""
            numbered = numbered_models(batch.tables[SHEET_PIECES], SHEET_PIECES, Piece)
            row, piece = next(((row, p) for row, p in numbered if p.id == piece_id), (None, None))
            if piece is None:
                raise CatalogError(CatalogErrorKind.GONE, f"{piece_id} is no longer in sheet {SHEET_PIECES}")
            edited = replace(piece, **{name: str(value) for name, value in values.items()})
            composers = read_models(batch.tables[SHEET_COMPOSERS], SHEET_COMPOSERS, Composer)
            clash = indistinct_piece(
                edited.title, composer_name(edited, composers), edited.arranger, edited.distinction,
                [p for _, p in numbered], composers, exclude_id=piece_id,
            )
            if clash is not None:
                raise _indistinct(clash)
            for name, value in values.items():
                batch.set(SHEET_PIECES, row, name, value)
            editions = read_models(batch.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)
            return FolderFollow.of_piece(
                piece_id, [piece_folder_name(piece, composers, batch.locale)],
                piece_folder_name(edited, composers, batch.locale), editions,
            )
        reads = dict.fromkeys((SHEET_PIECES, SHEET_COMPOSERS, SHEET_EDITIONS), WHOLE)
        return self.rename_folders(FolderRenames([self._write(plan, reads)]))

    def set_piece_duration(self, piece_id: str, seconds: Optional[int], operator: str) -> None:
        """改一首曲目整首的時長（譜庫視窗的曲目資訊），各版本共用；已經是這個值時不寫

        寫法與存檔寫回相同：寫入前一刻重讀，時長與一列編制寫入紀錄（來源是譜庫視窗）以一個請求寫入。

        Args:
            piece_id: 曲目 ID
            seconds: 時長（秒）；0 或 None 為清空
            operator: 操作者（登入的 email），寫進編制寫入紀錄

        Raises:
            CatalogError: 讀不到或寫不進去（沒有任何一格被寫入，以同樣的參數再呼叫一次即可）；
                曲目已經不在譜庫時為已經不在譜庫
        """
        require_numbered(piece_id)

        def plan(batch: CatalogBatch) -> None:
            """跟現在的值不同時，放進時長與編制寫入紀錄"""
            catalog = _PlaceTables(batch.tables, DEFAULT_ORCHESTRA_TYPE)
            piece = catalog.pieces.get(piece_id)
            if piece is None:
                raise CatalogError(CatalogErrorKind.GONE, f"{piece_id} is no longer in sheet {SHEET_PIECES}")
            old, new = catalog.durations.whole(piece_id), seconds or None
            if old == new:
                return
            edition = active_edition(piece, [e for e in catalog.editions.values() if e.piece_id == piece_id])
            edition_id = edition.id if edition else ""
            write_duration(batch, catalog.durations, catalog.durations.key(piece_id), piece_id, edition_id, new)
            batch.add(SHEET_INSTRUMENTATION_LOG, duration_log_record(
                now_text(), operator, WriteSource.CATALOG_WINDOW, edition_id, old, new,
            ))
        self._write_place(plan)

    def update_edition(self, edition_id: str, values: Mapping[str, str]) -> FolderRenames:
        """改一個版本的幾個欄位（「版本管理」頁籤）；曲目有兩個以上版本時，改完沒有名稱或跟另一個同名就不寫

        寫入前一刻讀版本工作表（一次請求，同時讀曲目的標題列認譜庫目錄的語言）找列號並檢查名稱
        （core/catalog_display.py 的 edition_names，只看這個版本：其他還沒有名稱的版本之後再補），
        再以一次寫入改給的欄位（標題列缺的欄一起補上）。存好之後，版本子資料夾的名稱（edition_folder_name）
        因此改變時，名稱還是照改之前的資料取的版本資料夾跟著改名（rename_folders）；曲目只有一個版本、
        版本資料夾就是曲目資料夾時，名稱照曲目取，不跟著版本名稱改。

        Args:
            edition_id: 版本 ID
            values: 要改的欄位與新值（欄位名稱見 SHEET_HEADERS 的版本；名稱是 edition_label）

        Returns:
            資料夾跟著改名的結果；改名失敗時譜庫目錄照樣存好了，error 記著錯誤

        Raises:
            CatalogError: 寫不進去；版本已經不在譜庫時為已經不在譜庫；名稱不合時為版本要有不同的名稱
        """
        require_numbered(edition_id)

        def plan(batch: CatalogBatch) -> FolderFollow:
            """檢查名稱後放進要改的格子；回傳版本資料夾要怎麼跟著改名"""
            numbered = numbered_models(batch.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)
            row, edition = next(((row, e) for row, e in numbered if e.id == edition_id), (None, None))
            if edition is None:
                raise CatalogError(CatalogErrorKind.GONE, f"{edition_id} is no longer in sheet {SHEET_EDITIONS}")
            edited = replace(edition, **{name: str(value) for name, value in values.items()})
            names = {e.id: e.edition_label for _, e in numbered if e.piece_id == edition.piece_id}
            names[edition_id] = edited.edition_label
            if not edition_names(names, [edition_id]).ok:
                raise CatalogError(CatalogErrorKind.EDITION_NAME, f"editions of {edition.piece_id} need distinct names")
            for name, value in values.items():
                batch.set(SHEET_EDITIONS, row, name, value)
            return FolderFollow.of_edition(
                edition, [edition_folder_name(edition, batch.locale)], edition_folder_name(edited, batch.locale),
            )
        # 曲目的標題列在前面：譜庫目錄的語言先看它
        reads = {SHEET_PIECES: HEADER, SHEET_EDITIONS: WHOLE}
        return self.rename_folders(FolderRenames([self._write(plan, reads)]))

    def rename_folders(self, renames: FolderRenames) -> FolderRenames:
        """把 renames 還沒改的資料夾改名：名稱還是照改之前的資料取的才改，人取的名稱（在 Drive 上改過的、
        原本就有的舊資料夾）不動；只改名不搬移，資料夾 ID 不變，連線與登記不斷

        曲目資料夾：版本資料夾所在的資料夾就在「樂譜」裡、又不是某個版本的資料夾時，它是曲目資料夾
        （core/catalog_reorganize.py 的 piece_folder_of，同 create_edition 與整理譜庫的認法），
        否則版本資料夾本身就是曲目資料夾（曲目只有一個版本）。

        Args:
            renames: update_piece、update_edition 回傳的結果；改名失敗後以同一個物件再呼叫只補剩下的

        Returns:
            同一個物件：都改好時 error 為 None，否則記著這次的錯誤
        """
        try:
            while renames._follows:
                self._follow(renames._follows[0])
                renames._follows.pop(0)
            renames.error = None
        except CatalogError as error:
            renames.error = error
        return renames

    @property
    def root_folder_id(self) -> str:
        """譜庫根資料夾的 Drive ID；不知道時是空字串"""
        return self._root_folder_id

    def known_scores_folder(self) -> str:
        """社團設定記著的「樂譜」的 Drive ID，不看它還在不在；沒有記時是空字串

        Raises:
            CatalogError: 讀不到
        """
        return self._club_settings_with()[0].get(CLUB_SETTING_SCORES_FOLDER, "")

    def piece_folders(self, folder_ids: Sequence[str], scores: str, taken: Collection[str]) -> List[DriveFile]:
        """一首的曲目資料夾：版本的資料夾所在的那一個（piece_folder_of），只有一個版本時就是版本的資料夾；認不出來時是空的

        兩個版本是兩台各建的、還沒有收進同一個曲目資料夾時（一台不要整張不見的版本之後又放了譜，另一台把原本的放回去），是直接在「樂譜」裡的
        那幾個：每一個都以曲名叫。

        版本的資料夾都在垃圾桶裡時是其中一個，它的 trashed 說得出來。

        Args:
            folder_ids: 每個版本的資料夾
            scores: 「樂譜」的 Drive ID（known_scores_folder）
            taken: 譜庫裡各版本記的資料夾 ID

        Raises:
            CatalogError: 讀不到
        """
        known = [each for each in map(self.drive_file, folder_ids) if each is not None]
        folders = [each for each in known if not each.trashed]
        if not folders:
            return known[:1]
        above = self._folder_above(folders, scores, taken)
        if above is not None:
            return [above]
        return folders if len(folder_ids) == 1 else [each for each in folders if scores and scores in each.parents]

    def _folder_above(self, folders: Sequence[DriveFile], scores: str, taken: Collection[str]) -> Optional[DriveFile]:
        """版本的資料夾所在、在「樂譜」裡的曲目資料夾；沒有時為 None"""
        parents: Dict[str, DriveFile] = {}
        for parent in dict.fromkeys(parent for folder in folders for parent in folder.parents if scores and parent != scores):
            found = self._live_file(parent)
            if found is not None:
                parents[parent] = found
        return parents.get(piece_folder_of(folders, scores, parents, taken)) if parents else None

    def _follow(self, follow: FolderFollow) -> bool:
        """改一組資料夾的名稱：Drive 上名稱是 follow.old 其中一個的改成 follow.new；回傳有沒有改到

        改曲目資料夾時，以 piece_folder_of 認版本資料夾所在的曲目資料夾，有就只改它；沒有時改版本資料夾本身。人在試算表上貼的
        自己的資料夾不改。
        """
        renamed = False
        folders = [f for f in (self._live_file(folder_id) for folder_id in follow.folder_ids) if f is not None]
        if not folders:
            return False
        scores = self.known_scores_folder()
        library, editions = LibraryFiles(scores), {*follow.taken, *follow.folder_ids}
        above = self._folder_above(folders, scores, follow.taken) if follow.piece else None

        def rename(folder: DriveFile) -> bool:
            """還叫泠靈取的名稱就改"""
            is_ours = folder.name in follow.old and folder.name != follow.new and not folder.trashed
            if is_ours:
                self.rename_file(folder.id, follow.new)
            return is_ours
        for folder in [above] if above is not None else folders:
            if folder.name in follow.old and folder.name != follow.new:
                renamed = bool(library.act(self, folder.id, editions, rename)) or renamed
        return renamed

    def create_library(self, pending: PendingLibrary) -> FoundCatalog:
        """在我的雲端硬碟開一個新的譜庫：以譜庫名稱取名的根資料夾，裡面是「樂譜」「雜項」與譜庫目錄

        Args:
            pending: 要開的譜庫；上一次失敗時傳入同一個

        Raises:
            CatalogError: 建不起來；以同一個 pending 再呼叫一次即可補齊
        """
        if pending._catalog is None:
            pending._root_id = pending._root_id or self.drive_ids(1)[0]
            root = self.create_folder(pending.name, DRIVE_ROOT_ALIAS, pending._root_id)
            name = t_in(pending.locale, "catalog.settings.default_catalog_name")
            pending._catalog = PendingCatalog(name, root.id, pending.locale)
        spreadsheet_id = self.create_catalog(pending._catalog)
        return FoundCatalog(spreadsheet_id, pending._root_id, pending.name)

    def create_catalog(self, pending: PendingCatalog) -> str:
        """在譜庫資料夾建出根目錄的三樣：「樂譜」「雜項」兩個資料夾，與新的譜庫目錄（每張工作表有 pending.locale 語言的
        標題列並凍結，社團設定記著兩個資料夾的 ID）

        先建資料夾再建試算表，搬進譜庫資料夾並取好名稱，最後補上給人看的頁（排在最前面）、隱藏程式用的工作表。每樣建好就記在
        pending：中途失敗時以同一個 pending 再呼叫一次只補缺的，不再建第二份；建試算表的回應沒收到時先找是不是已經建好了。

        Args:
            pending: 要建立的譜庫目錄；上一次失敗時傳入同一個

        Returns:
            新試算表的 ID

        Raises:
            CatalogError: 建不起來或搬不進資料夾；以同一個 pending 再呼叫一次即可補齊
        """
        if not pending.spreadsheet_id:
            if not pending._folder_ids:
                pending._folder_ids = self.drive_ids(2)
            folders = list(zip(_ROOT_FOLDER_NAMES, pending._folder_ids))
            for key, file_id in folders:
                if file_id not in pending._made:
                    self.create_folder(t_in(pending.locale, _ROOT_FOLDER_NAMES[key]), pending.folder_id, file_id)
                    pending._made.add(file_id)
            # 頁面紀錄與選單跟著給人看的頁一起建立
            sheets = {
                sheet: [header_row(sheet, pending.locale)] for sheet in SHEET_HEADERS
                if sheet not in (SHEET_PAGE_RECORD, SHEET_MENU)
            }
            sheets[SHEET_CLUB_SETTINGS] += [[key, file_id] for key, file_id in folders]
            query = f"name = {drive_literal(pending._draft_name)} and trashed = false"
            made = self._list_files(query) if pending._asked else []
            pending._asked = True
            pending.spreadsheet_id = made[0].id if made else self._call(
                lambda: self._sheets.create_spreadsheet(pending._draft_name, sheets),
            )
        self.place_file(self._call(lambda: self._drive.get_file(pending.spreadsheet_id)), pending.name, pending.folder_id)
        # 給人看的頁跟既有的譜庫走同一個補上的步驟：已經補好的不再補，重送不會有第二頁
        writer = self._writer_of(self._sheets.opened(pending.spreadsheet_id))
        writer.write(lambda batch: None, dict.fromkeys(CORE_SOURCES, WHOLE), open_pages=True)
        return pending.spreadsheet_id

    def header_locale(self) -> Optional[str]:
        """譜庫目錄標題列的語言（列出工作表名稱、讀各表第一列各一次請求）

        Returns:
            語言代碼；各工作表不一致或都認不出時為 None（見 core/catalog_headers.py）

        Raises:
            CatalogError: 讀不到
        """
        sheets = self._present_localized_sheets()
        if not sheets:
            return None
        rows = self._call(lambda: self._sheets.read_ranges([sheet_range(sheet, HEADER) for sheet in sheets]))
        return catalog_header_locale({sheet: (row[0] if row else []) for sheet, row in zip(sheets, rows)})

    def set_header_locale(self, locale: str) -> None:
        """把已經建立的各工作表的標題列整列改寫成 locale 的語言，給人看的頁的欄名與泠靈寫的文字跟著改（列出工作表名稱、
        讀取、寫入各一次請求）

        標題列較短的舊工作表一併補上缺的欄；還沒建立的工作表不建，之後建立時沿用譜庫已有的語言。
        人在頁上改的這時不收、原樣留著：譜庫設定沒有地方說收進了什麼，下次打開譜庫或寫入時再收。

        Raises:
            CatalogError: 讀不到或寫不進去（寫入全成或全不成）
        """
        self._writer.write(
            lambda batch: batch.rewrite_headers([sheet for sheet in localized_sheets() if sheet in batch.tables], locale),
            {}, dict.fromkeys(localized_sheets(), HEADER), take_in=False,
        )

    def _present_localized_sheets(self) -> List[str]:
        """已經建立、標題列分中英文的工作表（列出工作表名稱一次請求）"""
        titles = set(self._call(self._sheets.sheet_titles))
        return [sheet for sheet in localized_sheets() if sheet in titles]

    def create_place(self, pending: PendingPlace, orchestra_type: OrchestraType) -> CatalogPlace:
        """在譜庫新建群組要連的一處：建出還沒有的曲目、版本（create_edition，連同「樂譜」裡的 Drive 資料夾）與樂章，再讀出那處

        建好一部分就記在 pending：中途失敗時以同一個 pending 再呼叫一次，只補上缺的。

        Args:
            pending: 要新建的一處；上一次失敗時傳入同一個
            orchestra_type: 專案的樂團類型（讀聲部組對照用）

        Returns:
            新建好的那一處（read_place 讀到的）

        Raises:
            CatalogError: 寫不進去；以同一個 pending 再呼叫一次即可補齊。要新建版本卻沒設定根資料夾時為找不到；
                要新建的曲目跟已有的一首分不出來（core/catalog_display.py 的 indistinct_piece）時為分不出來，
                新版本的名稱不合（create_edition）時為版本要有不同的名稱，兩者都在寫入任何東西之前
        """
        self._create_entries(pending)
        return self.read_place(pending.edition_id, pending.movement_id, orchestra_type)

    def tag_folder_as_piece(self, pending: PendingPlace) -> str:
        """把 Drive 資料夾標記成一首曲目：新建曲目（連同作曲家），版本沿用 pending.folder_id 那個資料夾，不另外建

        跟 create_place 走同一個新建操作：分不出來的曲目建不出來，中途失敗時以同一個 pending 再呼叫一次只補上缺的。

        Args:
            pending: 曲名、作曲家、編曲者、區別、版本的欄位與資料夾；上一次失敗時傳入同一個

        Returns:
            曲目 ID

        Raises:
            CatalogError: 同 create_place
        """
        self._create_entries(pending)
        return pending.piece_id

    def _create_entries(self, pending: PendingPlace) -> None:
        """建出 pending 還沒有的曲目、版本與樂章，ID 記回 pending"""
        if not pending.edition_id and not pending.root_folder_id and not pending.folder_id:
            raise CatalogError(CatalogErrorKind.NOT_FOUND, f"{CATALOG_ROOT_FOLDER_ID_KEY} is empty")
        if not pending.piece_id:
            pending.piece_id = self._create_piece(pending)
        if not pending.edition_id:
            if pending._edition is None:
                pending._edition = PendingEdition(
                    pending.piece_id, pending.edition, pending.named, pending.root_folder_id, pending.folder_id,
                )
            pending.edition_id = self.create_edition(pending._edition)
        if pending.new_movement and not pending.movement_id:
            if pending._movement_rows is None:
                pending._movement_rows = self.new_movement(
                    pending.piece_id, pending.movement_number, pending.movement_name,
                )
            pending.movement_id = self.add_rows(pending._movement_rows)[0]

    def create_edition(self, pending: PendingEdition) -> str:
        """替曲目新建一個版本：三個入口（連線對話框、譜庫視窗的新增版本、標記為曲目）共用的新建操作

        第一次送出前讀曲目與版本（一次請求）檢查名稱：曲目已有版本時，新版本要有名稱，原本沒有名稱的要在
        pending.named 一併補上，彼此不能同名（core/catalog_display.py 的 edition_names）；不合時什麼都不寫。
        接著依序補上原本的版本的名稱、建版本資料夾（沿用 pending.folder_id 時不建；建在哪裡見 _edition_folder：
        曲目沒有別的版本時是「樂譜」裡的曲目資料夾，有時是曲目資料夾裡以版本名稱命名的子資料夾，原本的資料夾收進去）、
        新增版本列；曲目還沒有使用中的版本時，新版本設為使用中（同一個請求，core/catalog_register.py 的 add_editions）。

        Args:
            pending: 要新建的版本；上一次失敗時傳入同一個

        Returns:
            版本 ID

        Raises:
            CatalogError: 寫不進去，以同一個 pending 再呼叫一次即可補齊；名稱不合時為版本要有不同的名稱；
                曲目已不在譜庫時為已經不在譜庫；要建資料夾卻沒設定根資料夾時為找不到
        """
        require_numbered(pending.piece_id, *pending.named)
        if not pending.folder_id and not pending.root_folder_id:
            raise CatalogError(CatalogErrorKind.NOT_FOUND, f"{CATALOG_ROOT_FOLDER_ID_KEY} is empty")
        if not pending._checked:
            self._check_new_edition(pending)
        for edition_id in list(pending.named):
            self.update_record(SHEET_EDITIONS, edition_id, pending.named[edition_id].values())
            del pending.named[edition_id]
        if not pending.folder_id:
            pending.folder_id = self._edition_folder(
                pending.root_folder_id, pending.piece_id, pending._title,
                Edition(edition_label=pending.fields.name, publisher=pending.fields.publisher), pending._folder_ids,
            )
        def register(batch: CatalogBatch) -> None:
            """新增版本列；編號第一次抽好就不變，重送時認得出已經寫進去的"""
            pending.edition_id = pending.edition_id or batch.new_id(SHEET_EDITIONS)
            editions = read_models(batch.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)
            if all(edition.id != pending.edition_id for edition in editions):
                add_editions(batch, [{
                    **pending.fields.values(), "id": pending.edition_id, "piece_id": pending.piece_id,
                    "drive_folder_id": pending.folder_id,
                }])
        self._write(register, dict.fromkeys((SHEET_PIECES, SHEET_EDITIONS), WHOLE))
        return pending.edition_id

    def _check_new_edition(self, pending: PendingEdition) -> None:
        """讀曲目與版本，檢查新版本與要補的名稱；記下曲名與真的要補名稱的原本的版本"""
        piece_rows, edition_rows = self._read_taken_in(SHEET_PIECES, SHEET_EDITIONS)
        piece = next((p for p in read_models(piece_rows, SHEET_PIECES, Piece) if p.id == pending.piece_id), None)
        if piece is None:
            raise CatalogError(CatalogErrorKind.GONE, f"{pending.piece_id} is no longer in sheet {SHEET_PIECES}")
        existing = [e for e in read_models(edition_rows, SHEET_EDITIONS, Edition) if e.piece_id == pending.piece_id]
        pending.named = {e.id: pending.named[e.id] for e in existing if e.id in pending.named}
        names = current_edition_names(existing, pending.named)
        names[NEW_EDITION] = pending.fields.name
        if not edition_names(names).ok:
            raise CatalogError(CatalogErrorKind.EDITION_NAME, f"editions of {pending.piece_id} need distinct names")
        pending._title = piece.title.strip()
        pending._checked = True

    def _create_piece(self, pending: PendingPlace) -> str:
        """新增 pending 的曲目（作曲家以全名或簡稱找已有的，沒有就新增），回傳曲目 ID；新版本由 create_edition 設為使用中

        第一次送出前先讀曲目與作曲家，跟已有的一首分不出來時丟出分不出來，什麼都不寫。
        """
        composer = pending.composer.strip()
        composers: List[Composer] = []
        if pending._piece_rows is None:
            piece_rows, composer_rows = self._read_taken_in(SHEET_PIECES, SHEET_COMPOSERS)
            composers = read_models(composer_rows, SHEET_COMPOSERS, Composer)
            clash = indistinct_piece(
                pending.title, composer, pending.arranger, pending.distinction,
                read_models(piece_rows, SHEET_PIECES, Piece), composers,
            )
            if clash is not None:
                raise _indistinct(clash)
        if composer and not pending.composer_id:
            if pending._composer_rows is None:
                existing = composer_named(
                    composer, composers or read_models(self._read_sheets(SHEET_COMPOSERS)[0], SHEET_COMPOSERS, Composer),
                )
                if existing is not None:
                    pending.composer_id = existing.id
                else:
                    pending._composer_rows = self.new_rows(SHEET_COMPOSERS, [{"name": composer}])
            if pending._composer_rows is not None:
                pending.composer_id = self.add_rows(pending._composer_rows)[0]
        if pending._piece_rows is None:
            pending._piece_rows = self.new_rows(SHEET_PIECES, [{
                "title": pending.title, "composer_id": pending.composer_id, "arranger": pending.arranger,
                "distinction": pending.distinction,
            }])
        return self.add_rows(pending._piece_rows)[0]

    def create_edition_folder(self, pending: PendingEditionFolder) -> str:
        """替沒有 Drive 資料夾的版本補建資料夾（「版本管理」頁籤的「建立資料夾」），記進版本列

        資料夾建在哪裡、叫什麼跟新建版本（create_edition）同一套規則：曲目只有這個版本時是「樂譜」裡的曲目資料夾，
        否則是曲目資料夾裡以版本名稱命名的子資料夾（原本直接放在「樂譜」裡的版本資料夾一併收進去）。
        版本已經有資料夾（另一台電腦補建了）時沿用它，不再建。

        Args:
            pending: 要補建的版本；上一次失敗時傳入同一個

        Returns:
            版本資料夾的 Drive ID

        Raises:
            CatalogError: 讀不到或寫不進去，以同一個 pending 再呼叫一次即可補齊；版本或曲目已不在譜庫時為已經不在譜庫；
                沒設定根資料夾時為找不到
        """
        require_numbered(pending.edition_id)
        if not pending.root_folder_id:
            raise CatalogError(CatalogErrorKind.NOT_FOUND, f"{CATALOG_ROOT_FOLDER_ID_KEY} is empty")
        if not pending.folder_id:
            piece_rows, edition_rows, record_rows = self._read_taken_in(
                SHEET_PIECES, SHEET_EDITIONS, optional=(SHEET_PAGE_RECORD,),
            )
            # 收進時登記、資料夾還沒記好的版本：以那時要到的 ID 建立，可能已經建好了，不建第二個
            for reserved in pending_folders(record_rows):
                if reserved.edition_id == pending.edition_id:
                    pending._folder_ids = EditionFolderIds.reserved(reserved)
            edition = next(
                (e for e in read_models(edition_rows, SHEET_EDITIONS, Edition) if e.id == pending.edition_id), None,
            )
            if edition is None:
                raise CatalogError(CatalogErrorKind.GONE, f"{pending.edition_id} is no longer in sheet {SHEET_EDITIONS}")
            if edition.drive_folder_id:
                pending.folder_id = edition.drive_folder_id
                return pending.folder_id
            piece = next((p for p in read_models(piece_rows, SHEET_PIECES, Piece) if p.id == edition.piece_id), None)
            if piece is None:
                raise CatalogError(CatalogErrorKind.GONE, f"{edition.piece_id} is no longer in sheet {SHEET_PIECES}")
            pending.folder_id = self._edition_folder(
                pending.root_folder_id, piece.id, piece.title.strip(), edition, pending._folder_ids,
            )
        self.update_record(SHEET_EDITIONS, pending.edition_id, {"drive_folder_id": pending.folder_id})
        return pending.folder_id

    def _edition_folder(
        self, root_folder_id: str, piece_id: str, title: str, edition: Edition, ids: EditionFolderIds,
    ) -> str:
        """讀好譜庫目錄後建版本 edition 的 Drive 資料夾，回傳它的 ID（新建版本與補建資料夾用）

        讀曲目、作曲家、版本與社團設定一次請求（先列出工作表名稱），還沒有「樂譜」時建立並記進社團設定，
        再照 _place_edition_folder 的規則建。中途失敗時以同一個 ids 再呼叫只補缺的。

        Args:
            root_folder_id: 譜庫根資料夾的 Drive ID
            piece_id: 版本所屬的曲目 ID
            title: 譜庫裡已經沒有這首曲目時用的名稱
            edition: 要建資料夾的版本（新建時還沒有 ID，只看名稱與出版社）
            ids: 預先要到的 ID；上一次失敗時傳入同一個
        """
        settings, (piece_rows, composer_rows, edition_rows), locale = self._club_settings_with(
            SHEET_PIECES, SHEET_COMPOSERS, SHEET_EDITIONS,
        )
        piece = next(
            (p for p in read_models(piece_rows, SHEET_PIECES, Piece) if p.id == piece_id), Piece(id=piece_id, title=title),
        )
        scores = self._root_folder(CLUB_SETTING_SCORES_FOLDER, root_folder_id, ids.scores, settings, locale)
        return self._place_edition_folder(
            scores, root_folder_id, piece, edition, read_models(edition_rows, SHEET_EDITIONS, Edition),
            read_models(composer_rows, SHEET_COMPOSERS, Composer), locale, ids,
        )

    def scores_home(self, reserved_id: str) -> str:
        """「樂譜」的 Drive ID；還沒有時以預先要到的 reserved_id 在根資料夾建立（scores_folder）"""
        return self.scores_folder(self._root_folder_id, PendingRootFolder(reserved_id))

    def place_edition(
        self, scores: str, edition_id: str, tables: Mapping[str, List[List[str]]], locale: str, ids: EditionFolderIds,
    ) -> str:
        """照這台電腦的內容建一個版本的資料夾，回傳 ID；放哪裡、叫什麼照 _place_edition_folder，不讀試算表

        Args:
            scores: 「樂譜」的 Drive ID（scores_home）
            edition_id: 哪個版本
            tables: 工作表 → 全部的列（含標題列）
            locale: 譜庫目錄的語言
            ids: 預先要到的 ID；回應沒收到時以同樣的再呼叫一次，不會有第二個
        """
        editions = read_models(tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)
        edition = next(each for each in editions if each.id == edition_id)
        piece = next(
            (each for each in read_models(tables[SHEET_PIECES], SHEET_PIECES, Piece) if each.id == edition.piece_id),
            Piece(id=edition.piece_id),
        )
        return self._place_edition_folder(
            scores, self._root_folder_id, piece, edition, editions, read_models(tables[SHEET_COMPOSERS], SHEET_COMPOSERS, Composer),
            locale, ids,
        )

    def _place_edition_folder(
        self, scores: str, root_folder_id: str, piece: Piece, edition: Edition, editions: Sequence[Edition],
        composers: Sequence[Composer], locale: str, ids: EditionFolderIds,
    ) -> str:
        """照讀好的譜庫目錄建版本 edition 的資料夾，回傳它的 ID：版本資料夾放哪裡、叫什麼的唯一規則

        _edition_folder（新建版本、補建資料夾）讀好後呼叫它；舊譜批次登記先寫好登記、以寫入後讀到的譜庫目錄呼叫它。
        曲目沒有別的版本時，版本資料夾就是曲目資料夾：建在「樂譜」裡，以 piece_folder_name 命名。
        有別的版本時，版本資料夾是曲目資料夾裡以版本名稱命名的子資料夾（edition_folder_name）；曲目資料夾還沒有時
        在「樂譜」裡建立，別的版本現有的資料夾（原本就是曲目資料夾的那一個）改名成它的版本名稱、搬進去，裡面的檔不動，
        資料夾 ID 不變（_piece_folder）。資料夾以 ids.edition（沒有時先要一個）建立；每一步都以預先要到的 ID 或
        Drive 現況判斷做過沒有，重送不建第二個。

        Args:
            scores: 「樂譜」的 Drive ID
            root_folder_id: 譜庫根資料夾的 Drive ID
            piece: 版本所屬的曲目（譜庫裡已經沒有時只有 ID 與曲名）
            edition: 要建資料夾的版本（新建時還沒有 ID，只看名稱與出版社）
            editions: 版本工作表的全部版本
            composers: 作曲家工作表的全部作曲家
            locale: 譜庫目錄的語言（資料夾名稱照它取）
            ids: 預先要到的 ID；上一次失敗時傳入同一個
        """
        piece_name = piece_folder_name(piece, composers, locale)
        others = [e for e in editions if e.piece_id == piece.id and (not edition.id or e.id != edition.id)]
        if not ids.edition:
            ids.edition = self.drive_ids(1)[0]
        if not others:
            return self.create_folder(piece_name, scores, ids.edition).id
        taken = {e.drive_folder_id for e in editions if e.drive_folder_id}
        library, name = LibraryFiles(scores, root_folder_id), edition_folder_name(edition, locale)
        for _attempt in range(2):
            home = self._piece_folder(others, scores, library, piece_name, ids, locale, taken)
            made = library.act(
                self, home, taken, lambda folder: None if folder.trashed else self.create_folder(name, folder.id, ids.edition),
            )
            if made is not None:
                return made.id
            ids.piece = ""  # 剛剛，或上次建好、沒收到回應之後，被人搬走或丟掉了：另外建一個
        raise CatalogError(CatalogErrorKind.NOT_FOUND, "the piece folder is gone")

    def _piece_folder(
        self, others: Sequence[Edition], scores: str, library: LibraryFiles, piece_name: str,
        ids: EditionFolderIds, locale: str, taken: Set[str],
    ) -> str:
        """有兩個以上版本的曲目的曲目資料夾，回傳 ID

        別的版本的資料夾所在的資料夾就在「樂譜」裡（而且不是某個版本的資料夾）時，它就是曲目資料夾
        （core/catalog_reorganize.py 的 piece_folder_of，整理譜庫同一個認法）；都不是時在「樂譜」裡以預先要到的 ID 建立。
        別的版本還不在曲目資料夾裡的資料夾（只有一個版本時的曲目資料夾，或舊版放在根資料夾的）改名成它的版本名稱、
        搬進曲目資料夾（一個請求）；已經在裡面的不動，名稱也不改。人在試算表上貼的自己的資料夾（services/library_files.py）不看也不動。
        """
        folders: Dict[str, Tuple[DriveFile, Edition]] = {}
        for other in others:
            if other.drive_folder_id and other.drive_folder_id not in folders:
                folder = self._live_file(other.drive_folder_id)
                if folder is not None and folder.id != scores and library.holds(self, folder, taken):
                    folders[folder.id] = (folder, other)
        parents: Dict[str, DriveFile] = {}
        for folder, _ in folders.values():
            for parent in folder.parents:
                if parent not in parents and parent != scores:
                    found = self._live_file(parent)
                    if found is not None:
                        parents[parent] = found
        piece_folder = piece_folder_of([folder for folder, _ in folders.values()], scores, parents, taken)
        if not piece_folder:
            piece_folder = self._create_piece_folder(piece_name, scores, ids)
        for folder, other in folders.values():
            if folder.id != piece_folder and folder.parents != (piece_folder,):
                self._move_into(library, folder.id, piece_folder, edition_folder_name(other, locale), taken)
        return piece_folder

    def _move_into(self, library: LibraryFiles, folder_id: str, home: str, name: str, taken: Set[str]) -> None:
        """把版本的資料夾改名、搬進曲目資料夾（一個請求）；剛剛才被人搬出譜庫的、曲目資料夾被搬走的不動"""
        def move(folder: DriveFile) -> None:
            """兩邊都還在譜庫裡才搬"""
            piece = library.file(self, home)
            if piece is not None and not piece.trashed and library.holds(self, piece, taken):
                self.place_file(folder, name, home)
        library.act(self, folder_id, taken, move)

    def _create_piece_folder(self, name: str, scores: str, ids: EditionFolderIds) -> str:
        """在「樂譜」裡以預先要到的 ID（ids.piece，沒有時先要一個）建曲目資料夾，回傳 ID；重送時取已建好的那個

        新建版本收進曲目資料夾（_piece_folder）與整理譜庫（_reorganize_piece_folder）共用。
        """
        if not ids.piece:
            ids.piece = self.drive_ids(1)[0]
        return self.create_folder(name, scores, ids.piece).id

    def scores_folder(self, root_folder_id: str, pending: Optional[PendingRootFolder] = None) -> str:
        """譜庫根目錄的「樂譜」（曲目資料夾都平放在這裡）的 Drive ID；還沒有時在根資料夾建立並記進社團設定

        以社團設定記的 ID 認，被改名或搬移也一樣；記的資料夾已經不在（刪掉或在垃圾桶裡）時重建並改記新的。

        Args:
            root_folder_id: 譜庫根資料夾的 Drive ID
            pending: 建立用的 ID；上一次失敗時傳入同一個，不建第二個

        Raises:
            CatalogError: 讀不到或建不起來；以同一個 pending 再呼叫一次即可補齊
        """
        settings, _, locale = self._club_settings_with()
        return self._root_folder(
            CLUB_SETTING_SCORES_FOLDER, root_folder_id, pending or PendingRootFolder(), settings, locale,
        )

    def misc_folder(self, root_folder_id: str, pending: Optional[PendingRootFolder] = None) -> str:
        """譜庫根目錄的「雜項」（泠靈不讀、不寫、不登記）的 Drive ID；還沒有時在根資料夾建立並記進社團設定

        認法與重建同 scores_folder。

        Args:
            root_folder_id: 譜庫根資料夾的 Drive ID
            pending: 建立用的 ID；上一次失敗時傳入同一個，不建第二個

        Raises:
            CatalogError: 讀不到或建不起來；以同一個 pending 再呼叫一次即可補齊
        """
        settings, _, locale = self._club_settings_with()
        self._misc_folder_id = self._root_folder(
            CLUB_SETTING_MISC_FOLDER, root_folder_id, pending or PendingRootFolder(), settings, locale,
        )
        return self._misc_folder_id

    def _root_folder(
        self, key: str, root_folder_id: str, pending: PendingRootFolder, settings: Mapping[str, str], locale: str,
    ) -> str:
        """社團設定 key 記的資料夾還在就用它；沒有記或已經不在時在根資料夾以預先要到的 ID 建立（名稱照譜庫目錄的
        語言 locale），再記進社團設定"""
        recorded = settings.get(key, "")
        if recorded and self._live_file(recorded) is not None:
            return recorded
        if not root_folder_id:
            raise CatalogError(CatalogErrorKind.NOT_FOUND, f"{CATALOG_ROOT_FOLDER_ID_KEY} is empty")
        if not pending.file_id:
            pending.file_id = self.drive_ids(1)[0]
        folder = self.create_folder(t_in(locale, _ROOT_FOLDER_NAMES[key]), root_folder_id, pending.file_id)
        self._record_club_setting(key, folder.id)
        return folder.id

    def _record_club_setting(self, key: str, value: str) -> None:
        """把社團設定 key 那一列的值改成 value，沒有那一列時接在最後；沒有社團設定工作表時先建立（寫入前一刻才讀）"""
        def plan(batch: CatalogBatch) -> None:
            """找到那一列就改值，沒有就新增"""
            rows = batch.tables.get(SHEET_CLUB_SETTINGS, [])
            row = next((i + 1 for i, line in enumerate(rows) if i and line and line[0].strip() == key), None)
            if row is None:
                batch.add(SHEET_CLUB_SETTINGS, {_CLUB_KEY: key, _CLUB_VALUE: value})
            else:
                batch.set(SHEET_CLUB_SETTINGS, row, _CLUB_VALUE, value)
        self._write(plan, {}, {SHEET_CLUB_SETTINGS: WHOLE})

    def create_folder(self, name: str, parent_id: str, file_id: str = "") -> DriveFile:
        """在 Drive 資料夾裡建立子資料夾

        Args:
            name: 資料夾名稱
            parent_id: 上層資料夾的 Drive ID
            file_id: 預先以 drive_ids 要到的 ID；給了時重送不會建出第二個（上一次其實已建好時取那一個）

        Raises:
            CatalogError: 建不起來
        """
        try:
            return self._call(lambda: self._drive.create_folder(name, parent_id, file_id))
        except CatalogError as error:
            if error.kind is not CatalogErrorKind.EXISTS or not file_id:
                raise
            return self._call(lambda: self._drive.get_file(file_id))

    def make_subfolders(
        self, folder_id: str, folders: Sequence[str], existing: Mapping[Tuple[str, ...], str],
        ids: Mapping[FolderSpot, str], made: Dict[FolderSpot, str],
    ) -> str:
        """版本資料夾下這條子資料夾路徑的 ID，還沒有的那幾層以預先要到的 ID 建立（存入與整理譜庫共用）

        Args:
            folder_id: 版本資料夾的 Drive ID
            folders: 子資料夾路徑（由外而內）；空的時是版本資料夾本身
            existing: 版本資料夾下已有的子資料夾（core/deposit.py 的 tree_by_key）
            ids: 還沒有的各層預先要到的 ID（missing_folders 列出的每一層都要有）
            made: 這次建好的；建好一層就記進去，同一層不再建。回應沒收到而重送時 Drive 回已經存在，取已建好的那個

        Returns:
            最裡層子資料夾的 Drive ID

        Raises:
            CatalogError: 建不起來；以同一個 made 再呼叫一次即補齊
        """
        parent = folder_id
        for depth in range(1, len(folders) + 1):
            spot = (folder_id, folder_key(folders[:depth]))
            current = existing.get(spot[1]) or made.get(spot)
            if current is None:
                current = made[spot] = self.create_folder(folders[depth - 1], parent, ids[spot]).id
            parent = current
        return parent

    def move_file(self, file: DriveFile, folder_id: str) -> None:
        """把 Drive 上的檔案或資料夾搬進 folder_id，離開原本所在的資料夾；已經在裡面時不送請求

        Args:
            file: 列出時拿到的檔案（以它的 parents 為原本所在的資料夾）
            folder_id: 目標資料夾的 Drive ID

        Raises:
            CatalogError: 搬不動
        """
        if file.parents == (folder_id,):
            return
        self._call(lambda: self._drive.rename_or_move(
            file.id, add_parent=folder_id, remove_parents=[p for p in file.parents if p != folder_id],
        ))

    def move_files(self, pending: List[DriveFile], folder_id: str) -> None:
        """依序把 pending 裡的檔案搬進 folder_id，搬好一份就從 pending 拿掉

        Args:
            pending: 還沒搬的檔案（列出時拿到的）；呼叫後只剩還沒搬的
            folder_id: 目標資料夾的 Drive ID

        Raises:
            CatalogError: 搬不動；pending[0] 是失敗的那份，以同一個 pending 再呼叫一次即補齊
        """
        while pending:
            self.move_file(pending[0], folder_id)
            pending.pop(0)

    def rename_file(self, file_id: str, name: str) -> None:
        """改 Drive 上檔案的名稱

        Raises:
            CatalogError: 改不了
        """
        self._call(lambda: self._drive.rename_or_move(file_id, name=name))

    def delete_record(self, sheet: str, record_id: str) -> None:
        """刪掉一筆紀錄；請求數固定

        Raises:
            CatalogError: 刪不掉，沒有任何一列被刪掉；以同樣的參數再呼叫一次即可
        """
        require_numbered(record_id)
        self._delete([sheet], lambda records: {sheet: {record_id}})

    def delete_piece(self, piece_id: str) -> None:
        """刪掉一首曲目的紀錄，連同它的版本、樂章、版本的分譜與演出紀錄（不動 Drive 上的檔）；請求數固定

        Raises:
            CatalogError: 刪不掉，沒有任何一列被刪掉；以同樣的參數再呼叫一次即可
        """
        require_numbered(piece_id)

        self._delete(PIECE_SHEETS, lambda records: belongings(records, piece_id))

    def delete_movement(self, movement_id: str) -> None:
        """刪掉一個樂章，連同它的分譜；請求數固定

        Raises:
            CatalogError: 刪不掉，沒有任何一列被刪掉；以同樣的參數再呼叫一次即可
        """
        require_numbered(movement_id)
        self._delete([SHEET_MOVEMENTS, SHEET_PARTS], lambda records: {
            SHEET_MOVEMENTS: {movement_id},
            SHEET_PARTS: {r["id"] for r in records[SHEET_PARTS] if r["movement_id"] == movement_id},
        })

    def _delete(
        self, sheets: Sequence[str], doomed: Callable[[Dict[str, List[Dict[str, str]]]], Dict[str, Set[str]]],
    ) -> None:
        """寫入前一刻才讀 sheets 的全部列，刪掉 doomed 選出的 ID 所在的列（讀、刪各一次請求）

        這幾張工作表裡沒有自己編號的列在同一個請求裡先補上（number_rows）：複製來改、編號還重複的列是另一筆，
        不跟著刪，回應沒收到而重送時也不會刪到它。

        Args:
            sheets: 要讀的工作表
            doomed: 以各工作表的紀錄選出各工作表要刪的 ID
        """
        def plan(batch: CatalogBatch) -> None:
            """找列號，放進要刪的列"""
            tables = number_rows(batch, sheets)
            ids = doomed({sheet: read_records(tables[sheet], sheet) for sheet in sheets})
            for sheet in sheets:
                for index, line in enumerate(tables[sheet]):
                    if index > 0 and line and line[0] in ids.get(sheet, set()):
                        batch.delete(sheet, index + 1)
        self._write(plan, dict.fromkeys(sheets, WHOLE))

    # --- 舊譜批次登記 ---

    def bulk_register_plan(self, folder_id: str) -> BulkPlan:
        """讀公演資料夾，算出舊譜批次登記的計畫（只讀，不動試算表與 Drive）

        底下每個子資料夾一首曲目（core/bulk_register.py：曲名去掉書名號，PDF 以擷取規則認出總譜與聲部，譜庫用過的聲部也認得）。
        已經從某個子資料夾登記過的（版本的複製來源資料夾是它）帶著那個版本與曲目，譜庫裡已有的複本標成做完。
        每份 PDF 跟譜庫裡的檔（在「樂譜」或版本資料夾底下、或登記成分譜的；不含「雜項」與這首自己上一次的複本）比對 MD5，
        相同的記在 in_catalog，再以 mark_twins 標出要跳過的；每份都相同的曲目不勾。還沒登記的曲目跟譜庫裡的曲目曲名相同、
        或有相同的檔時記在 alike、不勾，由譜務挑；譜庫版本資料夾裡檔名與內容都相同、沒登記的檔記在 copied
        （上一次取代那個版本的譜、複製了還沒登記的：再取代一次時登記它，不再複製）。
        列出工作表名稱與讀試算表各一次；Drive 取公演資料夾一次，每個資料夾列出一次，登記過的曲目另外取曲目資料夾一次，
        譜庫裡的檔以列出全部資料夾與全部 PDF 兩次查詢取得（逐頁），不隨曲目數增加。

        Args:
            folder_id: 公演資料夾的 Drive ID（別人分享給譜庫帳號的）

        Returns:
            計畫：每首曲目（依資料夾名稱排序）連同譜庫裡的曲目與作曲家（畫面檢查分不分得出來）

        Raises:
            CatalogError: 公演資料夾譜庫帳號看不到（沒分享、網址填錯或不是資料夾）時為沒分享給譜庫帳號；其他讀不到
        """
        folder = self._shared_folder(folder_id)
        settings, (piece_rows, composer_rows, edition_rows, part_rows, movement_rows), _ = self._club_settings_with(
            SHEET_PIECES, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_PARTS, optional=(SHEET_MOVEMENTS,),
        )
        pieces = read_models(piece_rows, SHEET_PIECES, Piece)
        composers = read_models(composer_rows, SHEET_COMPOSERS, Composer)
        editions = read_models(edition_rows, SHEET_EDITIONS, Edition)
        parts = read_models(part_rows, SHEET_PARTS, Part)
        movements = read_models(movement_rows, SHEET_MOVEMENTS, Movement)
        known = _used_voice_names(part_rows)
        sources = {e.source_folder_id: e for e in editions if e.source_folder_id}
        songs = []
        for subfolder in self._children(folder.id, _IS_FOLDER):
            folders, files = self._drive_tree(subfolder.id)
            pdfs = sorted(
                ((path, file) for path, file in files if file.mime_type == DRIVE_PDF_MIME),
                key=lambda pair: (pair[0], pair[1].name),
            )
            roles = recognize_files([file.name for _, file in pdfs], known)
            song = BulkSong(
                subfolder, song_title(subfolder.name),
                [BulkFile(file, path, role, voice) for (path, file), (role, voice) in zip(pdfs, roles)],
                [file.name for _, file in files if file.mime_type != DRIVE_PDF_MIME],
            )
            song.selected = bool(song.files)
            if subfolder.id in sources:
                self._resume_song(song, sources[subfolder.id], pieces, composers, parts)
            songs.append(song)
        stored = self._stored_pdfs(settings, editions, parts, folder.id)
        for song in songs:
            for file in song.files:
                file.in_catalog = next((
                    copy.id for copy, above in stored.get(file.file.md5, ())
                    if not (song.target_folder_id and song.target_folder_id in above)
                ), "") if file.file.md5 else ""
        plan = BulkPlan(folder, songs, pieces, composers, editions, parts, movements)
        mark_twins(plan)
        registered = {p.drive_file_id for p in parts if p.drive_file_id}
        for song in songs:
            if song.registered:
                continue
            _mark_copied(song, editions, stored, registered)
            # 每份都相同、但有總譜或聲部的複本還沒登記：上一次取代版本的譜做到一半，照樣列出看起來相同的曲目
            halfway = any(f.copied for f in song.files if f.role is not FileRole.UNRECOGNISED)
            if song.identical and not halfway:
                song.selected = False
            else:
                song.alike = alike_pieces(song, pieces, editions, parts, stored)
                song.selected = song.selected and not song.alike and not song.identical
        mark_twins(plan)
        return plan

    def bulk_register(
        self, pending: PendingBulkRegister, should_stop: Callable[[], bool] = lambda: False,
        report: Callable[[int, int], None] = lambda done, total: None,
    ) -> BulkResult:
        """照計畫把勾選的曲目複製進「樂譜」並登記；原檔與公演資料夾不動

        做法同存入譜庫，先寫登記再動 Drive：複本、曲目資料夾與子資料夾的 ID 先一次要齊，以一次試算表寫入新增每首的曲目
        （作曲家以全名或簡稱找已有的，沒有就新增）、版本（資料夾是預先要到的 ID，記下複製來源資料夾）與分譜列（認出的聲部
        與總譜，登記預先要到的複本 ID 與檔名，不填人數），再以寫入後讀到的譜庫目錄照新建版本同一套規則
        （_place_edition_folder）建版本資料夾：新的曲目在「樂譜」裡以曲目資料夾的名稱（piece_folder_name）建，
        照原本的子資料夾一份一份複製。認不出的 PDF 照樣複製、不登記，之後在版本頁登記。內容相同而跳過的檔不複製、不登記。
        收成譜庫曲目另一個版本的（song.edition_of）不新增曲目：同一次寫入新增版本列（名稱、出版社、年份）並補上原本的
        版本的名稱（名稱規則同新建版本），版本資料夾是曲目資料夾裡以版本名稱命名的子資料夾（原本的資料夾改名收進去）。勾了「有弓法」的，新版本的備註欄寫「有弓法」。
        取代譜庫某個版本的譜的（song.replaces）不新增曲目與版本：複本照原本的子資料夾放進那個版本的資料夾，複製好之後
        照「有弓法」加上或拿掉那個版本備註欄的「有弓法」，再以 register_files 登記到版本整首（總譜對總譜列、聲部對同一聲部，
        沒有的聲部新增一列；樂章的列不動），換掉的舊檔丟進 Drive 垃圾桶。先複製再登記，所以中途停下時登記還沒改：
        重新算計畫時，版本資料夾裡檔名與內容相同、沒登記的檔就是上一次的複本（BulkFile.copied），登記它、不再複製。

        Args:
            pending: 要做的；上一次失敗或取消時傳入同一個
            should_stop: 每複製一份之前問一次，為 True 時停下（已做的保留）
            report: 每複製好一份回報（這次已複製幾份，這次要複製幾份）

        Returns:
            做完的曲目數、這次複製的份數與是否停在中途

        Raises:
            CatalogError: 寫不進去或複製失敗，以同一個 pending 再呼叫一次即可補齊；要登記的曲目跟譜庫裡已有的、
                或彼此分不出來時為分不出來（兩首要取代同一個版本的譜也是），收成另一個版本的名稱不合時為版本要有不同的
                名稱，那首曲目或要取代的版本已不在譜庫時為已經不在譜庫，都什麼都沒寫；沒設定根資料夾、要取代的版本沒有
                Drive 資料夾時為找不到
        """
        if not pending.root_folder_id:
            raise CatalogError(CatalogErrorKind.NOT_FOUND, f"{CATALOG_ROOT_FOLDER_ID_KEY} is empty")
        replaced = [song.replaces for song in pending.songs if song.replaces]
        if len(set(replaced)) < len(replaced):
            raise CatalogError(CatalogErrorKind.INDISTINCT, "two songs replace the same edition")
        settings, tables, locale = self._club_settings_with(SHEET_PIECES, SHEET_COMPOSERS, SHEET_EDITIONS)
        named = dict(zip((SHEET_PIECES, SHEET_COMPOSERS, SHEET_EDITIONS), tables))
        editions = {e.id: e for e in read_models(named[SHEET_EDITIONS], SHEET_EDITIONS, Edition)}
        for song in pending.songs:
            if song.replaces:
                self._replacement_folders(song, editions)
        self._reserve_bulk_ids(pending)
        if any(not song.registered and not song.replaces for song in pending.songs):
            named = self._write_bulk_rows(pending)
        pieces = {p.id: p for p in read_models(named[SHEET_PIECES], SHEET_PIECES, Piece)}
        editions = {e.id: e for e in read_models(named[SHEET_EDITIONS], SHEET_EDITIONS, Edition)}
        composers = read_models(named[SHEET_COMPOSERS], SHEET_COMPOSERS, Composer)
        total = sum(len(song.remaining) for song in pending.songs)
        copied = 0
        scores = ""
        for song in pending.songs:
            if () not in song.target_folders:
                if not scores:
                    scores = self._root_folder(
                        CLUB_SETTING_SCORES_FOLDER, pending.root_folder_id, pending._scores, settings, locale,
                    )
                edition = editions[song.edition_id]
                ids = pending._edition_folders.setdefault(song.folder.id, EditionFolderIds())
                ids.scores, ids.edition = pending._scores, song.target_folder_id
                piece = pieces.get(edition.piece_id, Piece(id=edition.piece_id, title=song.title))
                song.target_folders[()] = self._place_edition_folder(
                    scores, pending.root_folder_id, piece, edition, list(editions.values()), composers, locale, ids,
                )
            for file in song.remaining:
                if should_stop():
                    return BulkResult(sum(song.done for song in pending.songs), copied, stopped=True)
                parent = self._bulk_subfolder(pending, song, file.path)
                self._copy_file(file.file.id, file.target_id, file.file.name, parent)
                file.done = True
                copied += 1
                report(copied, total)
            if song.replaces:
                self._register_replacement(pending, song, editions.get(song.replaces), locale)
        return BulkResult(len(pending.songs), copied)

    def _replacement_folders(self, song: BulkSong, editions: Mapping[str, Edition]) -> None:
        """取代版本的譜的曲目：複本放進那個版本的資料夾，照原本的子資料夾（已有同名的就用它）；上一次已複製的檔
        （copied）以它為複本。重送時已經做過，不送請求

        Raises:
            CatalogError: 那個版本已不在譜庫時為已經不在譜庫；版本沒有 Drive 資料夾或資料夾已不在時為找不到
        """
        if () in song.target_folders:
            return
        edition = editions.get(song.replaces)
        if edition is None:
            raise CatalogError(CatalogErrorKind.GONE, f"{song.replaces} is no longer in sheet {SHEET_EDITIONS}")
        if not edition.drive_folder_id or self._live_file(edition.drive_folder_id) is None:
            raise CatalogError(CatalogErrorKind.NOT_FOUND, f"edition {edition.id} has no folder")
        folders, _ = self._drive_tree(edition.drive_folder_id)
        for file in song.files:
            if song.replaces in file.copied:
                file.target_id = file.copied[song.replaces]
        song.target_folder_id = edition.drive_folder_id
        song.target_folders = {(): edition.drive_folder_id, **folders}

    def _register_replacement(
        self, pending: PendingBulkRegister, song: BulkSong, edition: Optional[Edition], locale: str,
    ) -> None:
        """取代版本的譜的曲目複製好之後：照「有弓法」改版本的備註，再把複本登記到版本整首的聲部與總譜列
        （register_files：沒有的聲部新增一列，換掉的舊檔丟進 Drive 垃圾桶）；中途失敗時以同一個 pending 重送即補齊"""
        if edition is not None:
            notes = with_bowings(edition.notes, locale, song.bowings)
            if notes != edition.notes.strip():
                self.update_record(SHEET_EDITIONS, edition.id, {"notes": notes})
        registration = pending._registrations.get(song.folder.id)
        if registration is None:
            score = next((f for f in song.recognised if f.role is FileRole.SCORE), None)
            registration = PendingRegistration(
                song.replaces, "",
                {f.voice: f.as_copied for f in song.recognised if f.role is FileRole.VOICE},
                score.as_copied if score is not None else None,
                add_voices=True,
            )
            pending._registrations[song.folder.id] = registration
        self.register_files(registration)

    def _shared_folder(self, folder_id: str) -> DriveFile:
        """公演資料夾；譜庫帳號看不到（找不到、在垃圾桶裡或不是資料夾）時丟出沒分享給譜庫帳號"""
        file = self.drive_file(folder_id) if folder_id.strip() else None
        if file is None or file.trashed or file.mime_type != DRIVE_FOLDER_MIME:
            raise CatalogError(CatalogErrorKind.NOT_SHARED, f"cannot see folder {folder_id!r}")
        return file

    def _stored_pdfs(
        self, settings: Mapping[str, str], editions: Sequence[Edition], parts: Sequence[Part], concert_id: str,
    ) -> Dict[str, List[Tuple[DriveFile, Set[str]]]]:
        """譜庫裡的 PDF 依 MD5 分組，各帶它上面各層資料夾的 ID：在「樂譜」或某個版本資料夾底下的，與登記成分譜的；
        「雜項」與公演資料夾底下的不算

        Drive 整個列兩次（全部的資料夾、全部的 PDF，逐頁），不隨曲目數與資料夾層數增加請求；
        譜庫還沒有「樂譜」、版本資料夾與登記時不列。
        """
        homes = {e.drive_folder_id for e in editions if e.drive_folder_id}
        homes.add(settings.get(CLUB_SETTING_SCORES_FOLDER, ""))
        homes.discard("")
        registered = {p.drive_file_id for p in parts if p.drive_file_id}
        if not homes and not registered:
            return {}
        outside = {concert_id, settings.get(CLUB_SETTING_MISC_FOLDER, "")} - {""}
        parents = {
            f.id: f.parents
            for f in self._list_files(f"mimeType = {drive_literal(DRIVE_FOLDER_MIME)} and trashed = false")
        }
        stored: Dict[str, List[Tuple[DriveFile, Set[str]]]] = {}
        for pdf in self._list_files(f"mimeType = {drive_literal(DRIVE_PDF_MIME)} and trashed = false"):
            above = folders_above(pdf.parents, parents)
            if pdf.md5 and not above & outside and (pdf.id in registered or above & homes):
                stored.setdefault(pdf.md5, []).append((pdf, above))
        return stored

    def _drive_tree(self, folder_id: str) -> Tuple[Dict[Tuple[str, ...], str], List[Tuple[Tuple[str, ...], DriveFile]]]:
        """Drive 資料夾底下各層的子資料夾（路徑 → ID）與所有不是資料夾的檔（路徑，檔）；由外而內，每個資料夾一次請求"""
        folders: Dict[Tuple[str, ...], str] = {}
        files: List[Tuple[Tuple[str, ...], DriveFile]] = []
        waiting: List[Tuple[Tuple[str, ...], str]] = [((), folder_id)]
        while waiting:
            path, current = waiting.pop(0)
            for child in self._children(current):
                if child.mime_type == DRIVE_FOLDER_MIME:
                    folders.setdefault(path + (child.name,), child.id)
                    waiting.append((path + (child.name,), child.id))
                else:
                    files.append((path, child))
        return folders, files

    def _resume_song(
        self, song: BulkSong, edition: Edition, pieces: Sequence[Piece], composers: Sequence[Composer],
        parts: Sequence[Part],
    ) -> None:
        """上一次已從這個子資料夾登記的曲目：帶入它的曲目與版本，登記的聲部沿用登記的複本 ID，譜庫裡已有的複本標成做完

        登記的複本以 ID 認；沒登記的（認不出的）以曲目資料夾裡同一路徑的同名檔認。
        """
        song.edition_id = edition.id
        song.target_folder_id = edition.drive_folder_id
        piece = next((p for p in pieces if p.id == edition.piece_id), None)
        if piece is not None:
            song.title, song.arranger, song.distinction = piece.title, piece.arranger, piece.distinction
            song.composer = composer_name(piece, composers)
        here = [p for p in parts if p.edition_id == edition.id and not p.movement_id]
        score = next((p.drive_file_id for p in here if is_true(p.is_score)), "")
        voices = {voice_key(p.instrument_name): p.drive_file_id for p in here if not is_true(p.is_score)}
        for file in song.files:
            if file.role is FileRole.SCORE:
                file.target_id = score
            elif file.role is FileRole.VOICE:
                file.target_id = voices.get(voice_key(file.voice), "")
        if self._live_file(edition.drive_folder_id) is None:
            return
        folders, copies = self._drive_tree(edition.drive_folder_id)
        song.target_folders = {(): edition.drive_folder_id, **folders}
        ids = {copy.id for _, copy in copies}
        names = {(path, copy.name) for path, copy in copies}
        for file in song.files:
            file.done = file.target_id in ids if file.target_id else (file.path, file.file.name) in names

    def _reserve_bulk_ids(self, pending: PendingBulkRegister) -> None:
        """一次要齊還沒有 ID 的複本、曲目資料夾與子資料夾的 ID（重送時都已經有了，不送請求）"""
        wanted: List[Callable[[str], None]] = []
        for song in pending.songs:
            if not song.target_folder_id:
                wanted.append(lambda drive_id, song=song: setattr(song, "target_folder_id", drive_id))
            for file in song.remaining:
                if not file.target_id:
                    wanted.append(lambda drive_id, file=file: setattr(file, "target_id", drive_id))
                for depth in range(1, len(file.path) + 1):
                    key = (song.folder.id, file.path[:depth])
                    if file.path[:depth] not in song.target_folders and key not in pending._folder_ids:
                        pending._folder_ids[key] = ""
                        wanted.append(lambda drive_id, key=key: pending._folder_ids.__setitem__(key, drive_id))
        if wanted:
            for assign, drive_id in zip(wanted, self.drive_ids(len(wanted))):
                assign(drive_id)

    def _write_bulk_rows(self, pending: PendingBulkRegister) -> Dict[str, List[List[str]]]:
        """以一次寫入新增還沒登記的曲目的作曲家、曲目、版本與分譜列，回傳寫入後的各工作表（給曲目資料夾取名）；
        取代版本的譜的曲目不在這裡寫（複製好之後才登記，_register_replacement）"""
        sheets = [SHEET_PIECES, SHEET_COMPOSERS, SHEET_EDITIONS]
        registered = self._write(
            lambda batch: self._plan_bulk_rows(batch, pending), {**dict.fromkeys(sheets, WHOLE), SHEET_PARTS: IDS},
        )
        for song, edition_id in registered:
            song.edition_id = edition_id
        return self._read_named(sheets)

    @staticmethod
    def _plan_bulk_rows(batch: CatalogBatch, pending: PendingBulkRegister) -> List[Tuple[BulkSong, str]]:
        """放進還沒登記的曲目的作曲家、曲目、版本與分譜列，回傳各首曲目與它的版本 ID

        先以複製來源資料夾認出上一次其實已寫進去的（回應沒收到），那幾首不再寫。新的曲目跟譜庫裡已有的或彼此分不出來、
        登記成另一個版本的名稱不合（bulk_named_editions）時什麼都不寫。內容相同而跳過的檔不登記。
        """
        tables = batch.tables
        written = {
            e.source_folder_id: e for e in read_models(tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition) if e.source_folder_id
        }
        registered = []
        new = []
        for song in pending.songs:
            if song.registered or song.replaces:
                continue
            if song.folder.id in written:
                registered.append((song, written[song.folder.id].id))
            else:
                new.append(song)
        if not new:
            return registered
        pieces = read_models(tables[SHEET_PIECES], SHEET_PIECES, Piece)
        composers = read_models(tables[SHEET_COMPOSERS], SHEET_COMPOSERS, Composer)
        edition_rows = numbered_models(tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)
        new_pieces = [song for song in new if not song.edition_of]
        for i, song in enumerate(new_pieces):
            clash = indistinct_piece(song.title, song.composer, song.arranger, song.distinction, pieces, composers)
            twin = next((other for other in new_pieces[:i] if song_key(other) == song_key(song)), None)
            if clash is not None:
                raise _indistinct(clash)
            if twin is not None:
                raise CatalogError(CatalogErrorKind.INDISTINCT, f"{song.title!r} twice in the same concert folder")
        named = bulk_named_editions(new, pieces, [edition for _, edition in edition_rows])
        composer_ids: Dict[str, str] = {}
        for song in new_pieces:
            name = song.composer.strip()
            if not name or name in composer_ids:
                continue
            found = composer_named(name, composers)
            composer_ids[name] = found.id if found is not None else batch.add(SHEET_COMPOSERS, {"name": name})
        for row, edition in edition_rows:
            if edition.id in named:
                for column, value in named[edition.id].values().items():
                    batch.set(SHEET_EDITIONS, row, column, value)
        added_pieces: List[Dict[str, str]] = []
        added_editions: List[Dict[str, str]] = []
        for song in new:
            edition_id = batch.new_id(SHEET_EDITIONS)
            registered.append((song, edition_id))
            piece_id = song.edition_of or batch.new_id(SHEET_PIECES)
            if not song.edition_of:
                added_pieces.append({
                    "id": piece_id, "title": song.title.strip(), "composer_id": composer_ids.get(song.composer.strip(), ""),
                    "arranger": song.arranger.strip(), "distinction": song.distinction.strip(),
                })
            added_editions.append({
                **(song.edition.values() if song.edition_of else {}), "id": edition_id, "piece_id": piece_id,
                "drive_folder_id": song.target_folder_id,
                "source_folder_id": song.folder.id, "notes": t_in(batch.locale, "bulk.bowings") if song.bowings else "",
            })
            for order, file in enumerate(song.recognised, start=1):
                registered_file = file_cells(file.as_copied)
                if file.role is FileRole.SCORE:
                    add_score(batch, edition_id, "", **registered_file)
                else:
                    batch.add(SHEET_PARTS, {
                        "edition_id": edition_id, "instrument_name": file.voice, "sort_order": str(order), **registered_file,
                    })
        add_editions(batch, added_editions, added_pieces)
        return registered

    def _bulk_subfolder(self, pending: PendingBulkRegister, song: BulkSong, path: Tuple[str, ...]) -> str:
        """曲目資料夾裡 path 那層子資料夾的 ID；還沒有的各層以預先要到的 ID 建立"""
        for depth in range(1, len(path) + 1):
            here = path[:depth]
            if here not in song.target_folders:
                folder = self.create_folder(here[-1], song.target_folders[here[:-1]], pending._folder_ids[(song.folder.id, here)])
                song.target_folders[here] = folder.id
        return song.target_folders[path]

    def _copy_file(self, source_id: str, file_id: str, name: str, folder_id: str) -> DriveFile:
        """以預先要到的 ID 把檔複製進 folder_id；上一次其實已經複製了（Drive 回已經存在）時取那一份"""
        try:
            return self._call(lambda: self._drive.copy(source_id, file_id, name, folder_id))
        except CatalogError as error:
            if error.kind is not CatalogErrorKind.EXISTS:
                raise
            return self._call(lambda: self._drive.get_file(file_id))

    # --- 整理譜庫 ---

    def reorganize_plan(self, root_folder_id: str) -> ReorganizePlan:
        """讀譜庫目錄與 Drive，算出整理譜庫的計畫（core/catalog_reorganize.py 的規則）；只讀，不動 Drive 與試算表

        試算表列出工作表名稱一次、讀一次；Drive 列出根資料夾與「樂譜」的資料夾各一次，不在這兩處的版本資料夾與它們的
        各層上層各讀一次（讀過的不再讀），有檔登記到樂章的版本資料夾與列出的資料夾各逐層列出一次
        （每層子資料夾一次請求，同一個資料夾只列一次）；「樂譜」裡跟多版本曲目的曲目資料夾同名、沒登記的資料夾
        各列出一次，看是不是空的（same_named_folders）。還沒有「樂譜」時不建立，整理時才建。

        Args:
            root_folder_id: 譜庫根資料夾的 Drive ID

        Returns:
            整理的計畫

        Raises:
            CatalogError: 讀不到；沒設定根資料夾時為找不到
        """
        if not root_folder_id:
            raise CatalogError(CatalogErrorKind.NOT_FOUND, f"{CATALOG_ROOT_FOLDER_ID_KEY} is empty")
        settings, (piece_rows, composer_rows, edition_rows, movement_rows, part_rows), locale = self._club_settings_with(
            SHEET_PIECES, SHEET_COMPOSERS, SHEET_EDITIONS, optional=(SHEET_MOVEMENTS, SHEET_PARTS),
        )
        self._misc_folder_id = settings.get(CLUB_SETTING_MISC_FOLDER, "")
        editions = read_models(edition_rows, SHEET_EDITIONS, Edition)
        parts = read_models(part_rows, SHEET_PARTS, Part)
        folders: Dict[str, DriveFile] = {}
        missing: Set[str] = set()
        scores = self._live_file(settings[CLUB_SETTING_SCORES_FOLDER]) if settings.get(CLUB_SETTING_SCORES_FOLDER) else None
        folder_query = f"mimeType = {drive_literal(DRIVE_FOLDER_MIME)}"
        root_folders = self._children(root_folder_id, folder_query)
        scores_folders = self._children(scores.id, folder_query) if scores is not None else []
        for folder in root_folders + scores_folders + ([scores] if scores is not None else []):
            folders[folder.id] = folder
        for edition in editions:
            current = edition.drive_folder_id
            for _ in range(MAX_PATH_DEPTH):
                if not current or current == root_folder_id or current in missing:
                    break
                if current not in folders:
                    found = self._live_file(current)
                    if found is None:
                        missing.add(current)
                        break
                    folders[current] = found
                current = folders[current].parents[0] if folders[current].parents else ""
        trees: Dict[str, List[Tuple[Tuple[str, ...], str, List[DriveFile]]]] = {}

        def tree(folder_id: str) -> List[Tuple[Tuple[str, ...], str, List[DriveFile]]]:
            """資料夾逐層列出的樣子（同一個資料夾只列一次）"""
            if folder_id not in trees:
                trees[folder_id] = self._folder_tree(folder_id)
            return trees[folder_id]
        split = {part.edition_id for part in parts if part.movement_id.strip() and part.drive_file_id.strip()}
        for edition in editions:
            if edition.id in split and edition.drive_folder_id in folders:
                tree(edition.drive_folder_id)
        pieces = read_models(piece_rows, SHEET_PIECES, Piece)
        composers = read_models(composer_rows, SHEET_COMPOSERS, Composer)
        drive = DriveState(
            root_folder_id, scores.id if scores is not None else "",
            scores.name if scores is not None else t_in(locale, _ROOT_FOLDER_NAMES[CLUB_SETTING_SCORES_FOLDER]),
            self._misc_folder_id, tuple(f for f in root_folders if f.id != self._misc_folder_id),
            tuple(scores_folders), folders, dict(trees),
        )
        drive = replace(drive, empty_folders=frozenset(
            folder_id for folder_id in same_named_folders(drive, locale, pieces, composers, editions)
            if not self._children(folder_id)
        ))
        plan = reorganize_plan(
            drive, locale, pieces, composers, editions, read_models(movement_rows, SHEET_MOVEMENTS, Movement), parts,
        )
        listed = [step.folder_id for card in plan.cards for step in card.folders]
        listed += [folder.folder_id for folder in plan.loose]
        return with_file_counts(plan, {
            folder_id: sum(len(pdfs) for _, _, pdfs in tree(folder_id)) for folder_id in listed
        })

    def reorganize(self, pending: PendingReorganize) -> None:
        """照整理譜庫的計畫與選擇搬移、改名、分開混在一起的樂章、登記與移到「雜項」；檔案與資料夾的 ID 不變

        依序做：每首曲目勾了的資料夾（要收進還沒有的曲目資料夾時先在「樂譜」裡建立，還沒有「樂譜」時先建立並記進社團設定），
        再把勾了的樂章的檔一份一份搬進樂章資料夾（還沒有的子資料夾先一次要齊 ID，以 make_subfolders 建立，同存入），
        再做還沒登記的資料夾：登記為曲目的經 tag_folder_as_piece 新建曲目（沿用這個資料夾），再搬進「樂譜」、
        改成照規則的名稱；移到「雜項」的搬進「雜項」（還沒有時建立並記進社團設定），名稱不改。
        每個資料夾一個 Drive 請求同時改名與搬移；做好一個就記在 pending。

        Args:
            pending: 要做的；上一次失敗時傳入同一個

        Raises:
            CatalogError: 寫不進去，以同一個 pending 再呼叫一次即可補齊；登記的曲目跟已有的一首分不出來時為分不出來
        """
        plan, choices = pending.plan, pending.choices
        for card in plan.cards:
            for step in card.folders:
                if step.folder_id not in choices.names or step.folder_id in pending._done:
                    continue
                if step.target is FolderTarget.SCORES:
                    parent = self._reorganize_scores(pending)
                else:
                    parent = self._reorganize_piece_folder(pending, card.piece_id, card.piece_folder_id,
                                                           card.piece_folder_name)
                self._relocate(step.folder_id, step.parents, parent, choices.names[step.folder_id].strip() or step.name)
                pending._done.add(step.folder_id)
        self._split_movements(pending)
        for folder in plan.loose:
            if folder.folder_id in pending._done:
                continue
            if folder.folder_id in choices.register:
                self._register_loose_folder(pending, folder.folder_id, folder.parents)
            elif folder.folder_id in choices.misc:
                if not pending._misc_id:
                    pending._misc_id = self.misc_folder(plan.root_folder_id, pending._misc)
                self._relocate(folder.folder_id, folder.parents, pending._misc_id)
            pending._done.add(folder.folder_id)

    def _split_movements(self, pending: PendingReorganize) -> None:
        """把勾了的混在一起的樂章的檔搬進樂章資料夾（檔名不改），搬好一份記一份"""
        chosen = set(pending.choices.movements)
        splits = [split for card in pending.plan.cards for split in card.movements if split.key in chosen]
        if pending._subfolder_ids is None:
            missing = sorted({
                spot for split in splits for file in split.files
                for spot in missing_folders(split.edition_folder_id, split.subfolders, file.folders)
            })
            pending._subfolder_ids = dict(zip(missing, self.drive_ids(len(missing)))) if missing else {}
        for split in splits:
            for file in split.files:
                if file.file_id in pending._done:
                    continue
                folder = self.make_subfolders(
                    split.edition_folder_id, file.folders, split.subfolders, pending._subfolder_ids, pending._made,
                )
                self._relocate(file.file_id, file.parents, folder)
                pending._done.add(file.file_id)

    def _reorganize_scores(self, pending: PendingReorganize) -> str:
        """整理時的「樂譜」：計畫裡有就用它，沒有時建立並記進社團設定（只建一次）"""
        if not pending._scores_id:
            pending._scores_id = self.scores_folder(pending.plan.root_folder_id, pending._scores)
        return pending._scores_id

    def _reorganize_piece_folder(self, pending: PendingReorganize, piece_id: str, folder_id: str, name: str) -> str:
        """整理時版本要收進的曲目資料夾：已有就用它，沒有時在「樂譜」裡以預先要到的 ID 建立（重送時取已建好的那個）"""
        if folder_id:
            return folder_id
        scores = self._reorganize_scores(pending)
        ids = pending._piece_folder_ids.setdefault(piece_id, EditionFolderIds())
        return self._create_piece_folder(name, scores, ids)

    def _register_loose_folder(self, pending: PendingReorganize, folder_id: str, parents: Sequence[str]) -> None:
        """把還沒登記的資料夾登記為曲目（沿用這個資料夾），再搬進「樂譜」、改成照譜庫裡的曲目列取的名稱"""
        if folder_id not in pending._places:
            piece = pending.choices.register[folder_id]
            pending._places[folder_id] = PendingPlace(
                title=piece.title.strip(), composer=piece.composer, arranger=piece.arranger,
                distinction=piece.distinction, folder_id=folder_id,
            )
        piece_id = self.tag_folder_as_piece(pending._places[folder_id])
        if folder_id not in pending._names:
            piece_rows, composer_rows = self._read_sheets(SHEET_PIECES, SHEET_COMPOSERS)
            piece = next(p for p in read_models(piece_rows, SHEET_PIECES, Piece) if p.id == piece_id)
            pending._names[folder_id] = piece_folder_name(
                piece, read_models(composer_rows, SHEET_COMPOSERS, Composer), pending.plan.locale,
            )
        self._relocate(folder_id, parents, self._reorganize_scores(pending), pending._names[folder_id])

    def _relocate(self, folder_id: str, parents: Sequence[str], parent: str, name: str = "") -> None:
        """把資料夾搬進 parent、離開原本所在的 parents，name 不是空字串時一併改名（一個請求，重送也一樣）"""
        self._call(lambda: self._drive.rename_or_move(
            folder_id, name=name, add_parent=parent, remove_parents=[p for p in parents if p != parent],
        ))

    # --- 關口的呼叫 ---

    def _read_named(self, sheets: Sequence[str]) -> Dict[str, List[List[str]]]:
        """以一次請求讀多張工作表的全部列（含標題列），依工作表名稱交回"""
        return dict(zip(sheets, self._read_sheets(*sheets)))

    def _read_sheets(self, *sheets: str) -> List[List[List[str]]]:
        """以一次請求讀多張工作表的全部列（含標題列）"""
        return self._call(lambda: self._sheets.read_ranges([sheet_range(sheet, WHOLE) for sheet in sheets]))

    def _read_taken_in(self, *sheets: str, optional: Sequence[str] = ()) -> List[List[List[str]]]:
        """先收進人在頁上改的，再交出多張工作表的全部列（含標題列）：新建之前的檢查要看得到人在頁上改過的名稱；
        optional 是舊的譜庫目錄可能還沒有的，接在後面，不存在時沒有列"""
        return self._write(
            lambda batch: [batch.tables.get(sheet, []) for sheet in (*sheets, *optional)],
            dict.fromkeys(sheets, WHOLE), dict.fromkeys(optional, WHOLE),
        )

    def _children(self, folder_id: str, *conditions: str) -> List[DriveFile]:
        """列出 Drive 資料夾裡符合 conditions（Drive 查詢條件，以 and 連接）的全部檔案，不含垃圾桶裡的"""
        query = " and ".join([f"{drive_literal(folder_id)} in parents", *conditions, "trashed = false"])
        return self._list_files(query)

    def _folder_tree(self, folder_id: str) -> List[Tuple[Tuple[str, ...], str, List[DriveFile]]]:
        """Drive 資料夾與底下各層子資料夾，每個一項：（在資料夾裡的路徑，ID，裡面的 PDF）；資料夾本身的路徑是空的

        由外而內逐層列出，每個資料夾一次請求；子資料夾依名稱排序。
        """
        tree = []
        pending: List[Tuple[Tuple[str, ...], str]] = [((), folder_id)]
        while pending:
            path, current = pending.pop(0)
            contents = self.folder_contents(current)
            tree.append((path, current, contents.pdfs))
            pending += [(path + (folder.name,), folder.id) for folder in contents.folders]
        return tree

    def drive_file(self, file_id: str) -> Optional[DriveFile]:
        """Drive 上一個檔現在的樣子（一次請求；在垃圾桶裡的也取得到）；已經沒有時為 None

        Raises:
            CatalogError: 讀不到
        """
        try:
            return self._call(lambda: self._drive.get_file(file_id))
        except CatalogError as error:
            if error.kind is CatalogErrorKind.NOT_FOUND:
                return None
            raise

    def _live_file(self, file_id: str) -> Optional[DriveFile]:
        """Drive 上還在（不在垃圾桶）的檔；已經沒有或在垃圾桶裡時為 None"""
        file = self.drive_file(file_id)
        return None if file is None or file.trashed else file

    def _list_files(self, query: str) -> List[DriveFile]:
        """列出符合查詢的全部檔案（逐頁請求）"""
        files: List[DriveFile] = []
        token = ""
        while True:
            listing = self._call(lambda: self._drive.list_files(query, token))
            files.extend(listing.files)
            token = listing.next_page_token
            if not token:
                return files

    def in_one_go(self, act: Callable[[], T]) -> T:
        """先問再動手的幾個請求當成一個：中間達到用量上限時不在那裡等，等過之後從頭問起，不拿等之前問到的動手（LibraryFiles.act）

        Args:
            act: 問了就動手；可能呼叫好幾次
        """
        if self._is_in_one_go:
            return act()

        def once() -> T:
            """做一次，中間不等"""
            self._is_in_one_go = True
            try:
                return act()
            finally:
                self._is_in_one_go = False
        return self._call(once)

    def _call(self, request: Callable[[], T]) -> T:
        """送出一次關口呼叫（寫入是連同之前的讀取）；遇到 429 依指數退避等一下再送，寫的時候別台先寫了的馬上從讀取重來，再不行才等，
        超過重試次數就丟出最後一次的錯誤。在 in_one_go 裡的不等，由它從頭來"""
        waits = {
            CatalogErrorKind.RATE_LIMITED: [self._first_wait * 2 ** attempt for attempt in range(self._rate_limit_retries)],
            CatalogErrorKind.OUTRUN: list(_OUTRUN_WAITS),
        }
        while True:
            try:
                return request()
            except CatalogError as error:
                if self._is_in_one_go or not waits.get(error.kind):
                    raise
                self._sleep(waits[error.kind].pop(0))


def _page_trouble(page: Union[BlockedPage, FailedPage]) -> SheetTrouble:
    """給人看的一頁停了：欄被移動過，或收進時出錯"""
    if isinstance(page, BlockedPage):
        return SheetTrouble(SheetTroubleKind.PAGE_MOVED, page.page, page.column, page.found, page.expected)
    return SheetTrouble(SheetTroubleKind.PAGE_FAILED, page.page, detail=page.message)
