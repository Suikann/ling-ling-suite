# -*- coding: utf-8 -*-
"""
挑另一首的那一頁：把譜移過去，或抄它的樂器表

左邊挑一處，每個樂章、每個版本各一列，找東西跟曲目清單同一套（core/piece_search.py）；右邊是要移的每一份與移過去會怎樣，或要放上的
每個聲部。會怎樣由 core/score_moves.py 算，寫上畫面時記下是哪一份，按下去做的就是它：畫面還沒重寫、譜庫已經改了的不做，做的時候又改了
也不做（services/score_actions.py）。

使用範例：
    page = OtherPiecePage(core, window.say)
    page.accepted.connect(lambda chosen: …)      # Moving 或 Copying
    page.start_move(piece.place, voice.part_id)
    page.start_copy(piece.place)
"""
from dataclasses import dataclass
from typing import Any, Callable, List, NamedTuple, Optional, Set, Union

from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHBoxLayout, QWidget

from core.catalog_view import CatalogView, PieceView, SheetPlace, VoiceEntry
from core.locale import Phrase, phrase, t, written
from core.models import Headcount
from core.piece_search import FoundPlace, PieceSearch
from core.score_moves import CopiedSheet, Fate, MovePlan, PlaceName, copied_sheet, movable, name_of, planned_moves
from services.catalog_core import CatalogCore
from ui.app import look
from ui.app.parts import PushButton, SearchField, ShortText, Text, Words, band, beside, column, panel, row
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState, badge, check_box, check_words, search_in, two_lines, width_of
from ui.app.seen import Seen
from ui.app.voice_rows import people_words, voice_words

# 清單上「全部」那一列的 key；其他列是分譜的編號
_ALL = "all"


class Moving(NamedTuple):
    """要移的：從哪一處、到哪一處、看到的每一份會怎樣"""
    source: SheetPlace
    target: SheetPlace
    shown: MovePlan


class Copying(NamedTuple):
    """要抄的：抄哪一處的、放在哪一處、看到的會放上什麼"""
    source: SheetPlace
    target: SheetPlace
    shown: CopiedSheet


def place_words(name: PlaceName) -> str:
    """一處叫什麼：「春天 Ⅳ 水鄉綠野」；有兩個以上版本時連同是哪一個"""
    if name.edition is None:
        return name.title
    return t("pick.edition", title=name.title, edition=name.edition or t("library.edition.unnamed"))


# --- 左邊：挑哪一處 ---

class _PlacePainter(RowPainter):
    """一處：曲名連同樂章；作曲家、是不是整首、哪個版本"""

    def height(self, _data: FoundPlace) -> int:
        """每一列都一樣高"""
        return look.TWO_LINE_ROW

    def texts(self, data: FoundPlace, box: QRectF, state: RowState) -> List[Drawn]:
        """兩行字；放不下時截短"""
        title, below = two_lines(box.left() + look.INSET, box.right() - look.INSET, box)
        color = "on_selected" if state.chosen else "text"
        return [
            Drawn(data.title, title, color, weight=QFont.Medium, short=True),
            Drawn(written(_about(data)), below, "muted", look.CAPTION_SIZE, short=True),
        ]


def _about(found: FoundPlace) -> Words:
    """第二行：「顧冠仁　社團製譜」；有分樂章、整首自己那一處的寫「整首」"""
    return beside(
        found.piece.composer or phrase("library.no_composer"), phrase("library.whole") if found.is_whole else "",
        (found.at.edition or phrase("library.edition.unnamed")) if found.has_editions else "",
    )


# --- 右邊：要移的譜，要放上的聲部 ---

@dataclass(frozen=True)
class _Score:
    """要移的一份，或「全部」那一列

    Attributes:
        name: 哪個聲部
        checked: 勾了沒有；「全部」只勾了一部分時是 None
        after: 右邊寫的：移過去會怎樣，或有幾頁
        fate: 移過去會怎樣；沒有勾、還沒挑要移到哪裡時為 None
    """
    name: Words
    checked: Optional[bool]
    after: Words = ""
    fate: Optional[Fate] = None

    def spoken(self) -> str:
        """給螢幕閱讀器"""
        return written(beside(self.name, self.after, check_words(self.checked)))


class _ScorePainter(RowPainter):
    """勾選的方塊、哪個聲部、移過去會怎樣"""

    marks_chosen = False
    pad = look.PAD - look.INSET  # 勾選的方塊貼齊對齊線，底色往外多一點

    def height(self, _data: _Score) -> int:
        """每一列都一樣高：會怎樣寫在右邊，勾了列高才不會跳"""
        return look.LINE_ROW

    def texts(self, data: _Score, box: QRectF, _state: RowState) -> List[Drawn]:
        """名稱放不下時截短"""
        left, right = box.left() + look.INSET, box.right() - look.INSET
        texts, after = [check_box(data.checked, left, box.center().y())], written(data.after)
        if after:
            width = width_of(after, self.font(), look.CAPTION_SIZE)
            color = "warn" if data.fate is Fate.REPLACES else "muted"
            place = QRectF(right - width, box.top(), width, box.height())
            texts.append(Drawn(after, place, color, look.CAPTION_SIZE, align=Qt.AlignRight))
            right -= width + look.GAP
        left += look.CHECK_ROOM
        return [*texts, Drawn(
            written(data.name), QRectF(left, box.top(), right - left, box.height()), weight=QFont.Medium, short=True,
        )]


class _ScoreRows(DrawnList):
    """要移的每一份，第一列是「全部」；點哪裡都是勾"""

    def __init__(self):
        """還沒有譜"""
        super().__init__(phrase("pick.move.list"), _ScorePainter)

    def _promise(self, row: int, _zone: str) -> Any:
        """按這一列是勾還是不勾，移過去會怎樣；按著的時候在背後變了就不算"""
        data = self.line(row).data
        return data.checked, data.fate

    def mouseDoubleClickEvent(self, event):
        """連按兩下就是勾了又不勾；中間換成別列的不算"""
        if self._is_at(self._last, event.position()):
            self.mousePressEvent(event)


class _Copied(NamedTuple):
    """要放上的一個聲部"""
    number: int
    name: str
    headcount: Headcount


class _CopiedPainter(RowPainter):
    """編號、聲部、幾個人"""

    pad = look.PAD - look.INSET

    def height(self, _data: _Copied) -> int:
        """每一列都一樣高"""
        return look.LINE_ROW

    def texts(self, data: _Copied, box: QRectF, _state: RowState) -> List[Drawn]:
        """名稱放不下時截短"""
        left, right = box.left() + look.INSET, box.right() - look.INSET
        texts, people = [badge(str(data.number), left, box.center().y())], people_words(data.headcount)
        if people:
            width = width_of(people, self.font(), look.CAPTION_SIZE)
            place = QRectF(right - width, box.top(), width, box.height())
            texts.append(Drawn(people, place, "muted", look.CAPTION_SIZE, align=Qt.AlignRight))
            right -= width + look.GAP
        left += look.BADGE + look.ROW_GAP
        return [*texts, Drawn(
            data.name, QRectF(left, box.top(), right - left, box.height()), weight=QFont.Medium, short=True,
        )]


# --- 整頁 ---

class OtherPiecePage(QWidget):
    """挑另一首"""

    accepted = Signal(object)  # 按了右上那一顆：Moving 或 Copying
    cancelled = Signal()

    def __init__(self, core: CatalogCore, say: Callable[[Words], Any]):
        """
        Args:
            core: 譜庫核心
            say: 在下方說一句話
        """
        super().__init__()
        self._core = core
        self._here: Optional[SheetPlace] = None    # 從哪一處打開的
        self._chosen: Optional[SheetPlace] = None  # 挑了哪一處
        self._is_copying = False
        self._ticked: Set[str] = set()             # 勾了哪幾份（分譜的編號）
        self._written: Union[Moving, Copying, None] = None  # 畫面上寫著的：按下去會做的是它
        self._lost = ""                            # 挑好的那一處不能挑了：叫什麼；再挑一處之前寫在右邊
        self._searched: Optional[CatalogView] = None
        self._search = PieceSearch(())
        self._title, self._told = ShortText("", "title"), ShortText("", "muted")
        self._words, self._none = SearchField(phrase("library.find")), Text("", "muted")
        self._places = DrawnList(phrase("pick.list"), _PlacePainter)
        self._scores, self._copied = _ScoreRows(), DrawnList(phrase("pick.copy.list"), _CopiedPainter)
        self._cancel = PushButton(phrase("import.cancel"), self.cancelled.emit)
        self._accept = PushButton(phrase("pick.move.accept"), self._answer, "main")
        self._accept.watch(lambda: Seen(self._written, self._order, lambda _now: say(phrase("pick.changed"))))
        search_in(self._words, self._places, self._write_places)
        self._places.picked.connect(self._choose)
        self._scores.picked.connect(self._tick)
        self._arrange()

    # --- 打開 ---

    def start_move(self, here: SheetPlace, part_id: str):
        """把 here 的譜移到別首；先只勾正在看的那一份

        Args:
            here: 移走的那一處
            part_id: 正在看的那一份（分譜的編號）
        """
        self._start(here, False, {part_id})

    def start_copy(self, here: SheetPlace):
        """抄別首的樂器表放在 here"""
        self._start(here, True, set())

    def _start(self, here: SheetPlace, is_copying: bool, ticked: Set[str]):
        """從頭挑：打的字清掉，焦點在找曲目"""
        self._here, self._chosen, self._is_copying, self._ticked, self._lost = here, None, is_copying, ticked, ""
        self._words.clear()
        self._scores.setVisible(not is_copying)
        self._copied.setVisible(is_copying)
        self._write()
        for drawn in (self._places, self._scores, self._copied):
            drawn.scrollToTop()
        self._words.setFocus()

    def refresh(self) -> bool:
        """譜庫改了：重寫；挑好的那一處不在了要重新挑，寫在右邊，人在別頁時回來才看到

        Returns:
            還要不要挑：原本那一處不在了、沒有譜可以移了、已經有樂器表了時不必
        """
        view = self._core.view
        here = view.at(self._here)
        if here is None or (here.voices if self._is_copying else not movable(here)):
            return False
        if self._chosen is not None and not self._can_choose(view, self._chosen):
            if self._written is not None:
                shown = self._written.shown
                self._lost = place_words(shown.source if self._is_copying else shown.target)
            self._chosen = None
        self._write()
        return True

    def changeEvent(self, event):
        """換語言時重寫，「沒有名稱的版本」寫在別的句子裡，不會自己換"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange and self._here is not None and self._core.view.at(self._here) is not None:
            self._write()

    def _can_choose(self, view: CatalogView, place: SheetPlace) -> bool:
        """這一處還挑得到"""
        piece = view.at(place)
        return piece is not None and (bool(piece.voices) or not self._is_copying)

    # --- 寫上去 ---

    def _write(self):
        """照現在的譜庫重寫兩邊與按鈕"""
        self._write_places()
        self._write_right()

    def _write_right(self):
        """標題、右邊與按鈕，都照同一刻的譜庫；原本那一處剛剛不在了時不寫，馬上會收到通知離開"""
        view = self._core.view
        here = view.at(self._here)
        if here is None:
            return
        self._title.set_words(
            phrase("pick.copy.title") if self._is_copying else phrase("pick.move.title", title=place_words(name_of(here))),
        )
        self._ticked &= {each.part_id for each in movable(here)}
        self._written = self._order(view)
        if self._is_copying:
            self._write_copied()
        else:
            self._write_scores(here)

    def _write_places(self):
        """照打的字列出挑得到的每一處；現在這一處不列，抄樂器表時只列有樂器表的"""
        view = self._core.view
        if view is not self._searched:
            self._searched, self._search = view, PieceSearch(view.pieces)
        lines = [
            Line(found.at.place, found, lambda found=found: written(beside(found.title, _about(found))))
            for found in self._search.found_places(self._words.text().strip())
            if found.at.place != self._here and (found.at.voices or not self._is_copying)
        ]
        self._places.fill(lines, self._chosen)
        self._none.set_words(phrase("library.none_found"))
        self._none.setVisible(not lines)

    def _write_scores(self, here: PieceView):
        """要移的每一份：勾了的寫移過去會怎樣，其他的寫有幾頁

        Args:
            here: 移走的那一處
        """
        rows, plan = movable(here), self._written.shown if self._written is not None else None
        fates = {move.part_id: move.fate for move in plan.moves} if plan is not None else {}

        def line(entry: VoiceEntry) -> Line:
            """一份"""
            fate = fates.get(entry.part_id)
            after = phrase(f"pick.move.{fate.value}") if fate else self._pages(entry)
            score = _Score(voice_words(entry), entry.part_id in self._ticked, after, fate)
            return Line(entry.part_id, score, score.spoken)
        whole = _Score(phrase("pick.move.all"), None if 0 < len(self._ticked) < len(rows) else bool(self._ticked))
        self._scores.fill([Line(_ALL, whole, whole.spoken), *map(line, rows)])
        count = len(self._ticked)
        if plan is None:
            told: Phrase = phrase("pick.move.lost", title=self._lost) if self._lost else phrase("pick.move.choose")
        else:
            key = "pick.move.to.replacing" if plan.replaced else "pick.move.to"
            told = phrase(key, title=place_words(plan.target), count=plan.replaced)
        self._told.set_words(told)
        self._accept.set_words(phrase("pick.move.accept.count", count=count) if count and plan else phrase("pick.move.accept"))
        self._accept.setEnabled(bool(count and plan))

    def _write_copied(self):
        """要放上的每個聲部與人數"""
        voices = self._written.shown.voices if self._written is not None else ()
        self._copied.fill([
            Line(number, _Copied(number, name, headcount), written(beside(name, people_words(headcount))))
            for number, (name, headcount) in enumerate(voices, start=1)
        ])
        count = len(voices)
        choose = phrase("pick.copy.lost", title=self._lost) if self._lost else phrase("pick.copy.choose")
        self._told.set_words(phrase("pick.copy.about", count=count) if count else choose)
        self._accept.set_words(phrase("pick.copy.accept.count", count=count) if count else phrase("pick.copy.accept"))
        self._accept.setEnabled(bool(count))

    def _pages(self, entry: VoiceEntry) -> Words:
        """有幾頁；還沒抄到這台電腦時不寫"""
        count = self._core.pages_of(entry.md5) if entry.md5 else 0
        return phrase("score.pages", count=count) if count else ""

    # --- 現在會做什麼 ---

    def _order(self, view: Optional[CatalogView] = None) -> Union[Moving, Copying, None]:
        """照譜庫的這一刻（省略時是現在），按下去會做的；還沒挑、哪一處剛剛不在了時為 None"""
        view = view or self._core.view
        here, there = view.at(self._here), view.at(self._chosen) if self._chosen else None
        if here is None or there is None:
            return None
        if self._is_copying:
            return Copying(self._chosen, self._here, copied_sheet(there))
        return Moving(self._here, self._chosen, planned_moves(here, there, self._ticked, view.book))

    # --- 人的操作 ---

    def _choose(self, place: SheetPlace):
        """在左邊挑了一處"""
        self._chosen, self._lost = place, ""
        self._write()

    def _tick(self, key: str):
        """勾或不勾一份；「全部」只勾了一部分時是全勾"""
        rows = {self._scores.line(row).key for row in range(self._scores.count())} - {_ALL}
        if key == _ALL:
            self._ticked = set() if rows <= self._ticked else rows
        else:
            self._ticked ^= {key}
        self._write_right()

    def _answer(self):
        """按了右上那一顆：做畫面上寫著的"""
        if self._written is not None:
            self.accepted.emit(self._written)

    # --- 版面 ---

    def _arrange(self):
        """最上面一排標題與按鈕；左邊找曲目與清單，右邊一句話與清單"""
        left, right, sides = column(), column(), QHBoxLayout()
        search, told = row(self._words, margin=look.PAD), row(self._told, margin=look.PAD)
        search.setContentsMargins(look.PAD, look.PAD, look.PAD, look.GAP)
        told.setContentsMargins(look.PAD, look.PAD, look.PAD, look.CAPTION_GAP)
        left.addLayout(search)
        left.addLayout(row(self._none, None, margin=look.PAD))
        left.addWidget(self._places, 1)
        right.addLayout(told)
        right.addWidget(self._scores, 1)
        right.addWidget(self._copied, 1)
        picking = panel("base", left)
        picking.setFixedWidth(look.PIECE_PICK_WIDTH)
        sides.setContentsMargins(0, 0, 0, 0)
        sides.setSpacing(0)
        sides.addWidget(picking)
        sides.addWidget(panel("canvas", right), 1)
        whole = column()
        whole.addWidget(band(self._title, None, self._cancel, self._accept))
        whole.addLayout(sides, 1)
        self.setLayout(whole)
