# -*- coding: utf-8 -*-
"""
看譜：譜庫最右邊那一欄，樂器表選到的那一份

上面一排寫是哪一份；下面是譜的位置。
"""
from PySide6.QtWidgets import QWidget
from core.catalog_view import VoiceEntry
from ui.app.parts import ShortText, band, column, panel
from ui.app.voice_list import voice_words


class ScorePane(QWidget):
    """看譜那一欄"""

    def __init__(self):
        """一開始沒有打開哪一份"""
        super().__init__()
        self._name = ShortText("", "strong")
        whole = column()
        whole.addWidget(band(self._name, ground="base"))
        whole.addWidget(panel("canvas", column()), 1)
        self.setLayout(whole)

    def show_voice(self, voice: VoiceEntry):
        """換成樂器表的這一列"""
        self._name.set_words(voice_words(voice))
