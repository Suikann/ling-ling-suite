# -*- coding: utf-8 -*-
"""
曲目資訊最下面的「刪除這首」：只有一份時按了就刪；有好幾個樂章或版本時打開選單，分開寫刪的是哪些

使用範例：
    menu = PieceMenu(core, window, SheetEditor(…), sight, lambda: voices.piece)
    info = InfoPage(core, window, editor, menu.button)
"""
from typing import TYPE_CHECKING, Any, Callable, List

from PySide6.QtCore import QObject, QPoint

from core.catalog_view import PieceView
from core.locale import Phrase, phrase
from core.movement_names import movement_title
from core.score_edits import OnHuaXia
from services.catalog_core import CatalogCore
from ui.app import look
from ui.app.parts import MenuEntry, PushButton, open_menu
from ui.app.seen import Seen, Sight
from ui.app.sheet_editor import SheetEditor

if TYPE_CHECKING:
    from ui.app.window import AppWindow


class PieceMenu(QObject):
    """對打開的這一首能做的"""

    def __init__(
        self, core: CatalogCore, window: "AppWindow", editor: SheetEditor, sight: Sight, opened: Callable[[], PieceView],
    ):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；要跟人說的話經它的 say
            editor: 改的時候說原因的，跟樂器表同一個
            sight: 記下人看到的是哪一首
            opened: 現在打開的是哪一首
        """
        super().__init__(editor)
        self._core, self._window, self._editor, self._sight, self._opened = core, window, editor, sight, opened
        self.button = PushButton(phrase("piece.delete"), self._open, icon_name="trash")
        self.button.watch(self._seen)

    def _seen(self) -> Seen:
        """記下現在打開的是哪一首"""
        return self._sight.of_piece(self._opened)

    def _open(self):
        """按了：只有一份時就刪，好幾份時打開選單"""
        entries = self._entries()
        if len(entries) == 1:
            entries[0][1]()
        else:
            open_menu(self.button, QPoint(0, self.button.height() + look.MENU_GAP), entries, self._seen())

    def _entries(self) -> List[MenuEntry]:
        """只有一份時就是「刪除這首」；有好幾個樂章或版本時，先寫只刪掉打開的那一個。一個樂章每個版本都有，刪的是全部，要寫出來"""
        piece = self._opened()
        entries: List[MenuEntry] = []
        if piece.movement is not None:
            name, ways = movement_title("", piece.movement.number, piece.movement.name), ".everywhere" if piece.editions > 1 else ""
            entries.append((phrase(f"piece.delete.only{ways}", name=name), lambda: self._delete(
                self._core.remove_movement, piece.movement.id, phrase(f"piece.deleted{ways}", title=piece.full_title),
            )))
        if piece.editions > 1:
            words = phrase("piece.delete.edition", name=piece.edition) if piece.edition else phrase("piece.delete.edition.unnamed")
            entries.append((words, lambda: self._delete(
                self._core.remove_edition, piece.edition_id, phrase("piece.deleted.edition", title=piece.title, name=piece.edition)
                if piece.edition else phrase("piece.deleted.edition.unnamed", title=piece.title),
            )))
        whole = phrase("piece.delete.whole" if entries else "piece.delete")
        return [*entries, (whole, lambda: self._delete(
            self._core.remove_piece, piece.id, phrase("piece.deleted", title=piece.title),
        ))]

    def _delete(self, remove: Callable[[str], Any], row_id: str, words: Phrase):
        """刪掉；譜還在華夏上的不刪，說是哪一場

        Args:
            remove: 譜庫核心的哪一個操作
            row_id: 刪掉哪一個
            words: 刪好了說什麼
        """
        try:
            self._editor.do(lambda: remove(row_id), lambda _done: self._window.say(words, undoable=True), "thrown.gone")
        except OnHuaXia as error:
            self._window.say(on_huaxia_words(error))


def on_huaxia_words(error: OnHuaXia) -> Phrase:
    """譜還在華夏上、不能刪：是哪一場；沒有名稱也沒有日期的就不說是哪一場。刪的是那一場、曲目單的一首時說先收回"""
    if error.is_program:
        return phrase("concerts.on_huaxia")
    names = [name for name in error.concerts if name]
    return phrase("piece.on_huaxia", concert=names[0]) if names else phrase("piece.on_huaxia.unnamed")
