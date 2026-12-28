# -*- coding: utf-8 -*-
"""
一欄一個值的欄位：離開欄位或按 Enter 才收，Esc 改回原本的；日期的另外能點日曆

欄位記得現在寫的是誰的值（owner）：打到一半時換到別場、復原帶人到別處，打的字算在原本那一個上，不會寫到別場去。

打好直接去點一份清單時，等那一下按完才收：收了清單可能重排（改日期），按到的就不是按下時看到的那一列。寫不進這台電腦時打的字留著；
已經換到別場的由 stuck 交回去（ConcertsPage 回到原本那一場，放回欄位裡）。

使用範例：
    name = KeptField(phrase("concerts.name"), lambda concert_id, words, seen: save_name(concert_id, words, seen))   # 存成了沒有
    name.show_value(concert_id, "夏季公演", core.view)
"""
from datetime import date
from functools import partial
from typing import Any, Callable, Collection, List, NamedTuple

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


class Typed(NamedTuple):
    """打好的一格：誰的（編號）、打了什麼、要存成什麼、開始打字時看到的譜庫"""
    owner: Any
    words: str
    value: str
    seen: Any


class KeptField(Field):
    """改了就存的欄位（Field 的 saves），另外記得寫的是誰的、去點清單時等一下才收"""

    stuck = Signal(object)  # 換成別人的、看不到了之後才存，寫不進這台電腦：打好的那一格（Typed）

    def __init__(self, name: Words, save: Callable[[Any, str, Any], bool], hint: Words = "", icon_name: str = ""):
        """
        Args:
            name: 這一欄叫什麼
            save: 收下了：誰的、打了什麼（去掉前後空白）、開始打字時看到的譜庫；寫不進這台電腦時回傳 False，打的字留著可以再試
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

    def show_value(self, owner: Any, words: str, seen: Any = None):
        """寫上現在的值；人打了還沒存的是同一個時先不動，換成別人的之前先收好打到一半的

        Args:
            owner: 誰的（編號）
            words: 值
            seen: 現在的譜庫，存的時候交給 save：打字的時候別處改了同一格才看得出來
        """
        if owner == self._owner and self.is_changed:
            self.wait(words, seen)
            return
        if owner != self._owner and not self._is_saving:
            self._collect()
        self._owner = owner
        self.keep(words, seen)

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
            self._show_now()
            return True
        return self._take(words)

    def _show_now(self):
        """不存打的，或已經存好了：寫上現在的"""
        self.keep(*(self._behind or (self.kept, self.seen)))

    def _take(self, words: str) -> bool:
        """打的要存成什麼"""
        return self._put(words)

    def _put(self, value: str) -> bool:
        """把打的存成 value"""
        return self._store(Typed(self._owner, self.text(), value, self.seen))

    def _store(self, typed: Typed) -> bool:
        """存；正去點一份清單時等那一下按完，那一下可能先換到別首、別場去了"""
        if self._is_held:
            self._later.append(partial(self._store, typed))
            return True
        self._is_saving = True
        try:
            is_stored = self._save(typed.owner, typed.value, typed.seen)
        finally:
            self._is_saving = False
        if not is_stored:
            QTimer.singleShot(0, self, partial(self._tell_stuck, typed))
        elif typed.owner == self._owner:
            self._show_now()  # 存好的時候畫面重寫過一次，現在的就是存成的樣子
        return is_stored

    def _tell_stuck(self, typed: Typed):
        """沒有存成：還看得到的字就在欄位裡；已經換成別人的、跟著那一塊收起來的交回去"""
        if typed.owner != self._owner or not self.isVisible():
            self.stuck.emit(typed)

    def type_again(self, typed: Typed):
        """把沒存成的放回來，接著打；現在寫的不是它的時不做"""
        if typed.owner == self._owner:
            self.setText(typed.words)
            self.seen = typed.seen
            self.setFocus()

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

    def __init__(
        self, name: Words, save: Callable[[Any, str, Any], bool], today: Callable[[], date], busy: Callable[[], Collection[date]],
        looks_back: bool = False,
    ):
        """
        Args:
            name: 這一欄叫什麼
            save: 收下了：誰的、「年-月-日」（清空的是空字串）、開始打字時看到的譜庫；同 KeptField
            today: 今天
            busy: 有演出的日子，日曆上標一點
            looks_back: 同 typed_date：沒寫年時往前找
        """
        self._looks_back = looks_back
        super().__init__(name, save, phrase("concerts.date.hint"), "performances")
        self._today, self._busy, self._stored, self._length = today, busy, "", 0
        self._pressed: Any = None  # 按在左邊的圖示上時，那時是誰的
        self.setMouseTracking(True)

    def show_date(self, owner: Any, stored: str, seen: Any = None):
        """寫上存著的日期

        Args:
            owner: 誰的（編號）
            stored: 「年-月-日」；舊的演出紀錄寫了別的字時照原樣
            seen: 同 show_value
        """
        self.show_value(owner, day_text(stored), seen)
        self._stored = stored

    def _typed(self, words: str):
        """往後打才補斜線；刪字或在中間改的時候不插手"""
        if len(words) > self._length and self.cursorPosition() == len(words):
            words = slashed(words)
            self.setText(words)
        self._length = len(words)

    def _take(self, words: str) -> bool:
        """看懂打的；看不懂的、只是換一種寫法的，寫上現在的"""
        try:
            day = typed_date(words, self._today(), self._looks_back)
        except ValueError:
            self._show_now()
            self.misread.emit(words)
            return True
        if day is not None and day in (day_of(self.kept), day_of(self._stored)):
            self._show_now()
            return True
        return self._put(day.isoformat() if day else "")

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
