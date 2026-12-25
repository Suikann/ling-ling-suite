# -*- coding: utf-8 -*-
"""
系統的深淺色：現在是哪一種、什麼時候切換，以及讓標題列跟著泠靈選的外觀

測試時整個換成替身，不受執行測試的那台電腦影響。
"""
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication
from core.constants import AppearanceMode

_SCHEMES = {
    AppearanceMode.SYSTEM: Qt.ColorScheme.Unknown,
    AppearanceMode.LIGHT: Qt.ColorScheme.Light,
    AppearanceMode.DARK: Qt.ColorScheme.Dark,
}


class SystemAppearance(QObject):
    """系統的深淺色"""

    changed = Signal()  # 系統切換了深淺色

    def __init__(self):
        """開始聽系統的切換；要在 QApplication 建立之後"""
        super().__init__()
        self._hints = QGuiApplication.styleHints()
        self._hints.colorSchemeChanged.connect(self.changed)

    def is_dark(self) -> bool:
        """系統現在是不是暗色；讀不到時當成亮色"""
        return self._hints.colorScheme() == Qt.ColorScheme.Dark

    def follow(self, mode: AppearanceMode) -> None:
        """讓系統畫的部分（標題列、選檔視窗）用同一種外觀；跟隨系統時交還給系統"""
        self._hints.setColorScheme(_SCHEMES[mode])
