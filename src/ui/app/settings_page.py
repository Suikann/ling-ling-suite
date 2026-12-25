# -*- coding: utf-8 -*-
"""
設定頁：平常不用進來的都在這一頁，選了立即生效，沒有「確定」

這裡只顯示與送出選了什麼，套用與存偏好由主視窗做。
"""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget
from core.constants import AppearanceMode
from core.locale import get_locale, language_names, phrase
from ui.app import look
from ui.app.parts import Card, Choice, Scroll, Text, band, column, panel


class SettingsPage(QWidget):
    """設定"""

    language_chosen = Signal(object)    # 語言代碼
    appearance_chosen = Signal(object)  # AppearanceMode

    def __init__(self, mode: AppearanceMode):
        """
        Args:
            mode: 現在的外觀
        """
        super().__init__()
        name = phrase("settings.language")
        language = Choice(name, language_names(), get_locale())
        language.chosen.connect(self.language_chosen)
        interface = Card(phrase("settings.interface"))
        interface.add_line(name, language)
        name = phrase("settings.appearance")
        appearance = Choice(name, (
            (AppearanceMode.SYSTEM, phrase("settings.appearance.system")),
            (AppearanceMode.LIGHT, phrase("settings.appearance.light")),
            (AppearanceMode.DARK, phrase("settings.appearance.dark")),
        ), mode)
        appearance.chosen.connect(self.appearance_chosen)
        interface.add_line(name, appearance)
        cards = column(look.PAD, (look.PAD,) * 4)
        cards.addWidget(interface)
        cards.addStretch(1)
        whole = column()
        whole.addWidget(band(Text(phrase("window.settings"), "title"), None))
        whole.addWidget(Scroll(panel("canvas", cards)), 1)
        self.setLayout(whole)
