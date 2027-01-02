# -*- coding: utf-8 -*-
"""
這台電腦上的譜庫：現在用的是哪一個，與登入 Google、找出有哪些可以用、換一個、開一個新的；華夏帳號與現在這個譜庫的發譜也在這裡

每個譜庫在這台電腦上各有一個資料夾、各是一個 CatalogCore：還沒選 Google 上的譜庫時用只在這台電腦的那一個
（LOCAL_ONLY_CATALOG），選了之後把它併進去（services/catalog_arrivals.py）。併進哪一個記在那一份的資料夾裡：做到一半換到別的譜庫時，
剩下的留給原本那一個，後來的說得出放在哪裡（kept_in），人要的話也放一份（bring_here_too）。選了哪一個記在偏好設定，跟舊視窗共用同一組鍵；
偏好不見了、而沒登入時整理的已經放進一個譜庫時，就是用那一個。

登入、找譜庫與開新的都會等 Google（登入還要等人在瀏覽器按），在背景執行緒呼叫；換一個（use）在主執行緒呼叫，
馬上就換好，內容在背後讀。換了之後 core 是另一個，舊的已經停下來。

使用範例：
    catalogs = Catalogs(LOCAL_CATALOGS_DIR, FileService(), preferences, LOCALE_ZH_TW, GoogleSignIn(auth), BackgroundJobs())
    catalogs.start()
    catalogs.sign_in()                       # 背景執行緒
    catalogs.find(found.append)              # 背景執行緒
    catalogs.use(found[0])
    catalogs.core.view.pieces
    catalogs.status                          # 最左欄寫的
    catalogs.close(CLOSE_WAIT_SECONDS)
"""
import os
import threading
from dataclasses import replace
from datetime import datetime
from enum import Enum
from typing import Callable, List, Optional, Sequence, Tuple

from core.catalog_arrivals import any_placed, holds_any
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_expiry import is_brought_over
from core.catalog_models import FoundCatalog
from core.catalog_status import CatalogStatus, StatusKind
from core.constants import (
    CATALOG_ROOT_FOLDER_ID_KEY, CATALOG_SPREADSHEET_ID_KEY, GOOGLE_ACCOUNT_EMAIL_KEY, LOCAL_ONLY_CATALOG,
)
from services.activity_log import ActivityLog
from services.archives import unpacked_folder
from services.catalog_arrivals import Arriving
from services.catalog_core import CatalogCore
from services.catalog_service import CatalogService, PendingLibrary, SeenSpreadsheets
from services.file_service import FileService
from services.google_auth_service import GoogleAuthService, LoginReason
from services.google_catalog import open_google_catalog, open_google_drive
from services.google_link import Remote
from services.huaxia_account import HuaXiaAccount
from services.huaxia_auth_service import HuaXiaAuthService
from services.jobs import Jobs, Lane
from services.local_catalog import LocalCatalog
from services.local_only import Home, LocalOnly
from services.preferences_service import PreferencesService
from services.publish_desk import PublishDesk


# 怎麼等（達到用量上限時）
Sleep = Callable[[float], None]


def _connect_google(auth: GoogleAuthService, spreadsheet_id: str, root_folder_id: str, sleep: Sleep) -> CatalogService:
    """以登入的憑證接 Google；參數同 GoogleSignIn.open"""
    if spreadsheet_id:
        return open_google_catalog(auth, spreadsheet_id, root_folder_id, sleep, guards_writes=True)
    return open_google_drive(auth, sleep, guards_writes=True)


class SignedIn(Enum):
    """登不登入著"""
    UNKNOWN = "unknown"  # 還沒看過
    YES = "yes"
    NO = "no"
    EXPIRED = "expired"  # 登入過，過期或被撤銷了


class GoogleSignIn:
    """登入 Google：登入、登出、取消、現在登不登入著，與以登入的帳號接上譜庫

    同一時間只有一個在讀登入，系統的解鎖視窗才不會跳兩次。
    """

    def __init__(
        self, auth: GoogleAuthService,
        connect: Callable[[GoogleAuthService, str, str, Sleep], CatalogService] = _connect_google,
    ):
        """
        Args:
            auth: Google 登入服務
            connect: 以登入的憑證接上一個譜庫；測試換成接假 Google 的
        """
        self._auth, self._connect = auth, connect
        self._reading = threading.Lock()
        self._lock = threading.Lock()  # 底下兩項一起換
        self._state = SignedIn.UNKNOWN
        self._times = 0                # 登入、登出過幾次

    @property
    def state(self) -> SignedIn:
        """現在登不登入著；接上譜庫、登入與登出之後就知道"""
        return self._state

    def sign_in(self) -> Optional[LoginReason]:
        """開瀏覽器登入，等到登入好或沒登入成；在背景執行緒呼叫

        Returns:
            登入好了，但這台電腦記不住、下次打開要再登入時的原因；記住了時為 None

        Raises:
            LoginFailed: 沒登入成，原因見 failure
        """
        self._auth.authenticate()
        self._changed(SignedIn.YES)
        return self._auth.status().reason

    def cancel(self) -> None:
        """不等瀏覽器了；sign_in 隨即以 CANCELLED 結束"""
        self._auth.cancel_login()

    def sign_out(self) -> None:
        """登出；會碰安全儲存，在背景執行緒呼叫"""
        self._auth.logout()
        self._changed(SignedIn.NO)

    def look(self) -> None:
        """看還登不登入著：讀安全儲存，可能連網。連不上時當成登入著，連上了才知道"""
        times = self._times
        status = self._auth.status()
        self._learn(times, _state_of(status.signed_in or status.reason is LoginReason.UNREACHABLE, status.reason))

    def open(self, spreadsheet_id: str, root_folder_id: str, sleep: Sleep) -> CatalogService:
        """接上一個譜庫；還沒有選時兩個 ID 都是空字串，只能找譜庫與開新的

        Args:
            spreadsheet_id: 譜庫目錄的 ID
            root_folder_id: 根資料夾的 ID
            sleep: 達到用量上限時怎麼等

        Raises:
            CatalogError: 拿不到憑證：連不上 Google 為斷網，其餘為要重新登入
        """
        with self._reading:
            times = self._times
            try:
                service = self._connect(self._auth, spreadsheet_id, root_folder_id, sleep)
            except CatalogError as error:
                if error.kind is CatalogErrorKind.SIGN_IN:
                    self._learn(times, _state_of(False, self._auth.status().reason))
                raise
            self._learn(times, SignedIn.YES)
            return service

    def _changed(self, state: SignedIn) -> None:
        """人登入或登出了"""
        with self._lock:
            self._state = state
            self._times += 1

    def _learn(self, times: int, state: SignedIn) -> None:
        """看到了登不登入著；看的時候人又登入或登出過的不算

        Args:
            times: 開始看的時候登入、登出過幾次
            state: 看到的
        """
        with self._lock:
            if times == self._times:
                self._state = state


def _state_of(signed_in: bool, reason: Optional[LoginReason]) -> SignedIn:
    """登入服務說的換成登不登入著：沒有登入時，憑證被退回的是過期"""
    if signed_in:
        return SignedIn.YES
    return SignedIn.EXPIRED if reason is LoginReason.TOKEN_REJECTED else SignedIn.NO


class Catalogs:
    """現在用的譜庫、登入與換譜庫"""

    def __init__(
        self, folder: str, files: FileService, preferences: PreferencesService, locale: str, google: GoogleSignIn, jobs: Jobs,
        log: Optional[ActivityLog] = None, device: str = "", huaxia: Optional[HuaXiaAuthService] = None,
    ):
        """
        Args:
            folder: 放各個譜庫的資料夾
            files: 檔案服務
            preferences: 已載入的偏好，記著選了哪一個譜庫
            locale: 新譜庫的欄位語言
            google: 登入 Google 與接上譜庫
            jobs: 時鐘與背景工作；close 時一起關掉
            log: 讀不到、抄不下來與送不出去的寫進紀錄檔；沒有給時不寫
            device: 這台電腦的代號（services/this_computer.py）
            huaxia: 登入華夏；省略時接真的華夏，按了登入或發譜才會連
        """
        self._folder, self._files, self._preferences, self._locale = folder, files, preferences, locale
        files.discard_directory(unpacked_folder(folder))  # 上次還沒匯入就關掉的
        self._google, self._jobs, self._log, self._device = google, jobs, log, device
        self.huaxia = HuaXiaAccount(huaxia or HuaXiaAuthService(), preferences)
        self._listeners: List[Callable[[], None]] = []
        self._seen: SeenSpreadsheets = {}  # 找譜庫時看過的試算表，再找一次時沒改過的不重看
        self._pending: Optional[PendingLibrary] = None
        self._stop_listening: Callable[[], None] = lambda: None
        self._remember_home()
        self.kept_in: Optional[str] = None  # 沒登入時整理的放在哪一個譜庫、不是現在這個；不知道名稱的是空字串，沒有這回事時為 None
        # 看不出沒登入時整理的放過沒有：記著放在哪裡的檔壞了，別的譜庫在這台電腦上的內容又讀不出來。先不放，等人說（bring_here_too）
        self.is_unsure = False
        self.core = self._open_core()
        self.publishing = self._open_desk()

    # --- 現在怎麼樣 ---

    @property
    def spreadsheet_id(self) -> str:
        """用的是 Google 上的哪一個譜庫（譜庫目錄的 ID）；只在這台電腦的是空字串"""
        return self._preferences.get(CATALOG_SPREADSHEET_ID_KEY) or ""

    def now(self) -> datetime:
        """現在幾點，帶時區"""
        return self._jobs.now()

    @property
    def unreadable_source(self) -> str:
        """沒登入時整理的那一份讀不出來時，檔案在哪裡：不動它，也併不進來；沒事時為空字串"""
        return self._local.trouble_path if self.spreadsheet_id else ""

    @property
    def signed_in(self) -> bool:
        """登入著 Google；登入過期的不算"""
        if self.spreadsheet_id:
            return self.status.kind not in (StatusKind.SIGNED_OUT, StatusKind.EXPIRED)
        return self._google.state is SignedIn.YES

    @property
    def status(self) -> CatalogStatus:
        """最左欄寫的：沒登入、沒選譜庫，或這個譜庫讀到、抄到哪裡"""
        status = self.core.status
        if not self.spreadsheet_id:
            return CatalogStatus(StatusKind.UNCHOSEN) if self.signed_in and status.kind is StatusKind.SIGNED_OUT else status
        return replace(status, kind=StatusKind.SIGNED_OUT) if self._google.state is SignedIn.NO else status

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        """status 變了，或換了另一個譜庫之後呼叫 listener，在哪個執行緒不一定

        Returns:
            不再聽時呼叫的函式
        """
        self._listeners.append(listener)

        def stop() -> None:
            """不再聽"""
            if listener in self._listeners:
                self._listeners.remove(listener)
        return stop

    def start(self) -> None:
        """打開程式之後在背後接上 Google；沒有登入過的不讀安全儲存，不會跳解鎖視窗"""
        if self.spreadsheet_id:
            self.core.start()
        elif self._preferences.get(GOOGLE_ACCOUNT_EMAIL_KEY):
            self._jobs.run(Lane.CATALOG, self._look_whether_signed_in)

    def close(self, timeout: float) -> None:
        """停下背後的事

        Args:
            timeout: 正在做的最多等幾秒
        """
        self._stop_listening()
        self.publishing.stop()
        self.core.stop()
        self._jobs.close(timeout)

    # --- 登入 ---

    def sign_in(self) -> Optional[LoginReason]:
        """開瀏覽器登入，等到登入好或沒登入成；登入好之後接著讀與抄。在背景執行緒呼叫

        Returns:
            登入好了，但這台電腦記不住、下次打開要再登入時的原因；記住了時為 None

        Raises:
            LoginFailed: 沒登入成，原因見 failure
        """
        not_kept = self._google.sign_in()
        self._seen = {}
        self.core.start()
        self._tell()
        return not_kept

    def cancel_sign_in(self) -> None:
        """不等瀏覽器了；sign_in 隨即以 CANCELLED 結束"""
        self._google.cancel()

    def sign_out(self) -> None:
        """登出，不再碰 Google；譜庫在這台電腦上的那一份照樣能用。會碰安全儲存，在背景執行緒呼叫"""
        self.core.stop()
        self._google.sign_out()
        self._tell()

    def _look_whether_signed_in(self) -> None:
        """看還登不登入著：讀安全儲存，可能連網"""
        self._google.look()
        self._tell()

    # --- 選哪一個 ---

    def find(self, report: Callable[[FoundCatalog], None], should_stop: Callable[[], bool] = lambda: False) -> None:
        """找出這個帳號看得到的譜庫，找到一個就呼叫 report；在背景執行緒呼叫

        試算表很多的帳號會達到用量上限，等到能接著找為止；停下來再找一次時，看過而沒有人改過的不重看。

        Args:
            report: 找到一個就呼叫
            should_stop: 不必再找時為 True

        Raises:
            CatalogError: 讀不到
        """
        self._drive().find_catalogs(report, should_stop, self._seen)

    def create(self, name: str) -> FoundCatalog:
        """在 Google 上開一個新的譜庫；在背景執行緒呼叫。沒做完的以同一個名稱再呼叫一次就接著做，不會有兩個

        Args:
            name: 譜庫的名稱

        Raises:
            CatalogError: 沒做完
        """
        if self._pending is None or self._pending.name != name:
            self._pending = PendingLibrary(name, self._locale)
        found = self._drive().create_library(self._pending)
        self._pending = None
        return found

    def use(self, found: FoundCatalog) -> Optional[OSError]:
        """換成這個譜庫；內容在背後讀，原本用的那一份留在這台電腦上。正在發譜（publishing.run）時不能換

        Args:
            found: find 或 create 交出來的

        Returns:
            偏好設定寫不進去時的錯誤：這次照用，下次打開還是原本的。記下來了時為 None
        """
        self._preferences.set(CATALOG_SPREADSHEET_ID_KEY, found.spreadsheet_id)
        self._preferences.set(CATALOG_ROOT_FOLDER_ID_KEY, found.root_folder_id)
        self._stop_listening()
        self.core.close()
        self.core = self._open_core()
        self.publishing = self._open_desk()
        self.core.call_it(found.name)
        self.core.start()
        self._tell()
        try:
            self._preferences.save()
        except OSError as error:
            return error
        return None

    def _drive(self) -> CatalogService:
        """接上 Google，還沒有選哪一個譜庫"""
        return self._google.open("", "", self._jobs.sleep)

    def bring_here_too(self) -> None:
        """沒登入時整理的已經放在別的譜庫了（kept_in）、看不出放過沒有（is_unsure），人說放進現在這個：在背後放，跟平常一樣說得出放進來多少、
        哪幾首要問

        Raises:
            OSError: 寫不進這台電腦，沒有放
        """
        if self.kept_in is None and not self.is_unsure:
            return
        local, home = self._local, Home(self.spreadsheet_id, self._preferences.get(CATALOG_ROOT_FOLDER_ID_KEY) or "")
        others, _unreadable = self._holders(local, home.spreadsheet_id)
        local.share(home, others)
        self.kept_in, self.is_unsure = None, False
        self.core.take_arriving(self._arriving(local, home, others))
        self._tell()

    # --- 打開 ---

    def _remember_home(self) -> None:
        """偏好不見了：沒登入時整理的已經放進一個譜庫時，用的就是它。不然打開的是放過的那一份，在那裡改的都不算數"""
        if not self.spreadsheet_id:
            local = self._local
            home = local.home
            if home is not None and self._has_brought(local, home.spreadsheet_id) is not False:
                self._preferences.set(CATALOG_SPREADSHEET_ID_KEY, home.spreadsheet_id)
                self._preferences.set(CATALOG_ROOT_FOLDER_ID_KEY, home.root_folder_id)

    def _has_brought(self, local: LocalOnly, spreadsheet_id: str) -> Optional[bool]:
        """沒登入時整理的，有放在這個譜庫的；拿回去了的不算。這台電腦上的內容壞了、還沒重讀的看來源記著的；讀不出來、也沒有記的看不出來，是 None

        Args:
            local: 沒登入時整理的
            spreadsheet_id: 哪一個譜庫
        """
        there, noted = self._catalog_of(spreadsheet_id), any_placed(local.brought_to(spreadsheet_id))
        kept = there.peek()
        if kept is None:
            return True if noted else None if there.content_path else False
        return holds_any(kept.state) or noted and not kept.state.brought

    def _catalog_of(self, spreadsheet_id: str) -> LocalCatalog:
        """一個譜庫在這台電腦上的那一份"""
        return LocalCatalog(os.path.join(self._folder, spreadsheet_id), self._files)

    def _holders(self, local: LocalOnly, here: str) -> Tuple[List[str], List[str]]:
        """沒登入時整理的放在 here 以外的哪幾個譜庫，與這台電腦上的內容讀不出來、看不出有沒有的是哪幾個（譜庫目錄的 ID）

        照來源記著的看。沒有記、記的不見了壞了時，這台電腦上的每個譜庫自己的內容都看一遍：放過哪些那裡也有。
        """
        if local.has_note:
            others = list(local.homes)
        else:
            names = map(os.path.basename, self._files.list_subdirectories(self._folder))
            others = [each for each in names if each not in (LOCAL_ONLY_CATALOG, os.path.basename(unpacked_folder(self._folder)))]
        holding, unreadable = [], []
        for each in others:
            if each == here:
                continue
            has_brought = self._has_brought(local, each)
            if has_brought is not False:
                (holding if has_brought else unreadable).append(each)
        return holding, unreadable

    def _arriving_at(self, home: Home) -> Optional[Arriving]:
        """要併進這個譜庫的，連同一時讀不出來的；沒有那一份時為 None。已經放在別的譜庫的也是 None，放在哪裡記在 kept_in；看不出放過沒有的
        記在 is_unsure"""
        local, here = self._local, home.spreadsheet_id
        if not local.source.units and not local.trouble_path:
            return None
        holding, unreadable = self._holders(local, here)
        if not local.is_shared_with(here) and not self._has_brought(local, here):
            if holding:
                kept = self._catalog_of(holding[0]).peek()
                self.kept_in = kept.state.name if kept is not None else ""
                return None
            if unreadable and here not in local.homes[:1]:
                self.is_unsure = True
                return None
        return self._arriving(local, home, holding)

    def _arriving(self, local: LocalOnly, home: Home, others: Sequence[str]) -> Arriving:
        """要併進這個譜庫的；others 是也放著的其他譜庫"""
        def is_done(spreadsheet_id: str) -> bool:
            """另一個也要的譜庫都放好、滿 30 天了；全部拿回去了、沒有說也要放的不必等"""
            kept = self._catalog_of(spreadsheet_id).peek()
            waits = local.is_shared_with(spreadsheet_id) or kept is None or holds_any(kept.state)
            return not waits or kept is not None and is_brought_over(kept.state)

        def others_done() -> bool:
            """也要的那幾個都好了；記著放在哪裡的檔不見了時看不出來，先不算"""
            return local.has_note and all(is_done(each) for each in local.homes if each != home.spreadsheet_id)
        return Arriving(local, home, others_done, tuple(others))

    @property
    def _local(self) -> LocalOnly:
        """沒登入時用的那一份，照它現在的樣子"""
        return LocalOnly(os.path.join(self._folder, LOCAL_ONLY_CATALOG), self._files)

    def _open_core(self) -> CatalogCore:
        """照偏好打開選了的那一個；沒有選的是只在這台電腦的"""
        spreadsheet_id, root = self.spreadsheet_id, self._preferences.get(CATALOG_ROOT_FOLDER_ID_KEY) or ""
        self.kept_in, self.is_unsure = None, False

        def connect() -> CatalogService:
            """接上 Google 的譜庫"""
            return self._google.open(spreadsheet_id, root, self._jobs.sleep).count_past_concerts(lambda: self._jobs.now().date())
        remote = Remote(connect, self._jobs, self._log, spreadsheet_id)
        core = CatalogCore(
            os.path.join(self._folder, spreadsheet_id or LOCAL_ONLY_CATALOG), self._files, self._locale,
            remote if spreadsheet_id else None, self._device, self._jobs.now,
            self._arriving_at(Home(spreadsheet_id, root)) if spreadsheet_id else None,
        )
        self._stop_listening = core.subscribe_status(self._tell)
        core.watch()
        return core

    def _open_desk(self) -> PublishDesk:
        """現在用的譜庫的發譜"""
        return PublishDesk(self.core, self.huaxia, self._files, self._jobs, self._log)

    def _tell(self) -> None:
        """status 變了，或換了譜庫"""
        for listener in list(self._listeners):
            listener()
