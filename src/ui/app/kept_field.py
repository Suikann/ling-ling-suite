# -*- coding: utf-8 -*-
"""
一欄一個值的欄位：離開欄位或按 Enter 才收，Esc 改回原本的；日期的另外能點日曆

欄位記得現在寫的是誰的值（owner）：打到一半時換到別場、復原帶人到別處，打的字算在原本那一個上，不會寫到別場去。

打好直接去點一份清單時，等那一下按完才收：收了清單可能重排（改日期），按到的就不是按下時看到的那一列。

使用範例：
    name = KeptField(phrase("concerts.name"), lambda concert_id, words: save_name(concert_id, words))   # 存成了沒有
    name.show_value(concert_id, "夏季公演")
"""
from datetime import date
from functools import partial
from typing import Any, Callable, Collection, List

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QApplication

from core.locale import phrase
from core.typed_date import day_of, day_text, slashed, typed_date
from ui.app import look
from ui.app.icons import pixmap
from ui.app.month_panel import MonthPanel
from ui.app.parts import Field, Words
from ui.app.rows import DrawnList


class KeptField(Field):
    """改了就存的欄位（Field 的 saves），另外記得寫的是誰的、去點清單時等一下才收"""

    def __init__(self, name: Words, save: Callable[[Any, str], bool], hint: Words = "", icon_name: str = ""):
        """
        Args:
            name: 這一欄叫什麼
            save: 收下了：誰的、打了什麼（去掉前後空白）；寫不進這台電腦時回傳 False，打的字留著可以再試
            hint: 空著時的提示
            icon_name: 左邊的圖示；不要時為空字串
        """
        super().__init__(name, self._typed, hint, saves=self._finish)
        self._owner: Any = None
        self._save = save
        self._icon_name = icon_name
        self._is_held = False      # 正去點一份清單，那一下按完才收
        self._is_choosing = False  # 正打開日曆挑：打到一半的還不算打好
        self._is_saving = False    # 正在存：這時畫面會跟著重寫
        self._later: List[Callable[[], bool]] = []  # 按完才做的
        if icon_name:
            self.setTextMargins(look.ICON + look.GAP, 0, 0, 0)

    def show_value(self, owner: Any, words: str):
        """寫上現在的值；人正在打同一個的時候不動，換成別人的之前先收好打到一半的

        Args:
            owner: 誰的（編號）
            words: 值
        """
        is_busy = self.is_typing or self._is_held or self._is_choosing or self._is_saving
        if owner == self._owner and self.is_changed and is_busy:
            self.kept = words
            return
        if owner != self._owner and not self._is_saving:
            self._collect()
        self._owner = owner
        self.keep(words)

    def hand_to(self, owner: Any):
        """同一個東西換了編號（一項的第一個樂章被別台拿掉）：打到一半的跟著過去，不收"""
        self._owner = owner

    def commit(self) -> bool:
        """現在就收好打的；沒有改就沒有事。寫不進這台電腦時回傳 False"""
        self._is_held = False
        later, self._later = self._later, []
        return all([tell() for tell in later] + [self._collect()])

    def _collect(self) -> bool:
        """收下打的，算在現在的 owner 上"""
        words = self.text().strip()
        if self._owner is None or words == self.kept:
            self.keep(self.kept)
            return True
        return self._take(words)

    def _take(self, words: str) -> bool:
        """打的要存成什麼"""
        return self._put(self._owner, words)

    def _put(self, owner: Any, value: str) -> bool:
        """存；正去點一份清單時等那一下按完，那一下可能先換到別首、別場去了"""
        if self._is_held:
            self._later.append(partial(self._put, owner, value))
            return True
        self._is_saving = True
        try:
            is_stored = self._save(owner, value)
        finally:
            self._is_saving = False
        if is_stored and owner == self._owner:
            self.keep(self.kept)  # 存好之後畫面已經重寫過，kept 是存成的樣子
        return is_stored

    def _typed(self, _words: str):
        """打了一個字"""

    def _finish(self):
        """按了 Enter，或離開了欄位"""
        if not self._is_held and not self._is_choosing:
            self.commit()

    def focusOutEvent(self, event):
        """離開欄位；用滑鼠去點一份清單的，那一下按完才收"""
        if event.reason() == Qt.MouseFocusReason and isinstance(QApplication.focusWidget(), DrawnList):
            self._is_held = True
            QApplication.instance().installEventFilter(self)
        super().focusOutEvent(event)

    def eventFilter(self, _watched, event) -> bool:
        """等那一下按完（只有等的時候才裝）；換到別的視窗時也不等了"""
        if event.type() in (QEvent.MouseButtonRelease, QEvent.WindowDeactivate):
            QApplication.instance().removeEventFilter(self)
            QTimer.singleShot(0, self, self.commit)
        return False

    def icon_box(self) -> QRect:
        """左邊的圖示在哪裡"""
        return QRect(look.INSET, (self.height() - look.ICON) // 2, look.ICON, look.ICON)

    def paintEvent(self, event):
        """欄位，左邊加上圖示"""
        super().paintEvent(event)
        if self._icon_name:
            painter = QPainter(self)
            painter.drawPixmap(self.icon_box(), pixmap(self._icon_name, look.ICON, look.colors().muted, self.devicePixelRatioF()))
            painter.end()


class DateField(KeptField):
    """日期：打字，或點左邊的圖示、按下鍵開日曆"""

    misread = Signal(str)  # 打的看不懂，欄位已經改回原本的

    def __init__(self, name: Words, save: Callable[[Any, str], bool], today: Callable[[], date], busy: Callable[[], Collection[date]]):
        """
        Args:
            name: 這一欄叫什麼
            save: 收下了：誰的、「年-月-日」，清空的是空字串；同 KeptField
            today: 今天
            busy: 有演出的日子，日曆上標一點
        """
        super().__init__(name, save, phrase("concerts.date.hint"), "performances")
        self._today, self._busy, self._stored, self._length = today, busy, "", 0
        self._pressed: Any = None  # 按在左邊的圖示上時，那時是誰的
        self.setMouseTracking(True)

    def show_date(self, owner: Any, stored: str):
        """寫上存著的日期

        Args:
            owner: 誰的（編號）
            stored: 「年-月-日」；舊的演出紀錄寫了別的字時照原樣
        """
        self.show_value(owner, day_text(stored))
        self._stored = stored

    def _typed(self, words: str):
        """往後打才補斜線；刪字或在中間改的時候不插手"""
        if len(words) > self._length and self.cursorPosition() == len(words):
            words = slashed(words)
            self.setText(words)
        self._length = len(words)

    def _take(self, words: str) -> bool:
        """看懂打的；看不懂的、只是換一種寫法的，改回原本的"""
        try:
            day = typed_date(words, self._today())
        except ValueError:
            self.keep(day_text(self._stored))
            self.misread.emit(words)
            return True
        if day is not None and day == day_of(self._stored):
            self.keep(day_text(self._stored))
            return True
        return self._put(self._owner, day.isoformat() if day else "")

    def open_calendar(self):
        """打開日曆，從現在的那一天看起；打到一半的字不先說看不懂，挑好就換成挑的，沒挑就留著接著打"""
        owner, day = self._owner, day_of(self._stored)
        self._is_choosing = True

        def picked(new: date):
            """點了一天；日曆開著時換到別場的不算"""
            if owner != self._owner:
                return
            self.setText(day_text(new.isoformat()))
            self._collect()

        def closed():
            """日曆關了；焦點已經在別處的，打到一半的照平常收"""
            self._is_choosing = False
            if self.window().focusWidget() is not self:
                self.commit()
        panel = MonthPanel(self, day, self._today(), self._busy())
        panel.picked.connect(picked)
        panel.closed.connect(lambda: QTimer.singleShot(0, self, closed))
        panel.open_at(self.mapToGlobal(QPoint(0, self.height() + look.MENU_GAP)))

    def mousePressEvent(self, event):
        """按在圖示上：放開時開日曆"""
        is_icon = event.button() == Qt.LeftButton and event.position().x() < self.icon_box().right() + look.GAP / 2
        self._pressed = self._owner if is_icon else None
        if not is_icon:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        """在圖示上放開；按著的時候換到別場的不開"""
        if self._pressed is not None:
            pressed, self._pressed = self._pressed, None
            if pressed == self._owner:
                self.open_calendar()
        else:
            super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):
        """圖示上是手指，字上是打字的"""
        is_icon = event.position().x() < self.icon_box().right() + look.GAP / 2
        self.setCursor(Qt.PointingHandCursor if is_icon else Qt.IBeamCursor)
        super().mouseMoveEvent(event)

    def keyPressEvent(self, event):
        """下鍵開日曆"""
        if event.key() == Qt.Key_Down:
            self.open_calendar()
        else:
            super().keyPressEvent(event)
