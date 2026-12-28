# -*- coding: utf-8 -*-
"""
譜庫還是空的時候：怎麼開始。放第一份譜、還沒有譜先建曲目、搬舊的譜庫進來，或用 Google 上的譜庫；直接拖進視窗也行

譜庫那一頁沒有曲目、也沒有改到一半的匯入時整頁換成它（ui/app/catalog_page.py）。做什麼都交給那一頁與主視窗。
"""
from typing import Any, Callable
from PySide6.QtWidgets import QWidget
from core.locale import phrase
from ui.app.library_card import LibraryCard
from ui.app.parts import Card, Page, PushButton, Text, Words, row


class WelcomePage(Page):
    """譜庫還是空的"""

    def __init__(
        self, files: Callable[[], Any], folder: Callable[[], Any], blank: Callable[[], Any], move_in: Callable[[], Any],
        library: LibraryCard,
    ):
        """
        Args:
            files: 選檔案匯入
            folder: 選資料夾匯入
            blank: 還沒有譜，先建曲目
            move_in: 搬舊的譜庫進來，或回到搬到一半的
            library: 「用 Google 上的譜庫」那張卡片
        """
        super().__init__(phrase("welcome.title"))
        self._library = library
        self._first = PushButton(phrase("import.files"), files, "main")
        self._importing = (self._first, PushButton(phrase("import.folder"), folder), PushButton(phrase("import.blank"), blank))
        self._move_in = PushButton(phrase("old.choose"), move_in)
        self.add(_card(phrase("welcome.first"), phrase("welcome.first.about"), *self._importing))
        self.add(_card(phrase("old.title"), phrase("welcome.old.about"), self._move_in))
        self.add(library)

    def showEvent(self, event):
        """看得到了：登入著的話找有哪些譜庫"""
        super().showEvent(event)
        self._library.refresh()
        self._library.find()

    def set_state(self, can_import: bool):
        """現在能不能放譜進來：正在讀檔時先不能"""
        for button in self._importing:
            button.setEnabled(can_import)

    def set_moving(self, is_open: bool):
        """搬舊的譜庫搬到一半時，按的是回到那張清單"""
        self._move_in.set_words(phrase("old.back" if is_open else "old.choose"))

    def focus_first(self):
        """焦點放在第一顆按鈕，鍵盤才接得下去"""
        self._first.setFocus()


def _card(title: Words, about: Words, *buttons: PushButton) -> Card:
    """一種開始的方法：標題、一句說明、一排按鈕"""
    card, line = Card(title), QWidget()
    line.setLayout(row(*buttons, None))
    card.add(Text(about, "muted"))
    card.add(line)
    return card
