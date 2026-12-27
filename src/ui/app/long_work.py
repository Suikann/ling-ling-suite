# -*- coding: utf-8 -*-
"""
會久一點的事（讀檔、匯入）在背後做的時候：上方說做到第幾份、可以取消，換到別頁也看得到；做完時知道人有沒有去做別的

很快就做完的不提示。人這段時間按過鍵盤或滑鼠，做完就不換頁、不搶走游標（was_busy）：打到一半的字會進了別的欄位。

使用範例：
    work = LongWork(lambda watch: core.read_batches(paths, watch), window, "import.reading.at", page)
    work.finished.connect(lambda found: …)
    work.start()
"""
from typing import Any, Callable, TYPE_CHECKING
from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication
from core.locale import phrase
from services.watch import Progress, Watch
from ui.app.messages import Notice
from ui.background_task import BackgroundTask

if TYPE_CHECKING:
    from ui.app.window import AppWindow

# 上方提示的鍵；做多久（毫秒）才提示
_KEY, _SLOW = "import.working", 500


class LongWork(BackgroundTask):
    """在背後做、說得出做到第幾份、可以取消的一件事"""

    def __init__(self, work: Callable[[Watch], Any], window: "AppWindow", words: str, parent: QObject):
        """
        Args:
            work: 要做的事
            window: 主視窗；提示經它的 set_notice
            words: 提示的字串鍵，帶 done、total；空字串是停不下來的，不提示
            parent: 父物件
        """
        super().__init__(lambda should_stop, report: work(Watch(should_stop, report)), parent)
        self.was_busy = False
        self._window, self._text, self._progress, self._is_told = window, words, Progress(0, 0), False
        self._slow = QTimer(self, singleShot=True, interval=_SLOW)
        self._slow.timeout.connect(self._tell)
        self.progressed.connect(self._go_on)

    def start(self) -> None:
        """開始做，也開始看人有沒有做別的"""
        QApplication.instance().installEventFilter(self)
        if self._text:
            self._slow.start()
        super().start()

    def end(self) -> None:
        """做完了（或放著不管了）：收走提示，不再看人做什麼"""
        QApplication.instance().removeEventFilter(self)
        self._slow.stop()
        self._window.set_notice(_KEY, None)

    def abandon(self) -> None:
        """視窗關了，同 BackgroundTask.abandon"""
        QApplication.instance().removeEventFilter(self)
        self._slow.stop()
        super().abandon()

    def eventFilter(self, _watched: QObject, event: QEvent) -> bool:
        """人按了鍵盤或滑鼠，或用輸入法打了字；只看，不攔"""
        if event.type() in (QEvent.KeyPress, QEvent.InputMethod, QEvent.MouseButtonPress):
            self.was_busy = True
        return False

    def _go_on(self, progress: Progress):
        """又做了一份；提示只換字，按到一半的「取消」還在原地"""
        self._progress = progress
        if self._is_told:
            self._window.retell(_KEY, self._words)

    @property
    def _words(self):
        """現在做到哪裡"""
        done, total, is_unpacking = self._progress.done, self._progress.total, self._progress.is_unpacking
        return phrase("import.unpacking.at" if is_unpacking else self._text, done=done, total=total) if total else phrase("import.working")

    def _tell(self):
        """做了一會兒還沒好：在上方說"""
        self._is_told = True
        self._window.set_notice(_KEY, Notice(self._words, ((phrase("import.stop"), self.cancel),)))
