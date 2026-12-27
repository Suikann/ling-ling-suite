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
經 _change 一次套用、一次寫下，所以只會整個做完或整個沒做。從 Google 讀到的跟這台電腦改了的合在一起
（core/catalog_merge.py）。可以在背景執行緒呼叫。

使用範例：
    core = CatalogCore(os.path.join(LOCAL_CATALOGS_DIR, LOCAL_ONLY_CATALOG), FileService(), LOCALE_ZH_TW)
    draft = core.read_scores(["/home/me/望春風"])
    piece_id = core.import_piece(draft.chosen())
    piece = core.view.piece(piece_id)
    core.score_path(piece.voices[0].md5)

    core = CatalogCore(folder, FileService(), LOCALE_ZH_TW, Remote(connect, BackgroundJobs()), device="9f2c61d0")
    core.start()
    core.status.unsent
"""
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple, TypeVar

from core.catalog_conflicts import still_open
from core.catalog_constants import NUMBERED_SHEETS, SHEET_EDITIONS, SHEET_PARTS, STAMPS
from core.catalog_edits import SheetEdits
from core.catalog_import import PieceImport, add_import
from core.catalog_merge import Merged, without_base
from core.catalog_models import WholeCatalog
from core.catalog_reconcile import Reconciled, reconciled
from core.catalog_scores import SeenContent, as_on_drive, seen_contents, wanted_scores, with_contents
from core.catalog_rows import Rows
from core.catalog_state import CatalogState, rows_of
from core.catalog_status import CatalogStatus, StatusKind, Why
from core.catalog_steps import STEPS_KEPT, Spot, Step
from core.catalog_trouble import Trouble, TroubleKind
from core.catalog_undo import joined, reverted, step_between, with_merged_composers
from core.catalog_unsent import Outgoing, outgoing, settled, unsent_places
from core.catalog_unsent_scores import (
    held_parts, still_wanted, unmarked_parts, wanted_uploads, with_changes, with_merged, without_ours,
)
from core.catalog_view import CatalogView
from core.import_draft import ImportDraft
from core.models import Headcount
from core.voice_edits import add_voice, move_voice, remove_voice, rename_voice, set_headcount, set_section, use_preset
from services.catalog_mirror import CatalogMirror
from services.catalog_sending import CatalogSending
from services.catalog_uploads import ScoreUploads
from services.catalog_writer import CatalogBatch
from services.file_service import FileService
from services.google_link import GoogleLink, Remote, Turn
from services.import_reader import read_scores
from services.local_catalog import Importing, LocalCatalog

T = TypeVar("T")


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
        skipped: 有幾處之後被別台電腦改過，沒有動
        is_changed: 有改回去的；全部都被別台電腦改過時是 False
    """
    spot: Spot
    skipped: int = 0
    is_changed: bool = True


class _Together(threading.local):
    """這個執行緒在「算一步」的那一段裡時，併成的那一步以它認出來（one_step）；不在時是空字串"""
    mark = ""


@dataclass(frozen=True)
class _Delivery:
    """送一次：跟 Google 上的合好的、要寫哪幾格，與寫之前 Google 上的"""
    found: Reconciled
    out: Outgoing
    remote: Rows


def _listen(listeners: List[Callable[[], None]], listener: Callable[[], None]) -> Callable[[], None]:
    """把 listener 加進去，交出拿掉它的函式"""
    listeners.append(listener)

    def stop() -> None:
        """不再聽"""
        if listener in listeners:
            listeners.remove(listener)
    return stop


class CatalogCore:
    """一個譜庫"""

    def __init__(
        self, folder: str, files: FileService, locale: str, remote: Optional[Remote] = None, device: str = "",
        now: Optional[Callable[[], datetime]] = None,
    ):
        """打開這台電腦上的那一份；接 Google 的之後另外呼叫 start

        Args:
            folder: 譜庫在這台電腦上的資料夾；還沒有時第一次改動才建
            files: 檔案服務
            locale: 還沒有內容時，新譜庫的欄位語言
            remote: Google 那一邊；只在這台電腦的譜庫沒有
            device: 這台電腦的代號（services/this_computer.py），改過的列記著是在哪裡改的
            now: 現在幾點，帶時區；省略時用 remote 的時鐘，沒有 remote 時用系統的
        """
        self._files = files
        self._device, self._now = device, now or (remote.jobs.now if remote is not None else _local_now)
        self._store = LocalCatalog(folder, files)
        self._lock = threading.Lock()
        self._turns, self._together = 0, _Together()
        self._unfinished_steps: Set[str] = set()  # 還在做的那幾步（Step.mark）
        self._listeners: List[Callable[[], None]] = []
        self._status_listeners: List[Callable[[], None]] = []
        opened = self._store.open(locale)
        self._state = opened.state
        self._base = opened.base
        self._trouble = opened.trouble
        self._to_compare = False         # 要人選的那一處人又改了：要重新跟 Google 上的比一次
        self._on_drive: Mapping[str, SeenContent] = {}   # 登記的每一份譜，試算表寫的內容與 Drive 上真的是什麼
        self._just_put: Set[str] = set()  # 這次讀譜庫目錄以來，這台電腦換過內容的分譜
        self._unsent: Set[Tuple[str, str]] = set()
        self._link: Optional[GoogleLink] = None
        self._mirror: Optional[CatalogMirror] = None
        self._sending: Optional[CatalogSending] = None
        self._uploads: Optional[ScoreUploads] = None
        if remote is not None and not self._read_only:
            self._link = GoogleLink(remote, self._tell_status)
            keeper = _Keeper(self)
            self._mirror = CatalogMirror(self._store, self._link, remote, keeper, self._tell_status)
            self._sending = CatalogSending(self._link, remote.jobs, keeper, self._mirror.read_again, self._tell_status)
            self._uploads = ScoreUploads(self._store, self._link, keeper, self._tell_status)
            for member in (self._mirror, self._sending, self._uploads):
                self._link.join(member)
            uploads = {**opened.state.uploads, **unmarked_parts(opened.state, opened.base, self._has_score)}
            self._state = replace(opened.state, uploads=still_wanted(
                uploads, opened.state.rows, opened.base, opened.state.known_on_drive,
            ))
            self._look_over()
        self._view = CatalogView(opened.state)
        importing = opened.importing
        self._unfinished = importing.title if importing and not self._view.has(*importing) else ""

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
    def unfinished(self) -> str:
        """上次關掉或當掉時匯入到一半、沒有放進來的那一首的曲名；沒有時為空字串。只有那之後第一次打開說得出來"""
        return self._unfinished

    def score_path(self, md5: str) -> str:
        """一份譜在這台電腦的哪裡（樂器表一列的 md5）；不在這台電腦上時為空字串。只能讀，不能改"""
        return self._store.score_path(md5)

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
        status, failed = self._mirror.status, self._uploads.not_sent
        unsent = self._unsent - {(SHEET_PARTS, each.place.part_id) for each in failed}
        trouble, conflicts = self._sending.trouble, self._state.conflicts
        troubles = tuple(dict.fromkeys((*status.troubles, *((trouble,) if trouble else ()))))
        kind = status.kind
        if kind in (StatusKind.DOWNLOADING, StatusKind.INCOMPLETE, StatusKind.NOT_UPDATED, StatusKind.COMPLETE):
            if failed:
                kind = StatusKind.INCOMPLETE
            elif unsent and not self._sending.is_stuck:
                kind = StatusKind.UPLOADING
            elif kind is StatusKind.COMPLETE and (troubles or unsent):
                kind = StatusKind.NOT_UPDATED
            elif kind is StatusKind.COMPLETE and conflicts:
                kind = StatusKind.UNDECIDED
        return replace(
            status, kind=kind, not_sent=failed, troubles=troubles, never_read=not self._state.base,
            unsent=len(unsent), conflicts=len(conflicts),
        )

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

    def send_now(self) -> None:
        """不等停手，現在就把還沒送的送出去；要關閉、等它傳完時用"""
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

    # --- 匯入 ---

    def read_scores(self, paths: Sequence[str]) -> ImportDraft:
        """讀進使用者選的檔與資料夾，猜出要匯入的一首；還沒放進譜庫

        Raises:
            OSError: 有資料夾讀不到，或選的檔已經不在
        """
        return read_scores(self._files, paths)

    def import_piece(self, chosen: PieceImport) -> str:
        """把一首新的曲目連同譜放進譜庫；使用者的檔只讀

        沒做成時譜庫維持原本的樣子，這次抄進來的譜檔也刪掉，不佔空間。做到一半關掉或當掉的，下次打開由 unfinished 說。

        Args:
            chosen: 要放什麼

        Returns:
            曲目的編號

        Raises:
            PieceExists: 譜庫已經有同名的一首
            CatalogReadOnly: 這次不能改譜庫
            OSError: 有檔讀不到，或寫不進這台電腦
        """
        self._check_writable()
        contents: Dict[str, str] = {}
        new: List[str] = []
        try:
            self._store.begin_import(Importing(chosen.title, chosen.composer))
            for path in dict.fromkeys(chosen.paths):
                contents[path], is_new = self._store.keep(path)
                if is_new:
                    new.append(contents[path])
            piece_id = self._change(lambda edits: add_import(edits, chosen, contents), lambda piece_id: Spot(piece_id=piece_id))
        except Exception:
            self._discard_unused(new)
            self._store.end_import()
            raise
        self._store.end_import()
        return piece_id

    # --- 樂器表 ---
    # 每一個都丟得出 NotThere（曲目或聲部已經不在）、CatalogReadOnly 與 OSError（寫不進這台電腦）

    def add_voice(self, piece_id: str, movement_id: str, name: str, beside: str = "") -> str:
        """新增一個聲部，回傳分譜的編號；接在 beside 後面，不同聲部組時接在同一組的最後（core/voice_edits.py）"""
        return self._change(
            lambda edits: add_voice(edits, piece_id, movement_id, name, beside),
            lambda part_id: Spot(piece_id=piece_id, movement_id=movement_id, part_id=part_id),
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

    def use_preset(self, piece_id: str, movement_id: str, voices: Sequence[str]) -> int:
        """還沒有樂器表時放上預設的一套（core/preset_sheets.py），回傳放上幾個聲部"""
        return self._change(
            lambda edits: use_preset(edits, piece_id, movement_id, voices),
            lambda _done: Spot(piece_id=piece_id, movement_id=movement_id),
        )

    def _spot_of(self, part_id: str) -> Spot:
        """樂器表的一列在哪裡"""
        part = self._state.rows[SHEET_PARTS][part_id]
        edition = self._state.rows[SHEET_EDITIONS].get(part["edition_id"], {})
        return Spot(piece_id=edition.get("piece_id", ""), movement_id=part["movement_id"], part_id=part_id)

    # --- 復原與重做 ---

    @property
    def can_undo(self) -> bool:
        """有沒有可以復原的；最近的那一步還在做（one_step）時要等它做完"""
        return bool(self._state.steps) and not self.is_in_step and not self._read_only

    @property
    def is_in_step(self) -> bool:
        """最近的那一步還在做，做完才能復原，不會只拿掉一半"""
        steps = self._state.steps
        return bool(steps) and steps[-1].mark in self._unfinished_steps

    @property
    def can_redo(self) -> bool:
        """有沒有可以重做的"""
        return bool(self._state.undone) and not self._read_only

    @property
    def turns(self) -> int:
        """打開之後改過、復原過、重做過幾次；跟之前問的不一樣，就是又改了別的"""
        return self._turns

    def undo(self) -> Optional[Travelled]:
        """改回上一步；送到 Google 過的也再送一次。之後被別台電腦改過的那幾格不動

        Returns:
            改在哪裡、有幾處沒有動；沒有可以復原的時為 None

        Raises:
            CatalogReadOnly: 這次不能改譜庫
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        return self._travel(is_undo=True)

    def redo(self) -> Optional[Travelled]:
        """把剛剛復原的那一步再做一次；回傳與例外同 undo"""
        return self._travel(is_undo=False)

    @contextmanager
    def one_step(self) -> Iterator[None]:
        """這一段裡在同一個執行緒做的幾件事，復原時算一步；每一件照樣做完就寫下

        那一步排在它開始的地方：這段時間別的執行緒改的（例如背後匯入時人在畫面上改）各是一步，排在它後面。

        例如一次匯入幾十首：with core.one_step(): …
        """
        if self._together.mark:
            yield  # 已經在另一段裡面，跟著它算
            return
        mark = self._together.mark = _random_id()
        self._unfinished_steps.add(mark)
        try:
            yield
        finally:
            self._together.mark = ""
            self._unfinished_steps.discard(mark)
            self._tell_status()

    def _with_step(self, step: Step) -> Tuple[Step, ...]:
        """記下剛做的一步；在「算一步」的那一段裡時，併進那一段的那一步"""
        steps, mark = self._state.steps, self._together.mark
        place = next((place for place, each in enumerate(steps) if mark and each.mark == mark), None)
        if place is None:
            return (*steps, replace(step, mark=mark))[-STEPS_KEPT:]
        both = joined(steps[place], step)
        return (*steps[:place], *(() if both.is_empty else (both,)), *steps[place + 1:])

    def _travel(self, is_undo: bool) -> Optional[Travelled]:
        """復原或重做一步：這一步從一邊拿出來，真的改掉了什麼放進另一邊；早就跟改之前一樣的跳過"""
        self._check_writable()
        with self._lock:
            steps, others = (self._state.steps, self._state.undone) if is_undo else (self._state.undone, self._state.steps)
            rows, done = self._state.rows, None
            while steps and done is None and steps[-1].mark not in self._unfinished_steps:
                steps, step = steps[:-1], steps[-1]
                rows, skipped = reverted(step, self._state.rows)
                back = step_between(self._state.rows, rows, step.spot)
                if not back.is_empty:
                    others = (*others, back)[-STEPS_KEPT:]
                if skipped or not back.is_empty:
                    done = Travelled(step.spot, skipped, not back.is_empty)
            steps, undone = (steps, others) if is_undo else (others, steps)
            state = replace(self._state, rows=rows, steps=steps, undone=undone)
            if state == self._state:
                return None
            self._keep_changed(state)
        self._tell()
        self._tell_status()
        return done

    # --- 改 ---

    @property
    def _read_only(self) -> bool:
        """這次不能改"""
        return self._trouble is not None and self._trouble.read_only

    def _check_writable(self) -> None:
        """不能改時丟出 CatalogReadOnly"""
        if self._read_only:
            raise CatalogReadOnly(self._trouble.path)

    def _change(self, plan: Callable[[SheetEdits], T], spot: Callable[[T], Spot] = lambda _result: Spot()) -> T:
        """套用一次改動並寫下；全部的改動都經這裡，自己比出改了什麼，記成可以復原的一步。改完跟原本一樣時不寫也不通知

        Args:
            plan: 看著現在的內容放進改動；丟出例外就什麼都不改
            spot: 以 plan 的回傳值說改在哪裡，復原時帶人回去

        Returns:
            plan 的回傳值
        """
        self._check_writable()
        with self._lock:
            batch = CatalogBatch(self._state.tables(), set(), self._state.locale, _random_id)
            result = plan(batch)
            state = self._state.with_tables({sheet: batch.result(sheet) for sheet in NUMBERED_SHEETS})
            if state == self._state:
                self._look_over()  # 壞掉的譜換成同一份好的，內容一樣，也要再傳
                return result
            step = step_between(self._state.rows, state.rows, spot(result))
            self._keep_changed(replace(state, steps=self._with_step(step), undone=()))
        self._tell()
        self._tell_status()
        return result

    def _keep_changed(self, state: CatalogState) -> None:
        """寫下人改了之後的內容，_lock 拿著時呼叫

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        state = self._signed(state)
        view = CatalogView(state)
        self._store.save(state)
        self._to_compare = self._to_compare or len(state.conflicts) < len(self._state.conflicts)
        self._state, self._view = state, view
        self._turns += 1
        self._look_over(touched=True)

    def _signed(self, state: CatalogState) -> CatalogState:
        """人改了之後的內容：改過的列記下什麼時候、在哪台電腦改的，新放的譜記下要傳"""
        stamp = dict(zip(STAMPS, (self._now().isoformat(timespec="seconds"), self._device)))
        rows: Dict[str, Dict[str, Mapping[str, str]]] = {}
        for sheet, found in state.rows.items():
            before = self._state.rows[sheet]
            rows[sheet] = {
                row_id: before[row_id] if row == before.get(row_id) else {**row, **stamp} if STAMPS[0] in row else row
                for row_id, row in found.items()
            }
        return replace(
            with_changes(self._state, rows, self._base, self._has_score), conflicts=still_open(state.conflicts, rows),
            steps=state.steps, undone=state.undone,
        )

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
        self._mirror.want(wanted_scores(state))
        sheet = unsent_places(self._base_rows, state.rows, state.conflicts, held_parts(state), state.sent)
        uploads = wanted_uploads(state, self._base)
        self._unsent = sheet | {(SHEET_PARTS, each.place.part_id) for each in uploads}
        self._sending.expect(bool(sheet) or self._to_compare, touched)
        self._uploads.want(uploads)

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

    def _take_in(self, whole: WholeCatalog, turn: Turn) -> None:
        """讀到了 Google 上的全部內容：跟這台電腦改了的合在一起，寫下並通知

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
            self._on_drive = on_drive = without_ours(on_drive, self._state, self._base_rows, self._just_put)
            remote = as_on_drive(there, on_drive)
            base = self._base if self._base is not None else without_base(self._state.rows, remote)
            found = reconciled(self._state.rows, self._state.sent, base, remote)
            state = replace(self._with_composers_of(found), locale=whole.locale, name=self._state.name or whole.name)
            changed = self._keep_merged(state, found.both)
        if changed:
            self._tell()

    def _with_composers_of(self, found: Reconciled) -> CatalogState:
        """兩台各加的作曲家合的時候併成一位，復原與重做記的也跟著換"""
        steps, undone = (with_merged_composers(each, self._state.rows, found.rows) for each in (self._state.steps, self._state.undone))
        return replace(self._state, steps=steps, undone=undone)

    # --- 送到 Google 的 ---

    def _next_step(self, remote: Rows, turn: Turn) -> _Delivery:
        """照 Google 上現在的內容比出要寫哪幾格；寫之前先記下要寫什麼，回應沒收到時才認得出是自己寫的

        Args:
            remote: Google 上現在的
            turn: 哪一輪；不算數的什麼都不做

        Raises:
            OSError: 寫不進這台電腦，什麼都不送
        """
        with self._lock:
            if not turn.is_current:
                rows = self._state.rows
                return _Delivery(Reconciled(Merged(rows, remote), rows, remote), Outgoing(), remote)
            # 讀過之後才寫上去的內容指紋是對的，不必再換成那時 Drive 上的
            parts = remote[SHEET_PARTS]
            self._on_drive = {
                part_id: seen for part_id, seen in self._on_drive.items()
                if part_id not in parts or parts[part_id]["md5"] == seen.sheet
            }
            remote = as_on_drive(remote, self._on_drive)
            found = reconciled(self._state.rows, self._state.sent, self._base, remote)
            # 合好之後登記的檔可能換成別台傳的那一個了：這台電腦的內容還沒放進去的，先不說它就在裡面
            held = held_parts(with_merged(self._state, found.both.rows, found.both.base, self._has_score))
            out = outgoing(found.both, remote, held)
            changed = self._keep_read(replace(self._with_composers_of(found), rows=found.rows, sent=out.sent), found.base)
        if changed:
            self._tell()
        return _Delivery(found, out, remote)

    def _sent(self, step: _Delivery, turn: Turn) -> None:
        """寫進去了：base 往前，讀到的別處改的收進來；送的時候人又改的留著，下次再送

        Args:
            step: 送的那一次
            turn: 哪一輪；不算數的什麼都不做

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        with self._lock:
            if not turn.is_current:
                return
            done = settled(step.found.rows, self._state.rows, step.found.both, step.out, step.found.base, step.remote)
            changed = self._keep_merged(self._state, done)
        if changed:
            self._tell()

    def _keep_merged(self, state: CatalogState, both: Merged) -> bool:
        """寫下跟 Google 上的合好之後的樣子，_lock 拿著時呼叫

        Args:
            state: 列以外的都換好了
            both: 合好的

        Returns:
            內容有沒有變
        """
        self._to_compare = False
        state = replace(with_merged(state, both.rows, both.base, self._has_score), sent={}, conflicts=both.conflicts)
        return self._keep_read(state, both.base)

    # --- 傳到 Drive 的 ---

    def _fill(self, change: Callable[[CatalogState], CatalogState], turn: Turn) -> None:
        """寫下泠靈自己填的（檔案 ID、檔名、資料夾）與傳到哪裡了；看得到的都沒有變，不必通知

        Args:
            change: 吃現在的內容、交出新的（core/catalog_unsent_scores.py）
            turn: 哪一輪；不算數的什麼都不做

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        with self._lock:
            state = change(self._state)
            if not turn.is_current or state == self._state:
                return
            known, before = state.known_on_drive, self._state.known_on_drive
            self._just_put.update(part_id for part_id in known if known[part_id] != before.get(part_id))
            self._store.save(state)
            self._state = state
            self._look_over(touched=True)

    def _take_content(self, file_id: str, md5: str, turn: Turn) -> None:
        """Drive 上的檔換了內容，新的已經抄下來：分譜記的內容跟著換，算 Google 那邊的改動"""
        with self._lock:
            if not turn.is_current:
                return
            contents = {file_id: md5}
            self._on_drive = {
                part_id: seen._replace(drive=md5) if seen.file_id == file_id else seen for part_id, seen in self._on_drive.items()
            }
            state = replace(self._state, rows=with_contents(self._state.rows, contents))
            changed = self._keep_read(state, with_contents(self._base_rows, contents))
        if changed:
            self._tell()

    def _keep_read(self, state: CatalogState, base: Rows) -> bool:
        """寫下讀到 Google 上的內容之後的樣子，_lock 拿著時呼叫；跟原本一樣時不寫

        Returns:
            有沒有變
        """
        if state == self._state and base == self._base:
            self._look_over()
            return False
        is_same = state.rows == self._state.rows
        view = self._view if is_same and state.locale == self._state.locale else CatalogView(state)
        if state.base and base == self._base:
            self._store.save(state)
        else:
            state = self._store.save_read(state, base)
        self._state, self._base, self._view = state, base, view
        self._look_over()
        return not is_same

    def _discard_unused(self, scores: Sequence[str]) -> None:
        """刪掉沒有用到的譜檔

        Args:
            scores: 可以刪的（內容的 MD5）；譜庫有用到的留著
        """
        with self._lock:
            used = self._state.scores()
            for md5 in scores:
                if md5 not in used:
                    self._store.discard(md5)


class _Keeper:
    """背後抄來的、送出去的怎麼進譜庫核心，不放在譜庫核心對外的方法裡

    是 services/catalog_mirror.py 的 Keeper、catalog_sending.py 的 SendingKeeper 與 catalog_uploads.py 的 UploadKeeper。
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

    def next_step(self, remote: Rows, turn: Turn) -> _Delivery:
        """比出要寫哪幾格"""
        return self._core._next_step(remote, turn)

    def sent(self, step: _Delivery, turn: Turn) -> None:
        """寫進去了"""
        self._core._sent(step, turn)

    @property
    def state(self) -> CatalogState:
        """這台電腦現在的內容"""
        return self._core._state

    def change(self, change: Callable[[CatalogState], CatalogState], turn: Turn) -> None:
        """寫下泠靈自己填的"""
        self._core._fill(change, turn)
