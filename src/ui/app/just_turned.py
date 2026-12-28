# -*- coding: utf-8 -*-
"""
整頁自己換掉之後，半秒內在視窗裡按了不算：人按的是換之前看到的那一頁（連按兩下的第二下、正要按「停下來」就做完了）

一份清單裡一列一列換內容的由 kept_cards.py 守，算幾秒、哪些算按下都跟它一樣。

使用範例：
    self._turned = JustTurned(self)
    self.go(place)
    self._turned.start()
"""
from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication, QWidget

from ui.app.kept_cards import JUST_CHANGED, PRESS_KEYS, PRESSES


class JustTurned(QObject):
    """剛換過一整頁"""

    def __init__(self, window: QWidget):
        """
        Args:
            window: 主視窗；只管它裡面的，選單與對話框不管
        """
        super().__init__(window)
        self._window = window
        self._timer = QTimer(self, singleShot=True, interval=int(JUST_CHANGED * 1000))
        self._timer.timeout.connect(lambda: QApplication.instance().removeEventFilter(self))

    @property
    def is_on(self) -> bool:
        """現在按了不算"""
        return self._timer.isActive()

    def start(self):
        """剛換了一頁"""
        QApplication.instance().installEventFilter(self)
        self._timer.start()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """按下滑鼠、按了空白鍵或 Enter 的不送過去"""
        kind = event.type()
        is_press = kind in PRESSES or kind == QEvent.KeyPress and event.key() in PRESS_KEYS
        return is_press and isinstance(watched, QWidget) and watched.window() is self._window
