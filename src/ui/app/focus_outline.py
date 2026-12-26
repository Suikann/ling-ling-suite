# -*- coding: utf-8 -*-
"""
鍵盤外框：用鍵盤移動時，焦點在哪裡就在哪裡畫外框；用滑鼠時不畫。按 Tab 與上下鍵都是用鍵盤移動

只看 Qt 給的焦點原因（QFocusEvent.reason）不夠：滑鼠按了之後那顆按鈕消失，Qt 把焦點推給下一個，原因一樣寫 Tab；
選單關掉後焦點回來，原因寫的是選單。所以記住人最近一次是按這些鍵還是按滑鼠。

元件的 tabbed 屬性是 true 時，樣式表（ui/app/look.py）畫外框。主視窗打開時建一個，關閉時 stop。
"""
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QWidget


class FocusOutline(QObject):
    """替一個視窗裡的元件畫鍵盤外框"""

    def __init__(self, window: QWidget):
        """
        Args:
            window: 主視窗；管它裡面的元件，連同從它打開的小面板
        """
        super().__init__(window)
        self._window = window
        self._by_keyboard = False
        QApplication.instance().installEventFilter(self)

    def stop(self):
        """不再管；視窗關閉時呼叫"""
        QApplication.instance().removeEventFilter(self)

    def eventFilter(self, target: QObject, event: QEvent) -> bool:
        """記住最近一次是按鍵盤還是按滑鼠，焦點移動時照它畫或不畫；不攔下任何事件"""
        kind = event.type()
        if kind == QEvent.MouseButtonPress:
            self._by_keyboard = False
            self._show(QApplication.focusWidget(), False)
        elif kind == QEvent.KeyPress and event.key() in (Qt.Key_Tab, Qt.Key_Backtab):
            self._by_keyboard = True
        elif kind == QEvent.KeyPress and event.key() in (Qt.Key_Up, Qt.Key_Down):
            self._by_keyboard = True
            self._show(QApplication.focusWidget(), True)
        elif kind in (QEvent.FocusIn, QEvent.FocusOut):
            self._show(target, self._by_keyboard and kind == QEvent.FocusIn)
        return False

    def _show(self, target: QObject, shown: bool):
        """在這個元件畫上或拿掉外框"""
        if not isinstance(target, QWidget) or not self._has(target):
            return
        if bool(target.property("tabbed")) != shown:
            target.setProperty("tabbed", shown)
            target.style().unpolish(target)
            target.style().polish(target)

    def _has(self, widget: QWidget) -> bool:
        """是不是這個視窗的：在它裡面，或在從它打開的小面板裡（自己一個視窗，isAncestorOf 不算）"""
        while widget is not None and widget is not self._window:
            widget = widget.parentWidget()
        return widget is not None
