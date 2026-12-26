# -*- coding: utf-8 -*-
"""
譜庫核心：讀寫譜庫的唯一入口，沒有畫面（規格 #155 的〈譜庫核心〉、ADR 0009）

    - 讀：view 是現在的譜庫，不會變；改了之後是另一份。譜在這台電腦的哪裡是 score_path
    - 改：每個操作一個方法，回來時已經寫進這台電腦；做不成時丟出例外，譜庫維持原本的樣子
    - 通知：改了之後呼叫 subscribe 的函式，在做這件事的執行緒；畫面自己轉回主執行緒
    - 打開時的事：trouble 是譜庫讀不出來，unfinished 是上次沒匯入完的
    - Google：給了 remote 的是 Google 上的譜庫，start 之後在背後讀進全部的內容、把譜抄下來（services/catalog_mirror.py）；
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

    core = CatalogCore(folder, FileService(), LOCALE_ZH_TW, Remote(connect, BackgroundJobs()))
    core.start()
    core.status.remaining
"""
import threading
import uuid
from dataclasses import replace
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set, TypeVar

from core.catalog_constants import NUMBERED_SHEETS, SHEET_PARTS
from core.catalog_edits import SheetEdits
from core.catalog_import import PieceImport, add_import
from core.catalog_merge import merged, without_base
from core.catalog_models import WholeCatalog
from core.catalog_scores import wanted_scores, with_contents
from core.catalog_state import CatalogState, Rows, rows_of
from core.catalog_status import CatalogStatus, StatusKind, Why
from core.catalog_trouble import Trouble, TroubleKind
from core.catalog_view import CatalogView
from core.import_draft import ImportDraft
from services.catalog_mirror import CatalogMirror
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

    def __init__(self, folder: str, files: FileService, locale: str, remote: Optional[Remote] = None):
        """打開這台電腦上的那一份；接 Google 的之後另外呼叫 start

        Args:
            folder: 譜庫在這台電腦上的資料夾；還沒有時第一次改動才建
            files: 檔案服務
            locale: 還沒有內容時，新譜庫的欄位語言
            remote: Google 那一邊；只在這台電腦的譜庫沒有
        """
        self._files = files
        self._store = LocalCatalog(folder, files)
        self._lock = threading.Lock()
        self._listeners: List[Callable[[], None]] = []
        self._status_listeners: List[Callable[[], None]] = []
        opened = self._store.open(locale)
        self._state = opened.state
        self._base = opened.base
        self._trouble = opened.trouble
        self._link: Optional[GoogleLink] = None
        self._mirror: Optional[CatalogMirror] = None
        if remote is not None and not self._read_only:
            self._link = GoogleLink(remote, self._tell_status)
            self._mirror = CatalogMirror(self._store, self._link, remote, _Keeper(self), self._tell_status)
            self._link.join(self._mirror)
            self._mirror.want(wanted_scores(opened.state))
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
        """讀到哪裡、還有幾份譜沒抄下來、出了什麼事；只在這台電腦的譜庫一律是沒登入"""
        if self._mirror is not None:
            return replace(self._mirror.status, never_read=not self._state.base)
        if self._read_only:
            newer = self._trouble.kind is TroubleKind.NEWER
            return CatalogStatus(StatusKind.UNREADABLE, why=Why.NEWER if newer else Why.NOT_STORED)
        return CatalogStatus(StatusKind.SIGNED_OUT)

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
                return result
            view = CatalogView(state)
            self._store.save(state)
            self._state, self._view = state, view
            self._want_scores()
        self._tell()
        return result

    def _want_scores(self) -> None:
        """要抄的譜跟著現在的內容換；_lock 拿著時呼叫，兩邊同時改時才不會留下舊的那一份"""
        if self._mirror is not None:
            self._mirror.want(wanted_scores(self._state))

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

    def _take_in(self, whole: WholeCatalog, is_current: Callable[[], bool]) -> None:
        """讀到了 Google 上的全部內容：跟這台電腦改了的合在一起，寫下並通知

        Args:
            whole: 讀到的
            is_current: 這次讀的還算不算數；停下來了、重新開始了的不合進來

        Raises:
            OSError: 寫不進這台電腦，維持原本的樣子
        """
        remote = with_contents(rows_of(whole.tables), {file_id: file.md5 for file_id, file in whole.files.items()})
        with self._lock:
            if not is_current():
                return
            base = self._base if self._base is not None else without_base(self._state.rows, remote)
            both = merged(base, self._state.rows, remote)
            state = replace(self._state, locale=whole.locale, rows=both.rows, name=self._state.name or whole.name)
            changed = self._keep_read(state, both.base)
        if changed:
            self._tell()

    def _take_content(self, file_id: str, md5: str, is_current: Callable[[], bool]) -> None:
        """Drive 上的檔換了內容，新的已經抄下來：分譜記的內容跟著換，算 Google 那邊的改動"""
        with self._lock:
            if not is_current():
                return
            contents = {file_id: md5}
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
            return False
        view = CatalogView(state)
        self._state, self._base, self._view = self._store.save_read(state, base), base, view
        self._want_scores()
        return True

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
    """背後抄來的內容怎麼進譜庫核心（services/catalog_mirror.py 的 Keeper），不放在譜庫核心對外的方法裡"""

    def __init__(self, core: CatalogCore):
        """
        Args:
            core: 譜庫核心
        """
        self._core = core

    def filled_columns(self) -> Mapping[str, Set[str]]:
        """上次讀到的譜庫目錄裡，每張工作表有內容的欄"""
        return self._core._filled_columns()

    def take_in(self, whole: WholeCatalog, is_current: Callable[[], bool]) -> None:
        """讀到了全部的內容"""
        self._core._take_in(whole, is_current)

    def take_content(self, file_id: str, md5: str, is_current: Callable[[], bool]) -> None:
        """一份檔換了內容"""
        self._core._take_content(file_id, md5, is_current)
