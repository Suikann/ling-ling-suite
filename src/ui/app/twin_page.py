# -*- coding: utf-8 -*-
"""
兩台電腦都離線加了同一首時，選這是哪一種的那一頁：跟匯入時問的一樣（ui/app/question_box.py），選好才放在一起

就是同一首、而兩邊填的不一樣（備註、難度、時長……）時，下面一處一處選留哪一個，都選了才能按「好」。

選到一半的不留：離開再回來從頭選。
"""
from typing import Dict, NamedTuple, Optional, Tuple
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget
from core.catalog_import import PieceExists
from core.catalog_namesakes import Answer, Asks, Question
from core.catalog_twins import Difference, DifferencePlace, Twin
from core.catalog_words import CatalogWords, field_words
from core.import_draft import About
from core.locale import phrase
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from ui.app import look
from ui.app.parts import PushButton, ShortText, Text, band, column, panel, row
from ui.app.question_box import OptionList, QuestionBox, lacking_words, option_line, twin_options_of
from ui.app.seen import Seen


class Settled(NamedTuple):
    """人選好的

    Attributes:
        twin: 自己的那一首
        answer: 跟另一首是什麼關係
        about: 只是同名時的作曲家與編曲者
        picks: 兩邊不同的各用不用自己的
    """
    twin: Twin
    answer: Answer
    about: About
    picks: Dict[DifferencePlace, bool]


class TwinPage(QWidget):
    """選自己加的那一首跟另一首是哪一種"""

    accepted = Signal(object)  # 按了「好」：Settled
    cancelled = Signal()
    told = Signal(object)      # 要在下方說的一句

    def __init__(self, core: CatalogCore):
        """
        Args:
            core: 譜庫核心
        """
        super().__init__()
        self._core = core
        self._twin: Optional[Twin] = None
        self._about, self._asked = About(""), Question(Asks.NOTHING)
        self._differences: Tuple[Difference, ...] = ()
        self._picks: Dict[DifferencePlace, bool] = {}
        self._told, self._warning, self._differ = ShortText("", "muted"), ShortText("", "warn"), ShortText(phrase("twin.differ"), "muted")
        self._question, self._sides = QuestionBox(), OptionList(phrase("twin.differ"))
        self._question.chosen.connect(self._judge)
        self._question.typed.connect(self._judge)
        self._sides.picked.connect(self._take_side)
        self._cancel = PushButton(phrase("import.cancel"), self.cancelled.emit)
        self._accept = PushButton(phrase("twin.accept"), self._answer, "main")
        self._accept.watch(lambda: Seen(
            self._state(), self._state, lambda _now: self.told.emit(phrase("import.changed", title=self._about.title)),
        ))
        self._arrange()

    @property
    def twin(self) -> Optional[Twin]:
        """正在選的那一首；沒有時為 None"""
        return self._twin

    def show_twin(self, twin: Twin):
        """換上要選的一首，一個都還沒選"""
        self._twin, self._about, self._picks = twin, About(twin.title, twin.composer, twin.arranger), {}
        self._judge()
        order = (*self._question.tab_order, self._sides, self._cancel, self._accept)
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
        """寫上要問的、兩邊不同的與要注意的，看能不能按「好」"""
        twin, about = self._twin, self._about
        self._asked = self._core.view.question(twin.wanted(about.composer, about.arranger), about.choice)
        self._told.set_words(phrase("twin.about", title=twin.title))
        self._question.show_question(self._asked, about, twin_options_of(self._asked, twin, self._core.view.book))
        try:
            self._differences = self._core.twin_differences(twin.piece_id, self._chosen) if self._chosen else ()
        except (NotThere, PieceExists):  # 在背後變了：馬上會重新看一次
            self._differences = ()
        self._show_differences()
        self._warning.set_words(lacking_words(self._asked, twin.title))
        self._accept.setEnabled(self._chosen is not None and all(each.place in self._picks for each in self._differences))

    @property
    def _chosen(self) -> Optional[Answer]:
        """人選好的關係；另一首還沒有譜時泠靈知道怎麼放，但兩邊填的不同，還是要人說是不是同一首"""
        return self._asked.answer if self._about.choice.way else None

    def _show_differences(self):
        """兩邊不同的，每一處兩列：這台電腦寫的、別台寫的"""
        words, lines = CatalogWords(self._core.view.rows, self._core.view.locale), []
        for each in self._differences:
            name, field = words.name(each.sheet, each.theirs), field_words(each.sheet, each.keys[0])
            what = phrase("twin.differ.of", name=name, field=field) if name else field
            for is_mine, side in ((True, each.mine), (False, each.theirs)):
                lines.append(option_line(
                    (each.place, is_mine), words.value(each.sheet, side, each.keys),
                    phrase("twin.differ.mine" if is_mine else "twin.differ.theirs", field=what), self._picks.get(each.place) is is_mine,
                ))
        self._sides.show_options(lines, None, None)
        for part in (self._differ, self._sides):
            part.setVisible(bool(lines))

    def _take_side(self, key: Tuple[DifferencePlace, bool]):
        """選了一處留哪一邊的"""
        place, is_mine = key
        self._picks[place] = is_mine
        self._judge()

    def _state(self) -> tuple:
        """按「好」會做什麼"""
        return self._twin, self._chosen, self._about.composer, self._about.arranger, self._differences, dict(self._picks)

    def _answer(self):
        """按了「好」"""
        picks = {each.place: self._picks[each.place] for each in self._differences}
        self.accepted.emit(Settled(self._twin, self._chosen, self._about, picks))

    def _arrange(self):
        """標題列，跟哪一首，選項，兩邊不同的；放不下時清單自己捲"""
        told, warning, differ = (row(each, margin=look.PAD) for each in (self._told, self._warning, self._differ))
        told.setContentsMargins(look.PAD, look.PAD, look.PAD, look.CAPTION_GAP)
        differ.setContentsMargins(look.PAD, look.PAD, look.PAD, look.CAPTION_GAP)
        body = column()
        body.addLayout(told)
        body.addWidget(self._question)
        body.addLayout(warning)
        body.addLayout(differ)
        body.addWidget(self._sides)
        body.addStretch(1)
        whole = column()
        whole.addWidget(band(Text(phrase("twin.title"), "title"), None, self._cancel, self._accept))
        whole.addWidget(panel("canvas", body), 1)
        self.setLayout(whole)
