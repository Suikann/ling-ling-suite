# -*- coding: utf-8 -*-
"""
切換著比較兩份譜時，看譜上方多的那一條：比的是什麼、看哪一份的開關、不要與要。看以前的譜、壓縮好了都是它

使用範例：
    bar = CompareBar(phrase("score.old.see"), phrase("score.old.cancel"), phrase("score.old.restore"), turned, refused, accepted, pane.seen)
    bar.write(phrase("score.old", when="12/27 01:56"), phrase("score.pages", count=1))
    bar.offer_compare(True, is_on=True)
    bar.set_narrow(True)
"""
from typing import Any, Callable

from PySide6.QtWidgets import QBoxLayout, QFrame, QWidget

from ui.app import look
from ui.app.parts import PushButton, ShortText, Switch, Words, beside, row
from ui.app.seen import Seen


class CompareBar(QFrame):
    """比較的那一條；窄的時候按鈕換到下一排"""

    def __init__(
        self, see: Words, no: Words, yes: Words, turned: Callable[[bool], Any], refused: Callable[[], Any], accepted: Callable[[], Any],
        seen: Callable[[], Seen], switch_moves: bool = False,
    ):
        """
        Args:
            see: 開關開著時看的是哪一份
            no: 不要的那顆寫什麼
            yes: 要的那顆寫什麼
            turned: 切換看哪一份：開著是 True
            refused: 按了不要
            accepted: 按了要
            seen: 記下人看到的是哪一份；按著時換成別份了，放開就不算
            switch_moves: 窄的時候開關也換到下一排，上面那句話才寫得完整
        """
        super().__init__()
        self.setProperty("ground", "side")
        self._words = ShortText("", "strong")
        self._words.setFixedHeight(look.LABEL_HEIGHT)  # 有沒有中文字，一行的高度不一樣：寫的換了，下一排的按鈕也不動
        self._switch = Switch(see, turned)
        self._no = PushButton(no, refused)
        self._yes = PushButton(yes, accepted, "main")
        for button in (self._no, self._yes):
            button.watch(seen)
        self._about: Words = ""
        self._more: Words = ""
        self._is_narrow, self._switch_moves = False, switch_moves
        self._above, self._below = QWidget(), QWidget()
        self._above.setLayout(row(self._words, self._switch))
        self._above.layout().setStretchFactor(self._words, 1)
        self._below.setLayout(row(None, self._no, self._yes))
        self._line = QBoxLayout(QBoxLayout.LeftToRight)
        self._line.setContentsMargins(look.PAD, look.GAP, look.PAD, look.GAP)
        self._line.setSpacing(look.GAP)
        self._line.addWidget(self._above, 1)
        self._line.addWidget(self._below)
        self.setLayout(self._line)

    def write(self, about: Words, more: Words = ""):
        """比的是什麼

        Args:
            about: 一定要寫的
            more: 後面接的，窄的時候不寫
        """
        self._about, self._more = about, more
        self._words.set_words(beside(about, "" if self._is_narrow else more))

    def offer_compare(self, can_compare: bool, is_on: bool = None):
        """有沒有兩份可以切換著看

        Args:
            can_compare: 有
            is_on: 開關撥到哪一邊，不算人撥的；省略時不動
        """
        if is_on is not None:
            self._switch.blockSignals(True)
            self._switch.setChecked(is_on)
            self._switch.blockSignals(False)
            self._switch.update()
        self._switch.setVisible(can_compare)

    @property
    def is_on(self) -> bool:
        """開關開著"""
        return self._switch.isChecked()

    def set_ready(self, is_ready: bool, is_busy: bool = False):
        """要的那顆按不按得下去；還按不下去時也在原處，按得下去時「不要」才不會被擠開、讓人按錯

        Args:
            is_ready: 有得選了
            is_busy: 按了要，正在做：兩顆都按不下去，做好為止
        """
        if is_busy and (self._no.hasFocus() or self._yes.hasFocus()):
            self._switch.setFocus()  # 留在這一條，不讓 Qt 隨便挑下一個
        self._yes.setEnabled(is_ready and not is_busy)
        self._no.setEnabled(not is_busy)

    def set_narrow(self, narrow: bool):
        """窄的時候分成兩排"""
        self._is_narrow = narrow
        self._line.setDirection(QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight)
        if self._switch_moves:
            line, gap = (self._below if narrow else self._above).layout(), look.FILTER_GAP if narrow else look.GAP
            if gap != self._below.layout().spacing():  # 三樣東西一排，剛好放得下；設成一樣的也會重排，看譜那一欄就停不下來
                self._below.layout().setSpacing(gap)
            if line.indexOf(self._switch) < 0:
                line.insertWidget(0 if narrow else line.count(), self._switch)
        self.write(self._about, self._more)

    @property
    def no_button(self) -> PushButton:
        """不要的那顆"""
        return self._no

    def focus_yes(self):
        """焦點放到要的那顆"""
        self._yes.setFocus()

    def focus_no(self):
        """焦點放到不要的那顆"""
        self._no.setFocus()
