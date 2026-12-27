# -*- coding: utf-8 -*-
"""
看以前的譜時，看譜上方多的那一條：是哪一天的、有幾頁，切換著看現在的，換回來或取消

使用範例：
    bar = OldScoreBar(turned, cancelled, restored, pane.seen)
    bar.show_old(phrase("score.old", when="12/27 01:56"), pages=1, can_compare=True)
    bar.set_narrow(True)
"""
from typing import Any, Callable

from PySide6.QtWidgets import QBoxLayout, QFrame, QWidget

from core.locale import Phrase, phrase
from ui.app import look
from ui.app.parts import PushButton, ShortText, Switch, beside, row
from ui.app.seen import Seen


class OldScoreBar(QFrame):
    """看以前的譜時的那一條；窄的時候「取消」與「換回以前的」換到下一排"""

    def __init__(
        self, turned: Callable[[bool], Any], cancelled: Callable[[], Any], restored: Callable[[], Any], seen: Callable[[], Seen],
    ):
        """
        Args:
            turned: 切換看以前的（True）或現在的
            cancelled: 按了「取消」
            restored: 按了「換回以前的」
            seen: 記下人看到的是哪一份；按著「換回以前的」時換成別份了，放開就不算
        """
        super().__init__()
        self.setProperty("ground", "side")
        self._words = ShortText("", "strong")
        self._switch = Switch(phrase("score.old.see"), turned)
        self._cancel = PushButton(phrase("score.old.cancel"), cancelled)
        self._restore = PushButton(phrase("score.old.restore"), restored, "main")
        self._restore.watch(seen)
        self._about: Phrase = phrase("score.old.see")
        self._pages, self._is_narrow = 0, False
        above, below = QWidget(), QWidget()
        above.setLayout(row(self._words, None, self._switch))
        below.setLayout(row(None, self._cancel, self._restore))
        self._line = QBoxLayout(QBoxLayout.LeftToRight)
        self._line.setContentsMargins(look.PAD, look.GAP, look.PAD, look.GAP)
        self._line.setSpacing(look.GAP)
        self._line.addWidget(above, 1)
        self._line.addWidget(below)
        self.setLayout(self._line)

    def show_old(self, words: Phrase, pages: int, can_compare: bool):
        """寫上是哪一份，一開始看的是以前的

        Args:
            words: 哪一天換掉或刪掉的
            pages: 幾頁；不知道時是 0
            can_compare: 現在有譜可以切換著看
        """
        self._about, self._pages = words, pages
        self._write()
        self._switch.blockSignals(True)
        self._switch.setChecked(True)
        self._switch.blockSignals(False)
        self.offer_compare(can_compare)

    def offer_compare(self, can_compare: bool):
        """現在有沒有譜可以切換著看"""
        self._switch.setVisible(can_compare)

    def set_narrow(self, narrow: bool):
        """窄的時候分成兩排，也不寫頁數"""
        self._is_narrow = narrow
        self._line.setDirection(QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight)
        self._write()

    def _write(self):
        """哪一天的、幾頁"""
        pages = phrase("score.pages", count=self._pages) if self._pages and not self._is_narrow else ""
        self._words.set_words(beside(self._about, pages))

    def focus_restore(self):
        """焦點放到「換回以前的」"""
        self._restore.setFocus()

    def focus_cancel(self):
        """焦點放到「取消」"""
        self._cancel.setFocus()
