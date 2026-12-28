# -*- coding: utf-8 -*-
"""
新視窗的圖示：以線條畫成的 SVG，照現在的顏色上色

圖示一律配文字（清單上的垃圾桶、放大縮小的加減號除外），不單獨表達意思。加圖示就在 _SHAPES 加一項：24×24 的畫布，只寫線條，
粗細與顏色由 pixmap 統一給。

使用範例：
    from ui.app.icons import icon, pixmap
    button.setIcon(icon("undo", look.RAIL_ICON))
"""
from functools import lru_cache

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from ui.app import look

_SHAPES = {
    "catalog": '<path d="M5 4v16M9 4v16M13 4.5l5 15"/><path d="M3 20h18"/>',
    "performances": '<rect x="4" y="5" width="16" height="15" rx="2.5"/><path d="M4 10h16M8.5 3v4M15.5 3v4"/>',
    "settings": '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
    "undo": '<path d="M8 5L4 9l4 4"/><path d="M4 9h10a5.5 5.5 0 0 1 0 11h-4"/>',
    "cloud_off": (
        '<path d="M7 18.5a4 4 0 0 1-.6-7.95 5.5 5.5 0 0 1 10.7 1A3.6 3.6 0 0 1 17 18.5z"/><path d="M12 11v3M12 16.2v.1"/>'
    ),
    "cloud_ok": (
        '<path d="M7 18.5a4 4 0 0 1-.6-7.95 5.5 5.5 0 0 1 10.7 1A3.6 3.6 0 0 1 17 18.5z"/><path d="M9.3 14l2 2 3.6-3.7"/>'
    ),
    "cloud_down": (
        '<path d="M7 18.5a4 4 0 0 1-.6-7.95 5.5 5.5 0 0 1 10.7 1A3.6 3.6 0 0 1 17 18.5"/>'
        '<path d="M12 12.2v7M9.3 16.8l2.7 2.7 2.7-2.7"/>'
    ),
    "cloud_up": (
        '<path d="M7 18.5a4 4 0 0 1-.6-7.95 5.5 5.5 0 0 1 10.7 1A3.6 3.6 0 0 1 17 18.5"/>'
        '<path d="M12 19.5v-7M9.3 14.9l2.7-2.7 2.7 2.7"/>'
    ),
    "info": '<circle cx="12" cy="12" r="8"/><path d="M12 11v5M12 8v.2"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "venue": '<path d="M12 21s6.5-6 6.5-11a6.5 6.5 0 0 0-13 0c0 5 6.5 11 6.5 11z"/><circle cx="12" cy="10" r="2.3"/>',
    "copy": (
        '<rect x="8" y="8" width="12" height="12" rx="2.5"/>'
        '<path d="M16 8V6.5A2.5 2.5 0 0 0 13.5 4h-7A2.5 2.5 0 0 0 4 6.5v7A2.5 2.5 0 0 0 6.5 16H8"/>'
    ),
    "minus": '<path d="M6 12h12"/>',
    "down": '<path d="M7 10l5 5 5-5"/>',
    "right": '<path d="M10 7l5 5-5 5"/>',
    "trash": '<path d="M5 7h14M10 4h4M7 7l1 13h8l1-13"/>',
    "more": '<path d="M5.5 12v.1M12 12v.1M18.5 12v.1" stroke-width="3"/>',
    "back": '<path d="M14.5 6L8.5 12l6 6"/>',
    "open": '<path d="M9.5 6L15.5 12l-6 6"/>',
    "cut": '<circle cx="6.5" cy="7" r="2.5"/><circle cx="6.5" cy="17" r="2.5"/><path d="M8.6 8.5L20 17M8.6 15.5L20 7"/>',
    "export": '<path d="M12 4v11M7.5 10.5L12 15l4.5-4.5"/><path d="M5 19h14"/>',
    "join": '<path d="M8 5v5a4 4 0 0 0 8 0V5M12 14v6"/>',
    "option": '<circle cx="12" cy="12" r="9"/>',
    "option_on": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="1.8" stroke-width="4.5"/>',
    "box": '<rect x="3.5" y="3.5" width="17" height="17" rx="4.5"/>',
    "tick": '<path d="M7 12.4l3.3 3.3L17 9"/>',
    "turn_left": '<path d="M5 12a7 7 0 1 0 2.2-5.1"/><path d="M4.5 3.5v4h4"/>',
    "turn_right": '<path d="M19 12a7 7 0 1 1-2.2-5.1"/><path d="M19.5 3.5v4h-4"/>',
    "panel": '<rect x="3.5" y="5" width="17" height="14" rx="2.5"/><path d="M14 5v14"/>',
}
# 螢幕縮放 100%、125%、150%、200% 各畫一張，Qt 挑剛好的那張，不拿別的大小縮放
_RATIOS = (1.0, 1.25, 1.5, 2.0)


def pixmap(name: str, size: int, color: str, ratio: float) -> QPixmap:
    """把一個圖示畫成一種顏色

    Args:
        name: _SHAPES 的名稱
        size: 邊長
        color: 線條的顏色
        ratio: 螢幕縮放的倍數
    """
    source = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.7" '
        f'stroke-linecap="round" stroke-linejoin="round">{_SHAPES[name]}</svg>'
    )
    drawn = QPixmap(round(size * ratio), round(size * ratio))
    drawn.fill(Qt.transparent)
    painter = QPainter(drawn)
    QSvgRenderer(QByteArray(source.encode())).render(painter)
    painter.end()
    drawn.setDevicePixelRatio(ratio)
    return drawn


def icon(name: str, size: int, urgent: bool = False, on_accent: bool = False) -> QIcon:
    """按鈕用的圖示：平常、選到（checked）與按不下去時各一種顏色

    Args:
        name: _SHAPES 的名稱
        size: 邊長
        urgent: 出了事，平常也用警示的顏色
        on_accent: 放在強調的底上，平常也用那個底上的顏色
    """
    colors = look.colors()
    plain = colors.warn if urgent else colors.on_accent if on_accent else colors.text
    return _drawn(name, size, plain, colors.on_accent, colors.muted)


@lru_cache(maxsize=256)
def _drawn(name: str, size: int, plain: str, checked: str, disabled: str) -> QIcon:
    """畫好的留著：旋轉時一頁兩顆按鈕，一百頁的總譜每顆都重畫要半秒

    Args:
        name: _SHAPES 的名稱
        size: 邊長
        plain: 平常的顏色
        checked: 選到時的顏色
        disabled: 按不下去時的顏色
    """
    made = QIcon()
    for ratio in _RATIOS:
        made.addPixmap(pixmap(name, size, plain, ratio), QIcon.Normal, QIcon.Off)
        made.addPixmap(pixmap(name, size, checked, ratio), QIcon.Normal, QIcon.On)
        made.addPixmap(pixmap(name, size, disabled, ratio), QIcon.Disabled)
    return made
