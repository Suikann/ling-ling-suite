# -*- coding: utf-8 -*-
"""
登入華夏的過程：開瀏覽器以 Discord 登入、中途取消、沒登入成時說原因，與登出

設定與發譜頁都從這裡登入，同一時間只有一次。沒登入成的原因（不是幹部、沒連結 Discord）要做的事比一行長，不放上方的提示，由從哪裡
登入的那一頁寫出來（why）；等待中、登入好了、沒登入成都以 changed 通知。
"""
from typing import Any, Callable, Optional
from PySide6.QtCore import QObject, Signal
from core.constants import CLOSE_WAIT_SECONDS
from services.huaxia_account import HuaXiaAccount
from ui.app.huaxia_words import login_words
from ui.app.parts import Words
from ui.background_task import BackgroundTask


class HuaXiaSignIn(QObject):
    """登入與登出華夏"""

    changed = Signal()  # 開始等、不等了、沒登入成，或登出了
    done = Signal()     # 登入好了

    def __init__(self, account: HuaXiaAccount, parent: QObject):
        """
        Args:
            account: 華夏帳號
            parent: 主視窗
        """
        super().__init__(parent)
        self.account = account
        self._task: Optional[BackgroundTask] = None
        self._then: Callable[[], Any] = lambda: None  # 這一次登入好了接著做什麼
        self.waiting = False   # 等人在瀏覽器登入
        self.why: Words = ""   # 上次沒登入成的原因；沒事時為空字串

    def start(self, then: Callable[[], Any] = lambda: None):
        """開瀏覽器登入；已經在等的時候不再開一個

        Args:
            then: 這一次登入好了接著做什麼；沒登入成、不等了就不做，之後再登入也不做
        """
        self._then = then
        if self._task is None:
            self.waiting, self.why = True, ""
            self._run(self.account.sign_in, self._go_on)

    def cancel(self):
        """不等了"""
        self.account.cancel()

    def sign_out(self):
        """登出；發好的譜不受影響"""
        if self._task is None:
            self.why = ""
            self._run(self.account.sign_out, lambda: None)

    def stop(self):
        """視窗關了：不等瀏覽器"""
        if self._task is not None:
            self.account.cancel()
            self._task.wait(CLOSE_WAIT_SECONDS)
            self._task.abandon()

    def _go_on(self):
        """登入好了：先讓開著的頁跟上，再做這一次接著要做的"""
        then, self._then = self._then, lambda: None
        self.done.emit()
        then()

    def _run(self, work: Callable[[], Any], done: Callable[[], Any]):
        """在背景做一件，做完回到主執行緒"""
        task = self._task = BackgroundTask(lambda _should_cancel, _report: work(), self)

        def settle(why: Words):
            """做完了，不管成不成"""
            self._task, self.waiting, self.why = None, False, why
            task.deleteLater()
            self.changed.emit()

        def finished(_result: Any):
            """做成了"""
            settle("")
            done()

        def failed(_message: str):
            """沒做成"""
            self._then = lambda: None
            settle(login_words(task.error))
        task.finished.connect(finished)
        task.failed.connect(failed)
        task.start()
        self.changed.emit()
