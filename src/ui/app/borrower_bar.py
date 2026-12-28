# -*- coding: utf-8 -*-
"""
匯出那一頁第二排的右邊：借給誰。自己用就空著，填了的寫好之後記成外借

一首的旁邊看得到備註與以前借給過誰，知道要不要先問過別人；這個版本不可外借時沒有欄位，寫「此版本不可外借」。整場的每一首各寫在清單上。
借過的名字邊打邊列出來，只從譜庫的外借紀錄來。

使用範例：
    bar = BorrowerBar(lambda: core.view.loans.borrowers)
    bar.show_note(found.loan, is_busy=False)
    bar.borrower                                # 空字串是自己用
"""
from typing import Callable, Optional, Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QSizePolicy, QWidget

from core.locale import phrase
from core.score_export import LoanNote
from ui.app import look
from ui.app.export_list import before_words
from ui.app.parts import Field, ShortText, Text, row, suggest_names


class BorrowerBar(QWidget):
    """備註與以前借給過誰、「借給」與欄位"""

    changed = Signal()  # 人改了借給誰

    def __init__(self, borrowers: Callable[[], Sequence[str]]):
        """
        Args:
            borrowers: 以前借過的名字，最近的在前
        """
        super().__init__()
        self._is_closed = False
        self._before = ShortText("", "muted", look.LOAN_NOTE_LEAST)
        self._before.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._before.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._before.setContentsMargins(0, 0, look.GAP, 0)
        self._shut, self._to = Text(phrase("loans.to.closed"), "warn"), Text(phrase("loans.to"), "muted")
        self._field = Field(phrase("loans.to"), lambda _words: self.changed.emit(), phrase("loans.to.hint"))
        self._field.setMinimumWidth(look.BORROWER_LEAST)
        self._field.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._field.setMaximumWidth(look.BORROWER_WIDTH)
        suggest_names(self._field, borrowers)
        self._field.completer().activated.connect(lambda _name: self.changed.emit())  # 挑的不算打字
        self._to.setBuddy(self._field)
        line = row(self._before, self._shut, self._to, self._field)
        line.setStretch(0, 1)
        line.setStretch(3, 4)  # 欄位先寬到放得下一團的名稱，剩下的才給備註
        self.setLayout(line)

    @property
    def borrower(self) -> str:
        """借給誰；自己用的、不可外借的是空字串"""
        return "" if self._is_closed else self._field.text().strip()

    def show_note(self, note: Optional[LoanNote], is_busy: bool):
        """照現在的寫

        Args:
            note: 一首的，這個版本借不借得出去；整場的為 None
            is_busy: 正在寫，借給誰先不能改
        """
        self._is_closed = note is not None and note.closed
        self._before.set_words(before_words(note) if note is not None else "")
        self._shut.setVisible(self._is_closed)
        for each in (self._to, self._field):
            each.setVisible(not self._is_closed)
        self._field.setEnabled(not is_busy)

    def clear(self):
        """這一次匯出不留了"""
        self._field.clear()
