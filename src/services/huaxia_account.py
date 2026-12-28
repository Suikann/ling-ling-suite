# -*- coding: utf-8 -*-
"""
新視窗用的華夏帳號：登入、登出，與上次登入的是誰

登入、續期、權杖與安全儲存都是 HuaXiaAuthService 的事。這裡另外把登入的 Discord 帳號名稱記在偏好設定：沒有登入過的不讀安全儲存，
打開泠靈時不會跳解鎖視窗。會連網或碰安全儲存的都在背景執行緒呼叫，name、is_known 隨時可以看。

使用範例：
    account = HuaXiaAccount(HuaXiaAuthService(), preferences)
    account.is_known            # 上次登入著
    account.sign_in()           # 背景執行緒；沒登入成丟出 HuaXiaLoginFailed
"""
from typing import Callable, List

from core.constants import HUAXIA_ACCOUNT_NAME_KEY
from services.huaxia_auth_service import HuaXiaAuthService, HuaXiaReason
from services.preferences_service import PreferencesService

# 查不到帳號名稱時記這個：看得出登入過
_NAMELESS = "Discord"


class HuaXiaAccount:
    """華夏帳號"""

    def __init__(self, auth: HuaXiaAuthService, preferences: PreferencesService):
        """
        Args:
            auth: 華夏登入服務，全程式一份
            preferences: 已載入的偏好
        """
        self.auth, self._preferences = auth, preferences
        self._listeners: List[Callable[[], None]] = []

    @property
    def name(self) -> str:
        """登入的 Discord 帳號名稱；沒有登入時為空字串"""
        name = self._preferences.get(HUAXIA_ACCOUNT_NAME_KEY)
        return name if isinstance(name, str) else ""

    @property
    def is_known(self) -> bool:
        """登入著，或上次登入著"""
        return bool(self.name)

    def subscribe(self, listener: Callable[[], None]) -> None:
        """登入、登出或登入失效之後呼叫 listener，在哪個執行緒不一定"""
        self._listeners.append(listener)

    def sign_in(self) -> None:
        """開瀏覽器以 Discord 登入，等到登入好或沒登入成

        Raises:
            HuaXiaLoginFailed: 沒登入成，不是幹部也是；原因見 failure
        """
        self._remember(self.auth.authenticate() or _NAMELESS)

    def cancel(self) -> None:
        """不等瀏覽器了；sign_in 隨即以 CANCELLED 結束"""
        self.auth.cancel_login()

    def sign_out(self) -> None:
        """登出"""
        self.auth.logout()
        self._remember("")

    def look(self) -> bool:
        """看還登不登入著（讀安全儲存，不連網），記下來；安全儲存沒有解鎖時看不出來，記的照舊

        Returns:
            登入著
        """
        status = self.auth.status()
        if status.signed_in or status.reason is not HuaXiaReason.STORAGE_LOCKED:
            self._remember((status.discord_name or self.name or _NAMELESS) if status.signed_in else "")
        return status.signed_in

    def _remember(self, name: str) -> None:
        """記下登入的是誰；偏好存不下來時這次照樣知道"""
        if name == self.name:
            return
        self._preferences.set(HUAXIA_ACCOUNT_NAME_KEY, name)
        try:
            self._preferences.save()
        except OSError:
            pass
        for listener in list(self._listeners):
            listener()
