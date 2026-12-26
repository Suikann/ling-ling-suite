# -*- coding: utf-8 -*-
"""
設定的「帳號」：登入 Google 了沒有、用的是哪一個譜庫
"""
from typing import Any, Callable
from core.catalog_status import StatusKind
from core.locale import phrase
from services.catalogs import Catalogs
from ui.app.parts import Card, PushButton, ShortText
from ui.app.sign_in import SignIn


class AccountCard(Card):
    """帳號"""

    def __init__(self, catalogs: Catalogs, sign_in: SignIn, choose: Callable[[], Any]):
        """
        Args:
            catalogs: 這台電腦上的譜庫
            sign_in: 登入 Google
            choose: 到「換一個譜庫」
        """
        super().__init__(phrase("settings.account"))
        self._catalogs, self._sign_in = catalogs, sign_in
        self._google, self._library = ShortText("", "muted"), ShortText("", "strong")
        self._enter, self._change = PushButton("", self._toggle), PushButton("", choose)
        self.add_line(phrase("settings.account.google"), self._google, self._enter)
        self.add_line(phrase("settings.account.library"), self._library, self._change)
        sign_in.changed.connect(self.refresh)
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

    def _toggle(self):
        """登入、登出，或不等了"""
        if self._sign_in.waiting:
            self._sign_in.cancel()
        elif self._catalogs.signed_in:
            self._sign_in.sign_out()
        else:
            self._sign_in.start()
