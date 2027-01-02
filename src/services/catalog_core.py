# -*- coding: utf-8 -*-
"""
譜庫核心：讀寫譜庫的唯一入口，沒有畫面（規格 #155 的〈譜庫核心〉、ADR 0009）

    - 讀：view 是現在的譜庫，不會變；改了之後是另一份。譜在這台電腦的哪裡是 score_path
    - 改：每個操作一個方法，回來時已經寫進這台電腦；做不成時丟出例外，譜庫維持原本的樣子
    - 通知：改了之後呼叫 subscribe 的函式，在做這件事的執行緒；畫面自己轉回主執行緒
    - 打開時的事：trouble 是譜庫讀不出來，unfinished 是上次沒匯入完的
    - Google：給了 remote 的是 Google 上的譜庫，start 之後在背後讀進全部的內容、把譜抄下來（services/catalog_mirror.py），
      這台電腦改的停手一下就送出去（services/catalog_sending.py），譜也傳上去（services/catalog_uploads.py）；
      做到哪裡是 status，變了呼叫 subscribe_status 的函式。點到的那首以 fetch_first 先抄

畫面只透過它讀寫，不碰檔案、試算表與 Drive。每個操作都是一個 plan：看著現在的內容，把改動放進 SheetEdits，
經 _change 一次套用、一次寫下，所以只會整個做完或整個沒做。旋轉是連續的，先由 rotating 記著，停手才存成一次改動。從 Google 讀到的跟這台電腦改了的合在一起
（core/catalog_merge.py）。可以在背景執行緒呼叫。

使用範例：
    core = CatalogCore(os.path.join(LOCAL_CATALOGS_DIR, LOCAL_ONLY_CATALOG), FileService(), LOCALE_ZH_TW)
    batch, = core.read_batches(["/home/me/望春風"]).batches
    piece_id = core.import_piece(batch.drafts[0].chosen())
    piece = core.view.piece(piece_id)
    core.score_path(piece.voices[0].md5)

    core = CatalogCore(folder, FileService(), LOCALE_ZH_TW, Remote(connect, BackgroundJobs()), device="9f2c61d0")
    core.start()
    core.status.unsent
"""
import os
import threading
import uuid
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import Enum
from functools import wraps
from types import MappingProxyType
from typing import (
    Any, Callable, Collection, ContextManager, Deque, Dict, FrozenSet, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple,
    TypeVar,
)

from core.catalog_answers import again_open, answered, check_can_recall, rejoined, with_reopened, without_answered
from core.arrival_steps import whole_units
from core.catalog_arrivals import Plan, Source, again, placed_by, taken_back, without_brought
from core.catalog_conflicts import Conflict, filled_there, still_open, undecided_rows
from core.catalog_constants import (
    CHANGED_ON_SHEET, CORE_SHEETS, SHEET_EDITIONS, SHEET_PAGE_RECORD, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES, STAMPS,
)
from core.catalog_cuts import CutDraft, cut_made, moved_cuts, take_cut
from core.catalog_decisions import Answered, Decision, Retyped
from core.catalog_drive_bin import (
    bin_tasks, left_to_throw, pieces_coming_back, unseen_files, with_others_change, with_overwritten, with_own_change,
)
from core.catalog_drive_names import DriveNames
from core.catalog_edits import SheetEdits
from core.catalog_elsewhere import Elsewhere, FromPages, ToChoose, Unread, removal_of
from core.catalog_elsewhere import found as found_elsewhere
from core.catalog_expiry import CLEAN_EVERY, is_brought_over, with_expired_gone
from core.catalog_gone_titles import rows_thrown, with_gone_titles
from core.catalog_item_credits import one_by_item
from core.catalog_lost import Tabs, leaves_pages, listed_on_pages
from core.catalog_merge import Merged, typed_over, without_base
from core.catalog_models import DriveFile, WholeCatalog
from core.catalog_reconcile import Reconciled, reconciled
from core.catalog_renames import (
    given_names, rename_tasks, with_known_names, with_language_chosen, with_lost_names, with_moved, with_removed_names,
    with_replaced_names, with_taken_folders, with_unsure_places, without_moved_home,
)
from core.catalog_scores import (
    REPLACED, ScorePlace, SeenContent, WantedScore, as_on_drive, same_scores, score_place, seen_contents, seen_since, wanted_scores,
    with_contents,
)
from core.catalog_rows import Row, Rows
from core.catalog_same_moves import same_moves
from core.catalog_shared_scores import OneScore, renumbered, shared_scores, with_left_scores, with_one_score
from core.catalog_state import CatalogState, rows_of, with_discarded
from core.catalog_status import CatalogStatus, StatusKind, Why
from core.catalog_steps import STEPS_KEPT, Answer, Area, Spot, Step
from core.catalog_strange_files import with_contents_told
from core.catalog_take_back import OldScore, gone_between, once_thrown, with_new, with_returned_empty
from core.catalog_take_in_report import TakeInReport, UnreadCell
from core.catalog_taken import with_taken, without_seen
from core.catalog_taken_items import TakenItem
from core.catalog_thrown import Thrown
from core.catalog_trees import with_a_place, without_gone_movements
from core.catalog_trouble import Trouble, TroubleKind
from core.catalog_twins import with_new_twins
from core.catalog_undo import Reverted, joined, reverted, step_between, with_followed, with_merged_composers, with_places
from core.catalog_unread import Cell, Seen, changed_since, still_listed, with_edit
from core.catalog_unsent import (
    Outgoing, acknowledged, outgoing, settled, unsent_places, with_fingerprints, without_unseen, written, written_again,
)
from core.catalog_unsent_scores import (
    held_parts, outdated_fingerprints, put_over, replaced_contents, still_wanted, unmarked_parts, untold_parts, wanted_uploads, with_changes,
    with_kept_scores, with_merged, with_told, with_untold, without_ours,
)
from core.catalog_view import CatalogView
from core.club_settings import retype_setting, set_file_format, set_voice_language
from core.constants import OrchestraType
from core.file_owners import file_of, one_owner_each, same_files, undecided_scores
from core.instrument_edits import Changed, InstrumentField, choose_section, set_words
from core.models import Headcount
from core.movement_folder_steps import with_kept_folders, with_left_over
from core.old_library import Known
from core.piece_edits import set_info
from core.piece_info import InfoField
from core.publish_state import without_logged
from core.score_edits import remove_row
from core.score_rows import ShiftedScore, shifted_scores, with_scores_of_both
from core.voice_edits import NotThere, add_voice, move_voice, remove_voice, rename_voice, set_headcount, set_section, use_preset
from services.archives import Archives, unpacked_folder
from services.catalog_arrivals import ArrivalActions, ArrivalMover, Arriving, Over
from services.catalog_mirror import CatalogMirror
from services.catalog_renames import DriveRenames
from services.catalog_sending import CatalogSending
from services.catalog_service import CatalogService
from services.catalog_trash import DriveTrash
from services.catalog_uploads import ScoreUploads
from services.catalog_writer import ByCore, CatalogBatch
from services.concert_actions import ConcertActions
from services.cut_desk import CutDesk
from services.exporter import Exporter
from services.file_service import FileService
from services.google_link import GoogleLink, Halt, Remote, Turn
from services.import_actions import ImportActions
from services.loan_actions import LoanActions
from services.local_catalog import Kept, LocalCatalog
from services.publish_notes import PublishNotes
from services.rotate_desk import CannotTurn, RotateDesk
from services.score_actions import ScoreActions
from services.score_supply import ScoreSupply, Supply

T = TypeVar("T")

# 從 Google 收進來的記最近幾次：人打字打到一半時，看得出哪一格是別處改的
_TAKEN_IN_KEPT = 50


class CatalogReadOnly(Exception):
    """這次不能改譜庫；原因見 CatalogCore.trouble"""


def _random_id() -> str:
    """抽一個 16 碼的編號（十六進位）：離線時沒有別台電腦的編號可以對照，要長到不會撞"""
    return uuid.uuid4().hex[:16]


def _local_now() -> datetime:
    """這台電腦的現在，帶時區"""
    return datetime.now().astimezone()


@dataclass(frozen=True)
class Travelled:
    """復原或重做了一步

    Attributes:
        spot: 改在哪裡
        skipped: 有幾處之後被別台電腦改過，沒有動；stayed 的不算在裡面
        is_changed: 有改回去的；全部都被別台電腦改過時是 False
        stayed: 換到別的聲部、別首的譜，原本的地方放不回去，還留在那裡的
    """
    spot: Spot
    skipped: int = 0
    is_changed: bool = True
    stayed: Tuple[ScorePlace, ...] = ()


class Emptying(NamedTuple):
    """刪掉、拿回去的，從 Google 拿到哪裡了

    Attributes:
        files: Drive 上還有幾份譜沒丟；要人選的不算
        is_going: 放著就會拿完（試算表的列、譜與空的資料夾）；斷線、登入過期、試過幾次都沒成的是 False
        is_busy: 達到 Google 的用量上限，過一會兒才接著做
    """
    files: int = 0
    is_going: bool = False
    is_busy: bool = False


class Choosing(Enum):
    """選了一處之後"""
    DONE = "done"        # 做好了，復原得回來
    WAITING = "waiting"  # 記下了，跟著下一次送出做；不能復原
    GONE = "gone"        # 已經不是那一回事，沒有做


class _Together(threading.local):
    """這個執行緒正在做什麼

    Attributes:
        mark: 在「算一步」的那一段裡時，併成的那一步以它認出來（one_step）；不在時是空字串
        is_turning: 正在把轉好的放進譜庫
    """
    mark = ""
    is_turning = False


class _TurnFirst(Exception):
    """要換的內容會動到轉到一半的那一份，或該排在它後面：還沒換，先存好它（_after_turning）"""


def _after_turning(change: Callable[..., T]) -> Callable[..., T]:
    """換內容的操作都包著它：轉到一半的要先存好時（_TurnFirst）存好，再從頭做一次；這時什麼都還沒換。沒包的，測試一轉就會丟出來

    包著的另外丟得出 OSError：轉好的寫不進這台電腦，這次也不換，先後才不會亂，也不會蓋掉轉到一半的
    """
    @wraps(change)
    def whole(core: "CatalogCore", *args: Any, **kwargs: Any) -> T:
        """做到不必再存為止"""
        while True:
            try:
                return change(core, *args, **kwargs)
            except _TurnFirst:
                core._save_turned()
    return whole


@dataclass
class _Unfinished:
    """還在做的一步（one_step）清掉了哪些可以重做的；做到最後等於沒有改時放回去

    Attributes:
        undone: 清掉的
        turns: 這一步上次改完時是第幾次（CatalogCore.turns）；之後別的執行緒也改過的話，清掉的就不放回去
        start: 這一步的第一件做之前的內容；還沒做時為 None
    """
    undone: Tuple[Step, ...] = ()
    turns: int = -1
    start: Optional[Rows] = None


class _Wanted(NamedTuple):
    """這台電腦該有的譜，與照哪一份內容算的"""
    rows: Rows
    scores: Sequence[WantedScore]


@dataclass(frozen=True)
class _Delivery:
    """送一次：跟 Google 上的合好的、要寫哪幾格，與每張工作表的 ID"""
    found: Reconciled
    out: Outgoing
    tabs: Mapping[str, str]
    untold: Mapping[str, str] = MappingProxyType({})  # 要再寫一次讓別台看到的（core/catalog_unsent_scores.py 的 untold_parts）


def _listen(listeners: List[Callable[[], None]], listener: Callable[[], None]) -> Callable[[], None]:
    """把 listener 加進去，交出拿掉它的函式"""
    listeners.append(listener)

    def stop() -> None:
        """不再聽"""
        if listener in listeners:
            listeners.remove(listener)
    return stop


class CatalogCore(ImportActions, ScoreActions, ConcertActions, LoanActions, PublishNotes, ArrivalActions):
    """一個譜庫；匯入在 services/import_actions.py，換譜、刪除與找回在 services/score_actions.py，演出在 services/concert_actions.py，
    外借在 services/loan_actions.py，發譜發到哪裡了在 services/publish_notes.py，沒登入時整理的併進來在 services/catalog_arrivals.py"""

    def __init__(
        self, folder: str, files: FileService, locale: str, remote: Optional[Remote] = None, device: str = "",
        now: Optional[Callable[[], datetime]] = None, arriving: Optional[Arriving] = None,
    ):
        """打開這台電腦上的那一份；接 Google 的之後另外呼叫 start

        Args:
            folder: 譜庫在這台電腦上的資料夾；還沒有時第一次改動才建
            files: 檔案服務
            locale: 還沒有內容時，新譜庫的欄位語言
            remote: Google 那一邊；只在這台電腦的譜庫沒有
            device: 這台電腦的代號（services/this_computer.py），改過的列記著是在哪裡改的
            now: 現在幾點，帶時區；省略時用 remote 的時鐘，沒有 remote 時用系統的
            arriving: 沒登入時整理的那一份，讀到譜庫裡有什麼之後併進來；沒有時省略
        """
        self._files = files
        self._device, self._now = device, now or (remote.jobs.now if remote is not None else _local_now)
        self._store = LocalCatalog(folder, files)
        self._archives = Archives(files, unpacked_folder(os.path.dirname(folder)))
        self._lock = threading.Lock()
        self._turns, self._together = 0, _Together()
        self._known_of: Optional[Tuple[CatalogState, Known]] = None  # 上次算 known 時的內容
        self._joined_twins: Dict[str, str] = {}  # 不必問、已經併掉的：自己的那一首 → 另一首
        self._joined_untold: List[str] = []  # 併到哪幾首，還沒跟人說
        self._unfinished_steps: Dict[str, _Unfinished] = {}  # 還在做的那幾步，以 Step.mark 認
        self._listeners: List[Callable[[], None]] = []
        self._status_listeners: List[Callable[[], None]] = []
        opened = self._store.open(locale)
        self._state = opened.state
        self._old_steps = len(self._state.steps)  # 最底下這幾步不是人這次打開之後做的：背後放進來的接在它們後面
        self._base = opened.base
        self._cuts = CutDesk(self._store, lambda: self._state, self._now, _random_id, opened.drafts)
        self._rotating = RotateDesk(self._store, self._lock, self._content_of, self._put_turned, self._tell_turned, opened.turns)
        self._turned_in = ""             # 最近按的旋轉在哪一段「算一步」裡（Step.mark）；不在時為空字串
        self._trouble = opened.trouble
        self._elsewhere: Optional[Tuple[CatalogState, FromPages, Elsewhere]] = None  # 算好的，內容換了再算
        self._pages = FromPages()        # 最近一次從給人看的頁收進時沒有收的
        self._seen_unread: Seen = {}     # 列出來過的、看不懂的每一格，與之後人在這台電腦上改了什麼
        self._left_pages = False         # 上一次送的時候沒有動給人看的頁：要等人選，再送也一樣
        self._follow_pages = False       # 剛把不見的放回去，頁要再送一次才跟上
        self._to_compare = False         # 要人選的那一處人又改了：要重新跟 Google 上的比一次
        self._on_drive: Mapping[str, SeenContent] = {}   # 登記的每一份譜，試算表寫的內容與 Drive 上真的是什麼
        self._differing: Dict[str, SeenContent] = {}     # 其中兩邊不同的；舊版泠靈沒有寫的不算
        self._just_put: Set[str] = set()  # 這次讀譜庫目錄以來，這台電腦換過內容的分譜
        self._in_files: Dict[str, str] = {}  # Drive 檔的 ID → 看到裡面真的是哪個內容；之後這台又換過的拿掉
        self._unsent: Set[Tuple[str, str]] = set()
        self._wanted: Optional[_Wanted] = None    # 這台電腦該有的譜；還沒算過時為 None
        self._link: Optional[GoogleLink] = None
        self._mirror: Optional[CatalogMirror] = None
        self._sending: Optional[CatalogSending] = None
        self._uploads: Optional[ScoreUploads] = None
        self._trash: Optional[DriveTrash] = None
        self._renames: Optional[DriveRenames] = None
        self._mover: Optional[ArrivalMover] = None
        self._is_source_unread = False   # 沒登入時整理的那一份這次讀不出來：不能當成已經清掉了
        self._names = DriveNames()       # 每一首在 Drive 上該叫什麼
        self._taken_in: Deque[Tuple[int, Rows, Rows]] = deque(maxlen=_TAKEN_IN_KEPT)  # 每次收進來的：第幾份 view，之前與之後
        self._fresh_files: Set[str] = set()  # 這台電腦剛傳好、試算表還不知道的 Drive 檔：別台動不到，不必再看
        self._seen_files: Set[str] = set()   # 這一次送之前問過 Drive 的檔，連同不必問的
        self._strange: Set[str] = set()      # 其中要拿掉登記、裡面卻是這台電腦沒看過的內容的分譜
        self._put_over: Set[str] = set()     # 這台電腦換好之後，別處又換過的分譜
        self._given: Dict[str, str] = {}  # 打開之後這台電腦在 Drive 上取過的檔名（core/catalog_renames.py 的 with_known_names）
        self._page_counts: Dict[str, int] = {}  # 看過的譜有幾頁
        self._sizes: Dict[str, int] = {}        # 看過的譜多大
        self._held = 0                   # 正在抄譜進來、還沒寫進譜庫的有幾件：這時不清譜檔
        if remote is not None and not self._read_only:
            self._link = GoogleLink(remote, self._tell_status)
            keeper = _Keeper(self)
            self._mirror = CatalogMirror(self._store, self._link, remote, keeper, self._tell_status)
            self._sending = CatalogSending(
                self._link, remote.jobs, keeper, self._mirror.read_again, self._mirror.note_sent, self._tell_status,
            )
            self._uploads = ScoreUploads(
                self._store, self._link, keeper, self._now, self._after_upload,
                lambda md5: self._mover is not None and md5 in self._mover.source.scores,
            )
            self._trash = DriveTrash(self._store, self._link, keeper, self._now, self._uploading, self._tell_status)
            self._renames = DriveRenames(self._link, keeper, self._uploading, self._tell_status)
            for member in (self._mirror, self._sending, self._uploads, self._trash, self._renames):
                self._link.join(member)
            self._is_source_unread = arriving is not None and arriving.local.trouble_path != ""
            if arriving is not None and arriving.local.source.units:
                self._take_from(arriving)
            else:  # 已經放進別的譜庫了：在這裡拿回去過的不能重做，不然兩邊都有
                self._state = replace(self._state, undone=tuple(step for step in self._state.undone if not step.brought))
            uploads = {**opened.state.uploads, **unmarked_parts(opened.state, opened.base, self._has_score)}
            self._state = replace(self._state, uploads=still_wanted(
                uploads, opened.state.rows, opened.base, opened.state.known_on_drive,
            ))
            self._look_over()
        self._can_clean, self._cleaned = opened.can_clean, None  # 清得了譜檔；上次什麼時候清的
        self._view = CatalogView(self._state)
        importing, there = opened.importing, {part["md5"] for part in self._state.rows[SHEET_PARTS].values()}
        is_done = importing is None or importing.scores and there.issuperset(importing.scores)  # 寫好才當掉的
        self._unfinished = () if is_done else importing.titles
        with self._lock:
            self._clean_up()
        if not self._read_only:
            self._try_to_save_turned()  # 上次當掉、沒存到的；已經存好、只是沒來得及拿掉那個檔的，這時拿掉

    # --- 讀 ---

    @property
    def view(self) -> CatalogView:
        """現在的譜庫"""
        return self._view

    @property
    def name(self) -> str:
        """Google 上的譜庫叫什麼；只在這台電腦的、還沒讀到的是空字串"""
        return self._state.name

    @property
    def trouble(self) -> Optional[Trouble]:
        """打開時出了什麼事；沒事時為 None"""
        return self._trouble

    @property
    def unfinished(self) -> Tuple[str, ...]:
        """上次關掉或當掉時匯入到一半、沒有放進來的那一首的曲名；沒有時為空字串。只有那之後第一次打開說得出來"""
        return self._unfinished

    def score_path(self, md5: str) -> str:
        """一份譜在這台電腦的哪裡（樂器表一列的 md5）；不在這台電腦上時為空字串。只能讀，不能改"""
        return self._store.score_path(md5)

    def supplied(self, scores: Sequence[OldScore], should_stop: Callable[[], bool]) -> Iterator[Tuple[OldScore, Supply]]:
        """一份一份交出這幾個內容在這台電腦的哪裡，還沒抄下來的先向 Google 要（services/score_supply.py）；在背景執行緒用。交到最後之前
        都不清譜檔，背後換掉、刪掉了也讀得到

        Args:
            scores: 要哪幾份內容
            should_stop: 人要不要停；要停時丟出 Stopped
        """
        with self._holding():
            yield from ScoreSupply(self._store, lambda: self._link).each(scores, should_stop)

    @property
    def exporter(self) -> Exporter:
        """把譜寫到人選的資料夾（services/exporter.py）；要寫哪些由 core/score_export.py 照檢視列出來"""
        return Exporter(self._files, self.supplied)

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        """譜庫每次改了之後呼叫 listener，在做這件事的執行緒

        Returns:
            不再聽時呼叫的函式；呼叫幾次都可以
        """
        return _listen(self._listeners, listener)

    # --- 跟 Google 上的那一份 ---

    @property
    def status(self) -> CatalogStatus:
        """讀到哪裡、還有幾處沒送、幾份譜沒抄下來、出了什麼事；只在這台電腦的譜庫一律是沒登入"""
        if self._mirror is not None:
            return self._google_status()
        if self._read_only:
            newer = self._trouble.kind is TroubleKind.NEWER
            return CatalogStatus(StatusKind.UNREADABLE, why=Why.NEWER if newer else Why.NOT_STORED)
        return CatalogStatus(StatusKind.SIGNED_OUT)

    def _google_status(self) -> CatalogStatus:
        """讀與抄的那一邊說的，加上還沒送的：沒傳上去的先說，再來是正在傳、正在抄"""
        status, failed = self._mirror.status, (*self._uploads.not_sent, *self._trash.not_back)
        not_arrived, not_renamed = self._uploads.not_arrived, self._renames.not_renamed
        unsent = self._unsent - {(SHEET_PARTS, each.place.part_id) for each in (*failed, *not_arrived)}
        unsent |= {(SHEET_PIECES, piece_id) for piece_id in self._renames.waiting}
        unsent |= {(SHEET_PARTS, self._rotating.waiting)} if self._rotating.waiting else set()  # 轉了還沒存的，存好就送
        failed = (*failed, *not_renamed)
        trouble, to_choose, arrivals = self._sending.trouble, len(self.elsewhere.to_choose), self.arrivals
        troubles = tuple(dict.fromkeys((*status.troubles, *((trouble,) if trouble else ()))))
        kind = status.kind
        if kind in (StatusKind.DOWNLOADING, StatusKind.INCOMPLETE, StatusKind.NOT_UPDATED, StatusKind.COMPLETE):
            if failed or not_arrived:
                kind = StatusKind.INCOMPLETE
            elif self._is_held:
                kind = StatusKind.UNDECIDED
            elif (unsent or self._state.waiting) and not self._sending.is_stuck:
                kind = StatusKind.UPLOADING
            elif kind is StatusKind.COMPLETE and (troubles or unsent):
                kind = StatusKind.NOT_UPDATED
            elif kind is StatusKind.COMPLETE and (arrivals.unreadable or arrivals.error):
                kind = StatusKind.NOT_PLACED
            elif kind is StatusKind.COMPLETE and (to_choose or arrivals.asked):
                kind = StatusKind.UNDECIDED
        return replace(
            status, kind=kind, lacking=(*status.lacking, *not_arrived), not_sent=failed, troubles=troubles,
            never_read=not self._state.base, unsent=len(unsent) + len(self._state.waiting), to_choose=to_choose,
            arriving=len(arrivals.asked),
        )

    @property
    def emptying(self) -> Emptying:
        """刪掉、拿回去的，從 Google 拿到哪裡了；只在這台電腦的譜庫是沒有要拿的"""
        if self._trash is None:
            return Emptying()
        will_send = self.status.will_send
        with self._lock:  # 先看列送完了沒有，再看有沒有要丟的：列送完那一刻才排進要丟的，倒過來看會像是都拿完了
            files, is_throwing = sum(not item.is_folder for item in left_to_throw(self._state)), self._trash.is_throwing
        turn = self._link.turn
        is_running = turn.is_current and turn.halted in (None, Halt.BUSY)
        return Emptying(files, is_running and (will_send or is_throwing), turn.halted is Halt.BUSY)

    def subscribe_status(self, listener: Callable[[], None]) -> Callable[[], None]:
        """status 變了之後呼叫 listener，在哪個執行緒不一定；每抄好一份譜都會呼叫

        Returns:
            不再聽時呼叫的函式；呼叫幾次都可以
        """
        return _listen(self._status_listeners, listener)

    def start(self) -> None:
        """在背後讀進 Google 上的全部內容，把還沒有的譜抄下來；重新登入之後、人要再試一次時也是它

        從頭來過：狀態回到讀取中，抄不下來的再試。只是要看別處有沒有改時用 look。
        """
        if self._link is not None:
            self._link.start()

    def look(self) -> None:
        """看別處有沒有改，改過才重讀；start 之後定時或切回視窗時呼叫，沒有改過時只有一個請求，狀態不變"""
        if self._mirror is not None:
            self._mirror.look()

    def look_if_due(self) -> None:
        """切回視窗時呼叫的 look：剛看過的不再看。一直開著、沒有改東西的，也在這時候清滿 30 天的"""
        with self._lock:
            self._clean_up()
        if self._mirror is not None:
            self._mirror.look_if_due()

    def watch(self) -> None:
        """從現在起，閒置時每分鐘看一次別處有沒有改（services/catalog_mirror.py 的 LOOK_SECONDS）"""
        if self._mirror is not None:
            self._mirror.watch()

    def send_now(self) -> None:
        """不等停手，現在就把還沒送的送出去；要關閉、等它傳完時用"""
        self._try_to_save_turned()
        if self._sending is not None:
            self._sending.hurry()

    def fetch_first(self, piece_id: str) -> None:
        """這一首的譜先抄"""
        if self._mirror is not None:
            self._mirror.fetch_first(piece_id)

    def stop(self) -> None:
        """停下來，不再碰 Google；要接著做時再呼叫 start

        回來之後，背後正在做的那幾件不會再改這台電腦的內容：同一個譜庫可以馬上由另一個 CatalogCore 打開。
        """
        if self._link is not None:
            with self._lock:  # 正在寫的先寫完
                self._link.stop()

    def close(self) -> None:
        """換成別的譜庫了：停下來，之後什麼都不寫進這台電腦，要寫的丟出 CatalogClosed（一種 OSError）

        還拿著這一個的（匯出時順便記的、背後排著的）記得的是舊的內容，寫下去會蓋掉重新打開的那一個改的。只是登出時用 stop：
        同一個接著用。
        """
        self.stop()
        with self._lock:
            self._store.close()

    def call_it(self, name: str) -> None:
        """記下這個譜庫在 Google 上叫什麼；寫不進這台電腦也沒關係，讀到內容時再記一次"""
        with self._lock:
            state = replace(self._state, name=name)
            if self._read_only or state == self._state:
                return
            self._state = state
            try:
                self._store.save(state)
            except OSError:
                pass

    # --- 別處改的 ---

    @property
    def elsewhere(self) -> Elsewhere:
        """別處改的：要人選的、看不懂沒收進來的、已經收進來的"""
        state, pages = self._state, self._pages
        if self._elsewhere is None or self._elsewhere[0] is not state or self._elsewhere[1] is not pages:
            self._elsewhere = state, pages, found_elsewhere(state, self._base_rows, pages, self._device)
        return self._elsewhere[2]

    def choose(self, item: ToChoose, option: int, values: Mapping[str, str] = MappingProxyType({})) -> Choosing:
        """選好一處；兩邊改到同一格的馬上照選的換，復原時再問一次。給人看的頁上的記在這台電腦，跟著下一次送出做，關掉再開也是

        Args:
            item: elsewhere.to_choose 裡的一處
            option: 選了第幾個（從 0 起算）
            values: 選了要填的：欄位的鍵 → 填的字

        Returns:
            做好了沒有、復原得回來沒有

        Raises:
            CatalogReadOnly: 這次不能改譜庫
            OnHuaXia: 選了會拿掉譜還在華夏上的一首，要先收回
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        if isinstance(item.source, Conflict):
            return Choosing.DONE if self._answer(item.source, use_theirs=bool(option)) else Choosing.GONE
        spot = removal_of(item.source, option)
        if spot is None:
            self._send_with(Answered(item.source.mark, option, tuple(values.items())))
            return Choosing.WAITING
        turns = self.turns
        try:
            self._change(lambda edits: remove_row(edits, spot.page, spot.row_id), lambda _done: Spot(Area.ELSEWHERE))
        except NotThere:
            return Choosing.GONE
        return Choosing.DONE if self.turns != turns else Choosing.GONE

    def retype(self, item: Unread, text: str) -> None:
        """看不懂的一格重打，跟著下一次送出寫到試算表上再收進來，關掉再開也是；還是看不懂的會再列出來。社團設定的馬上改，
        復原得回來

        Raises:
            CatalogReadOnly: 這次不能改譜庫
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        if isinstance(item.source, str):
            self._change(lambda edits: retype_setting(edits, item.source, text), lambda _done: Spot(Area.ELSEWHERE))
            return
        self._send_with(Retyped(item.source.spot, item.typed, text, item.kept))

    @_after_turning
    def put_back(self, item: TakenItem) -> Travelled:
        """把收進來的一項改回去，也送到 Google；之後又改過的那幾格不動

        Returns:
            有幾處沒有動；什麼都沒有動時 is_changed 是 False

        Raises:
            CatalogReadOnly: 這次不能改譜庫
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        self._check_writable()
        spot = Spot(Area.ELSEWHERE)
        with self._lock:
            # 移動的另一半可能已經不在這一項裡（那一列之後又改過）：從記著的全部看，移過來的那一份才不會兩邊都沒有
            moves = shifted_scores([*item.changes, *(change for each in self._state.taken for change in each.changes)])
            (rows, skipped, shifted), one = self._reverted(Step(spot, item.changes), moves)
            stayed = self._places_left(rows, shifted, one)
            step = step_between(self._state.rows, rows, spot)
            if step.is_empty:
                return Travelled(spot, skipped, is_changed=False, stayed=stayed)
            self._keep_step(self._with_left_scores(replace(self._state, rows=rows), one), step)
        self._tell()
        self._tell_status()
        return Travelled(spot, skipped, stayed=stayed)

    def mark_seen(self, shown: Optional[Elsewhere] = None) -> None:
        """人看過了：收進來的不再列，還沒選、還沒改的留著，不再提示；寫不進這台電腦也沒關係，下次再提示一次

        Args:
            shown: 人看到的那一刻的 elsewhere；之後又收進的不算看過。省略時是現在的全部
        """
        with self._lock:
            now = self.elsewhere
            shown = shown or now
            state = replace(
                self._state, taken=without_seen(self._state.taken, shown.taken), seen=(self._state.seen | shown.keys) & now.keys,
                discarded=tuple(each for each in self._state.discarded if each not in shown.discarded),
                left_on_drive=tuple(each for each in self._state.left_on_drive if each not in shown.left),
            )
            if not self._read_only and state != self._state:
                try:
                    self._store.save(state)
                except OSError:
                    pass
                self._state = state
        self._tell_status()

    @_after_turning
    def _answer(self, conflict: Conflict, use_theirs: bool) -> bool:
        """選好兩邊改到同一格的一處；已經不必選的不做"""
        self._check_writable()
        with self._lock:
            state = self._state
            if conflict not in state.conflicts:
                return False
            rows, base = answered(conflict, use_theirs, state.rows, self._base_rows)
            check_can_recall(conflict, state.rows, rows)
            rows = with_gone_titles(rows, (state.rows, *rows_thrown(state.thrown)), state.locale)  # 選了照刪掉的：用過它的留得住曲名
            conflicts = tuple(each for each in state.conflicts if each != conflict)
            state = replace(state, rows=rows, conflicts=conflicts)
            step = replace(
                step_between(self._state.rows, state.rows, Spot(Area.ELSEWHERE)),
                answers=(Answer(conflict, conflict.seen_in(self._state.rows)),),
            )
            self._to_compare = True
            state = with_contents_told(state, conflict, base)
            self._keep_step(state if use_theirs else with_kept_scores(state, conflict, self._has_score), step, base)
        self._tell()
        self._tell_status()
        return True

    def _send_with(self, decision: Decision) -> None:
        """跟著下一次送出做的一件：記在這台電腦，馬上送"""
        self._check_writable()
        with self._lock:
            if decision not in self._state.waiting:
                state = replace(self._state, waiting=(*self._state.waiting, decision))
                self._store.save(state)
                self._state = state
            self._look_over(touched=True)
        self.send_now()
        self._tell_status()

    # --- 切譜 ---

    @property
    def cuts(self) -> CutDesk:
        """切譜的工作檯：從哪一份切、切法改到哪裡"""
        return self._cuts

    def take_cut(self, draft: CutDraft) -> int:
        """收下切好的：每個聲部各有自己的譜，合併譜從譜庫拿掉；切法與合併譜在這台電腦上留 30 天

        切過的再切時，頁沒有變的那幾份不動，也不重傳；上次切給它、這次不是它的聲部變成缺譜。沒做成時譜庫與切法都維持原本的樣子。

        Args:
            draft: 切法（cuts 的 open）

        Returns:
            切好幾份；留著換過的譜的不算

        Raises:
            NotThere: 要切的，或指定的聲部已經不在
            CatalogReadOnly: 這次不能改譜庫
            OSError: 合併譜讀不到，或寫不進這台電腦
            DefectivePdf: 合併譜打不開
            ValueError: 一份都沒有留下
        """
        self._check_writable()
        draft = self._cuts.followed(draft)
        is_turning = self._rotating.waiting == draft.part_id and self._content_of(draft.part_id) == draft.source
        self._save_turned()  # 切的要是轉好的
        source = self._state.rows[SHEET_PARTS].get(draft.part_id, {})
        draft = replace(draft, source=source.get("md5", "")) if is_turning else draft
        draft = replace(draft, movement_id=source.get("movement_id", draft.movement_id))  # 切到一半時整首改成了樂章
        voices, new = [voice.part_id for voice in self._cuts.voices(draft)], []
        missing = draft.missing_voice(voices)  # 剛在別處刪掉，畫面還不知道：不能把它的頁給下一個聲部
        if missing:
            raise NotThere(missing)
        draft = draft.on_sheet(voices)
        if not draft.cutting.kept(voices):
            raise ValueError("nothing to keep")
        count = len(draft.cutting.kept(voices)) - len(self._cuts.left_alone(draft, voices))
        with self._holding(), self.one_step():
            try:
                files = self._cuts.cut_files(draft, voices, new)
                self._change(
                    lambda edits: take_cut(edits, draft, voices, files.contents, files.origin.applied),
                    lambda _done: Spot(
                        piece_id=draft.piece_id, movement_id=draft.movement_id, part_id=draft.part_id,
                        edition_id=self._told_edition(files.edition_id),
                    ),
                    lambda state: replace(state, cuts=(
                        *state.cuts,
                        cut_made(
                            draft, files.edition_id, voices, files.contents, files.origin, self._now().isoformat(timespec="seconds"),
                        ),
                    )),
                )
            except Exception:
                self._discard_unused(new)
                raise
        self._cuts.drop(draft)
        return count

    # --- 旋轉 ---

    @property
    def rotating(self) -> RotateDesk:
        """旋轉的工作檯：按一下轉幾頁，停手或離開那一份時存成一份新的譜"""
        return self._rotating

    def _content_of(self, part_id: str) -> str:
        """一份分譜現在的內容（MD5）；不在、沒有譜時為空字串"""
        return self._state.rows[SHEET_PARTS].get(part_id, {}).get("md5", "")

    def _put_turned(self, part_id: str, source: str, md5: str, turned: bytes) -> None:
        """換成轉好的，自己是一步；按的時候在一段「算一步」裡的算那一步，不是存的時候剛好在做的那一段

        Args:
            part_id: 分譜的編號
            source: 從哪一份內容轉來的
            md5: 轉好的內容的 MD5
            turned: 轉好的內容

        Raises:
            NotThere: 那一份已經不在，或換過了
            OSError: 寫不進這台電腦
        """
        mark, self._together.mark = self._together.mark, self._turned_in
        self._together.is_turning = True
        try:
            with self._holding():
                is_new = not self._has_score(md5)
                self._store.put(md5, turned)
                self._replace_content(part_id, source, Kept(md5, is_new))
        finally:
            self._together.mark, self._together.is_turning = mark, False

    def _save_turned(self) -> None:
        """轉到一半的先存好，接下來改的、收進來的才在它後面；復原掉的那幾下也不能再重做了。轉不了的丟掉，由 rotating.take_lost 說

        Raises:
            OSError: 寫不進這台電腦，轉到一半的留著
        """
        try:
            self._rotating.save()
        except CannotTurn:
            pass

    def _try_to_save_turned(self) -> None:
        """同 _save_turned；寫不進這台電腦也接著做，之後再存"""
        try:
            self._save_turned()
        except OSError:
            pass

    def _check_turned(self, rows: Rows, is_next: bool = False) -> None:
        """要換成 rows 了：會換掉、拿掉轉到一半的那一份時先存好它。動到別的不打斷，連續轉的才存成一份；_lock 拿著時呼叫

        Args:
            rows: 要換成的
            is_next: 是人接著做的一步：不管動到哪一份，轉的都是前一步，復原時才照先後回去

        Raises:
            _TurnFirst: 要先存好
        """
        part_id = self._rotating.on_desk
        if part_id and not self._together.is_turning and (
            is_next or rows[SHEET_PARTS].get(part_id, {}).get("md5", "") != self._content_of(part_id)
        ):
            raise _TurnFirst()

    def _tell_turned(self) -> None:
        """按了一下旋轉，或復原了一下：畫面重畫，剛剛說的「復原」已經不是最近的一件了"""
        self._turned_in = self._together.mark
        with self._lock:
            self._turns += 1
        self._tell()
        self._tell_status()

    # --- 樂器表 ---
    # 每一個都丟得出 NotThere（曲目或聲部已經不在）、CatalogReadOnly 與 OSError（寫不進這台電腦）

    def add_voice(self, piece_id: str, movement_id: str, name: str, beside: str = "", edition_id: str = "") -> str:
        """新增一個聲部，回傳分譜的編號；接在 beside 後面，不同聲部組時接在同一組的最後（core/voice_edits.py）。省略版本時是使用中的"""
        return self._change(
            lambda edits: add_voice(edits, piece_id, movement_id, name, beside, edition_id=edition_id),
            lambda part_id: Spot(
                piece_id=piece_id, movement_id=movement_id, part_id=part_id, edition_id=self._told_edition(edition_id),
            ),
        )

    def rename_voice(self, part_id: str, name: str) -> None:
        """改聲部的名稱"""
        self._change(lambda edits: rename_voice(edits, part_id, name), lambda _done: self._spot_of(part_id))

    def set_headcount(self, part_id: str, headcount: Headcount) -> None:
        """改樂譜要求幾個人"""
        self._change(lambda edits: set_headcount(edits, part_id, headcount), lambda _done: self._spot_of(part_id))

    def remove_voice(self, part_id: str) -> None:
        """刪掉一個聲部，連同它的譜；譜檔留在這台電腦，復原拿得回來"""
        self._change(lambda edits: remove_voice(edits, part_id), lambda _done: self._spot_of(part_id))

    def move_voice(self, part_id: str, follows: str, section: str) -> int:
        """把聲部移到 follows 後面；到了別的聲部組時整種樂器換組，回傳有幾首曲目一起換，沒有換組時是 0"""
        return self._change(
            lambda edits: move_voice(edits, part_id, follows, section), lambda _done: self._spot_of(part_id),
        )

    def set_section(self, part_id: str, section: str) -> int:
        """把聲部的樂器換到另一個聲部組，全社團共用；回傳有幾首曲目一起換"""
        return self._change(lambda edits: set_section(edits, part_id, section), lambda _done: self._spot_of(part_id))

    def use_preset(self, piece_id: str, movement_id: str, voices: Sequence[str], edition_id: str = "") -> int:
        """還沒有樂器表時放上預設的一套（core/preset_sheets.py），回傳放上幾個聲部；省略版本時是使用中的"""
        return self._change(
            lambda edits: use_preset(edits, piece_id, movement_id, voices, edition_id),
            lambda _done: Spot(piece_id=piece_id, movement_id=movement_id, edition_id=self._told_edition(edition_id)),
        )

    # --- 曲目資訊 ---

    def set_info(
        self, piece_id: str, movement_id: str, edition_id: str, field: InfoField, text: str, seen: Optional[CatalogView] = None,
    ) -> str:
        """改曲目資訊的一欄（core/piece_edits.py）：整套共用的每個樂章都改，版本的只改那個版本

        Args:
            piece_id: 哪一首
            movement_id: 打開的是哪個樂章；沒有分樂章的是空字串
            edition_id: 打開的是哪個版本
            field: 哪一欄
            text: 人打的字
            seen: 人開始打字時看到的 view；打字的時候別處改了同一格的，列成要人選的。省略時直接換掉

        Returns:
            改完之後是哪個樂章：填了第幾樂章才成為樂章的是新的編號

        Raises:
            BadInfo: 這樣改不行，什麼都沒改
            NotThere: 曲目、樂章或版本已經不在
            CatalogReadOnly: 這次不能改譜庫
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        return self._change(
            lambda edits: set_info(edits, piece_id, movement_id, edition_id, field, text),
            lambda place: Spot(Area.INFO, piece_id, place, edition_id=self._told_edition(edition_id)), seen=seen,
        )

    def _told_edition(self, edition_id: str) -> str:
        """說改在哪裡時的版本；那一首只有一個版本時是空字串"""
        editions = self._state.rows[SHEET_EDITIONS]
        piece_id = editions.get(edition_id, {}).get("piece_id")
        return edition_id if sum(row["piece_id"] == piece_id for row in editions.values()) > 1 else ""

    # --- 整個譜庫一套的設定 ---

    def set_file_format(self, template: str, seen: Optional[CatalogView] = None) -> None:
        """改檔名格式（core/file_name_format.py），整個譜庫一起換；Drive 上的檔名之後跟著改

        Args:
            template: 新的格式
            seen: 同 set_info

        Raises:
            BadFormat: 這個格式不能用
            CatalogReadOnly: 這次不能改譜庫
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        self._change(lambda edits: set_file_format(edits, template), lambda _done: Spot(Area.SETTINGS), seen=seen)

    def set_voice_language(self, language: str) -> None:
        """改聲部名稱寫哪種語言（介面語言的代碼），整個譜庫一起換，Drive 上的檔名跟著改；存的是同一個聲部，換回來一字不差

        Raises:
            CatalogReadOnly、OSError: 同 set_file_format
        """
        self._change(lambda edits: set_voice_language(edits, language), lambda _done: Spot(Area.SETTINGS))

    def set_instrument(
        self, instrument_id: str, field: InstrumentField, text: str, seen: Optional[CatalogView] = None,
    ) -> Changed:
        """改一種樂器的全名、英文，或譜上也會寫成什麼（core/instrument_edits.py 的 set_words），全部的曲目一起換

        Args:
            instrument_id: 哪種樂器（樂器對照的編號）
            field: 哪一欄
            text: 改成什麼；英文與別的寫法清空是照內建的
            seen: 人開始打字時看到的 view（_change）

        Returns:
            有幾首曲目的聲部名稱跟著換，與沒有收的寫法

        Raises:
            BadName: 這個名稱不能用
            NoInstrument: 譜庫裡已經沒有這種樂器
            CatalogReadOnly、OSError: 同 set_file_format
        """
        spot = Spot(Area.SETTINGS, instrument_id=instrument_id)
        return self._change(lambda edits: set_words(edits, instrument_id, field, text), lambda _done: spot, seen=seen)

    def set_instrument_section(self, instrument_id: str, orchestra: OrchestraType, section: str) -> int:
        """把一種樂器在一種樂團換到另一個聲部組，全部的曲目一起換；每一首的先後不動

        Args:
            instrument_id: 哪種樂器（樂器對照的編號）
            orchestra: 哪一種樂團
            section: 聲部組（中文名稱）

        Returns:
            有幾首曲目一起換

        Raises:
            NoInstrument: 譜庫裡已經沒有這種樂器
            CatalogReadOnly、OSError: 同 set_file_format
        """
        spot = Spot(Area.SETTINGS, instrument_id=instrument_id, orchestra=orchestra.value)
        return self._change(lambda edits: choose_section(edits, instrument_id, orchestra, section), lambda _count: spot)

    def _spot_of(self, part_id: str) -> Spot:
        """樂器表的一列在哪裡"""
        part = self._state.rows[SHEET_PARTS][part_id]
        edition = self._state.rows[SHEET_EDITIONS].get(part["edition_id"], {})
        return Spot(
            piece_id=edition.get("piece_id", ""), movement_id=part["movement_id"], part_id=part_id,
            edition_id=self._told_edition(part["edition_id"]),
        )

    # --- 復原與重做 ---

    @property
    def can_undo(self) -> bool:
        """有沒有可以復原的；最近的那一步還在做（one_step）時要等它做完"""
        return self._rotating.can_undo or bool(self._state.steps) and not self.is_in_step and not self._read_only

    @property
    def is_in_step(self) -> bool:
        """最近的那一步還在做，做完才能復原，不會只拿掉一半"""
        steps = self._state.steps
        return bool(steps) and steps[-1].mark in self._unfinished_steps

    @property
    def can_redo(self) -> bool:
        """有沒有可以重做的"""
        return self._rotating.can_redo or bool(self._state.undone) and not self._rotating.can_undo and not self._read_only

    @property
    def turns(self) -> int:
        """打開之後改過、復原過、重做過幾次；跟之前問的不一樣，就是又改了別的"""
        return self._turns

    def undo(self) -> Optional[Travelled]:
        """改回上一步；送到 Google 過的也再送一次。之後被別台電腦改過的那幾格不動。旋轉還沒存的，一次拿掉一下

        Returns:
            改在哪裡、有幾處沒有動；沒有可以復原的時為 None

        Raises:
            CatalogReadOnly: 這次不能改譜庫
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        turned = self._rotating.undo()
        if turned:
            return Travelled(self._spot_of(turned))
        return self._travel(is_undo=True)

    def redo(self) -> Optional[Travelled]:
        """把剛剛復原的那一步再做一次；回傳與例外同 undo"""
        turned = self._rotating.redo()
        if turned:
            return Travelled(self._spot_of(turned))
        return None if self._rotating.can_undo else self._travel(is_undo=False)  # 又轉了別的，之前復原的不能重做了

    @contextmanager
    def one_step(self) -> Iterator[None]:
        """這一段裡在同一個執行緒做的幾件事，復原時算一步；每一件照樣做完就寫下

        那一步排在它開始的地方：這段時間別的執行緒改的（例如背後匯入時人在畫面上改）各是一步，排在它後面。人在這段時間轉的譜也是，
        所以做好一件不必先存好它；在背後要做一陣子的（抄檔）就算只有一件也包著。

        例如一次匯入幾十首：with core.one_step(): …
        """
        if self._together.mark:
            yield  # 已經在另一段裡面，跟著它算
            return
        self._try_to_save_turned()  # 這之前按的不算這一步
        mark = self._together.mark = _random_id()
        self._unfinished_steps[mark] = _Unfinished()
        try:
            yield
            if self._turned_in == mark:
                self._try_to_save_turned()
        finally:
            self._together.mark = self._turned_in = ""
            del self._unfinished_steps[mark]
            self._tell_status()

    def _keep_step(self, state: CatalogState, step: Step, base: Optional[Rows] = None, is_aside: bool = False) -> None:
        """寫下人做的一步，記成可以復原的，換掉與刪掉的也記下；又改了別的，剛剛復原的就不能重做了。_lock 拿著時呼叫

        在「算一步」的那一段裡時，併進那一段的那一步。併完等於沒有改的不算一步，這一段清掉的重做也放回去，除非別的執行緒
        這段時間也改過。

        Args:
            state: 改了之後的，steps 與 undone 由這裡換
            step: 這一步
            base: 同 _keep_changed
            is_aside: 背後自己做的：排在人這次打開之後做的每一步下面，也不動剛剛復原的，人接著按的才是他剛做的那一件

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        one = with_one_score(self._state.rows, state.rows, self._base_rows if base is None else base, prefers_new=True)
        fitting = self._one_owner_each(replace(state, rows=one.rows), base)
        if fitting.rows is not state.rows:
            spot = replace(step.spot, part_id=one.names.get(step.spot.part_id, step.spot.part_id))
            step = replace(step_between(self._state.rows, fitting.rows, spot), answers=step.answers, brought=step.brought)
            state = fitting
        steps, undone, mark = self._state.steps, (), self._together.mark
        self._check_turned(state.rows, is_next=not mark)
        unfinished = self._unfinished_steps.get(mark)
        cleared, start = self._state.undone, self._state.rows
        if unfinished and unfinished.turns == self._turns:
            cleared = unfinished.undone
        if unfinished and unfinished.start is not None:
            start = unfinished.start
        place = next((place for place, each in enumerate(steps) if mark and each.mark == mark), None)
        old_steps = min(self._old_steps, len(steps))
        if place is None:
            above = old_steps if is_aside else len(steps)
            steps = (*steps[:above], replace(step, mark=mark), *steps[above:])
            old_steps = max(0, old_steps + is_aside - max(0, len(steps) - STEPS_KEPT))
            steps, undone = steps[-STEPS_KEPT:], self._state.undone if is_aside else ()
        else:
            both = with_places(joined(steps[place], step), start, state.rows)
            undone = cleared if both.is_empty else ()
            steps = (*steps[:place], *(() if both.is_empty else (both,)), *steps[place + 1:])
        state = self._with_left_scores(self._with_thrown(state, step), one)
        self._keep_changed(replace(state, steps=steps, undone=undone), base, counts=not (is_aside and self._turns))
        self._old_steps = old_steps
        if unfinished:
            unfinished.undone, unfinished.turns, unfinished.start = cleared, self._turns, start

    def _reverted(self, step: Step, moves: Optional[Sequence[ShiftedScore]] = None) -> Tuple[Reverted, OneScore]:
        """現在的內容把一步改回去之後，與那裡已經有另一份總譜、沒有放回去的：別台後來放的不換掉，算沒有動；_lock 拿著時呼叫

        Args:
            step: 哪一步
            moves: 換了一列的譜；只改回其中一部分時給全部的（core/catalog_undo.py）
        """
        found = reverted(step, self._state.rows, moves, filled_there(self._state.conflicts))
        rows = with_gone_titles(found.rows, rows_thrown(self._state.thrown), self._state.locale)
        one = with_one_score(self._state.rows, rows, self._base_rows, prefers_new=False)
        rows = self._one_owner_each(replace(self._state, rows=one.rows)).rows
        return Reverted(rows, found.skipped + len(one.names), found.stayed), one

    def _places_left(self, rows: Rows, shifted: Sequence[ShiftedScore], one: OneScore) -> Tuple[ScorePlace, ...]:
        """復原、改回去時放不回原本那一列的譜（Reverted.stayed）現在在哪裡"""
        return tuple(score_place(rows, self._state.locale, one.names.get(each.target, each.target)) for each in shifted)

    def _with_left_scores(self, state: CatalogState, one: OneScore) -> CatalogState:
        """一處只留一列總譜，沒有留下的記成換掉的"""
        return replace(state, thrown=with_left_scores(state.thrown, one.names, one.left, self._now(), _random_id))

    @_after_turning
    def _travel(self, is_undo: bool) -> Optional[Travelled]:
        """復原或重做一步：這一步從一邊拿出來，真的改掉了什麼放進另一邊；早就跟改之前一樣的跳過"""
        self._check_writable()
        with self._lock:
            steps, others = (self._state.steps, self._state.undone) if is_undo else (self._state.undone, self._state.steps)
            rows, conflicts, done, one = self._state.rows, self._state.conflicts, None, OneScore(self._state.rows)
            passed: List[Step] = []
            while steps and done is None and steps[-1].mark not in self._unfinished_steps:
                steps, step = steps[:-1], steps[-1]
                (rows, skipped, shifted), one = self._reverted(step)
                if step.brought:
                    part = whole_units(
                        step, self._state.rows, self._state.brought, self._arriving_source.unit_of_row, is_undo,
                        lambda each: self._reverted(each)[0].rows,
                    )
                    if part != step:
                        step, skipped = part, max(skipped, 1)
                        (rows, _skipped, shifted), one = self._reverted(step)
                answers = again_open(step.answers, rows) if is_undo else step.answers
                moved = [(change.sheet, change.row_id) for change in step.changes if change.moved]
                back = replace(step_between(self._state.rows, rows, step.spot, moved), answers=answers, brought=step.brought)
                passed.append(step)
                conflicts = with_reopened(conflicts, answers) if is_undo else without_answered(conflicts, answers)
                if not back.is_empty:
                    others = (*others, back)[-STEPS_KEPT:]
                if skipped or shifted or not back.is_empty:
                    done = Travelled(step.spot, skipped, not back.is_empty, self._places_left(rows, shifted, one))
            steps, undone = (steps, others) if is_undo else (others, steps)
            old_steps = min(self._old_steps, len(steps))
            state = replace(self._state, rows=rows, conflicts=conflicts, steps=steps, undone=undone)
            for step in passed:
                state = self._with_brought(state, step, is_undo) if step.brought else state
            if state == self._state:
                return None
            gone = step_between(self._state.rows, rows, Spot())
            self._check_turned(rows, is_next=True)  # 復原到更早的一步了：剛剛拿掉的那幾下不能再重做，先後才不會亂
            state = self._with_thrown(state, gone, once_thrown(state.thrown, steps) if is_undo else None)
            self._keep_changed(self._with_left_scores(state, one))
            self._old_steps = old_steps
        self._tell()
        self._tell_status()
        return done

    def _with_brought(self, state: CatalogState, step: Step, is_undo: bool) -> CatalogState:
        """復原或重做了沒登入時整理的放進來的那一步：記下拿回去了哪些、又放了哪些，跟著帶過來的刪掉清單、切法與發譜也是"""
        if self._mover is not None and not is_undo:
            self._mover.claim()
        return (taken_back if is_undo else again)(state, self._arriving_source, step)

    @property
    def _arriving_source(self) -> Source:
        """沒登入時整理的那一份；沒有、讀不到的是空的"""
        return self._mover.source if self._mover is not None else Source(CatalogState.empty(self._state.locale))

    @_after_turning
    def _place_arrived(
        self, before: CatalogState, plan: Plan, turn: Optional[Turn], spot: Optional[Spot] = None,
    ) -> bool:
        """寫下放好之後的樣子，算一步；自己放的時候一件都沒放、只是看過了的不算一步

        Args:
            before: 這個安排是照哪一份內容算的
            plan: 怎麼放
            turn: 哪一輪；人按了才放的為 None
            spot: 放在哪裡；省略時是第一首

        Returns:
            寫下了；內容又變了、譜檔又不見了時是 False，要重新看

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
            Over: 這一輪不算數了
        """
        with self._lock:
            if turn is not None and not turn.is_current:
                raise Over
            if self._state is not before or self._mover.lacking(plan):
                return False
            self._mover.claim()
            if spot is None and plan.state.rows == before.rows:
                self._store.save(plan.state)
                self._state = plan.state
                self._mover.note_arrived(plan, has_changed=False)
                return True
            first = next((into for into in plan.placed.values() if into in plan.state.rows[SHEET_PIECES]), "")
            here, uploads = self._store.here, before.uploads
            lost = {  # 不見了、壞了的也列進要傳的，狀態才說得出是哪一份
                part_id: "" for part_id, part in plan.state.rows[SHEET_PARTS].items()
                if part_id not in before.rows[SHEET_PARTS] and part["md5"] and part["md5"] not in here
            }
            plan = plan._replace(state=replace(plan.state, uploads={**lost, **uploads}))
            step = step_between(before.rows, plan.state.rows, spot or Spot(piece_id=first))
            self._keep_step(plan.state, replace(step, brought=placed_by(before, plan)), is_aside=turn is not None)
            if spot is None:
                self._mover.note_arrived(plan, has_changed=True)
        self._tell()
        self._tell_status()
        return True

    # --- 改 ---

    @property
    def _read_only(self) -> bool:
        """這次不能改"""
        return self._trouble is not None and self._trouble.read_only

    def _check_writable(self) -> None:
        """不能改時丟出 CatalogReadOnly"""
        if self._read_only:
            raise CatalogReadOnly(self._trouble.path)

    def _change(
        self, plan: Callable[[SheetEdits], T], spot: Callable[[T], Spot] = lambda _result: Spot(),
        noted: Callable[[CatalogState], CatalogState] = lambda state: state, seen: Optional[CatalogView] = None,
    ) -> T:
        """套用一次改動並寫下；全部的改動都經這裡，自己比出改了什麼，記成可以復原的一步。改完跟原本一樣時不寫也不通知

        Args:
            plan: 看著現在的內容放進改動；丟出例外就什麼都不改
            spot: 以 plan 的回傳值說改在哪裡，復原時帶人回去
            noted: 改好之後另外記下只留在這台電腦的（切法），跟著一起寫下；不算改動，復原時不動
            seen: 人開始打字時看到的 view；之後別處把同一格改掉了的，兩邊的都留著讓人選（core/catalog_merge.py 的 typed_over）

        Returns:
            plan 的回傳值
        """
        def edited(state: CatalogState) -> Tuple[CatalogState, T]:
            """plan 改好的內容"""
            batch = self._scratch(state)
            result = plan(batch)
            return self._changed_by(state, batch), result
        return self._apply(edited, spot, noted, seen)

    @staticmethod
    def _scratch(state: CatalogState) -> CatalogBatch:
        """放改動的地方，還沒套用"""
        return CatalogBatch(state.tables(), set(), state.locale, _random_id)

    @staticmethod
    def _changed_by(state: CatalogState, batch: CatalogBatch) -> CatalogState:
        """套用放進 _scratch 的改動"""
        return state.with_tables({sheet: batch.result(sheet) for sheet in CORE_SHEETS})

    @_after_turning
    def _apply(
        self, change: Callable[[CatalogState], Tuple[CatalogState, T]], spot: Callable[[T], Spot],
        noted: Callable[[CatalogState], CatalogState] = lambda state: state, seen: Optional[CatalogView] = None,
    ) -> T:
        """_change 的內裡：直接交出改好的內容（只換列）與回傳值，不經 SheetEdits。change 可能做兩次：轉到一半的要先存好時"""
        self._check_writable()
        with self._lock:
            state, result = change(self._state)
            if state == self._state:
                self._look_over()  # 壞掉的譜換成同一份好的，內容一樣，也要再傳
                return result
            base = None
            if seen is not None and self._base is not None:
                taken_in = [(was, came) for number, was, came in self._taken_in if number > seen.number]
                base, conflicts = typed_over(self._state.rows, state.rows, self._base, taken_in)
                state = replace(state, conflicts=(*state.conflicts, *one_by_item(conflicts, state.rows, self._base)))
                base = base if conflicts else None
            self._keep_step(noted(state), step_between(self._state.rows, state.rows, spot(result)), base)
            self._clean_up()
        self._tell()
        self._tell_status()
        return result

    def _one_owner_each(self, state: CatalogState, base: Optional[Rows] = None) -> CatalogState:
        """人改的內容換上之前，一個 Drive 檔只留在分譜的一列（core/file_owners.py）；合好的由 _reconciled 做。_lock 拿著時呼叫

        Args:
            state: 換好的，還沒寫下
            base: 上次同步時的樣子跟著換了的；省略時是現在的
        """
        if base is None and same_files(self._state.rows, state.rows):
            return state
        rows = one_owner_each(
            state.rows, self._state.rows, self._base_rows if base is None else base, self._has_score, self._device,
            undecided_scores(state.conflicts),
        )
        return state if rows is state.rows else replace(state, rows=rows)

    def _with_thrown(self, state: CatalogState, step: Step, only: Optional[Collection[Tuple[str, str, str]]] = None) -> CatalogState:
        """要換成 state 了：這一次換掉、刪掉的記進去，從現在留 30 天；復原的只記以前就不見過的（only，見 once_thrown）"""
        return replace(state, thrown=with_new(state.thrown, step, self._state.rows, state.rows, self._now(), _random_id, only))

    def _keep_changed(self, state: CatalogState, base: Optional[Rows] = None, counts: bool = True) -> None:
        """寫下人改了之後的內容，_lock 拿著時呼叫

        Args:
            state: 改了之後的
            base: 上次同步時的樣子跟著換成什麼（人選了兩邊改到同一格的）；省略時不換
            counts: 算在 turns 裡；人已經在改的時候背後自己做的不算，下方那句話附的「復原」還是他剛做的那一件

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        base = self._base if base is None else base
        state = replace(state, rows=without_gone_movements(state.rows, state.conflicts))
        state = with_unsure_places(self._state, with_moved(self._state, self._signed(state, base)))
        state = with_lost_names(self._state, state, base if base is not None else self._base_rows)
        state = with_replaced_names(self._state, state, self._base_rows)
        state = replace(state, cuts=moved_cuts(state.cuts, self._state.rows, state.rows))
        if base is not None:
            asked, base = rejoined(state.conflicts, state.rows, base)
            state = replace(state, conflicts=asked)
        before = self._state
        self._put_in_place(state, CatalogView(state, self._view), None if base is self._base else base)
        self._to_compare = self._to_compare or len(state.conflicts) < len(before.conflicts)
        self._seen_unread = with_edit(self._seen_unread, before.rows, state.rows)
        self._turns += counts
        self._look_over(touched=True)

    def _put_in_place(self, state: CatalogState, view: CatalogView, base: Optional[Rows] = None) -> None:
        """寫下換過的內容、換上；_lock 拿著時呼叫。人改的、從 Google 讀到的、泠靈自己填的，換列都只經這裡，轉到一半的譜才不會無聲不見

        Args:
            state: 換過的
            view: 照它給人看的
            base: 上次同步時的樣子跟著換成什麼；省略時不換

        Raises:
            _TurnFirst: 會換掉轉到一半的那一份，還沒換；呼叫的包著 _after_turning
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        self._check_turned(state.rows)
        if base is None:
            self._store.save(state)
        else:
            state, self._base = self._store.save_read(state, base), base
            if self._fresh_files:  # 試算表知道了的，別台也動得到了
                self._fresh_files -= {part["drive_file_id"] for part in base[SHEET_PARTS].values()}
        self._state, self._view = state, view

    def _signed(self, state: CatalogState, base: Optional[Rows]) -> CatalogState:
        """人改了之後的內容：改過的列記下什麼時候、在哪台電腦改的，新放的譜記下要傳；base 是上次同步時的樣子"""
        stamp = dict(zip(STAMPS, (self._now().isoformat(timespec="seconds"), self._device)))
        marked = replace(self._state, uploads=state.uploads, known_on_drive=state.known_on_drive)
        rows: Dict[str, Mapping[str, Mapping[str, str]]] = {}
        for sheet, found in state.rows.items():
            before = self._state.rows[sheet]
            rows[sheet] = found if found is before else {
                row_id: before[row_id] if row == before.get(row_id) else {**row, **stamp} if STAMPS[0] in row else row
                for row_id, row in found.items()
            }
        return with_own_change(self._state, replace(
            with_changes(marked, rows, base, self._has_score), steps=state.steps, undone=state.undone, thrown=state.thrown,
            conflicts=with_a_place(
                still_open(state.conflicts, rows, base if base is not None else CatalogState.empty(state.locale).rows), rows,
            ),
            cuts=state.cuts, twins=state.twins, passed=state.passed, brought=state.brought, ages=state.ages,
            publishing=state.publishing,
        ))

    @property
    def _base_rows(self) -> Rows:
        """上次同步時的樣子；還沒讀過、記的那一份壞了時是空的"""
        return self._base if self._base is not None else CatalogState.empty(self._state.locale).rows

    def _look_over(self, touched: bool = False) -> None:
        """內容換了：要抄的、要傳的與還有幾處沒送跟著換；_lock 拿著時呼叫，兩邊同時改時才不會留下舊的那一份

        Args:
            touched: 是這台電腦剛改的，要等人停手才送
        """
        if self._mirror is None:
            return
        state = self._state
        if self._wanted is None or not same_scores(self._wanted.rows, state.rows):
            self._wanted = _Wanted(state.rows, wanted_scores(state, self._wanted.scores if self._wanted else ()))
        held = held_parts(state, self._base_rows, state.conflicts)
        sheet = unsent_places(self._base_rows, state.rows, state.conflicts, held, state.sent)
        if self._mover is not None and state.base:
            self._mover.note_brought(self._base_rows)
        sheet |= {(SHEET_PARTS, part_id) for part_id in untold_parts(state)}
        uploads, tasks, unseen = wanted_uploads(state, self._base), bin_tasks(state, self._base), unseen_files(state)
        self._unsent = sheet | {(SHEET_PARTS, each.place.part_id) for each in (*uploads, *tasks) if each.place is not None}
        log = state.publishing.log
        self._unsent |= {(SHEET_PERFORMANCES, row["group_id"]) for row in log}  # 發譜紀錄跟那一首算同一處
        # 要傳的內容不在這台電腦上時（別台放的，還沒抄下來就換掉又改回去），由傳的那一邊從舊版本拿回來；Drive 上現在的是這台電腦
        # 剛放的，去抄會當成別處換的
        fetching = {each.place.part_id for each in uploads if each.md5 not in self._store.here}
        self._mirror.want(self._wanted.scores if not fetching else [
            score for score in self._wanted.scores if score.place.part_id not in fetching
        ])
        self._left_pages = self._left_pages and not touched
        waits = bool(state.waiting) and not self._left_pages
        has_unsent = bool(sheet or log or self._to_compare or self._follow_pages or waits or self._outdated()) and not self._is_held
        self._sending.expect(has_unsent, touched)
        returning = pieces_coming_back(state) if unseen else ()
        self._uploads.want([
            each for each in uploads if (each.is_theirs or each.file_id not in unseen)  # 那一列還在問的，不會去看它在不在垃圾桶
            and (each.is_registered or each.folder_id or each.place.piece_id not in returning)
        ])
        self._trash.want(tasks)
        self._renames.want([] if self._is_held else rename_tasks(state, self._base, self._names, self._device))

    def _uploading(self) -> Set[str]:
        """正在傳的是哪幾個 Drive 檔"""
        return self._uploads.running_files

    def _after_upload(self) -> None:
        """一份傳完了，不管成不成：等它傳完才能丟、才能改名的，現在可以了"""
        self._trash.go_on()
        self._renames.look_again()
        self._tell_status()

    @property
    def _is_held(self) -> bool:
        """Google 上有工作表整張換過、一次少掉很多列，等人選：這之前不合併也不送"""
        return any(conflict.holds for conflict in self._state.conflicts)

    def _has_score(self, md5: str) -> bool:
        """這份內容在不在這台電腦上"""
        return self._store.score_path(md5) != ""

    def _tell(self) -> None:
        """內容換了"""
        for listener in list(self._listeners):
            listener()

    def _tell_status(self) -> None:
        """status 變了"""
        for listener in list(self._status_listeners):
            listener()

    # --- 從 Google 讀到的 ---

    def _filled_columns(self) -> Dict[str, Set[str]]:
        """上次讀到的譜庫目錄裡，每張工作表有內容的欄；還沒讀過時是空的。記的那一份壞了時照這台電腦現在的"""
        with self._lock:
            rows = self._base if self._base is not None else self._state.rows if self._state.base else {}
        filled = {sheet: {key for row in found.values() for key, value in row.items() if value} for sheet, found in rows.items()}
        # 上傳過的譜，內容指紋是照 Drive 填的（with_contents），舊的譜庫目錄可能從來沒有這一欄
        if not any(part["md5"] and not part["drive_file_id"] for part in rows.get(SHEET_PARTS, {}).values()):
            filled.get(SHEET_PARTS, set()).discard("md5")
        return filled

    def _before_read(self) -> None:
        """要讀譜庫目錄了：之後這台電腦又換了內容的，這次讀到的是換之前或之後說不準"""
        with self._lock:
            self._just_put = set()

    @_after_turning
    def _take_in(self, whole: WholeCatalog, turn: Turn) -> None:
        """讀到了 Google 上的全部內容：跟這台電腦改了的合在一起，寫下並通知。別台也換了轉到一半的那一份時，先存好再合，照常問人用哪一份

        Args:
            whole: 讀到的
            turn: 哪一輪；不算數的什麼都不做

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        there = rows_of(whole.tables)
        on_drive = seen_contents(there, {file_id: file.md5 for file_id, file in whole.files.items()})
        with self._lock:
            if not turn.is_current:
                return
            view = self._view
            self._put_over = put_over(on_drive, self._state, self._just_put)
            stirred = {seen.file_id for part_id, seen in on_drive.items() if part_id in self._just_put}
            self._in_files = {file_id: file.md5 for file_id, file in whole.files.items() if file_id not in stirred}
            on_drive = without_ours(on_drive, self._state, self._base_rows, self._just_put)
            self._see_drive(on_drive)
            remote = as_on_drive(there, on_drive)
            base = self._base if self._base is not None else without_base(self._state.rows, remote)
            found = self._reconciled(base, remote, Tabs(self._state.tabs, whole.sheet_ids, whole.listed))
            self._see_pages(whole.report)
            state = replace(self._with_composers_of(found), locale=whole.locale, name=self._state.name or whole.name)
            if self._base is not None and state.base and not found.is_held:  # 第一次讀到的、不知道原本是什麼的，不算收進了什麼
                state = replace(state, taken=with_taken(
                    state.taken, found.rows, found.both.rows, found.base, found.remote, found.both.followed,
                ))
            changed = self._keep_merged(state, found, found.both, whole.sheet_ids) or self._view is not view
            self._clean_up()
        if changed:
            self._tell()

    def _reconciled(self, base: Rows, remote: Rows, tabs: Tabs) -> Reconciled:
        """這台電腦的跟 Google 上的合起來；tabs 是每張工作表的 ID 與頁上列著誰。同一處的總譜兩台各加了一列的、兩台同時把同一份移到同一首的，
        先換成同一列"""
        shared = shared_scores(base, self._state.rows, remote)
        same = same_moves(acknowledged(base, self._state.sent, remote), self._state.rows, remote)  # 這台自己送過、沒收到回應的不算
        names = {**{old: new for old, new in same.items() if new not in shared.values()}, **shared}
        if names:
            for unfinished in tuple(self._unfinished_steps.values()):
                blank = CatalogState.empty(self._state.locale)
                kept = renumbered(replace(blank, undone=unfinished.undone, rows=unfinished.start or blank.rows), names)
                unfinished.undone, unfinished.start = kept.undone, kept.rows if unfinished.start is not None else None
            state = renumbered(self._state, names)
            state = self._with_left_scores(state, OneScore(state.rows, {row_id: row_id for row_id in shared.values()}))
            self._put_in_place(state, CatalogView(state, self._view))
            self._just_put = {names.get(part_id, part_id) for part_id in self._just_put}
        state = self._state
        replaced = {part_id: contents for part_id, contents in replaced_contents(state).items() if part_id not in self._put_over}
        found = reconciled(
            state.rows, state.sent, base, remote, state.conflicts, tabs, self._device, replaced, state.locale,
            (*state.steps, *state.undone),
        )
        if found.is_held:
            return found
        rows = one_owner_each(
            found.both.rows, state.rows, found.remote, self._has_score, self._device, undecided_scores(found.both.conflicts),
        )
        return found if rows is found.both.rows else replace(found, both=replace(found.both, rows=rows))

    def _see_drive(self, on_drive: Mapping[str, SeenContent]) -> None:
        """登記的每一份譜兩邊各是什麼內容；_lock 拿著時呼叫"""
        self._on_drive = on_drive
        self._differing = {part_id: seen for part_id, seen in on_drive.items() if seen.sheet and seen.sheet != seen.drive}

    def _outdated(self) -> Dict[str, str]:
        """試算表上要由這台電腦改正的內容指紋：分譜的編號 → Drive 上真的內容"""
        return outdated_fingerprints(self._differing, self._state)

    def _see_pages(self, report: Optional[TakeInReport]) -> None:
        """從給人看的頁收進了一次，換上沒有收的；這次沒有動頁、不知道的（None）照舊。_lock 拿著時呼叫"""
        if report is not None:
            self._pages = FromPages.of(report)
            self._seen_unread = still_listed(self._seen_unread, self._pages.unread)
            self._left_pages = self._follow_pages = False

    def _leaves_pages(self, tables: Mapping[str, List[List[str]]], sheet_ids: Mapping[str, str]) -> bool:
        """照這份內容寫的話，給人看的頁會被清空，這次先不動

        Args:
            tables: 剛讀到、整理好的各工作表
            sheet_ids: 現在每張工作表的 ID
        """
        remote = rows_of({sheet: tables.get(sheet, []) for sheet in CORE_SHEETS})
        with self._lock:
            state = self._state
            if not state.base:
                return False  # 第一次讀
            base = acknowledged(self._base_rows, state.sent, remote)
            return leaves_pages(base, state.rows, remote, Tabs(state.tabs, sheet_ids, _listed(tables)))

    def _changed_since_seen(self, cells: Sequence[UnreadCell]) -> Set[Cell]:
        """看不懂的這幾格裡，列出來之後人又在這台電腦上改過的"""
        with self._lock:
            seen, locale = self._seen_unread, self._state.locale
        return changed_since(cells, seen, locale)

    def _with_composers_of(self, found: Reconciled) -> CatalogState:
        """兩台各加的作曲家合的時候併成一位，復原與重做記的也跟著換"""
        for unfinished in tuple(self._unfinished_steps.values()):
            unfinished.undone = with_merged_composers(unfinished.undone, self._state.rows, found.rows)
        steps, undone = (with_merged_composers(each, self._state.rows, found.rows) for each in (self._state.steps, self._state.undone))
        return replace(self._state, steps=steps, undone=undone)

    # --- 送到 Google 的 ---

    @_after_turning
    def _look_at_files(self, service: CatalogService, turn: Turn) -> None:
        """要動到的檔現在在 Drive 上是什麼內容

        - 要拿掉登記的，連同檔跟著譜換到別列的：別處換過、這台電腦還沒看到的，合的時候就是兩邊改到同一份，先問人才刪；移走的那一份
          不能登記那個檔了，另外傳
        - 要放回去的（整張工作表不見之後，或刪掉又放回來）：放回去的可能是更早的一列，檔裡是之後換上去的，照檔裡的寫
        - 這台電腦換好了、試算表還沒寫的：別台看到之後又換回原本的，那是最後換的，這台電腦也換回去；不然試算表寫的跟 Drive 上的不同，
          之後沒有人會改。換成別的內容的，照兩邊改到同一份問人

        Raises:
            CatalogError: 讀不到，這次不送
        """
        with self._lock:
            parts, uploads = self._state.rows[SHEET_PARTS], self._state.uploads
            base = self._base_rows[SHEET_PARTS]
            leaving = {
                part_id: part for part_id, part in base.items()
                if part["drive_file_id"] and file_of(parts, part_id) != part["drive_file_id"]
            }
            # 檔跟著譜換了列的，裡面換過了算原本那一列的，不照它換掉移過去的
            sure = {"", *self._fresh_files, *(part["drive_file_id"] for part in leaving.values())}
            put = {
                part_id: part["md5"] for part_id, part in parts.items()
                if part_id not in uploads and part["drive_file_id"] not in sure and part["md5"] and (
                    (there := base.get(part_id)) is None
                    or there["drive_file_id"] in ("", part["drive_file_id"]) and there["md5"] != part["md5"]
                )
            }
        wanted = {*(part["drive_file_id"] for part in leaving.values()), *(parts[part_id]["drive_file_id"] for part_id in put)}
        files = service.files_now(wanted) if wanted else {}
        with self._lock:
            if turn.is_current:
                self._seen_files = {*sure, *wanted}
                stirred = {file_of(self._state.rows[SHEET_PARTS], part_id) for part_id in self._just_put}  # 問的時候可能正在換
                self._in_files.update((file_id, file.md5) for file_id, file in files.items() if file_id in wanted - stirred)
                self._check_again(put, files)
                self._put_back(put, files)
                on_sheet = {part_id: seen.sheet for part_id, seen in self._on_drive.items()}  # 人選過的，base 已經不是試算表上寫的
                changed = {part_id: base[part_id] for part_id in put if part_id in base}
                looked = {
                    part_id: SeenContent(file_id, on_sheet.get(part_id, part["md5"]), files[file_id].md5)
                    for part_id, part in (*leaving.items(), *changed.items())
                    if (file_id := part["drive_file_id"] or parts[part_id]["drive_file_id"]) in files
                }
                over = put_over({part_id: seen for part_id, seen in looked.items() if part_id in changed}, self._state, frozenset())
                self._put_over = self._put_over - changed.keys() | over
                looked = {part_id: seen for part_id, seen in looked.items() if part_id in leaving or part_id in over}
                told = without_ours(looked, self._state, self._base_rows, frozenset())  # 剛剛才問的，不必管讀的時候換到哪裡
                self._on_drive = {**self._on_drive, **told}
                self._strange = {
                    part_id for part_id, seen in told.items() if seen == looked[part_id] and seen.drive != base[part_id]["md5"]
                }

    def _check_again(self, put: Mapping[str, str], files: Mapping[str, DriveFile]) -> None:
        """試算表上還沒有登記過檔的一列（剛移過來、剛放回來的），這台看過檔裡是它要的，現在卻換成別的了：不照那個檔換掉，當成還沒傳好的再傳
        一次，由傳的那一邊問人，或另外傳一份；_lock 拿著時呼叫

        別台還看到那份譜在原本那一列，往檔裡放了別的又拿掉就會這樣：這台移好就關掉或睡著，試算表一直沒寫。

        Args:
            put: 同 _put_back
            files: 同 _put_back
        """
        state, base = self._state, self._base_rows[SHEET_PARTS]
        again = {
            part_id: file_id for part_id, md5 in put.items()
            if part_id not in state.uploads and not file_of(base, part_id) and md5 in state.known_on_drive.get(part_id, ())
            and state.rows[SHEET_PARTS].get(part_id, {}).get("md5") == md5
            and (file := files.get(file_id := file_of(state.rows[SHEET_PARTS], part_id))) is not None and file.md5 not in ("", md5)
        }
        if again:
            self._keep_read(replace(state, uploads={**state.uploads, **again}), self._base_rows)

    def _put_back(self, put: Mapping[str, str], files: Mapping[str, DriveFile]) -> None:
        """別台把這台電腦換上去的又換回試算表上那一份了，或要放回去的那一列比 Drive 上的舊：照 Drive 上的，換掉的那份記進「換掉的」；
        _lock 拿著時呼叫

        Args:
            put: 分譜 → 這台電腦換上去、已經傳好的內容，或要放回去的；問 Drive 之後人又改了的不算
            files: Drive 檔現在的樣子
        """
        parts, base = self._state.rows[SHEET_PARTS], self._base_rows[SHEET_PARTS]
        back = {
            part_id: {**parts[part_id], "md5": file.md5} for part_id, md5 in put.items()
            if parts.get(part_id, {}).get("md5") == md5 and part_id not in self._state.uploads
            and (file := files.get(parts[part_id]["drive_file_id"])) is not None and file.md5 not in ("", md5)
            and (part_id not in base or file.md5 == base[part_id]["md5"])
        }
        if back:
            # 換上去的是從別列移過來的時，那一份回到試算表上還登記著它的那一列
            rows = with_scores_of_both({**self._state.rows, SHEET_PARTS: {**parts, **back}}, self._state.rows, self._base_rows)
            gone = {key for part_id in back for key in (part_id, REPLACED + part_id)}
            known = {key: contents for key, contents in self._state.known_on_drive.items() if key not in gone}
            if self._keep_read(replace(self._state, rows=rows, known_on_drive=known), self._base):
                self._tell()

    @_after_turning
    def _next_step(
        self, remote: Rows, tables: Mapping[str, List[List[str]]], tabs: Mapping[str, str], turn: Turn,
    ) -> _Delivery:
        """照 Google 上現在的內容比出要寫哪幾格；寫之前先記下要寫什麼，回應沒收到時才認得出是自己寫的

        Args:
            remote: Google 上現在的
            tables: 同一份，讀到的各工作表，連同頁面紀錄
            tabs: 現在每張工作表的 ID
            turn: 哪一輪；不算數的什麼都不做

        Raises:
            OSError: 寫不進這台電腦，什麼都不送
        """
        with self._lock:
            if not turn.is_current:
                rows = self._state.rows
                return _Delivery(Reconciled(Merged(rows, remote), rows, remote, remote), Outgoing(), tabs)
            view, parts = self._view, remote[SHEET_PARTS]
            self._see_drive(seen_since(self._on_drive, remote, self._strange))
            self._differing = {part_id: seen for part_id, seen in self._differing.items() if part_id in parts}
            remote = as_on_drive(remote, self._on_drive)
            found = self._reconciled(self._base, remote, Tabs(self._state.tabs, tabs, _listed(tables)))
            if found.is_held:
                return _Delivery(found, Outgoing(), tabs)
            # 合好之後登記的檔可能換成別台傳的那一個了：這台電腦的內容還沒放進去的，先不說它就在裡面
            held = held_parts(with_merged(
                self._state, found.both.rows, found.both.base, self._has_score, self._device, found.remote, self._in_files,
            ), found.remote, found.both.conflicts)
            out = without_unseen(outgoing(found.both, found.remote, held), found.remote, self._seen_files)
            out, untold = with_fingerprints(out, found.both.rows, self._outdated()), untold_parts(self._state)
            out, both = written_again(out, found.both, found.remote, untold, self._device)
            found = replace(found, both=both)
            state = replace(self._with_composers_of(found), rows=found.rows, sent=out.sent)
            state = with_removed_names(state, parts, out.removed.get(SHEET_PARTS, ()))
            state = with_others_change(self._state, state, self._base_rows)  # 這台替同一個版本建的資料夾沒有算數的
            changed = self._keep_read(with_overwritten(state, remote, written(remote, out)), found.base) or self._view is not view
        if changed:
            self._tell()
        return _Delivery(found, out, tabs, untold)

    @_after_turning
    def _sent(
        self, step: _Delivery, report: Optional[TakeInReport], decisions: Sequence[Decision], log: Sequence[Row], turn: Turn,
    ) -> None:
        """寫進去了：base 往前，讀到的別處改的收進來；送的時候人又改的留著，下次再送

        Args:
            step: 送的那一次
            report: 從給人看的頁收進了什麼；這次沒有動頁時為 None
            decisions: 一起送去的，人選的與重打的
            log: 一起送去的發譜紀錄
            turn: 哪一輪；不算數的什麼都不做

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        with self._lock:
            if not turn.is_current:
                return
            self._see_pages(report)
            found, state = step.found, without_logged(self._state, [row["id"] for row in log])
            if report is None:
                self._left_pages, self._follow_pages = True, any(step.out.added.values())
            else:
                state = replace(state, waiting=tuple(each for each in state.waiting if each not in decisions))
            if found.is_held:
                changed = self._keep_merged(state, found, found.both, step.tabs)
            else:
                told = step.out.cells.get(SHEET_PARTS, {})
                self._see_drive({
                    part_id: seen._replace(sheet=seen.drive) if told.get(part_id, {}).get("md5") == seen.drive else seen
                    for part_id, seen in self._on_drive.items()
                })
                state = with_told(state, step.untold)
                done = settled(
                    found.rows, state.rows, found.both, step.out, found.base, found.remote, (*state.steps, *state.undone),
                )
                state = replace(
                    state, taken=with_taken(state.taken, state.rows, done.rows, found.base, found.remote, done.followed),
                )
                changed = self._keep_merged(state, found, done, step.tabs)
        if changed:
            self._tell()

    def _note_discarded(self, report: TakeInReport) -> None:
        """送出之前先記下：打在已經刪掉的那一筆上、頁上接著就沒有了的，人看過之前都要說得出來

        Raises:
            OSError: 寫不進這台電腦，什麼都不送
        """
        with self._lock:
            state = with_discarded(self._state, report.discarded)
            if state is not self._state:
                self._store.save(state)
                self._state = state

    def _keep_merged(self, state: CatalogState, found: Reconciled, both: Merged, tabs: Mapping[str, str]) -> bool:
        """寫下跟 Google 上的合好之後的樣子，_lock 拿著時呼叫；要先問人的只記下要問什麼

        Args:
            state: 列以外的都換好了
            found: 合的結果
            both: 合好的；送的時候人又改的也在
            tabs: 讀到的時候每張工作表的 ID

        Returns:
            內容有沒有變
        """
        self._to_compare = False
        if found.is_held:
            return self._keep_read(replace(self._state, conflicts=found.both.conflicts, waiting=state.waiting), self._base_rows)
        tabs = {**state.tabs, **{sheet: tab for sheet, tab in tabs.items() if tab and sheet in CORE_SHEETS}}
        state = with_merged(state, both.rows, both.base, self._has_score, self._device, found.remote, self._in_files)
        for unfinished in tuple(self._unfinished_steps.values()):
            unfinished.undone = with_followed(unfinished.undone, both.followed)
        steps, undone = (with_followed(each, both.followed) for each in (state.steps, state.undone))
        asked, base = rejoined(both.conflicts, state.rows, both.base)
        state = replace(state, sent={}, conflicts=asked, tabs=tabs, steps=steps, undone=undone)
        state = replace(state, twins=with_new_twins(state.twins, self._state.rows, self._base_rows, state.rows))
        changed = self._keep_read(with_others_change(self._state, state, self._base_rows), base)
        self._join_plain_twins()
        self._join_scores()
        return changed

    def _join_scores(self) -> None:
        """合好之後一處有兩列總譜的（兩台都寫好了才讀到對方的）只留一列；_lock 拿著時呼叫。不算人做的一步，留不留還沒選好的先不動

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        state = self._state
        one = with_one_score(state.rows, state.rows, self._base_rows, prefers_new=False)
        if one.names and undecided_rows(state.conflicts, SHEET_PARTS, "").isdisjoint((*one.names, *one.names.values())):
            gone = step_between(state.rows, one.rows, Spot())
            self._keep_changed(self._with_left_scores(self._with_thrown(replace(state, rows=one.rows), gone), one))

    # --- 發譜 ---

    @_after_turning
    def _note(self, change: Callable[[CatalogState], CatalogState]) -> None:
        """寫下發譜填的（services/publish_notes.py）：不是人的操作，不成一步，不接 Google 時也寫

        Args:
            change: 吃現在的內容、交出新的（core/publish_state.py）

        Raises:
            CatalogReadOnly: 這次不能改譜庫
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        self._check_writable()
        with self._lock:
            state = change(self._state)
            if state == self._state:
                return
            is_seen = state.rows is not self._state.rows
            self._put_in_place(state, CatalogView(state, self._view) if is_seen else self._view)
            self._look_over(touched=True)
        self._tell()
        self._tell_status()

    # --- 傳到 Drive 的 ---

    @_after_turning
    def _fill(self, change: Callable[[CatalogState], CatalogState], turn: Turn) -> None:
        """寫下泠靈自己填的（檔案 ID、檔名、資料夾）與傳到哪裡了；看得到的多半沒有變，那時不必通知。Drive 與這台電腦都沒有了的變成缺譜

        Args:
            change: 吃現在的內容、交出新的（core/catalog_unsent_scores.py）
            turn: 哪一輪；不算數的什麼都不做

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        with self._lock:
            # 不再接著原本那個檔的（別台又換過了，另外傳一個），沒有人要的話也要丟
            state = with_others_change(self._state, change(self._state), self._base_rows)
            state = with_untold(self._state, state, self._base_rows, self._now().isoformat(timespec="seconds"))
            if not turn.is_current or state == self._state:
                return
            known, before = state.known_on_drive, self._state.known_on_drive
            put = [part_id for part_id in known if known[part_id] != before.get(part_id)]
            self._just_put.update(put)
            for file_id in {file_of(each.rows[SHEET_PARTS], part_id) for each in (self._state, state) for part_id in put}:
                self._in_files.pop(file_id, None)
            self._given.update(given_names(self._state, state))
            old_parts = self._state.rows[SHEET_PARTS]
            self._fresh_files.update(
                part["drive_file_id"] for part_id, part in state.rows[SHEET_PARTS].items()
                if part is not (old := old_parts.get(part_id)) and old is not None and part["drive_file_id"] and not old["drive_file_id"]
            )
            is_seen = [part["md5"] for part in self._state.rows[SHEET_PARTS].values()] != [
                part["md5"] for part in state.rows[SHEET_PARTS].values()
            ]
            self._put_in_place(state, CatalogView(state, self._view) if is_seen else self._view)
            self._look_over(touched=True)
        if is_seen:
            self._tell()

    @_after_turning
    def _take_content(self, file_id: str, md5: str, turn: Turn) -> None:
        """Drive 上的檔換了內容，新的已經抄下來：分譜記的內容跟著換，算 Google 那邊的改動"""
        with self._lock:
            if not turn.is_current:
                return
            contents = {file_id: md5}
            self._see_drive({
                part_id: seen._replace(drive=md5) if seen.file_id == file_id else seen for part_id, seen in self._on_drive.items()
            })
            state = replace(self._state, rows=with_contents(self._state.rows, contents))
            changed = self._keep_read(state, with_contents(self._base_rows, contents))
        if changed:
            self._tell()

    def _keep_read(self, state: CatalogState, base: Rows) -> bool:
        """寫下讀到 Google 上的內容之後的樣子，_lock 拿著時呼叫；跟原本一樣時不寫

        Returns:
            有沒有變
        """
        state = replace(state, rows=without_gone_movements(state.rows, state.conflicts))
        state = without_moved_home(self._state, with_left_over(with_kept_folders(self._state, state)))
        state = with_unsure_places(self._state, with_taken_folders(self._state, state))
        state = with_lost_names(self._state, state, base)
        state = with_known_names(self._state, self._base_rows, state, base, self._names, self._given)
        state = with_language_chosen(self._state, self._base_rows, state, base)
        state = replace(state, cuts=moved_cuts(state.cuts, self._state.rows, state.rows))
        if state == self._state and base == self._base:
            self._look_over()
            return False
        is_same = state.rows == self._state.rows
        if not is_same:
            state = self._with_thrown(state, gone_between(self._state.rows, state.rows))
            state = replace(state, thrown=with_returned_empty(
                state.thrown, self._state.rows, state.rows, self._now(), _random_id, self._has_score,
            ))
        view = self._view if is_same and state.locale == self._state.locale else CatalogView(state, self._view)
        before = self._state.rows
        self._put_in_place(state, view, None if state.base and base == self._base else base)
        if not is_same:
            self._taken_in.append((view.number, before, state.rows))
        self._look_over()
        return not is_same

    def take_arriving(self, arriving: Arriving) -> None:
        """人說沒登入時整理的也放進這個譜庫：跟打開時就要放的一樣，在背後放"""
        if self._link is not None and self._mover is None and not self._read_only:
            with self._lock:
                self._take_from(arriving)
            self._link.go_on()

    def _take_from(self, arriving: Arriving) -> None:
        """沒登入時整理的那一份要放進這個譜庫"""
        self._mover = ArrivalMover(self._store, self._link, _Keeper(self), arriving, self._tell_status)
        self._link.join(self._mover)
        self._state = replace(self._state, brought=self._state.brought or self._mover.noted)  # 這台電腦上的內容壞了、重讀的

    def _clean_up(self) -> None:
        """打開時與之後一天一次：滿 30 天的不再記著（core/catalog_expiry.py），沒有任何地方提到的譜檔清掉；_lock 拿著時呼叫

        不清比清錯好：有譜正在抄進來、寫不進這台電腦、不確定用到哪些時都不清，下次再說。
        """
        now = self._now()
        is_busy = self._held or self._unfinished_steps  # 一次做好幾件的還沒做完時，可以重做的暫時放在別處，最後可能放回來
        if not self._can_clean or is_busy or self._cleaned is not None and now - self._cleaned < CLEAN_EVERY:
            return
        self._cleaned = now
        state = with_expired_gone(self._state, now)
        if is_brought_over(state) and not self._is_source_unread and (self._mover is None or self._mover.discard()):
            state, self._mover = without_brought(state), None
        try:
            if state != self._state:
                self._store.save(state)
                self._state = state
        except OSError:
            return
        self._store.clean(state, self._base)

    @contextmanager
    def _holding(self) -> Iterator[None]:
        """這一段裡抄進來的譜還沒有任何地方提到，先不清譜檔"""
        with self._lock:
            self._held += 1
        try:
            yield
        finally:
            with self._lock:
                self._held -= 1

    def _discard_unused(self, scores: Sequence[str], turn: Optional[Turn] = None) -> None:
        """刪掉沒有用到的譜檔

        Args:
            scores: 可以刪的（內容的 MD5）；譜庫有用到的留著
            turn: 背後做的是哪一輪；已經不算數的不刪，同一個譜庫可能又由另一個打開了，正要用它。之後打開時會清
        """
        with self._lock:
            if turn is not None and not turn.is_current:
                return
            used = self._state.scores()
            for md5 in scores:
                if md5 not in used:
                    self._store.discard(md5)


def _listed(tables: Mapping[str, List[List[str]]]) -> FrozenSet[str]:
    """讀到的頁面紀錄列著的編號"""
    return listed_on_pages(tables.get(SHEET_PAGE_RECORD, []))


class _Keeper:
    """背後抄來的、送出去的怎麼進譜庫核心，不放在譜庫核心對外的方法裡

    是 services/catalog_mirror.py 的 Keeper、catalog_sending.py 的 SendingKeeper、catalog_uploads.py 的 UploadKeeper 與 catalog_arrivals.py 的
    ArrivalKeeper。
    """

    def __init__(self, core: CatalogCore):
        """
        Args:
            core: 譜庫核心
        """
        self._core = core

    def filled_columns(self) -> Mapping[str, Set[str]]:
        """上次讀到的譜庫目錄裡，每張工作表有內容的欄"""
        return self._core._filled_columns()

    def before_read(self) -> None:
        """要讀譜庫目錄了"""
        self._core._before_read()

    def take_in(self, whole: WholeCatalog, turn: Turn) -> None:
        """讀到了全部的內容"""
        self._core._take_in(whole, turn)

    def take_content(self, file_id: str, md5: str, turn: Turn) -> None:
        """一份檔換了內容"""
        self._core._take_content(file_id, md5, turn)

    def by_core(self) -> ByCore:
        """從頁上收進時另外要的"""
        stamp = dict(zip(STAMPS, (self._core._now().isoformat(timespec="seconds"), CHANGED_ON_SHEET)))
        return ByCore(
            stamp, self._core._note_discarded, self._core._leaves_pages, self._core._follow_pages, self._core._changed_since_seen,
        )

    def decisions(self) -> Sequence[Decision]:
        """人選好、重打了的"""
        return self._core._state.waiting

    def look_at_files(self, service: CatalogService, turn: Turn) -> None:
        """要送了，先看要拿掉登記的、換了內容的檔"""
        self._core._look_at_files(service, turn)

    def next_step(self, remote: Rows, tables: Mapping[str, List[List[str]]], tabs: Mapping[str, str], turn: Turn) -> _Delivery:
        """比出要寫哪幾格"""
        return self._core._next_step(remote, tables, tabs, turn)

    def log(self) -> Sequence[Row]:
        """還沒送的發譜紀錄"""
        return self._core._state.publishing.log

    def sent(
        self, step: _Delivery, report: Optional[TakeInReport], decisions: Sequence[Decision], log: Sequence[Row], turn: Turn,
    ) -> None:
        """寫進去了"""
        self._core._sent(step, report, decisions, log, turn)

    @property
    def state(self) -> CatalogState:
        """這台電腦現在的內容"""
        return self._core._state

    def change(self, change: Callable[[CatalogState], CatalogState], turn: Turn) -> None:
        """寫下泠靈自己填的"""
        self._core._fill(change, turn)

    # --- 沒登入時整理的 ---

    @property
    def synced(self) -> Tuple[CatalogState, Rows]:
        """現在的內容，與上次跟 Google 一樣時的那些列"""
        with self._core._lock:
            return self._core._state, self._core._base_rows

    @property
    def view(self) -> CatalogView:
        """現在的內容給人看的樣子"""
        return self._core.view

    @property
    def drafts(self) -> Sequence[CutDraft]:
        """切到一半的"""
        return self._core.cuts.started

    def keep_draft(self, draft: CutDraft) -> None:
        """切到一半的帶過來"""
        self._core.cuts.keep(draft)

    def edit(self, rows: Rows, plan: Callable[[SheetEdits], T]) -> Tuple[Rows, T]:
        """在一份內容上做一次改動，不寫下"""
        state = replace(self._core._state, rows=rows)
        batch = self._core._scratch(state)
        result = plan(batch)
        return self._core._changed_by(state, batch).rows, result

    def thrown_by(self, before: Rows, after: Rows) -> Sequence[Thrown]:
        """從一份內容到另一份，刪掉、換掉了哪幾件"""
        return with_new((), step_between(before, after, Spot()), before, after, self._core._now(), _random_id)

    def holding(self) -> ContextManager[None]:
        """抄進來的譜還沒有任何地方提到，先不清譜檔"""
        return self._core._holding()

    def discard_unused(self, scores: Sequence[str], turn: Optional[Turn] = None) -> None:
        """抄進來又沒有用到的譜檔刪掉"""
        self._core._discard_unused(scores, turn)

    def place(self, before: CatalogState, plan: Plan, turn: Optional[Turn], spot: Optional[Spot] = None) -> bool:
        """寫下放好之後的樣子"""
        return self._core._place_arrived(before, plan, turn, spot)
