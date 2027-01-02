# -*- coding: utf-8 -*-
"""
挑另一首：打開那一頁，按下去照看到的做，做完打開該看的那一首

「更多」與樂器表的選單裡的「移到別首…」，樂器表空的時候的「從別首複製」都從這裡打開 ui/app/other_piece_page.py。那一頁跟切譜一樣佔滿，
離開時回到樂器表與看譜。

使用範例：
    desk = OtherPieceDesk(core, window, editor, page.show_place, page.leave_other_piece)
    stack.addWidget(desk.page)
    desk.open_move(piece, voice)
"""
from typing import TYPE_CHECKING, Any, Callable, Union

from PySide6.QtCore import QObject

from core.catalog_view import PieceView, SheetPlace, VoiceEntry
from core.locale import phrase, written
from services.catalog_core import CatalogCore
from services.score_actions import NotAsShown, ScoreNotHere
from ui.app.other_piece_page import Copying, Moving, OtherPiecePage, place_words
from ui.app.sheet_editor import SheetEditor
from ui.app.voice_rows import voice_words

if TYPE_CHECKING:
    from ui.app.window import AppWindow


class OtherPieceDesk(QObject):
    """挑另一首來做的兩件事"""

    def __init__(
        self, core: CatalogCore, window: "AppWindow", editor: SheetEditor, open_place: Callable[[SheetPlace, str], Any],
        leave: Callable[[], Any],
    ):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；要跟人說的話經它的 say
            editor: 改樂器表的；寫不進這台電腦時由它說
            open_place: 離開這一頁，打開一處並選到一列（分譜的編號；空字串是總譜）
            leave: 離開這一頁，回到原本打開的那一首
        """
        super().__init__(window)
        self._core, self._window, self._editor, self._open_place, self._leave = core, window, editor, open_place, leave
        self.page = OtherPiecePage(core, window.say)
        self.page.accepted.connect(self._do)
        self.page.cancelled.connect(leave)

    # --- 有沒有得挑 ---

    def can_move(self, piece: PieceView) -> bool:
        """譜庫裡還有別處可以移去"""
        return any(place.place != piece.place for entry in self._core.view.pieces for place in entry.places)

    def can_copy(self, piece: PieceView) -> bool:
        """別處有樂器表可以抄"""
        return any(place.voices and place.place != piece.place for entry in self._core.view.pieces for place in entry.places)

    # --- 做 ---

    def _do(self, order: Union[Moving, Copying]):
        """按了右上那一顆；剛剛在別處改過的不做，那一頁重寫好讓人再看一次"""
        try:
            self._editor.do(
                lambda: self._move(order) if isinstance(order, Moving) else self._copy(order), gone="pick.changed",
            )
        except NotAsShown:
            self._window.say(phrase("pick.changed"))
        except ScoreNotHere as error:
            self._window.say(phrase("pick.move.not_here", name=self._name_of(order.source, str(error))))

    def _move(self, order: Moving):
        """移過去，打開那首，選到移過去的第一份"""
        moved = self._core.move_scores(*order)
        self._open_place(order.target, moved[order.shown.moves[0].part_id])
        words = phrase("pick.move.done", count=len(order.shown.moves), title=place_words(order.shown.target))
        self._window.say(words, undoable=True)

    def _copy(self, order: Copying):
        """放上抄來的樂器表，回到這一首"""
        count = self._core.copy_sheet(*order)
        self._leave()
        self._window.say(phrase("library.preset.used", count=count), undoable=True)

    def _name_of(self, place: SheetPlace, part_id: str) -> str:
        """一處的一列叫什麼；剛剛不在了時是空字串"""
        piece = self._core.view.at(place)
        rows = (piece.score, *piece.combined, *piece.voices) if piece is not None else ()
        found: VoiceEntry = next((row for row in rows if row.part_id == part_id), None)
        return written(voice_words(found)) if found is not None else ""
