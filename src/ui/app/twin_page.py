# -*- coding: utf-8 -*-
"""
兩台電腦都離線加了同一首時，選這是哪一種的那一頁：跟匯入時問的一樣（ui/app/question_box.py），選好才放在一起

選到一半的不留：離開再回來從頭選。
"""
from typing import Optional
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget
from core.catalog_import import Changes, changes_of
from core.catalog_namesakes import Asks, Lacks, Namesake, Question, Wanted
from core.catalog_twins import Twin
from core.import_draft import About
from core.locale import phrase
from services.catalog_core import CatalogCore
from ui.app import look
from ui.app.parts import PushButton, ShortText, Text, band, column, panel, row
from ui.app.question_box import QuestionBox


class TwinPage(QWidget):
    """選自己加的那一首跟另一首是哪一種"""

    accepted = Signal(object, object, object)  # 按了「好」：Twin、Answer、About
    cancelled = Signal()

    def __init__(self, core: CatalogCore):
        """
        Args:
            core: 譜庫核心
        """
        super().__init__()
        self._core = core
        self._twin: Optional[Twin] = None
        self._about, self._asked = About(""), Question(Asks.NOTHING)
        self._told, self._warning = ShortText("", "muted"), ShortText("", "warn")
        self._question = QuestionBox()
        self._question.chosen.connect(self._judge)
        self._question.typed.connect(self._judge)
        self._cancel = PushButton(phrase("import.cancel"), self.cancelled.emit)
        self._accept = PushButton(phrase("twin.accept"), self._answer, "main")
        told, warning = row(self._told, margin=look.PAD), row(self._warning, margin=look.PAD)
        told.setContentsMargins(look.PAD, look.PAD, look.PAD, look.CAPTION_GAP)
        body = column()
        body.addLayout(told)
        body.addWidget(self._question)
        body.addLayout(warning)
        body.addStretch(1)
        whole = column()
        whole.addWidget(band(Text(phrase("twin.title"), "title"), None, self._cancel, self._accept))
        whole.addWidget(panel("canvas", body), 1)
        self.setLayout(whole)

    @property
    def twin(self) -> Optional[Twin]:
        """正在選的那一首；沒有時為 None"""
        return self._twin

    def show_twin(self, twin: Twin):
        """換上要選的一首，一個都還沒選"""
        self._twin, self._about = twin, About(twin.title, twin.composer, twin.arranger)
        self._judge()
        order = (*self._question.tab_order, self._cancel, self._accept)
        for before, after in zip(order, order[1:]):
            self.setTabOrder(before, after)
        order[0].setFocus()

    def refresh(self) -> bool:
        """譜庫改了：重新看要問什麼

        Returns:
            還要不要問；那一首不在了、別處說好了時不必
        """
        self._twin = next((each for each in self._core.twins if self._twin and each.piece_id == self._twin.piece_id), None)
        if self._twin is not None:
            self._judge()
        return self._twin is not None

    def _judge(self):
        """寫上要問的與要注意的，看能不能按「好」"""
        twin, about = self._twin, self._about
        wanted = Wanted(twin.title, about.composer, about.arranger, twin.piece_id)
        self._asked = self._core.view.question(wanted, about.choice)

        def changes(one: Namesake, edition_id: str) -> Changes:
            """換成自己的那一首會換掉什麼"""
            return changes_of(one, edition_id, twin.suite)
        self._told.set_words(phrase("twin.about", title=twin.title))
        self._question.show_question(self._asked, about, "", changes)
        self._warning.set_words({
            Lacks.SAME_NAME: phrase("import.same_edition"), Lacks.SAME_PIECE: phrase("import.same_piece", title=twin.title),
        }.get(self._asked.lacks, ""))
        self._accept.setEnabled(self._asked.answer is not None)

    def _answer(self):
        """按了「好」"""
        self.accepted.emit(self._twin, self._asked.answer, self._about)
