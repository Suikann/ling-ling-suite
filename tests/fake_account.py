# -*- coding: utf-8 -*-
"""
譜庫帳號的替身：假 Google、權杖端點、安全儲存與瀏覽器湊成一組，從登入一路用到讀譜庫

登入走真的 GoogleAuthService，只有瀏覽器、權杖端點與系統的安全儲存是替身；登入之後接的是假 Google。

使用範例：
    account = FakeAccount(folder)
    released = add_released_catalog(account.google)
    catalogs = Catalogs(folder, FileService(), preferences, LOCALE_ZH_TW, account.sign_in_with(preferences), ManualJobs())
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.catalog_errors import CatalogError, CatalogErrorKind
from services.catalog_service import CatalogService
from services.catalogs import GoogleSignIn
from services.google_auth_service import GoogleAuthService, LoginReason
from services.preferences_service import PreferencesService
from services.secure_storage import SecureStorage
from tests.drive_guard import Acts, GuardedDrive
from tests.fake_browser import CallbackBrowser
from tests.fake_google import FakeTokenEndpoint, write_client_secrets
from tests.fake_google_catalog import FakeGoogle, FakeSheets
from tests.memory_keyring import MemoryKeyring


class FakeAccount:
    """一個譜庫帳號：登入過之後，關掉再開還是登入著"""

    def __init__(self, folder: str):
        """
        Args:
            folder: 放用戶端檔的臨時資料夾
        """
        self.google = FakeGoogle()
        self.keyring = MemoryKeyring()
        self.browser = CallbackBrowser()
        self.endpoint = FakeTokenEndpoint()
        self.endpoint.grant("access-2")
        self._folder = folder
        self.acts = Acts()  # 泠靈動過 Drive 的每一次（tests/drive_guard.py）

    def sign_in_with(self, preferences: PreferencesService) -> GoogleSignIn:
        """打開程式時的那一份登入；再呼叫一次就是關掉再開"""
        return GoogleSignIn(GoogleAuthService(
            storage=SecureStorage("test-google", backend=self.keyring), request=self.endpoint, opener=self.browser,
            preferences=preferences, client_secrets_path=write_client_secrets(os.path.join(self._folder, "client_secret.json")),
            legacy_token_path=os.path.join(self._folder, "google_token.json"), login_timeout=30,
        ), self._connect)

    def _connect(self, auth: GoogleAuthService, spreadsheet_id: str, root_folder_id: str, sleep) -> CatalogService:
        """同 services/google_catalog.py：拿不到憑證時依原因丟出斷網或要重新登入，拿得到時接假 Google"""
        if auth.get_credentials() is None:
            offline = auth.status().reason is LoginReason.UNREACHABLE
            raise CatalogError(CatalogErrorKind.OFFLINE if offline else CatalogErrorKind.SIGN_IN, "no Google credentials")
        sheets = self.google.sheets.opened(spreadsheet_id) if spreadsheet_id else FakeSheets(self.google)
        drive = GuardedDrive(self.google, root_folder_id, self.acts) if root_folder_id else None  # 沒有的是正在找、正在開新的譜庫
        return CatalogService(
            drive.sheets(sheets.connected()) if drive else sheets.connected(), drive or self.google.drive, sleep,
            root_folder_id=root_folder_id, guards_writes=True,
        )

    def assert_nothing_of_theirs_was_touched(self) -> None:
        """每次動 Drive 之前都問過現在在哪裡，人自己的都沒有動"""
        if self.acts.wrong:
            raise AssertionError(list(dict.fromkeys(self.acts.wrong)))
