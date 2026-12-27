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
from ui.app.seen import Seen


class DropSpot(NamedTuple):
    """視窗裡另外有用的一個地方：拖著經過時只有它變色，放下時交給它

    拖進這個地方時建一個，留到離開它為止：停在上面時背後換了內容，放下還是照拖進來時看到的，換過了就不收。

    Attributes:
        light: 變色與恢復
        covers: 螢幕上的這一點還在這個地方
        seen: 拖進來時人看到的是什麼（ui/app/seen.py）
        dropped: 放下時以檔案與資料夾的路徑呼叫
    """
    light: Callable[[bool], Any]
    covers: Callable[[QPoint], bool]
    seen: Seen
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
        self._over: Optional[DropSpot] = None  # 正在上面的那個地方
        self._is_import = False  # 正停在匯入的框上；放下之前底下換了內容，還是匯入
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
            place = self._window.mapToGlobal(event.position().toPoint())
            if kind == QEvent.Drop:
                spot = self._over if self._is_import or self._over is not None else self._spot(place, paths)
                self._leave()
                (spot.seen.only(spot.dropped) if spot else self._dropped)(paths)
            elif self._over is None or not self._over.covers(place):
                self._go_to(self._spot(place, paths))
            else:
                self._over.light(self._over.seen.is_still())
            return True
        if kind == QEvent.DragLeave:
            self._leave()
        return False

    def _go_to(self, spot: Optional[DropSpot]):
        """到了一個另外有用的地方，只有它變色；None 是其他地方，蓋上匯入的框"""
        if self._over is not None:
            self._over.light(False)
        if spot is not None:
            spot.light(True)
        self._over, self._is_import = spot, spot is None
        self._show(self._is_import)

    def _leave(self):
        """離開視窗，或放下了"""
        self._go_to(None)
        self._is_import = False
        self._show(False)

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
