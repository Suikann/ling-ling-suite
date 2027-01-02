# -*- coding: utf-8 -*-
"""
設定的「帳號」：登入 Google 了沒有、用的是哪一個譜庫、發譜的華夏登入了沒有
"""
from typing import Any, Callable, Tuple
from core.catalog_status import StatusKind
from core.locale import phrase
from services.catalogs import Catalogs
from ui.app.huaxia_sign_in import HuaXiaSignIn
from ui.app.parts import Card, PushButton, ShortText, Text
from ui.app.seen import Seen
from ui.app.sign_in import SignIn


class AccountCard(Card):
    """帳號"""

    def __init__(self, catalogs: Catalogs, sign_in: SignIn, choose: Callable[[], Any], huaxia: HuaXiaSignIn):
        """
        Args:
            catalogs: 這台電腦上的譜庫
            sign_in: 登入 Google
            choose: 到「換一個譜庫」
            huaxia: 登入華夏
        """
        super().__init__(phrase("settings.account"))
        self._catalogs, self._sign_in, self._huaxia = catalogs, sign_in, huaxia
        self._google, self._library = ShortText("", "muted"), ShortText("", "strong")
        self._enter, self._change = PushButton("", self._toggle), PushButton("", choose)
        self.add_line(phrase("settings.account.google"), self._google, self._enter)
        self.add_line(phrase("settings.account.library"), self._library, self._change)
        self._there, self._enter_there = ShortText("", "muted"), PushButton("", self._toggle_there)
        self.add_line(phrase("settings.account.huaxia"), self._there, self._enter_there)
        self._why = Text("", "muted")
        self._why.setWordWrap(True)
        self.add(self._why)
        for button in (self._enter, self._enter_there):
            button.watch(lambda: Seen(self._standing, lambda: self._standing, lambda _now: None))
        sign_in.changed.connect(self.refresh)
        huaxia.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        """照現在的狀態重寫"""
        signed_in, waiting = self._catalogs.signed_in, self._sign_in.waiting
        expired = self._catalogs.status.kind is StatusKind.EXPIRED
        state, action = (
            (phrase("google.waiting"), phrase("google.cancel")) if waiting else
            (phrase("google.expired"), phrase("google.sign_in_again")) if expired else
            (phrase("google.signed_in"), phrase("google.sign_out")) if signed_in else
            (phrase("google.signed_out"), phrase("google.sign_in"))
        )
        self._google.set_words(state)
        self._enter.set_words(action)
        chosen = self._catalogs.spreadsheet_id
        self._library.set_words((self._catalogs.core.name or phrase("google.unnamed")) if chosen else phrase("google.only_here"))
        self._change.set_words(phrase("google.change" if chosen else "google.choose"))
        account = self._huaxia.account
        state, action = (
            (phrase("distribute.login.waiting"), phrase("google.cancel")) if self._huaxia.waiting else
            (phrase("huaxia.signed_in", name=account.name), phrase("google.sign_out")) if account.is_known else
            (phrase("huaxia.signed_out"), phrase("distribute.login"))
        )
        self._there.set_words(state)
        self._enter_there.set_words(action)
        is_out = not account.is_known and not self._huaxia.waiting
        self._why.set_words(self._huaxia.why or phrase("distribute.login.link_first"))
        self._why.set_role("warn" if self._huaxia.why else "muted")
        self._why.setVisible(is_out)

    @property
    def _standing(self) -> Tuple[bool, ...]:
        """兩顆按鈕現在做的是什麼：按著「取消」時剛好登入好了，放開不能變成登出"""
        return self._catalogs.signed_in, self._sign_in.waiting, self._huaxia.account.is_known, self._huaxia.waiting

    def _toggle(self):
        """登入、登出，或不等了"""
        if self._sign_in.waiting:
            self._sign_in.cancel()
        elif self._catalogs.signed_in:
            self._sign_in.sign_out()
        else:
            self._sign_in.start()

    def _toggle_there(self):
        """登入、登出華夏，或不等了"""
        if self._huaxia.waiting:
            self._huaxia.cancel()
        elif self._huaxia.account.is_known:
            self._huaxia.sign_out()
        else:
            self._huaxia.start()
