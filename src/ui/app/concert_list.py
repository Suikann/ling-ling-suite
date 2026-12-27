# -*- coding: utf-8 -*-
"""
場次清單那一欄：日期方塊、演出名稱、哪一年、場地與備註；新的在上

使用範例：
    concerts = ConcertList(new_concert, folded=False)
    concerts.opened.connect(page.open_concert)      # 場次的編號
    concerts.show_concerts(view.concerts.entries, opened=concert_id)
"""
from typing import Any, Callable, List, Sequence, Tuple

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QFont

from core.concert_view import ConcertEntry
from core.locale import phrase, t, written
from core.typed_date import day_text
from ui.app import look
from ui.app.parts import PushButton, beside
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState
from ui.app.side_list import SideList


def concert_words(entry: ConcertEntry):
    """一場叫什麼：演出名稱，還沒取名的說明"""
    return entry.name or phrase("concerts.unnamed")


class _ConcertPainter(RowPainter):
    """一場"""

    def height(self, _data: ConcertEntry) -> int:
        """每一列都一樣高"""
        return look.CONCERT_ROW

    @staticmethod
    def _day(box: QRectF) -> QRectF:
        """日期方塊在哪裡"""
        return QRectF(box.left() + look.INSET, box.center().y() - look.DAY_BOX_HEIGHT / 2, look.DAY_BOX_WIDTH, look.DAY_BOX_HEIGHT)

    def tiles(self, _data: ConcertEntry, box: QRectF) -> List[Tuple[QRectF, str, int]]:
        """日期方塊的底"""
        return [(self._day(box), "field", look.DAY_BOX_RADIUS)]

    def texts(self, data: ConcertEntry, box: QRectF, state: RowState) -> List[Drawn]:
        """日期方塊裡的月與日；名稱，底下是哪一年、場地與備註。日期看不懂的方塊裡是一橫，字寫在底下"""
        day = self._day(box)
        month = t("concerts.months").split()[data.day.month - 1] if data.day else ""
        left = day.right() + look.ROW_GAP
        inside = QRectF(left, day.top(), box.right() - look.INSET - left, day.height())
        name = QRectF(inside.left(), inside.top(), inside.width(), 21)
        below = QRectF(inside.left(), inside.bottom() - 19, inside.width(), 19)
        color = "on_selected" if state.chosen and data.name else "text" if data.name else "muted"
        about = written(beside(str(data.day.year) if data.day else data.date, data.venue, " ".join(data.notes.split())))
        return [
            *([Drawn(month, QRectF(day.left(), day.top() + 3, day.width(), 14), "muted", look.DAY_MONTH_SIZE, align=Qt.AlignHCenter)]
              if month else []),
            Drawn(
                str(data.day.day) if data.day else "—",
                QRectF(day.left(), day.top() + 16, day.width(), 20) if month else day, "text" if month else "muted",
                look.DAY_SIZE, QFont.Bold, Qt.AlignHCenter,
            ),
            Drawn(written(concert_words(data)), name, color, weight=QFont.Medium, short=True),
            *([Drawn(about, below, "muted", look.CAPTION_SIZE, short=True)] if about else []),
        ]


class ConcertList(SideList):
    """場次清單"""

    opened = Signal(object)  # 人點了一場：場次的編號

    def __init__(self, create: Callable[[], Any], folded: bool = False):
        """
        Args:
            create: 「新演出」做什麼
            folded: 一開始是不是收著（SideList）
        """
        self.create = PushButton(phrase("concerts.new"), create, icon_name="plus")
        self.rows = DrawnList(phrase("concerts.list"), _ConcertPainter)
        super().__init__(phrase("concerts.list"), self.create, (self.rows,), folded=folded)
        self.rows.picked.connect(self.opened)

    def show_concerts(self, entries: Sequence[ConcertEntry], opened: str):
        """列出每一場

        Args:
            entries: 每一場，新的在前
            opened: 打開的是哪一場；沒有時為空字串
        """
        self.rows.fill([Line(entry.id, entry, lambda entry=entry: written(beside(
            concert_words(entry), day_text(entry.date), entry.venue, entry.notes,
        ))) for entry in entries], opened or None)

    def show_open(self, concert_id: str):
        """標出打開的那一場，捲到看得到"""
        self.rows.choose(concert_id)
