# -*- coding: utf-8 -*-
"""
覆寫 Qt 方法的函式多拿著很多份參照：畫面的程式出了錯，不會變成整個程式當掉（PySide6 的錯）

PySide6 從 6.10 起（到 6.12.1 都還沒修）：我們自己呼叫 Qt（例如 show、hide）時，Qt 叫到的一個覆寫丟了例外，同一次呼叫接著叫到
另一個元件的覆寫，那個函式的參照就被多扣一次（libshiboken 的 Sbk_GetPyOverride 還了它沒有拿的參照）。扣到 0 就釋放了，類別卻還指著它，
之後再建同一種元件時當掉。那個例外也不見了，不會印出來。

丟例外的是要修的錯，測試裡有就算失敗（tests/stray_errors.py）；這裡只讓漏掉的不至於帶走整個程式。用到才載入的舊對話框不在裡面，跟著
舊視窗一起拿掉。不改用沒有這個錯的 6.9：它不能在 Python 3.14 以上用，選單與系統深淺色也跟現在不一樣。

使用範例：
    from ui.app.window import AppWindow
    keep_overrides()    # 元件的類別都載入了，還沒建任何一個
    window = AppWindow(preferences, catalogs)
"""
import ctypes
from types import FunctionType
from typing import Iterator, Set, Type

from shiboken6 import Shiboken

# 每個覆寫多拿幾份：一次那種例外扣掉一份
_SPARE = 100

_kept: Set[FunctionType] = set()
_take = ctypes.pythonapi.Py_IncRef
_take.argtypes, _take.restype = [ctypes.py_object], None


def keep_overrides() -> None:
    """替現在載入的每個元件類別，覆寫 Qt 方法的函式各多拿 _SPARE 份參照，不還；拿過的不再拿"""
    for override in {*_overrides()} - _kept:
        _kept.add(override)
        for _time in range(_SPARE):
            _take(override)


def _overrides() -> Iterator[FunctionType]:
    """我們的類別裡，跟 Qt 的方法同名的函式"""
    for kind in {*_kinds_of(Shiboken.Object)}:
        if _is_qt(kind):
            continue
        qt = [above for above in kind.__mro__ if _is_qt(above)]
        for name, value in vars(kind).items():
            if isinstance(value, FunctionType) and not name.startswith("__") and any(name in vars(above) for above in qt):
                yield value


def _kinds_of(top: Type) -> Iterator[Type]:
    """底下的每一種類別"""
    for kind in type.__subclasses__(top):
        yield kind
        yield from _kinds_of(kind)


def _is_qt(kind: Type) -> bool:
    """PySide6 自己的類別"""
    return str(kind.__module__).partition(".")[0] in ("PySide6", "shiboken6")
