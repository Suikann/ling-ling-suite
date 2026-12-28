# -*- coding: utf-8 -*-
"""
沒有人接住的例外：收集起來，算那個測試失敗

Qt 的 slot 與事件處理、背景執行緒、__del__ 裡丟的例外傳不到測試，Python 只印出來，測試照樣通過。StrayErrors 接住 Python
印它們的三個地方（sys.excepthook、threading.excepthook、sys.unraisablehook），照常印，另外記下來；tests/conftest.py
在每個測試的準備、進行與收尾之後看有沒有，有就算它失敗。故意丟的，由那個測試自己換掉 hook 收下，並寫出為什麼。

覆寫 Qt 方法的函式丟的，PySide6 有時候連印都不印，還會讓程式之後當掉（ui/kept_overrides.py）：在它因為例外離開的那一刻就看
（sys.monitoring），不管有沒有印。
"""
import os
import sys
import threading
import traceback
from typing import List
from weakref import WeakKeyDictionary

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_OWN = (os.path.join("tests", "conftest.py"), os.path.join("tests", "stray_errors.py"))
# sys.monitoring 給工具用的位置：0、1、2、5 分別留給除錯、涵蓋率、剖析與最佳化
_WATCHER = 3


class StrayErrors:
    """沒有人接住的例外，一個一個記成看得出是哪裡丟的文字"""

    def __init__(self):
        """還沒開始看"""
        self._told: List[str] = []
        self._hooks = ()
        self._left_by: WeakKeyDictionary = WeakKeyDictionary()  # 測試做完還在跑的背景執行緒 → 哪個測試留下的

    def watch(self) -> None:
        """開始看"""
        self._hooks = sys.excepthook, threading.excepthook, sys.unraisablehook
        sys.excepthook, threading.excepthook, sys.unraisablehook = self._in_slot, self._in_thread, self._ignored
        sys.monitoring.use_tool_id(_WATCHER, "stray errors")
        sys.monitoring.register_callback(_WATCHER, sys.monitoring.events.PY_UNWIND, self._left)
        sys.monitoring.set_events(_WATCHER, sys.monitoring.events.PY_UNWIND)

    def stop(self) -> None:
        """不看了，還原成原本的"""
        sys.excepthook, threading.excepthook, sys.unraisablehook = self._hooks
        sys.monitoring.free_tool_id(_WATCHER)

    def take(self) -> str:
        """到現在為止有哪些，交出去就不再記著；沒有時是空字串"""
        told = []
        while self._told:  # 背景執行緒可能正在記：一個一個拿，不漏掉
            told.append(self._told.pop(0))
        return "\n".join(told)

    def leave(self, test: str) -> None:
        """一個測試做完了：還在跑的背景執行緒是它留下的，之後丟了例外才說得出來

        Args:
            test: 哪個測試
        """
        for thread in threading.enumerate():
            self._left_by.setdefault(thread, test)

    def _in_slot(self, kind, error, trace):
        """slot 或事件處理裡丟的：連同是哪一行觸發的"""
        sys.__excepthook__(kind, error, trace)
        self._tell("slot 或事件處理裡", kind, error, trace, _callers())

    def _left(self, code, _offset, error):
        """一個函式因為例外離開了；是覆寫 Qt 方法的就記下來"""
        if _is_override(code):
            self._tell(f"覆寫的 {code.co_qualname} 裡", type(error), error, error.__traceback__, _callers())

    def _in_thread(self, ended):
        """背景執行緒裡丟的；SystemExit 是執行緒自己停下來，Python 也不印"""
        threading.__excepthook__(ended)
        if ended.exc_type is not SystemExit:
            test = self._left_by.get(ended.thread) if ended.thread else None
            self._tell(f"{test} 留下的背景執行緒裡" if test else "背景執行緒裡", ended.exc_type, ended.exc_value, ended.exc_traceback)

    def _ignored(self, ignored):
        """Python 只能略過的，例如 __del__ 裡丟的"""
        sys.__unraisablehook__(ignored)
        self._tell(f"{ignored.err_msg or '收走'} {ignored.object!r} 時", ignored.exc_type, ignored.exc_value, ignored.exc_traceback)

    def _tell(self, where: str, kind, error, trace, callers: str = ""):
        """記成文字：不留著例外，它的 traceback 會讓畫面與執行緒收不掉"""
        self._told.append(f"{where}丟的例外沒有人接住：\n{callers}{''.join(traceback.format_exception(kind, error, trace))}")


def _is_override(code) -> bool:
    """正要離開的這個函式是元件的方法，跟 Qt 的同名；由它的回呼呼叫"""
    qt = sys.modules.get("PySide6.QtCore")
    if qt is None or not code.co_argcount or code.co_name.startswith("__"):
        return False
    owner = sys._getframe(2).f_locals.get(code.co_varnames[0])
    return isinstance(owner, qt.QObject) and any(
        code.co_name in vars(kind) for kind in type(owner).__mro__ if str(kind.__module__).startswith("PySide6.")
    )


def _callers() -> str:
    """現在是從這個 repo 的哪幾行一路呼叫過來的"""
    return "".join(traceback.format_list([
        frame for frame in traceback.extract_stack()
        if frame.filename.startswith(_ROOT) and not frame.filename.endswith(_OWN)
    ]))
