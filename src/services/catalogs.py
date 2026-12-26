# -*- coding: utf-8 -*-
"""
這台電腦上的譜庫：現在用的是哪一個，與登入 Google、找出有哪些可以用、換一個、開一個新的

每個譜庫在這台電腦上各有一個資料夾、各是一個 CatalogCore：還沒選 Google 上的譜庫時用只在這台電腦的那一個
（LOCAL_ONLY_CATALOG），選了之後那一份留著不動。選了哪一個記在偏好設定，跟舊視窗共用同一組鍵。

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
from typing import Callable, List, Optional

from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import FoundCatalog
from core.catalog_status import CatalogStatus, StatusKind
from core.constants import (
    CATALOG_ROOT_FOLDER_ID_KEY, CATALOG_SPREADSHEET_ID_KEY, GOOGLE_ACCOUNT_EMAIL_KEY, LOCAL_ONLY_CATALOG,
)
from services.activity_log import ActivityLog
from services.catalog_core import CatalogCore
from services.catalog_mirror import Remote
from services.catalog_service import CatalogService, PendingLibrary
from services.file_service import FileService
from services.google_auth_service import GoogleAuthService, LoginReason
from services.google_catalog import open_google_catalog, open_google_drive
from services.jobs import Jobs, Lane
from services.preferences_service import PreferencesService


# 怎麼等（達到用量上限時）
Sleep = Callable[[float], None]


def _connect_google(auth: GoogleAuthService, spreadsheet_id: str, root_folder_id: str, sleep: Sleep) -> CatalogService:
    """以登入的憑證接 Google；參數同 GoogleSignIn.open"""
    if spreadsheet_id:
        return open_google_catalog(auth, spreadsheet_id, root_folder_id, sleep)
    return open_google_drive(auth, sleep)


class GoogleSignIn:
    """登入 Google，與以登入的帳號接上譜庫；同一時間只有一個在讀登入，系統的解鎖視窗才不會跳兩次

    Attributes:
        auth: Google 登入服務
        expired: 接不上而要重新登入時，是登入過期了；False 是本來就沒登入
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
        self.auth = auth
        self.expired = True
        self._connect = connect
        self._reading = threading.Lock()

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
            self.expired = True  # 接上之後才要重新登入的，都是過期
            try:
                return self._connect(self.auth, spreadsheet_id, root_folder_id, sleep)
            except CatalogError as error:
                if error.kind is CatalogErrorKind.SIGN_IN:
                    self.expired = self.auth.status().reason is LoginReason.TOKEN_REJECTED
                raise


class Catalogs:
    """現在用的譜庫、登入與換譜庫"""

    def __init__(
        self, folder: str, files: FileService, preferences: PreferencesService, locale: str, google: GoogleSignIn, jobs: Jobs,
        log: Optional[ActivityLog] = None,
    ):
        """
        Args:
            folder: 放各個譜庫的資料夾
            files: 檔案服務
            preferences: 已載入的偏好，記著選了哪一個譜庫
            locale: 新譜庫的欄位語言
            google: 登入 Google 與接上譜庫
            jobs: 時鐘與背景工作；close 時一起關掉
            log: 讀不到與抄不下來的寫進紀錄檔；沒有給時不寫
        """
        self._folder, self._files, self._preferences, self._locale = folder, files, preferences, locale
        self._google, self._jobs, self._log = google, jobs, log
        self._listeners: List[Callable[[], None]] = []
        self._account: Optional[bool] = None  # 登入著；還沒看過時為 None，選了譜庫的看譜庫的狀態就知道
        self._pending: Optional[PendingLibrary] = None
        self._stop_listening: Callable[[], None] = lambda: None
        self.core = self._open_core()

    # --- 現在怎麼樣 ---

    @property
    def spreadsheet_id(self) -> str:
        """用的是 Google 上的哪一個譜庫（譜庫目錄的 ID）；只在這台電腦的是空字串"""
        return self._preferences.get(CATALOG_SPREADSHEET_ID_KEY) or ""

    @property
    def signed_in(self) -> bool:
        """登入著 Google；登入過期的不算"""
        if self.spreadsheet_id:
            return self.status.kind not in (StatusKind.SIGNED_OUT, StatusKind.EXPIRED)
        return bool(self._account)

    @property
    def status(self) -> CatalogStatus:
        """最左欄寫的：沒登入、沒選譜庫，或這個譜庫讀到、抄到哪裡"""
        status = self.core.status
        if not self.spreadsheet_id:
            return CatalogStatus(StatusKind.UNCHOSEN) if self._account and status.kind is StatusKind.SIGNED_OUT else status
        if self._account is False or status.kind is StatusKind.EXPIRED and not self._google.expired:
            return replace(status, kind=StatusKind.SIGNED_OUT)
        return status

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
        self._google.auth.authenticate()
        self._account = True
        self.core.start()
        self._tell()
        return self._google.auth.status().reason

    def cancel_sign_in(self) -> None:
        """不等瀏覽器了；sign_in 隨即以 CANCELLED 結束"""
        self._google.auth.cancel_login()

    def sign_out(self) -> None:
        """登出，不再碰 Google；譜庫在這台電腦上的那一份照樣能用。會碰安全儲存，在背景執行緒呼叫"""
        self.core.stop()
        self._google.auth.logout()
        self._account = False
        self._tell()

    def _look_whether_signed_in(self) -> None:
        """看還登不登入著：讀安全儲存，可能連網"""
        status = self._google.auth.status()
        self._account = status.signed_in or status.reason is LoginReason.UNREACHABLE
        self._tell()

    # --- 選哪一個 ---

    def find(self, report: Callable[[FoundCatalog], None], should_stop: Callable[[], bool] = lambda: False) -> None:
        """找出這個帳號看得到的譜庫，找到一個就呼叫 report；在背景執行緒呼叫

        Raises:
            CatalogError: 讀不到
        """
        self._drive().find_catalogs(report, should_stop)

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
        """換成這個譜庫；內容在背後讀，原本用的那一份留在這台電腦上

        Args:
            found: find 或 create 交出來的

        Returns:
            偏好設定寫不進去時的錯誤：這次照用，下次打開還是原本的。記下來了時為 None
        """
        self._account = True
        self._preferences.set(CATALOG_SPREADSHEET_ID_KEY, found.spreadsheet_id)
        self._preferences.set(CATALOG_ROOT_FOLDER_ID_KEY, found.root_folder_id)
        self._stop_listening()
        self.core.stop()
        self.core = self._open_core()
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

    # --- 打開 ---

    def _open_core(self) -> CatalogCore:
        """照偏好打開選了的那一個；沒有選的是只在這台電腦的"""
        spreadsheet_id, root = self.spreadsheet_id, self._preferences.get(CATALOG_ROOT_FOLDER_ID_KEY) or ""
        remote = Remote(lambda: self._google.open(spreadsheet_id, root, self._jobs.sleep), self._jobs, self._log)
        core = CatalogCore(
            os.path.join(self._folder, spreadsheet_id or LOCAL_ONLY_CATALOG), self._files, self._locale,
            remote if spreadsheet_id else None,
        )
        self._stop_listening = core.subscribe_status(self._tell)
        return core

    def _tell(self) -> None:
        """status 變了，或換了譜庫"""
        for listener in list(self._listeners):
            listener()
