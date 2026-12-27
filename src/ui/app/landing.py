# -*- coding: utf-8 -*-
"""
把檔案與資料夾拖進視窗：拖著經過時蓋上一個框，放下時交出是哪些

整個視窗都能放，哪一頁都一樣。一律當成複製：有的檔案總管在放下之後會把「搬移」的原檔刪掉。
"""
from typing import Any, Callable, List, NamedTuple, Optional
from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QRect, Qt
from PySide6.QtWidgets import QFrame, QWidget
from core.locale import phrase
from ui.app import look
from ui.app.parts import Text, column, panel, row


class DropSpot(NamedTuple):
    """視窗裡另外有用的一個地方：拖著經過時只有它變色，放下時交給它"""
    light: Callable[[bool], Any]
    dropped: Callable[[List[str]], Any]


class Landing(QObject):
    """接住拖進視窗的檔案"""

    def __init__(
        self, window: QWidget, area: QWidget, allowed: Callable[[], bool], dropped: Callable[[List[str]], Any],
        spot: Callable[[QPoint, List[str]], Optional[DropSpot]] = lambda _place, _paths: None,
    ):
        """
        Args:
            window: 主視窗
            area: 框蓋在哪一塊上面
            allowed: 現在能不能放
            dropped: 放下時以檔案與資料夾的路徑呼叫
            spot: （滑鼠在螢幕的哪裡，拖著什麼）→ 那裡另外有用的地方；沒有時為 None
        """
        super().__init__(window)
        self._window, self._area, self._allowed, self._dropped, self._spot = window, area, allowed, dropped, spot
        self._lit: Optional[DropSpot] = None  # 正在上面的那個地方
        plate = panel("plate", row(Text(phrase("import.drop"), "title")))
        plate.layout().setContentsMargins(look.PAD, look.GAP, look.PAD, look.GAP)
        inside = column()
        inside.addWidget(plate, 0, Qt.AlignCenter)
        self._cover: QFrame = panel("landing", inside)
        self._cover.setParent(window)
        self._cover.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._cover.hide()
        window.setAcceptDrops(True)
        window.installEventFilter(self)

    def eventFilter(self, _window: QObject, event: QEvent) -> bool:
        """拖進來、移動、離開、放下"""
        kind = event.type()
        if kind in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop):
            paths = _local_paths(event.mimeData())
            if not paths or not self._allowed():
                event.ignore()
                return True
            event.setDropAction(Qt.CopyAction)
            event.accept()
            spot = self._spot(self._window.mapToGlobal(event.position().toPoint()), paths)
            is_over = kind != QEvent.Drop
            self._light(spot if is_over else None)
            self._show(is_over and spot is None)
            if not is_over:
                (spot.dropped if spot else self._dropped)(paths)
            return True
        if kind == QEvent.DragLeave:
            self._light(None)
            self._show(False)
        return False

    def _light(self, spot: Optional[DropSpot]):
        """換一個地方亮著；None 是都不亮"""
        if self._lit is not None and (spot is None or spot.light != self._lit.light):
            self._lit.light(False)
        if spot is not None:
            spot.light(True)
        self._lit = spot

    def _show(self, shown: bool):
        """蓋上或拿掉那個框"""
        if shown:
            room = QRect(self._area.mapTo(self._window, QPoint(0, 0)), self._area.size())
            self._cover.setGeometry(room.adjusted(look.PAD, look.PAD, -look.PAD, -look.PAD))
            self._cover.raise_()
        self._cover.setVisible(shown)


def _local_paths(data: QMimeData) -> List[str]:
    """拖著的東西裡，這台電腦上的檔案與資料夾；網頁上的連結不算"""
    return [url.toLocalFile() for url in data.urls() if url.isLocalFile()]
