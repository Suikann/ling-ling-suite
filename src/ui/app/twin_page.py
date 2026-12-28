# -*- coding: utf-8 -*-
"""
兩台電腦都離線加了同一首，或沒登入時整理的跟譜庫裡的同名時，選這是哪一種的那一頁：跟匯入時問的一樣（ui/app/question_box.py），選好才放在一起

自己的那一首有好幾個版本時，一個版本一個版本問，按「下一個版本」；說不是同一首的就不必再問。都說好之後，兩邊填的不一樣（備註、難度、
時長……）的，下面一處一處選留哪一個，都選了才能按「好」。

選到一半的不留：離開再回來從頭選。
"""
from typing import Dict, NamedTuple, Optional, Tuple
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget
from core.catalog_import import PieceExists
from core.catalog_namesakes import Answer, Asks, Choice, Question, Way
from core.catalog_twins import Difference, DifferencePlace, Twin
from core.catalog_words import CatalogWords, field_words
from core.import_draft import About
from core.locale import phrase
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from ui.app import look
from ui.app.parts import PushButton, ShortText, Text, band, beside, column, panel, row
from ui.app.question_box import OptionList, QuestionBox, lacking_words, option_line, twin_options_of
from ui.app.seen import Seen


class Settled(NamedTuple):
    """人選好的

    Attributes:
        twin: 自己的那一首
        answer: 跟另一首是什麼關係
        about: 只是同名時的作曲家與編曲者
        picks: 兩邊不同的各用不用自己的
        others: 自己的那一首有好幾個版本時，其他的各怎麼放
    """
    twin: Twin
    answer: Answer
    about: About
    picks: Dict[DifferencePlace, bool]
    others: Tuple[Answer, ...] = ()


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
        self._answers: Tuple[Answer, ...] = ()  # 自己的那一首前面幾個版本說好的
        self._is_busy = False
        self._differences: Tuple[Difference, ...] = ()
        self._picks: Dict[DifferencePlace, bool] = {}
        self._title = Text(phrase("twin.title"), "title")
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
        self._is_busy = False
        self._ask(twin, ())
        order = (*self._question.tab_order, self._sides, self._cancel, self._accept)
        for before, after in zip(order, order[1:]):
            self.setTabOrder(before, after)
        order[0].setFocus()

    def set_busy(self, busy: bool):
        """正在放：不能再按一次，也不能取消"""
        self._is_busy = busy
        self._cancel.setEnabled(not busy)
        if busy:
            self._accept.setEnabled(False)
        else:
            self.refresh()

    def _ask(self, twin: Twin, answers: Tuple[Answer, ...]):
        """問自己的下一個版本；那個版本原本就有名稱時先填好

        Args:
            twin: 哪一首
            answers: 前面幾個版本說好的
        """
        self._twin, self._answers, self._picks = twin, answers, {}
        self._about = About(twin.title, twin.composer, twin.arranger, choice=Choice(name=twin.editions[len(answers)].name))
        self._judge()

    def refresh(self) -> bool:
        """譜庫改了：重新看要問什麼

        Returns:
            還要不要問；那一首不在了、別處說好了時不必
        """
        if self._is_busy:
            return True
        before, self._twin = self._twin, next(
            (each for each in self._core.twins if self._twin and each.piece_id == self._twin.piece_id), None)
        if self._twin is not None and self._answers and len(self._twin.editions) != len(before.editions):
            self._ask(self._twin, ())  # 多了、少了版本：前面說好的對不上了
        elif self._twin is not None:
            self._judge()
        return self._twin is not None

    def _judge(self):
        """寫上要問的、兩邊不同的與要注意的，看能不能按「好」"""
        twin, about, place = self._twin, self._about, len(self._answers)
        try:
            self._asked = self._core.twin_question(twin, about.choice, about.composer, about.arranger, self._answers)
            self._differences = self._core.twin_differences(twin.piece_id, *self._every) if self._chosen and self._is_last else ()
        except (NotThere, PieceExists):  # 前面選好的那一首、那個版本在別處變了：從第一個版本重新問
            if self._answers:
                self._ask(twin, ())
                return
            self._differences = ()  # 馬上會重新看一次
        there = "twin.arriving" if twin.is_arriving else "twin"
        self._title.set_words(phrase(f"{there}.title"))
        which = phrase("twin.edition", edition=twin.editions[place].name, place=place + 1, count=len(twin.editions))
        self._told.set_words(beside(phrase(f"{there}.about", title=twin.title), which if len(twin.editions) > 1 else ""))
        options = twin_options_of(self._asked, twin.editions[place], self._core.view.book, twin.is_arriving, bool(self._answers))
        self._question.show_question(self._asked, about, options)
        self._show_differences()
        self._warning.set_words(lacking_words(self._asked, twin.title))
        self._accept.set_words(phrase("twin.accept" if self._is_last else "twin.next"))
        is_ready = self._chosen is not None and all(each.place in self._picks for each in self._differences)
        self._accept.setEnabled(is_ready and not self._is_busy)
        for each in (self._question, self._question.parentWidget(), self):  # 選項多了、少了馬上排好，才不會點到別的
            each.layout().activate()

    @property
    def _chosen(self) -> Optional[Answer]:
        """人選好的關係；另一首還沒有譜時泠靈知道怎麼放，但兩邊填的不同，還是要人說是不是同一首"""
        return self._asked.answer if self._about.choice.way else None

    @property
    def _is_last(self) -> bool:
        """說好這一個就都說好了：最後一個版本，或不是同一首"""
        return len(self._answers) + 1 == len(self._twin.editions) or self._about.choice.way is Way.NAMESAKE

    @property
    def _every(self) -> Tuple[Answer, Tuple[Answer, ...]]:
        """說好的：第一個版本的，與其他的"""
        first, *others = (*self._answers, self._chosen)
        return first, tuple(others)

    def _show_differences(self):
        """兩邊不同的，每一處兩列：這台電腦寫的、別台寫的"""
        words, lines = CatalogWords(self._core.view.rows, self._core.view.locale), []
        theirs = "twin.arriving.differ.theirs" if self._twin.is_arriving else "twin.differ.theirs"
        for each in self._differences:
            name, field = words.name(each.sheet, each.theirs), field_words(each.sheet, each.keys[0])
            what = phrase("twin.differ.of", name=name, field=field) if name else field
            for is_mine, side in ((True, each.mine), (False, each.theirs)):
                lines.append(option_line(
                    (each.place, is_mine), words.value(each.sheet, side, each.keys),
                    phrase("twin.differ.mine" if is_mine else theirs, field=what), self._picks.get(each.place) is is_mine,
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
        return self._twin, self._answers, self._chosen, self._about.composer, self._about.arranger, self._differences, dict(self._picks)

    def _answer(self):
        """按了「好」，或「下一個版本」"""
        if not self._is_last:
            self._ask(self._twin, (*self._answers, self._chosen))
            self._question.tab_order[0].setFocus()
            return
        answer, others = self._every
        picks = {each.place: self._picks[each.place] for each in self._differences}
        self.accepted.emit(Settled(self._twin, answer, self._about, picks, others))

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
        whole.addWidget(band(self._title, None, self._cancel, self._accept))
        whole.addWidget(panel("canvas", body), 1)
        self.setLayout(whole)
