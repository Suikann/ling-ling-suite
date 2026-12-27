# -*- coding: utf-8 -*-
"""
設定頁：平常不用進來的都在這一頁，選了立即生效，沒有「確定」

這裡只顯示與送出選了什麼，套用與存偏好由主視窗做。
"""
from PySide6.QtCore import Signal
from core.constants import AppearanceMode
from core.locale import get_locale, language_names, phrase
from ui.app.account_card import AccountCard
from ui.app.instrument_card import InstrumentCard
from ui.app.naming_card import NamingCard
from ui.app.parts import Card, Choice, Page, PushButton
from ui.app.thrown_card import ThrownCard


class SettingsPage(Page):
    """設定"""

    language_chosen = Signal(object)    # 語言代碼
    appearance_chosen = Signal(object)  # AppearanceMode
    moving_in = Signal()                # 要搬舊的譜庫進來，或回到搬到一半的

    def __init__(
        self, mode: AppearanceMode, account: AccountCard, naming: NamingCard, instruments: InstrumentCard, thrown: ThrownCard,
    ):
        """
        Args:
            mode: 現在的外觀
            account: 「帳號」那張卡片
            naming: 「寫法」那張卡片
            instruments: 「樂器」那張卡片
            thrown: 「刪掉和換掉的」那張卡片
        """
        super().__init__(phrase("window.settings"))
        self.add(account)
        language_name, appearance_name = phrase("settings.language"), phrase("settings.appearance")
        language = Choice(language_name, language_names(), get_locale())
        language.chosen.connect(self.language_chosen)
        appearance = Choice(appearance_name, (
            (AppearanceMode.SYSTEM, phrase("settings.appearance.system")),
            (AppearanceMode.LIGHT, phrase("settings.appearance.light")),
            (AppearanceMode.DARK, phrase("settings.appearance.dark")),
        ), mode)
        appearance.chosen.connect(self.appearance_chosen)
        interface = Card(phrase("settings.interface"))
        interface.add_line(language_name, language)
        interface.add_line(appearance_name, appearance)
        self.add(interface)
        self.add(naming)
        self.add(instruments)
        self.add(thrown)
        old_name = phrase("old.title")
        self._move_in = PushButton(phrase("old.choose"), self.moving_in.emit)
        tools = Card(phrase("settings.tools"))
        tools.add_line(old_name, self._move_in)
        self.add(tools)

    def set_moving(self, is_open: bool):
        """搬舊的譜庫搬到一半時，按的是回到那張清單"""
        self._move_in.set_words(phrase("old.back" if is_open else "old.choose"))
