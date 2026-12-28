# -*- coding: utf-8 -*-
"""
曲名下面的兩個選單：換樂章、換版本，寫著各缺幾份；只有一個的不出現，都沒有時整排不佔位置
"""
from typing import Optional, Union

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QWidget

from core.catalog_view import EditionEntry, MovementEntry, PieceView
from core.locale import phrase
from core.movement_names import movement_title
from ui.app import look
from ui.app.parts import Choice, Words, beside


class PlaceMenus(QWidget):
    """換樂章與版本；放在曲名下面"""

    chosen = Signal(str, str)  # 人選了另一個：樂章（整首是空字串）、版本

    def __init__(self):
        """還沒有打開哪一首時不出現"""
        super().__init__()
        self._piece: Optional[PieceView] = None
        self._movements = Choice(phrase("library.movement"), ((None, ""),), None, shrinks=True)
        self._editions = Choice(phrase("library.edition"), ((None, ""),), None, shrinks=True)
        self._movements.chosen.connect(lambda movement_id: self.chosen.emit(movement_id, self._piece.edition_id))
        self._editions.chosen.connect(lambda edition_id: self.chosen.emit(_movement_of(self._piece), edition_id))
        whole = QHBoxLayout()
        whole.setContentsMargins(look.PAD, look.MENU_GAP, look.PAD, look.GAP)
        whole.setSpacing(look.GAP)
        whole.addWidget(self._movements, 1)
        whole.addWidget(self._editions, 1)
        self.setLayout(whole)
        self.hide()

    def show_piece(self, piece: PieceView):
        """照打開的這一首重寫；選單正開著的等它收起來才換"""
        self._piece = piece
        has_movements, has_editions = len(piece.places) > 1, len(piece.all_editions) > 1
        if has_movements:
            opened = next((each for each in piece.places if each.id == _movement_of(piece)), piece.places[0])
            self._movements.offer(
                [(each.id, _with_missing(place_words(each), each)) for each in piece.places], opened.id, place_words(opened),
            )
        if has_editions:
            edition = next(each for each in piece.all_editions if each.id == piece.edition_id)
            self._editions.offer(
                [(
                    each.id, beside(_with_missing(edition_words(each), each), phrase("loans.closed") if each.not_for_loan else ""),
                ) for each in piece.all_editions], edition.id,
                edition_words(edition),
            )
        self._movements.setVisible(has_movements)
        self._editions.setVisible(has_editions)
        self.setVisible(has_movements or has_editions)


def _movement_of(piece: PieceView) -> str:
    """打開的是哪個樂章；整首是空字串"""
    return piece.movement.id if piece.movement else ""


def place_words(entry: MovementEntry) -> Words:
    """「Ⅰ 杜鵑花開」；整首也有自己的樂器表時那一項寫「整首」"""
    return movement_title("", entry.number, entry.name) or phrase("library.whole" if not entry.id else "library.movement.unnamed")


def edition_words(entry: EditionEntry) -> Words:
    """「社團製譜」"""
    return entry.name or phrase("library.edition.unnamed")


def _with_missing(name: Words, entry: Union[MovementEntry, EditionEntry]) -> Words:
    """選單裡的一項：「Ⅰ 杜鵑花開　缺 1」；收著時只寫名稱，缺幾份在曲名下面"""
    return beside(name, phrase("library.missing", count=entry.missing) if entry.missing else "")
