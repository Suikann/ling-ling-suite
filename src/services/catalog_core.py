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
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple, TypeVar

from core.catalog_conflicts import still_open
from core.catalog_constants import NUMBERED_SHEETS, SHEET_EDITIONS, SHEET_PARTS, STAMPS
from core.catalog_edits import SheetEdits
from core.catalog_import import PieceImport, add_import
from core.catalog_files import (
    ScoreUpload, folder_keys, held_parts, still_known, still_wanted, unmarked_parts, wanted_uploads, with_changes, with_merged,
)
from core.catalog_merge import Merged, without_base
from core.catalog_models import DriveFile, WholeCatalog
from core.catalog_reconcile import Reconciled, reconciled
from core.catalog_scores import SeenContent, as_on_drive, seen_contents, wanted_scores, with_contents
from core.catalog_rows import Rows
from core.catalog_state import CatalogState, rows_of
from core.catalog_status import CatalogStatus, StatusKind, Why
from core.catalog_trouble import Trouble, TroubleKind
from core.catalog_unsent import Outgoing, outgoing, settled, unsent_places
from core.catalog_view import CatalogView
from core.import_draft import ImportDraft
from services.catalog_mirror import CatalogMirror
from services.catalog_sending import CatalogSending
from services.catalog_uploads import ScoreUploads
from services.catalog_writer import CatalogBatch
from services.file_service import FileService
from services.google_link import GoogleLink, Remote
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
class _Step:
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
            self._sending = CatalogSending(
                self._link, remote.jobs, keeper, lambda: self._mirror.is_read, self._mirror.read_again, self._tell_status,
            )
            self._uploads = ScoreUploads(self._store, self._link, keeper, lambda: self._mirror.is_read, self._tell_status)
            for member in (self._mirror, self._sending, self._uploads):
                self._link.join(member)
            uploads = {**opened.state.uploads, **unmarked_parts(opened.state, opened.base)}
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
            piece_id = self._change(lambda edits: add_import(edits, chosen, contents))
        except Exception:
            self._discard_unused(new)
            self._store.end_import()
            raise
        self._store.end_import()
        return piece_id

    # --- 改 ---

    @property
    def _read_only(self) -> bool:
        """這次不能改"""
        return self._trouble is not None and self._trouble.read_only

    def _check_writable(self) -> None:
        """不能改時丟出 CatalogReadOnly"""
        if self._read_only:
            raise CatalogReadOnly(self._trouble.path)

    def _change(self, plan: Callable[[SheetEdits], T]) -> T:
        """套用一次改動並寫下；全部的改動都經這裡。改完跟原本一樣時不寫也不通知

        Args:
            plan: 看著現在的內容放進改動；丟出例外就什麼都不改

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
            state = self._signed(state)
            view = CatalogView(state)
            self._store.save(state)
            self._to_compare = self._to_compare or len(state.conflicts) < len(self._state.conflicts)
            self._state, self._view = state, view
            self._look_over(touched=True)
        self._tell()
        self._tell_status()
        return result

    def _signed(self, state: CatalogState) -> CatalogState:
        """人改了之後的內容：改過的列記下什麼時候、在哪台電腦改的，新放的譜記下要傳"""
        stamp = dict(zip(STAMPS, (self._now().isoformat(timespec="seconds"), self._device)))
        rows: Dict[str, Dict[str, Mapping[str, str]]] = {}
        for sheet, found in state.rows.items():
            before = self._state.rows[sheet]
            rows[sheet] = {
                row_id: row if row == before.get(row_id) or STAMPS[0] not in row else {**row, **stamp}
                for row_id, row in found.items()
            }
        return replace(with_changes(self._state, rows, self._base, self._has_score), conflicts=still_open(state.conflicts, rows))

    def _look_over(self, touched: bool = False) -> None:
        """內容換了：要抄的、要傳的與還有幾處沒送跟著換；_lock 拿著時呼叫，兩邊同時改時才不會留下舊的那一份

        Args:
            touched: 是這台電腦剛改的，要等人停手才送
        """
        if self._mirror is None:
            return
        state, base = self._state, self._base if self._base is not None else CatalogState.empty(self._state.locale).rows
        self._mirror.want(wanted_scores(state))
        sheet = unsent_places(base, state.rows, state.conflicts, held_parts(state), state.sent)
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

    def _take_in(self, whole: WholeCatalog, is_current: Callable[[], bool]) -> None:
        """讀到了 Google 上的全部內容：跟這台電腦改了的合在一起，寫下並通知

        Args:
            whole: 讀到的
            is_current: 這次讀的還算不算數；停下來了、重新開始了的不合進來

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        there = rows_of(whole.tables)
        on_drive = seen_contents(there, {file_id: file.md5 for file_id, file in whole.files.items()})
        with self._lock:
            if not is_current():
                return
            self._on_drive = on_drive = self._without_ours(on_drive)
            remote = as_on_drive(there, on_drive)
            base = self._base if self._base is not None else without_base(self._state.rows, remote)
            found = reconciled(self._state.rows, self._state.sent, base, remote)
            state = replace(self._state, locale=whole.locale, name=self._state.name or whole.name)
            changed = self._keep_merged(state, found.both)
        if changed:
            self._tell()

    def _without_ours(self, on_drive: Mapping[str, SeenContent]) -> Mapping[str, SeenContent]:
        """這台電腦換過、內容已經到了 Drive、還沒寫進試算表的檔，照試算表的：照樣要寫，別台電腦才看得出換過

        試算表上已經是別台寫的內容時也照試算表的，才看得出兩台都換過。讀的時候這台電腦還在換的，讀到的是換之前或之後說不準，一樣算。
        """
        base = self._base[SHEET_PARTS] if self._base is not None else {}

        def as_written(part_id: str, seen: SeenContent) -> SeenContent:
            """一份：是這台電腦放的就換成試算表上的；舊的泠靈沒有寫內容指紋的，是上次同步時的"""
            if part_id not in base or not (part_id in self._just_put or seen.drive in self._state.known_on_drive.get(part_id, ())):
                return seen
            return seen._replace(drive=seen.sheet or base[part_id]["md5"])
        return {part_id: as_written(part_id, seen) for part_id, seen in on_drive.items()}

    # --- 送到 Google 的 ---

    def _next_step(self, remote: Rows, is_current: Callable[[], bool]) -> _Step:
        """照 Google 上現在的內容比出要寫哪幾格；寫之前先記下要寫什麼，回應沒收到時才認得出是自己寫的

        Args:
            remote: Google 上現在的
            is_current: 這一輪還算不算數；不算數的一格都不寫

        Raises:
            OSError: 寫不進這台電腦，什麼都不送
        """
        with self._lock:
            if not is_current():
                rows = self._state.rows
                return _Step(Reconciled(Merged(rows, remote), rows, remote), Outgoing(), remote)
            # 讀過之後才寫上去的內容指紋是對的，不必再換成那時 Drive 上的
            parts = remote[SHEET_PARTS]
            self._on_drive = {
                part_id: seen for part_id, seen in self._on_drive.items()
                if part_id not in parts or parts[part_id]["md5"] == seen.sheet
            }
            remote = as_on_drive(remote, self._on_drive)
            found = reconciled(self._state.rows, self._state.sent, self._base, remote)
            # 合好之後登記的檔可能換成別台傳的那一個了：這台電腦的內容還沒放進去的，先不說它就在裡面
            held = held_parts(with_merged(self._state, found.both.rows, found.both.base))
            out = outgoing(found.both, remote, held)
            changed = self._keep_read(replace(self._state, rows=found.rows, sent=out.sent), found.base)
        if changed:
            self._tell()
        return _Step(found, out, remote)

    def _sent(self, step: _Step, is_current: Callable[[], bool]) -> None:
        """寫進去了：base 往前，讀到的別處改的收進來；送的時候人又改的留著，下次再送

        Args:
            step: 送的那一次
            is_current: 這一輪還算不算數；不算數的不收，下次讀到時認得出是自己寫的

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        with self._lock:
            if not is_current():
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
        state = replace(with_merged(state, both.rows, both.base), sent={}, conflicts=both.conflicts)
        return self._keep_read(state, both.base)

    # --- 傳到 Drive 的 ---

    def _fill(self, state: CatalogState) -> None:
        """寫下泠靈自己填的（檔案 ID、檔名、資料夾）；看得到的都沒有變，不必通知。_lock 拿著時呼叫

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        if state != self._state:
            self._store.save(state)
            self._state = state
            self._look_over(touched=True)

    def _reserve(self, files: Mapping[str, str], folders: Mapping[str, str], is_current: Callable[[], bool]) -> None:
        """記下跟 Drive 要好的 ID；已經有的不換"""
        with self._lock:
            if is_current():
                uploads = {part_id: file_id or files.get(part_id, "") for part_id, file_id in self._state.uploads.items()}
                self._fill(replace(self._state, uploads=uploads, folders={**folders, **self._state.folders}))

    def _folder_made(self, edition_id: str, folder_id: str, is_current: Callable[[], bool]) -> None:
        """版本的資料夾建好了，登記在版本上"""
        with self._lock:
            editions = self._state.rows[SHEET_EDITIONS]
            if is_current() and edition_id in editions and not editions[edition_id]["drive_folder_id"]:
                rows = {**self._state.rows, SHEET_EDITIONS: {
                    **editions, edition_id: {**editions[edition_id], "drive_folder_id": folder_id},
                }}
                folders = {key: value for key, value in self._state.folders.items() if key not in folder_keys(edition_id)}
                self._fill(replace(self._state, rows=rows, folders=folders))

    def _folder_gone(self, edition_id: str, folder_id: str, is_current: Callable[[], bool]) -> None:
        """版本登記的資料夾被人刪掉了，拿掉登記；已經換成另一個的不動"""
        with self._lock:
            editions = self._state.rows[SHEET_EDITIONS]
            if is_current() and editions.get(edition_id, {}).get("drive_folder_id") == folder_id:
                rows = {**self._state.rows, SHEET_EDITIONS: {
                    **editions, edition_id: {**editions[edition_id], "drive_folder_id": ""},
                }}
                self._fill(replace(self._state, rows=rows))

    def _let_go(self, upload: ScoreUpload, is_current: Callable[[], bool]) -> None:
        """分譜登記的檔不能用了：拿掉登記，之後當成新的另外傳一個"""
        part_id = upload.place.part_id
        with self._lock:
            parts = self._state.rows[SHEET_PARTS]
            if is_current() and parts.get(part_id, {}).get("drive_file_id") == upload.file_id:
                row = {**parts[part_id], "drive_file_id": "", "file_name": ""}
                known = {key: contents for key, contents in self._state.known_on_drive.items() if key != part_id}
                self._fill(replace(
                    self._state, rows={**self._state.rows, SHEET_PARTS: {**parts, part_id: row}},
                    uploads={**self._state.uploads, part_id: ""}, known_on_drive=known,
                ))

    def _putting(self, upload: ScoreUpload, is_current: Callable[[], bool]) -> None:
        """要換掉登記過的檔的內容了：先記下放的是什麼"""
        part_id = upload.place.part_id
        with self._lock:
            if is_current():
                self._just_put.add(part_id)
                contents = dict.fromkeys((*self._state.known_on_drive.get(part_id, ()), upload.md5))
                self._fill(replace(self._state, known_on_drive={**self._state.known_on_drive, part_id: list(contents)}))

    def _uploaded(self, upload: ScoreUpload, file: DriveFile, is_current: Callable[[], bool]) -> None:
        """一份的內容到了 Drive：登記在分譜上；傳的時候人又換了內容的，之後再以同一個檔傳一次"""
        part_id = upload.place.part_id
        with self._lock:
            parts = self._state.rows[SHEET_PARTS]
            if not is_current() or part_id not in parts:
                return
            row = {**parts[part_id], "drive_file_id": file.id, "file_name": file.name}
            uploads = dict(self._state.uploads)
            if row["md5"] == upload.md5:
                uploads.pop(part_id, None)
            elif part_id in uploads:
                uploads[part_id] = file.id
            rows = {**self._state.rows, SHEET_PARTS: {**parts, part_id: row}}
            self._just_put.add(part_id)
            known = {**self._state.known_on_drive, part_id: [upload.md5]}  # Drive 上確定是這一份了
            known = still_known(known, rows, self._base, uploads)
            self._fill(replace(self._state, rows=rows, uploads=uploads, known_on_drive=known))

    def _take_content(self, file_id: str, md5: str, is_current: Callable[[], bool]) -> None:
        """Drive 上的檔換了內容，新的已經抄下來：分譜記的內容跟著換，算 Google 那邊的改動"""
        with self._lock:
            if not is_current():
                return
            contents = {file_id: md5}
            self._on_drive = {
                part_id: seen._replace(drive=md5) if seen.file_id == file_id else seen for part_id, seen in self._on_drive.items()
            }
            state = replace(self._state, rows=with_contents(self._state.rows, contents))
            changed = self._keep_read(state, with_contents(self._base or CatalogState.empty(state.locale).rows, contents))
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

    def take_in(self, whole: WholeCatalog, is_current: Callable[[], bool]) -> None:
        """讀到了全部的內容"""
        self._core._take_in(whole, is_current)

    def take_content(self, file_id: str, md5: str, is_current: Callable[[], bool]) -> None:
        """一份檔換了內容"""
        self._core._take_content(file_id, md5, is_current)

    def next_step(self, remote: Rows, is_current: Callable[[], bool]) -> _Step:
        """比出要寫哪幾格"""
        return self._core._next_step(remote, is_current)

    def sent(self, step: _Step, is_current: Callable[[], bool]) -> None:
        """寫進去了"""
        self._core._sent(step, is_current)

    @property
    def state(self) -> CatalogState:
        """這台電腦現在的內容"""
        return self._core._state

    def reserve(self, files: Mapping[str, str], folders: Mapping[str, str], is_current: Callable[[], bool]) -> None:
        """記下跟 Drive 要好的 ID"""
        self._core._reserve(files, folders, is_current)

    def folder_made(self, edition_id: str, folder_id: str, is_current: Callable[[], bool]) -> None:
        """版本的資料夾建好了"""
        self._core._folder_made(edition_id, folder_id, is_current)

    def folder_gone(self, edition_id: str, folder_id: str, is_current: Callable[[], bool]) -> None:
        """版本登記的資料夾被人刪掉了"""
        self._core._folder_gone(edition_id, folder_id, is_current)

    def let_go(self, upload: ScoreUpload, is_current: Callable[[], bool]) -> None:
        """登記的檔不能用了"""
        self._core._let_go(upload, is_current)

    def putting(self, upload: ScoreUpload, is_current: Callable[[], bool]) -> None:
        """要換掉登記過的檔的內容了"""
        self._core._putting(upload, is_current)

    def uploaded(self, upload: ScoreUpload, file: DriveFile, is_current: Callable[[], bool]) -> None:
        """一份的內容到了 Drive"""
        self._core._uploaded(upload, file, is_current)
