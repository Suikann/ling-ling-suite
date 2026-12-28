# -*- coding: utf-8 -*-
"""
譜庫那一頁的「別台電腦也加了同一首」與沒登入時整理的跟譜庫同名的：在上方提示、打開選哪一種的那一頁（ui/app/twin_page.py）、照選的放好

規則在 core/catalog_twins.py。人按了「先不理」就不再提示，從最左欄的狀態那一塊回得來（ui/app/status_panel.py）。沒登入時整理的要連同
譜檔放進來，在背景做；放好一首接著問下一首。
"""
from typing import Any, Callable, TYPE_CHECKING, Tuple
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QStackedWidget, QWidget
from core.catalog_import import PieceExists, Placed
from core.catalog_namesakes import Choice, Way
from core.catalog_twins import Twin, Undecided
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
        failed: Callable[[Exception], Any], work: Callable[[Callable, Callable, Callable], bool],
    ):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；提示經它的 set_notice
            open_piece: 打開一首（曲目，樂章，版本）；曲目是空字串時只到這一頁來。離不開現在那一頁時回傳 False
            leave: 離開選哪一種的那一頁，回到打開的那一首
            failed: 寫不進去時說原因
            work: 在背景做一件事（做什麼，做成了，沒做成）；正在做別的時回傳 False
        """
        super().__init__(window)
        self._core, self._window, self._open_piece, self._leave, self._failed = core, window, open_piece, leave, failed
        self._work = work
        self._told: Tuple[str, int] = ("", 0)  # 上方提示說的是哪一首，與沒登入時整理的有幾首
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
        """在上方說有同名的要選，正在選的時候不說；說的還是同樣的時不動它，人先不理的不再提"""
        twins = () if self.is_open else self._core.twins
        first, arriving = next(iter(twins), None), sum(each.is_arriving for each in twins)
        told = (first.piece_id, arriving if first.is_arriving else 0) if first else ("", 0)
        if told == self._told:
            return
        is_same, self._told = told[0] == self._told[0], told
        if first is None:
            self._window.set_notice(_TOLD, None)
            return
        key = "twin.notice" if not first.is_arriving else "twin.arriving.notice.several" if arriving > 1 else "twin.arriving.notice"
        words = phrase(key, title=first.title, count=arriving)
        if is_same:
            self._window.retell(_TOLD, words)
            return
        self._window.set_notice(_TOLD, None)
        self._window.set_notice(_TOLD, Notice(words, ((phrase("twin.look"), lambda: self.open(first.piece_id)),), urgent=True))

    def open(self, piece_id: str = ""):
        """打開來選；已經不必問時收走提示

        Args:
            piece_id: 自己的哪一首；省略時、或那一首已經不必問時是第一首要選的
        """
        twins = self._core.twins
        twin = next((each for each in twins if each.piece_id == piece_id), None) or next(iter(twins), None)
        if twin is not None and self._open_piece(self._beside(twin), "", ""):
            self._stack.setCurrentWidget(self._place)
            self.page.show_twin(twin)
        self.tell()

    def _beside(self, twin: Twin) -> str:
        """選的時候清單上亮哪一首：自己的那一首；還沒放進來的是譜庫裡同名的，不只一首時不換"""
        if not twin.is_arriving:
            return twin.piece_id
        same = self._core.twin_question(twin, Choice(), twin.composer, twin.arranger).pieces
        return same[0].piece.id if len(same) == 1 else ""

    def stop(self):
        """換成別的譜庫了：收走提示"""
        self._window.set_notice(_TOLD, None)

    def _cancel(self):
        """按了「取消」：提示回到上方，之後再選"""
        self._leave()
        self.tell()

    def _settle(self, settled: Settled):
        """按了「好」：照選的放好，打開放好的那一首；沒登入時整理的還有要選的就接著問"""
        twin, answer, said, picks, others = settled

        def settle() -> Tuple[Placed, int]:
            """放好；連同做完時改過幾次，之後又改了別的才認得出來"""
            return self._core.settle_twin(twin.piece_id, answer, said.composer, said.arranger, picks, others), self._core.turns

        def done(result: Tuple[Placed, int]):
            """放好了"""
            self.page.set_busy(False)
            self._go_on(result[0])
            words = phrase("twin.done.namesake", title=twin.title) if answer.way is Way.NAMESAKE else phrase("twin.done")
            self._window.say(words, undoable=self._core.turns == result[1])
        if not twin.is_arriving:
            try:
                done(settle())
            except (PieceExists, NotThere, Undecided, CatalogReadOnly, OSError) as error:
                self._not_settled(twin, error)
            return
        self.page.set_busy(True)
        if not self._work(settle, done, lambda error: self._not_settled(twin, error)):
            self.page.set_busy(False)
            self._window.say(phrase("twin.busy"))

    def _go_on(self, placed: Placed):
        """放好了：接著問下一首沒登入時整理的，沒有了就打開放好的；人已經去別頁時不拉回來"""
        following = next((each for each in self._core.twins if each.is_arriving), None)
        if following is not None and self.page.isVisible():
            self.open(following.piece_id)
        elif self.page.isVisible():
            self._open_piece(placed.piece_id, next(iter(placed.movement_ids), ""), placed.edition_id)
            self._leave()
        elif self.is_open:
            self._leave()
        self.tell()

    def _not_settled(self, twin: Twin, error: Exception):
        """沒放成：按下去之前別處又改了的再問一次，寫不進去、讀不到的說原因"""
        self.page.set_busy(False)
        if not isinstance(error, (PieceExists, NotThere, Undecided)):
            self._failed(error)
            return
        self._window.say(phrase("import.changed", title=twin.title))
        if not self.page.refresh():
            self._cancel()
