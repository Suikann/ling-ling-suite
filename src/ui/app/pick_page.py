# -*- coding: utf-8 -*-
"""
從譜庫挑曲目：找得到的排在一起，有樂章的可以只挑某幾個；已經在這場的變淡、排到最後

找東西跟曲目清單同一套（core/piece_search.py）。打字換了清單，勾好的照樣算。

使用範例：
    page = PickPage()
    page.accepted.connect(lambda picks: core.add_to_program(concert_id, picks))    # Pick，依曲目清單的先後
    page.start(view.pieces, taken)
"""
from dataclasses import dataclass
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Sequence, Set

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QWidget

from core.catalog_view import MovementEntry, PieceEntry
from core.concerts import Pick
from core.locale import phrase, t, written
from core.movement_names import movement_title
from core.piece_search import PieceSearch
from ui.app import look
from ui.app.parts import PushButton, SearchField, ShortText, Text, beside, column, panel, row
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState, check_box, check_words, search_in, two_lines, width_of


class PickKey(NamedTuple):
    """清單的一列：哪一首的哪個樂章；有樂章的那一首自己（勾整套）is_suite 是 True"""
    piece_id: str
    movement_id: str = ""
    is_suite: bool = False


@dataclass(frozen=True)
class _Row:
    """清單的一列

    Attributes:
        piece: 哪一首
        movement: 哪個樂章；整首，或有樂章的那一首自己為 None
        checked: 勾了（True）、沒有勾（False）、只勾了一部分（None）
        is_taken: 已經在這場，不能再勾
    """
    piece: PieceEntry
    movement: Optional[MovementEntry]
    checked: Optional[bool]
    is_taken: bool

    @property
    def words(self) -> str:
        """曲名，或「Ⅳ 水鄉綠野」"""
        return movement_title("", self.movement.number, self.movement.name) or t("concerts.movement") if self.movement else self.piece.title

    @property
    def about(self) -> str:
        """第二行：作曲家與有幾個樂章"""
        if self.movement:
            return ""
        count = len(self.piece.movements)
        return written(beside(
            self.piece.composer or phrase("library.no_composer"), phrase("library.movements", count=count) if count > 1 else "",
        ))

    def spoken(self) -> str:
        """給螢幕閱讀器"""
        state = phrase("concerts.pick.taken") if self.is_taken else check_words(self.checked)
        return written(beside(self.words, self.about, state))


class _PickPainter(RowPainter):
    """一首，或它的一個樂章"""

    marks_chosen = False
    pad = look.PAD - look.INSET  # 勾選的方塊貼齊對齊線，底色往外多一點

    def height(self, data: _Row) -> int:
        """樂章只有一行"""
        return look.LINE_ROW if data.movement else look.TWO_LINE_ROW

    def texts(self, data: _Row, box: QRectF, _state: RowState) -> List[Drawn]:
        """勾選的方塊、寫什麼、缺幾份或已經在這場"""
        left = box.left() + look.INSET + (look.MOVEMENT_INDENT if data.movement else 0)
        right, texts = box.right() - look.INSET, []
        if not data.is_taken:
            texts.append(check_box(data.checked, left, box.center().y()))
        left += look.CHECK_ROOM
        tail = t("concerts.pick.taken") if data.is_taken else (
            t("library.missing", count=data.piece.missing) if not data.movement and data.piece.missing else ""
        )
        if tail:
            width = width_of(tail, self.font(), look.CAPTION_SIZE)
            place = QRectF(right - width, box.top(), width, box.height())
            texts.append(Drawn(tail, place, "muted" if data.is_taken else "warn", look.CAPTION_SIZE, align=Qt.AlignRight))
            right -= width + look.GAP
        color, weight = "muted" if data.is_taken else "text", QFont.Normal if data.movement else QFont.Medium
        if data.movement:
            return [*texts, Drawn(data.words, QRectF(left, box.top(), right - left, box.height()), color, weight=weight, short=True)]
        title, below = two_lines(left, right, box)
        return [
            *texts, Drawn(data.words, title, color, weight=weight, short=True),
            Drawn(data.about, below, "muted", look.CAPTION_SIZE, short=True),
        ]


class _PickRows(DrawnList):
    """每一首；點哪裡都是勾"""

    def __init__(self):
        """還沒有曲目"""
        super().__init__(phrase("concerts.pick.list"), _PickPainter)

    def mouseDoubleClickEvent(self, event):
        """連按兩下就是勾了又不勾；中間換成別列的不算"""
        if self._is_at(self._last, event.position()):
            self.mousePressEvent(event)


class PickPage(QWidget):
    """從譜庫挑曲目"""

    accepted = Signal(list)  # 按了「加入」：挑了哪幾個（Pick）
    cancelled = Signal()

    def __init__(self):
        """還沒有曲目"""
        super().__init__()
        self._pieces: Sequence[PieceEntry] = ()
        self._taken: FrozenSet[Pick] = frozenset()
        self._picked: Set[Pick] = set()
        self.words = SearchField(phrase("library.find"))
        self._cancel = PushButton(phrase("concerts.pick.cancel"), self.cancelled.emit)
        self.accept = PushButton(phrase("concerts.pick.accept"), self._add, "main")
        self._none = Text("", "muted")
        self.rows = _PickRows()
        self.rows.picked.connect(self._toggle)
        self._best: Optional[PickKey] = None  # 打的字最像哪一列；靠樂章找到的是那個樂章
        search_in(self.words, self.rows, self._write, self._best_row)
        inside = column()
        self._first = row(ShortText(phrase("concerts.pick"), "title"), None, self._cancel, self.accept, margin=look.PAD)
        self._second = row(margin=look.PAD)  # 放不下時找東西的欄位到下一排
        self._first.addStrut(look.TOP)
        inside.addLayout(self._first)  # 兩排放在同一個元件裡：換排不換上層元件，打字的焦點才還在
        inside.addLayout(self._second)
        inside.addLayout(row(self._none, None, margin=look.PAD))
        inside.addWidget(self.rows, 1)
        self._panel, whole = panel("canvas", inside), column()
        whole.addWidget(self._panel)
        self.setLayout(whole)

    @property
    def picked(self) -> FrozenSet[Pick]:
        """勾好的"""
        return frozenset(self._picked)

    def resizeEvent(self, event):
        """找東西的欄位跟標題同一排，放不下就到下一排"""
        super().resizeEvent(event)
        is_wide = self.width() >= look.PICK_ROOM
        home = self._first if is_wide else self._second
        if home.indexOf(self.words) < 0:
            home.insertWidget(1 if is_wide else 0, self.words)
            self.words.setMaximumWidth(look.PICK_SEARCH_WIDTH if is_wide else look.NO_LIMIT)
            self._second.setContentsMargins(look.PAD, 0, look.PAD, 0 if is_wide else look.GAP)
            self._panel.layout().activate()  # 馬上排好，不等下一輪

    def start(self, pieces: Sequence[PieceEntry], taken: FrozenSet[Pick]):
        """重新開始挑：打的字與勾的都清掉，焦點到找東西的欄位

        Args:
            pieces: 譜庫的每一首
            taken: 已經在這場的
        """
        self._pieces, self._taken = pieces, taken
        self._picked.clear()
        self.words.clear()
        self._write()
        self.rows.scrollToTop()
        self.words.setFocus()

    def show_pieces(self, pieces: Sequence[PieceEntry], taken: FrozenSet[Pick]):
        """譜庫或曲目單改了：勾好的照舊，已經不在譜庫、已經排進這場的不算"""
        if (pieces, taken) == (self._pieces, self._taken) and self.rows.count():
            return
        self._pieces, self._taken = pieces, taken
        self._picked &= {pick for piece in pieces for pick in _picks_of(piece)} - taken
        self._write()

    def _write(self):
        """照打的字重寫每一列；已經整首都在這場的排到最後"""
        found = PieceSearch(self._pieces).found(self.words.text().strip())
        self._best = PickKey(found[0].piece.id, found[0].movement.id) if found and found[0].movement else None
        pieces: Dict[str, PieceEntry] = {each.piece.id: each.piece for each in found}
        order = sorted(pieces.values(), key=lambda piece: all(pick in self._taken for pick in _picks_of(piece)))
        lines = []
        for piece in order:
            free = [pick for pick in _picks_of(piece) if pick not in self._taken]
            ticked = [pick for pick in free if pick in self._picked]
            state = None if ticked and len(ticked) < len(free) else bool(ticked)
            whole = _Row(piece, None, state, not free)
            lines.append(Line(PickKey(piece.id, is_suite=bool(piece.movements)), whole, whole.spoken))
            for movement in piece.movements:
                pick = Pick(piece.id, movement.id)
                each = _Row(piece, movement, pick in self._picked, pick in self._taken)
                lines.append(Line(PickKey(piece.id, movement.id), each, each.spoken))
        self.rows.fill(lines)
        self._none.set_words(phrase("library.none_found") if self._pieces else phrase("window.catalog.empty"))
        self._none.setVisible(not lines)
        count = len(self._picked)
        self.accept.set_words(phrase("concerts.pick.accept.count", count=count) if count else phrase("concerts.pick.accept"))
        self.accept.setEnabled(bool(count))

    def _best_row(self) -> int:
        """按 Enter 勾第幾列：靠樂章名稱找到的是那個樂章，其他的是最上面那一列"""
        return max(0, next((row for row in range(self.rows.count()) if self.rows.line(row).key == self._best), 0))

    def _toggle(self, key: PickKey):
        """勾或不勾一列；勾的是有樂章的那一首時，全部的樂章一起，只勾了一部分時是全勾"""
        piece = next((piece for piece in self._pieces if piece.id == key.piece_id), None)
        if piece is None:
            return
        picks = {Pick(key.piece_id, key.movement_id)} if not key.is_suite else set(_picks_of(piece))
        picks -= self._taken
        self._picked = self._picked - picks if picks <= self._picked else self._picked | picks
        self._write()

    def _add(self):
        """按了「加入」：依曲目清單的先後，同一首依樂章的先後"""
        order = [pick for found in PieceSearch(self._pieces).found() for pick in _picks_of(found.piece)]
        picks = [pick for pick in dict.fromkeys(order) if pick in self._picked]
        if picks:
            self.accepted.emit(picks)


def _picks_of(piece: PieceEntry) -> List[Pick]:
    """一首挑得到的：每個樂章，沒有分樂章的是整首"""
    return [Pick(piece.id, movement.id) for movement in piece.movements] or [Pick(piece.id)]
