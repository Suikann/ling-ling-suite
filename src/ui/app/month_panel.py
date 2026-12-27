# -*- coding: utf-8 -*-
"""
一個月的日曆：點一天就選它；有演出的日子下面有一點，今天描框，選到的那一天是實心的

鍵盤：方向鍵移一天、一週，PageUp 與 PageDown 換月，Enter 選，Esc 收起來。滾輪換月。

使用範例：
    panel = MonthPanel(field, date(2027, 7, 17), today, busy_days)
    panel.picked.connect(use)
    panel.open_at(field.mapToGlobal(field.rect().bottomLeft()))
"""
import calendar
from datetime import date, timedelta
from typing import Collection, List, Optional, Tuple

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from core.locale import t
from core.typed_date import day_text
from ui.app import look
from ui.app.icons import pixmap

# 上面一排（哪一年哪一月與換月的按鈕）與星期那一排的高
_TITLE_HEIGHT, _WEEK_HEIGHT = 32, 24
_WEEKS = 6


class MonthPanel(QWidget):
    """浮出來的日曆"""

    picked = Signal(object)  # date
    closed = Signal()        # 關了，不管有沒有挑

    def __init__(self, owner: QWidget, day: Optional[date], today: date, busy: Collection[date]):
        """
        Args:
            owner: 從哪個元件打開；關掉後焦點回到它
            day: 現在是哪一天；沒有時從今天看起
            today: 今天
            busy: 有演出的日子
        """
        super().__init__(owner, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self._day, self._today, self._busy = day, today, busy
        self._at = day or today  # 鍵盤走到哪一天；也決定看的是哪一月
        self._hover: Optional[date] = None
        self._pressed: Optional[date] = None
        self.setMouseTracking(True)
        self.setAccessibleName(t("concerts.calendar"))
        cells = look.DAY_CELL
        self.setFixedSize(cells * 7 + 2 * look.PAD, look.PAD + _TITLE_HEIGHT + look.GAP + _WEEK_HEIGHT + cells * _WEEKS + look.PAD)

    def open_at(self, place: QPoint):
        """在螢幕的這裡打開；放不下時往回移

        Args:
            place: 左上角
        """
        area = self.parentWidget().screen().availableGeometry()
        self.move(min(place.x(), area.right() - self.width()), min(place.y(), area.bottom() - self.height()))
        self.show()
        self.setFocus()

    def closeEvent(self, event):
        """關了：挑好、按 Esc，或點了別處"""
        super().closeEvent(event)
        self.closed.emit()

    # --- 哪裡是什麼 ---

    def days(self) -> List[date]:
        """看得到的每一天，由左到右、由上到下"""
        weeks = calendar.Calendar(firstweekday=6).monthdatescalendar(self._at.year, self._at.month)
        return [day for week in weeks for day in week]

    def box_of(self, day: date) -> QRectF:
        """一天的格子"""
        place, cell = self.days().index(day), look.DAY_CELL
        top = look.PAD + _TITLE_HEIGHT + look.GAP + _WEEK_HEIGHT
        return QRectF(look.PAD + place % 7 * cell, top + place // 7 * cell, cell, cell)

    def _arrows(self) -> Tuple[QRectF, QRectF]:
        """上個月與下個月的按鈕"""
        side, right = _TITLE_HEIGHT, self.width() - look.PAD
        return QRectF(right - 2 * side - look.GAP, look.PAD, side, side), QRectF(right - side, look.PAD, side, side)

    def _day_at(self, place: QPointF) -> Optional[date]:
        """滑鼠在哪一天上；不在格子上時為 None"""
        return next((day for day in self.days() if self.box_of(day).contains(place)), None)

    # --- 畫 ---

    def paintEvent(self, _event):
        """底、哪一年哪一月、換月的按鈕、星期與每一天"""
        colors, painter = look.colors(), QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(colors.button), look.PANEL_EDGE))
        painter.setBrush(QColor(colors.base))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), look.CARD_RADIUS, look.CARD_RADIUS)
        title = QRectF(look.PAD + look.INSET, look.PAD, self.width(), _TITLE_HEIGHT)
        self._write(painter, title, self.title(), "text", look.BODY_SIZE, QFont.DemiBold, Qt.AlignLeft)
        for box, name in zip(self._arrows(), ("back", "open")):
            image = pixmap(name, look.ICON, colors.text, self.devicePixelRatioF())
            painter.drawPixmap(box.center() - QPointF(look.ICON / 2, look.ICON / 2), image)
        week = look.PAD + _TITLE_HEIGHT + look.GAP
        for place, name in enumerate(t("concerts.weekdays").split()):
            box = QRectF(look.PAD + place * look.DAY_CELL, week, look.DAY_CELL, _WEEK_HEIGHT)
            self._write(painter, box, name, "muted", look.CAPTION_SIZE)
        for day in self.days():
            self._draw_day(painter, day)

    def _draw_day(self, painter: QPainter, day: date):
        """一天；別的月份淡一點"""
        colors, box = look.colors(), self.box_of(day).adjusted(2, 2, -2, -2)
        is_chosen = day == self._day
        if is_chosen or day in (self._hover, self._at):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colors.accent if is_chosen else colors.hover))
            painter.drawRoundedRect(box, look.CARD_RADIUS, look.CARD_RADIUS)
        if day == self._today and not is_chosen:
            painter.setPen(QPen(QColor(colors.accent_text), 1.3))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(box, look.CARD_RADIUS, look.CARD_RADIUS)
        color = "on_accent" if is_chosen else "text" if day.month == self._at.month else "muted"
        self._write(painter, box, str(day.day), color, look.BODY_SIZE, QFont.DemiBold if is_chosen else QFont.Normal)
        if day in self._busy:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colors.on_accent if is_chosen else colors.accent_text))
            painter.drawEllipse(QPointF(box.center().x(), box.bottom() - 4), 2, 2)

    def _write(
        self, painter: QPainter, box: QRectF, words: str, color: str, size: int, weight: QFont.Weight = QFont.Normal,
        align: Qt.AlignmentFlag = Qt.AlignHCenter,
    ):
        """在格子裡寫字；color 是 look.Colors 的欄位"""
        font = QFont(self.font())
        font.setPixelSize(size)
        font.setWeight(weight)
        painter.setFont(font)
        painter.setPen(QColor(getattr(look.colors(), color)))
        painter.drawText(box, align | Qt.AlignVCenter, words)

    def title(self) -> str:
        """哪一年哪一月"""
        return t("concerts.month", year=self._at.year, month=t("concerts.months").split()[self._at.month - 1])

    # --- 人按的 ---

    def _go(self, day: date):
        """走到一天"""
        self._at, self._hover = day, None
        self.setAccessibleDescription(day_text(day.isoformat()))
        self.update()

    def turn(self, months: int):
        """往前或往後幾個月；那個月沒有這一天時是最後一天"""
        count = self._at.year * 12 + self._at.month - 1 + months
        year, month = count // 12, count % 12 + 1
        self._go(date(year, month, min(self._at.day, calendar.monthrange(year, month)[1])))

    def _pick(self, day: date):
        """選了一天"""
        self.picked.emit(day)
        self.close()

    def mouseMoveEvent(self, event):
        """滑過的那一天亮著"""
        hover = self._day_at(event.position())
        if hover != self._hover:
            self._hover = hover
            self.update()

    def mousePressEvent(self, event):
        """換月，或按住一天；按在外面收起來"""
        place = event.position()
        back, ahead = self._arrows()
        self._pressed = self._day_at(place)
        if back.contains(place) or ahead.contains(place):
            self.turn(-1 if back.contains(place) else 1)
        elif not QRectF(self.rect()).contains(place):
            self.close()

    def mouseReleaseEvent(self, event):
        """在按住的那一天放開才算"""
        pressed, self._pressed = self._pressed, None
        if pressed is not None and self._day_at(event.position()) == pressed:
            self._pick(pressed)

    def wheelEvent(self, event):
        """滾輪換月"""
        if event.angleDelta().y():
            self.turn(-1 if event.angleDelta().y() > 0 else 1)

    def keyPressEvent(self, event):
        """方向鍵、換月、選、收起來"""
        days = {Qt.Key_Left: -1, Qt.Key_Right: 1, Qt.Key_Up: -7, Qt.Key_Down: 7}
        if event.key() in days:
            self._go(self._at + timedelta(days=days[event.key()]))
        elif event.key() in (Qt.Key_PageUp, Qt.Key_PageDown):
            self.turn(-1 if event.key() == Qt.Key_PageUp else 1)
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self._pick(self._at)
        else:
            super().keyPressEvent(event)
