# -*- coding: utf-8 -*-
"""
發譜頁的清單：每一首勾不勾、跟上次發的差在哪、缺哪些譜；人數跟華夏上的不同的，底下一個聲部一列，勾了就照泠靈的

整列都點得到，空白鍵也是勾；發不了的沒有勾選盒，寫出原因，太大的右邊有「去壓縮」。這裡只管看得到什麼、人按了什麼。

使用範例：
    rows = PublishRows()
    rows.show_rows([PublishRow(PublishKey("a1"), "望春風", about=phrase("distribute.same"), check=False)])
    rows.ticked.connect(toggle)          # 哪一列（PublishKey）
"""
from dataclasses import dataclass
from typing import Any, List, NamedTuple, Optional, Sequence

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QFont

from core.locale import phrase, t, written
from ui.app import look
from ui.app.parts import Words, beside
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState, button, check_box, check_words, two_lines, width_of

_SQUEEZE, _TICK = "squeeze", "tick"
# 說明與後面的警示隔多遠，說明至少留多寬才寫
_ASIDE, _LEAST = 12, 40


class PublishKey(NamedTuple):
    """清單的一列：演出紀錄的編號，全部的那一列是空字串；人數要選的那一列另外有分譜的編號"""
    performance_id: str
    part_id: str = ""


ALL = PublishKey("")


@dataclass(frozen=True)
class PublishRow:
    """清單的一列

    Attributes:
        key: 哪一列
        title: 曲名、「全部」，或人數怎麼改
        lost: 華夏上不見了哪些；寫在最前面，放不下時別的先縮
        about: 差在哪裡；人數的是華夏上幾個人
        warning: 缺哪些譜，或發不了的原因
        check: 勾了（True）、沒有勾（False）、只勾了一部分（None）
        is_tickable: 有勾選盒
        is_locked: 正在發，勾了哪些看得到、改不得
        state: 右邊寫發了沒有；沒有在發時為空字串
        is_done: 這次發好了
        has_squeeze: 有「去壓縮」
    """
    key: PublishKey
    title: Words
    lost: Words = ""
    about: Words = ""
    warning: Words = ""
    check: Optional[bool] = False
    is_tickable: bool = True
    is_locked: bool = False
    state: Words = ""
    is_done: bool = False
    has_squeeze: bool = False

    @property
    def is_piece(self) -> bool:
        """是一首，不是全部、不是人數"""
        return self.key != ALL and not self.key.part_id

    def spoken(self) -> str:
        """給螢幕閱讀器"""
        ticked = check_words(self.check) if self.is_tickable else ""
        return written(beside(self.title, ticked, self.lost, self.about, self.warning, self.state))


class _PublishPainter(RowPainter):
    """勾選盒、曲名與差在哪裡，右邊發了沒有或「去壓縮」"""

    marks_chosen = False
    pad = look.PAD - look.INSET  # 勾選的方塊貼齊對齊線，底色往外多一點

    def height(self, data: PublishRow) -> int:
        """一首兩行，其他一行"""
        return look.TWO_LINE_ROW if data.is_piece else look.LINE_ROW

    def squeeze(self, box: QRectF, lit: bool = False) -> Drawn:
        """「去壓縮」，右緣貼著對齊線"""
        return button(t("distribute.squeeze"), box.right() - look.INSET, box.center().y(), self.font(), lit)

    def texts(self, data: PublishRow, box: QRectF, state: RowState) -> List[Drawn]:
        """這一列的每一段字"""
        left, right, texts = box.left() + look.INSET, box.right() - look.INSET, []
        if data.key.part_id:
            left += look.CHECK_ROOM
        if data.is_tickable:
            texts.append(check_box(data.check, left, box.center().y(), data.is_locked))
        left += look.CHECK_ROOM
        if data.has_squeeze:
            texts.append(self.squeeze(box, state.lit))
            right = texts[-1].box.left() - look.GAP
        elif data.state:
            words = written(data.state)
            width = width_of(words, self.font(), look.CAPTION_SIZE)
            place, color = QRectF(right - width, box.top(), width, box.height()), "accent_text" if data.is_done else "muted"
            texts.append(Drawn(words, place, color, look.CAPTION_SIZE, align=Qt.AlignRight))
            right -= width + look.GAP
        title, whole = written(data.title), QRectF(left, box.top(), right - left, box.height())
        if data.key.part_id:
            return [*texts, *self._count(title, written(data.about), whole)]
        weight = QFont.Medium
        if not data.is_piece:
            return [*texts, Drawn(title, whole, weight=weight, short=True)]
        above, below = two_lines(left, right, box)
        facts = self._facts(written(data.lost), written(data.about), written(data.warning), below)
        return [*texts, Drawn(title, above, weight=weight, short=True), *facts]

    def _count(self, title: str, theirs: str, whole: QRectF) -> List[Drawn]:
        """一個聲部的人數：改成幾人，後面寫華夏上幾人；放不下時前面的先縮"""
        tail = width_of(theirs, self.font(), look.CAPTION_SIZE)
        wide = min(width_of(title, self.font()), max(whole.width() - tail - _ASIDE, 0))
        name = QRectF(whole.left(), whole.top(), wide, whole.height())
        return [
            Drawn(title, name, short=True),
            Drawn(theirs, QRectF(name.right() + _ASIDE, whole.top(), tail, whole.height()), "muted", look.CAPTION_SIZE),
        ]

    def _facts(self, lost: str, about: str, warning: str, place: QRectF) -> List[Drawn]:
        """不見了什麼、差在哪裡與缺哪些譜寫成一行；放不下時中間的先縮，再來是警示，不見了什麼一直看得到"""
        texts = []
        if lost:
            wide = width_of(lost, self.font(), look.CAPTION_SIZE)
            if place.width() - wide - _ASIDE < _LEAST:  # 後面的寫不下：接在一起截短，停在上面看得到全文
                return [Drawn(written(beside(lost, about, warning)), place, "muted", look.CAPTION_SIZE, short=True)]
            texts.append(Drawn(lost, QRectF(place.left(), place.top(), wide, place.height()), "muted", look.CAPTION_SIZE, short=True))
            place = place.adjusted(wide + _ASIDE, 0, 0, 0)
        if warning:
            needed = width_of(about, self.font(), look.CAPTION_SIZE)
            room = place.width() - width_of(warning, self.font(), look.CAPTION_SIZE) - _ASIDE
            used = 0 if not about or room < min(needed, _LEAST) else min(needed, room) + _ASIDE
            texts.append(Drawn(warning, place.adjusted(used, 0, 0, 0), "warn", look.CAPTION_SIZE, short=True))
            place = QRectF(place.left(), place.top(), max(used - _ASIDE, 0), place.height())
            about = about if used else ""
        return [*texts, Drawn(about, place, "muted", look.CAPTION_SIZE, short=True)] if about else texts


class PublishRows(DrawnList):
    """發譜頁的每一首"""

    ticked = Signal(object)     # 人勾了或拿掉了一列：哪一列（PublishKey）
    squeezed = Signal(str)      # 按了「去壓縮」：演出紀錄的編號

    def __init__(self):
        """還沒有打開哪一場"""
        super().__init__(phrase("distribute.list"), _PublishPainter)

    def show_rows(self, rows: Sequence[PublishRow]):
        """照現在的重寫；跟寫著的一樣時不動"""
        lines = [Line(row.key, row, row.spoken) for row in rows]
        if [line.data for line in lines] != [self.line(row).data for row in range(self.count())]:
            self.fill(lines)

    # --- 人的操作 ---

    def press(self, row: int):
        """用鍵盤按這一列：有「去壓縮」的按它，其他的是勾"""
        data = self.line(row).data
        if data.has_squeeze:
            self.squeezed.emit(data.key.performance_id)
        else:
            self._tick(row)

    def click(self, row: int, place: QPointF):
        """點「去壓縮」，或點別處勾"""
        if self._zone_at(row, place) == _SQUEEZE:
            self.squeezed.emit(self.line(row).key.performance_id)
        else:
            self._tick(row)

    def mouseDoubleClickEvent(self, event):
        """連按兩下就是勾了又不勾；中間換成別列的不算"""
        if self._is_at(self._last, event.position()):
            self.mousePressEvent(event)

    def mouseMoveEvent(self, event):
        """停在「去壓縮」上面時看得出按得到"""
        super().mouseMoveEvent(event)
        row = self._row_at(event.position())
        on_button = row >= 0 and self._zone_at(row, event.position()) == _SQUEEZE
        self.viewport().setCursor(Qt.PointingHandCursor if on_button else Qt.ArrowCursor)

    def _tick(self, row: int):
        """勾或不勾；沒有勾選盒、改不得的不做"""
        data = self.line(row).data
        if data.is_tickable and not data.is_locked:
            self.ticked.emit(self.line(row).key)

    def _zone_at(self, row: int, place: QPointF) -> str:
        """點的是「去壓縮」還是別處"""
        box = self.box(self.visualItemRect(self.item(row)))
        return _SQUEEZE if self.line(row).data.has_squeeze and self._painter.squeeze(box).box.contains(place) else _TICK

    def _promise(self, row: int, zone: str) -> Any:
        """勾的是這時看到的：按著的時候背後改了內容、變成勾著的就不算；「全部」是這時的每一首"""
        data = self.line(row).data
        if zone == _SQUEEZE:
            return None
        if data.key == ALL:
            return tuple((self.line(each).key, self.line(each).data.check) for each in range(self.count()))
        return data.check, data.about, data.warning
