# -*- coding: utf-8 -*-
"""
登入 Google 的過程：開瀏覽器等人按、中途取消、沒登入成時說原因，與登出

設定、最左欄的狀態、「換一個譜庫」與上方的提示都從這裡登入，同一時間只有一次。等待中與登入好了各頁以 changed 重寫，
登入好了接著做什麼由主視窗聽 done。
"""
from typing import Any, Callable, Optional
from PySide6.QtCore import QObject, Signal
from core.constants import CLOSE_WAIT_SECONDS
from core.locale import Phrase, phrase
from services.catalogs import Catalogs
from services.google_auth_service import LoginFailed, LoginFailure, LoginReason
from ui.app.messages import Notice
from ui.background_task import BackgroundTask

# 上方提示的鍵：沒登入成的原因、這台電腦記不住登入
_FAILED = "google.failed"
_NOT_KEPT = "google.not_kept"


class SignIn(QObject):
    """登入與登出"""

    changed = Signal()  # 開始等、不等了，或登出了
    done = Signal()     # 登入好了

    def __init__(self, catalogs: Catalogs, set_notice: Callable[[str, Optional[Notice]], Any], parent: QObject):
        """
        Args:
            catalogs: 這台電腦上的譜庫
            set_notice: 主視窗的 set_notice
            parent: 主視窗
        """
        super().__init__(parent)
        self._catalogs, self._set_notice = catalogs, set_notice
        self._task: Optional[BackgroundTask] = None
        self.waiting = False  # 等人在瀏覽器登入

    def start(self):
        """開瀏覽器登入；已經在等的時候不再開一個"""
        if self._task is None:
            self.waiting = True
            self._set_notice(_FAILED, None)
            self._run(self._catalogs.sign_in, self._signed_in)

    def cancel(self):
        """不等了"""
        self._catalogs.cancel_sign_in()

    def sign_out(self):
        """登出；譜庫在這台電腦上的照樣能用"""
        if self._task is None:
            self._run(self._catalogs.sign_out, lambda _nothing: None)

    def stop(self):
        """視窗關了：不等瀏覽器"""
        if self._task is not None:
            self._catalogs.cancel_sign_in()
            self._task.wait(CLOSE_WAIT_SECONDS)
            self._task.abandon()

    def _run(self, work: Callable[[], Any], done: Callable[[Any], Any]):
        """在背景做一件，做完回到主執行緒"""
        task = self._task = BackgroundTask(lambda _should_cancel, _report: work(), self)

        def settle():
            """做完了，不管成不成"""
            self._task, self.waiting = None, False
            task.deleteLater()
            self.changed.emit()

        def finished(result: Any):
            """做成了"""
            settle()
            done(result)

        def failed(_message: str):
            """沒做成；人自己取消的不說"""
            settle()
            if not (isinstance(task.error, LoginFailed) and task.error.failure is LoginFailure.CANCELLED):
                self._set_notice(_FAILED, Notice(_why(task.error), ((phrase("google.sign_in_again"), self.start),), urgent=True))
        task.finished.connect(finished)
        task.failed.connect(failed)
        task.start()
        self.changed.emit()

    def _signed_in(self, reason: Optional[LoginReason]):
        """登入好了；這台電腦記不住時說一聲"""
        self._set_notice(_NOT_KEPT, Notice(phrase("google.not_kept")) if reason else None)
        self.done.emit()


def _why(error: Exception) -> Phrase:
    """沒登入成的原因"""
    failure = error.failure if isinstance(error, LoginFailed) else LoginFailure.FAILED
    return {
        LoginFailure.CLIENT_MISSING: phrase("google.failed.client_missing"),
        LoginFailure.BROWSER_NOT_OPENED: phrase("google.failed.browser"),
        LoginFailure.TIMED_OUT: phrase("google.failed.timed_out"),
        LoginFailure.DENIED: phrase("google.failed.denied"),
        LoginFailure.SCOPES_MISSING: phrase("google.failed.scopes"),
    }.get(failure, phrase("google.failed.other", error=str(error)))
