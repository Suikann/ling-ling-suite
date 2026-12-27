# -*- coding: utf-8 -*-
"""
譜庫那一頁的「別台電腦也加了同一首」：在上方提示、打開選哪一種的那一頁（ui/app/twin_page.py）、照選的放好

規則在 core/catalog_twins.py。人按了「先不理」就不再提示，從最左欄的狀態那一塊回得來（ui/app/status_panel.py）。
"""
from typing import Any, Callable, TYPE_CHECKING
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QStackedWidget, QWidget
from core.catalog_import import PieceExists
from core.catalog_namesakes import Way
from core.catalog_twins import Undecided
from core.locale import phrase
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore, CatalogReadOnly
from ui.app.messages import Notice
from ui.app.twin_page import Settled, TwinPage

if TYPE_CHECKING:
    from ui.app.window import AppWindow

_TOLD = "library.twin"


class TwinDesk(QObject):
    """別台也加了同一首的"""

    def __init__(
        self, core: CatalogCore, window: "AppWindow", open_piece: Callable[[str, str, str], bool], leave: Callable[[], Any],
        failed: Callable[[Exception], Any],
    ):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；提示經它的 set_notice
            open_piece: 打開一首（曲目，樂章，版本）；離不開現在那一頁時回傳 False
            leave: 離開選哪一種的那一頁，回到打開的那一首
            failed: 寫不進去時說原因
        """
        super().__init__(window)
        self._core, self._window, self._open_piece, self._leave, self._failed = core, window, open_piece, leave, failed
        self._told = ""  # 上方提示說的是哪一首
        self.page = TwinPage(core)
        self.page.accepted.connect(self._settle)
        self.page.cancelled.connect(self._cancel)
        self.page.told.connect(window.say)
        self._place: QWidget = self.page
        self._stack: QStackedWidget = QStackedWidget()

    def put_in(self, stack: QStackedWidget, place: QWidget) -> None:
        """這一頁放在哪裡

        Args:
            stack: 右邊那一疊
            place: 包著這一頁的那一格，已經在 stack 裡
        """
        self._stack, self._place = stack, place

    @property
    def is_open(self) -> bool:
        """右邊是選哪一種的那一頁"""
        return self._stack.currentWidget() is self._place

    def refresh(self) -> bool:
        """譜庫改了：正在選的重新看要問什麼

        Returns:
            正在選，而且還要選
        """
        return self.is_open and self.page.refresh()

    def tell(self):
        """在上方說有兩首同名的，正在選的時候不說；說的還是同一首時不動它，人先不理的不再提"""
        twin = None if self.is_open else next(iter(self._core.twins), None)
        piece_id = twin.piece_id if twin else ""
        if piece_id != self._told:
            self._told = piece_id
            self._window.set_notice(_TOLD, None)
            if twin is not None:
                self._window.set_notice(_TOLD, Notice(
                    phrase("twin.notice", title=twin.title), ((phrase("twin.look"), lambda: self.open(piece_id)),), urgent=True,
                ))

    def open(self, piece_id: str = ""):
        """打開來選；已經不必問時收走提示

        Args:
            piece_id: 自己的哪一首；省略時是第一首要選的
        """
        twin = next((each for each in self._core.twins if piece_id in ("", each.piece_id)), None)
        if twin is not None and self._open_piece(twin.piece_id, "", ""):
            self._stack.setCurrentWidget(self._place)
            self.page.show_twin(twin)
        self.tell()

    def stop(self):
        """換成別的譜庫了：收走提示"""
        self._window.set_notice(_TOLD, None)

    def _cancel(self):
        """按了「取消」：提示回到上方，之後再選"""
        self._leave()
        self.tell()

    def _settle(self, settled: Settled):
        """按了「好」：照選的放好，打開放好的那一首"""
        twin, answer, said, picks = settled
        try:
            placed = self._core.settle_twin(twin.piece_id, answer, said.composer, said.arranger, picks)
        except (PieceExists, NotThere, Undecided):  # 按下去之前別處又改了
            self._window.say(phrase("import.changed", title=twin.title))
            if not self.page.refresh():
                self._cancel()
            return
        except (CatalogReadOnly, OSError) as error:
            self._failed(error)
            return
        self._open_piece(placed.piece_id, next(iter(placed.movement_ids), ""), placed.edition_id)
        self._leave()
        is_namesake = answer.way is Way.NAMESAKE
        self._window.say(phrase("twin.done.namesake", title=twin.title) if is_namesake else phrase("twin.done"), undoable=True)
