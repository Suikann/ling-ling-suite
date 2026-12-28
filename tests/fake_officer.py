# -*- coding: utf-8 -*-
"""
華夏幹部的替身：假 HuaXia、瀏覽器與安全儲存湊成一組，從登入一路用到發譜

登入走真的 HuaXiaAuthService，只有瀏覽器、HuaXia 與系統的安全儲存是替身。華夏上有本學期、相符版本的發譜函式。

使用範例：
    officer = FakeOfficer()
    auth = officer.auth()            # 打開程式時的那一份登入；再呼叫一次就是關掉再開
    officer.sign_in()                # 之前登入過
    officer.huaxia.folder("夏季公演 臺北場")
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from services.huaxia_auth_service import HuaXiaAuthService
from services.huaxia_client import PUBLISH_INTERFACE_VERSION, HuaXiaClient
from services.secure_storage import SecureStorage
from tests.fake_browser import CallbackBrowser
from tests.fake_huaxia import FakeHuaXia
from tests.memory_keyring import MemoryKeyring

TAIPEI = timezone(timedelta(hours=8))


class FakeOfficer:
    """一位幹部，與他看到的華夏"""

    def __init__(self, name: str = "officer_amy"):
        """
        Args:
            name: Discord 帳號名稱
        """
        self.name = name
        self.huaxia = FakeHuaXia()
        self.huaxia.add_account(name, roles=("member", "officer"))
        self.huaxia.sign_in_as(name)
        self.huaxia.install_publish_function(PUBLISH_INTERFACE_VERSION)
        self.semester = self.huaxia.add_semester("115-2", is_current=True)
        self.keyring = MemoryKeyring()
        self.browser = CallbackBrowser(provider=self.huaxia.authorize)

    def auth(self, keyring: MemoryKeyring = None) -> HuaXiaAuthService:
        """打開程式時的那一份登入

        Args:
            keyring: 別台電腦的安全儲存；省略時是這一台的
        """
        return HuaXiaAuthService(
            HuaXiaClient(session=self.huaxia), storage=SecureStorage("test-huaxia", backend=keyring or self.keyring),
            opener=self.browser, login_timeout=30,
        )

    def sign_in(self) -> None:
        """這台電腦之前登入過，權杖在安全儲存裡"""
        self.auth().authenticate()

    def add_concert(self, title: str, day: str, hour: int = 19) -> str:
        """華夏行程表上的一場公演，回傳場次編號

        Args:
            title: 名稱
            day: 哪一天，「年-月-日」
            hour: 幾點開始，臺灣的時間
        """
        start = datetime.fromisoformat(day).replace(hour=hour, tzinfo=TAIPEI)
        return self.huaxia.add_event(self.semester, title, start, start + timedelta(hours=2))
