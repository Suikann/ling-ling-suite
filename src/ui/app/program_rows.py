# -*- coding: utf-8 -*-
"""
曲目單的清單：一項一列，同一套連著演的樂章合成一項、底下一個樂章一列；拖動換先後

    - 拖一整項，樂章一起走；拖單一樂章只動它。鍵盤按著 Alt 用上下鍵，放開才算，Esc 不移
    - 滑過與選到的列有垃圾桶，從這場拿掉；鍵盤是 Delete

這裡只管看得到什麼、人做了什麼，要改的由訊號交出去。

使用範例：
    rows = ProgramRows()
    rows.show_program(concert, chosen, is_past=False)
    rows.moved.connect(core.move_in_program)       # 移哪幾列（演出紀錄的編號），接在哪一列後面
"""
from dataclasses import dataclass
from typing import Any, List, NamedTuple, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QFont

from core.concert_view import ConcertView, ProgramItem, ProgramRow
from core.locale import phrase, t, written
from core.publish_contents import PublishState
from ui.app import look
from ui.app.edited_rows import REMOVES, EditedRows, Gap
from ui.app.parts import beside
from ui.app.rows import Drawn, Line, RowPainter, RowState, badge, two_lines, width_of


class ProgramKey(NamedTuple):
    """清單的一列：演出紀錄的編號；一整項（好幾個樂章）的那一列是它的第一個樂章的，is_item 是 True"""
    performance_id: str
    is_item: bool = False


def key_in(concert: ConcertView, key: Optional[ProgramKey]) -> Optional[ProgramKey]:
    """這一列現在是哪一列：一項拆開、連起來之後，一整項的那一列認的樂章可能不一樣了；已經不在時為 None"""
    item = concert.item_of(key.performance_id) if key is not None else None
    if item is None:
        return None
    return ProgramKey(item.rows[0].id, True) if key.is_item and len(item.rows) > 1 else ProgramKey(key.performance_id)


def rows_in(concert: ConcertView, key: ProgramKey) -> List[str]:
    """這一列是哪幾筆演出紀錄：一整項的每個樂章，或單一列"""
    item = concert.item_of(key.performance_id)
    return list(item.ids) if key.is_item and item else [key.performance_id]


@dataclass(frozen=True)
class _Row:
    """清單的一列

    Attributes:
        item: 在哪一項
        row: 哪一列；好幾個樂章的那一項自己為 None
        is_past: 這一場已經演過
    """
    item: ProgramItem
    row: Optional[ProgramRow]
    is_past: bool

    @property
    def is_movement(self) -> bool:
        """是一項底下的一個樂章"""
        return self.row is not None and len(self.item.rows) > 1

    @property
    def words(self) -> str:
        """寫什麼：一項照節目單的寫法，底下的樂章寫「Ⅳ 水鄉綠野」"""
        return self.row.movement_text or t("concerts.movement") if self.is_movement else self.item.text or t("concerts.piece.gone")

    @property
    def credits(self) -> str:
        """第二行：指揮與獨奏"""
        return written(beside(self.item.conductor or phrase("concerts.no_conductor"), self.item.soloist))

    @property
    def state(self) -> str:
        """右邊寫發了沒有；演過的沒有發過就不寫"""
        if self.row is None:
            return ""
        if self.row.state is PublishState.CHANGED:
            return t("concerts.changed")
        return t("concerts.sent") if self.row.is_sent else "" if self.is_past else t("concerts.unsent")

    @property
    def is_changed(self) -> bool:
        """發過之後又改了"""
        return self.row is not None and self.row.state is PublishState.CHANGED

    def spoken(self) -> str:
        """給螢幕閱讀器"""
        return written(beside(self.words, "" if self.is_movement else self.credits, self.state))


class _ProgramPainter(RowPainter):
    """一項，或一項底下的一個樂章"""

    def height(self, data: _Row) -> int:
        """樂章的只有一行"""
        return look.LINE_ROW if data.is_movement else look.TWO_LINE_ROW

    def trash(self, box: QRectF, data: _Row) -> QRectF:
        """垃圾桶在哪裡：發了沒有的左邊"""
        state = self._state(data, box).box.width() + look.GAP if data.state else 0
        right = box.right() - look.INSET - state
        return QRectF(right - look.TRASH, box.center().y() - look.TRASH / 2, look.TRASH, look.TRASH)

    def _state(self, data: _Row, box: QRectF) -> Drawn:
        """右邊的發了沒有；有更動的醒目一點"""
        color, weight = ("accent_text", QFont.DemiBold) if data.is_changed else ("muted", QFont.Normal)
        width, right = width_of(data.state, self.font(), look.CAPTION_SIZE, weight), box.right() - look.INSET
        return Drawn(
            data.state, QRectF(right - width, box.top(), width, box.height()), color, look.CAPTION_SIZE, weight, Qt.AlignRight,
        )

    def texts(self, data: _Row, box: QRectF, state: RowState) -> List[Drawn]:
        """編號、寫什麼、指揮與獨奏、垃圾桶、發了沒有"""
        color, trash = "on_selected" if state.chosen else "text", self.trash(box, data)
        texts, right = [], box.right() - look.INSET
        if data.state:
            texts.append(self._state(data, box))
            right -= texts[-1].box.width() + look.GAP
        if state.chosen or state.lit:
            texts.append(Drawn(t("concerts.take_off"), trash, "muted", icon="trash"))
            right = trash.left() - look.INLINE_PAD / 2
        left = box.left() + look.INSET + look.MOVEMENT_INDENT - 2
        if data.is_movement:
            texts.append(Drawn(data.words, QRectF(left, box.top(), right - left, box.height()), color, short=True))
            return texts
        title, below = two_lines(left, right, box)
        return [
            badge(str(data.item.number), box.left() + look.INSET, box.center().y()),
            Drawn(data.words, title, color, weight=QFont.Medium, short=True),
            Drawn(data.credits, below, "muted", look.CAPTION_SIZE, short=True), *texts,
        ]


class ProgramRows(EditedRows):
    """曲目單"""

    moved = Signal(list, str)     # 換先後：移哪幾列（演出紀錄的編號），接在哪一列後面（最前面是空字串）
    removing = Signal(list)       # 從這場拿掉哪幾列

    def __init__(self):
        """還沒有打開哪一場"""
        super().__init__(phrase("concerts.program"), _ProgramPainter)
        self._concert: Optional[ConcertView] = None
        self._is_past = False
        self._clicked = ""  # 正在放開的這一下，是在哪一塊按的

    # --- 內容 ---

    def show_program(self, concert: ConcertView, chosen: Optional[ProgramKey], is_past: bool):
        """列出一場的曲目單；同一場拿著一列時，先留著原本的，放下才換

        Args:
            concert: 哪一場
            chosen: 選到哪一列；沒有曲目時為 None
            is_past: 這一場已經演過
        """
        is_same = self._concert is not None and self._concert.entry.id == concert.entry.id
        self._concert, self._is_past = concert, is_past
        self.note_astray(is_same)
        if is_same and self.is_busy():
            self.wait(chosen)
        else:
            self.write(chosen)

    def write(self, chosen: Any):
        """照現在的曲目單重寫每一列"""
        self.start_over()
        lines = []
        for item in self._concert.items:
            if len(item.rows) > 1:
                whole = _Row(item, None, self._is_past)
                lines.append(Line(ProgramKey(item.rows[0].id, True), whole, whole.spoken))
            for each in item.rows:
                row = _Row(item, each, self._is_past)
                lines.append(Line(ProgramKey(each.id), row, row.spoken))
        self.fill(lines, self.nearest(chosen))

    def nearest(self, key: Optional[ProgramKey]) -> Optional[ProgramKey]:
        """這一列現在是哪一列（key_in）"""
        return key_in(self._concert, key) if self._concert is not None else None

    def is_there(self, key: Any) -> bool:
        """這一列還在"""
        return key is not None and self.nearest(key) == key

    def ids_of(self, key: ProgramKey) -> List[str]:
        """這一列是哪幾筆演出紀錄（rows_in）"""
        return rows_in(self._concert, key)

    # --- 換先後 ---

    def block_of(self, key: ProgramKey) -> Tuple[int, int]:
        """一整項連同它的樂章"""
        first = self._row_of(key)
        return first, first + (len(self.line(first).data.item.rows) if key.is_item else 0)

    def gaps_for(self, key: ProgramKey) -> List[Gap]:
        """每一項、每個樂章底下，與最前面；一整項的那一列與它的第一個樂章之間，只有它自己的樂章放得進去"""
        mine = self.line(self._row_of(key)).data.item
        gaps, last = [Gap("", -1)], ""
        for row in range(self.count()):
            line = self.line(row)
            if not line.key.is_item:
                last = line.key.performance_id
            elif line.data.item is not mine or key.is_item:
                continue
            gaps.append(Gap(last, row))
        return gaps

    def put(self, key: ProgramKey, gap: Gap):
        """換到別處"""
        self.moved.emit(self.ids_of(key), gap.follows)

    # --- 滑鼠與鍵盤 ---

    def _zone_at(self, row: int, place: QPointF) -> str:
        """按在垃圾桶上"""
        box = self.box(self.visualItemRect(self.item(row)))
        return "trash" if self._painter.trash(box, self.line(row).data).contains(place) else ""

    def _promise(self, row: int, zone: str) -> Any:
        """垃圾桶拿掉的是這時看到的這幾列：按著的時候旁邊的樂章連進來、拆出去了就不拿"""
        return tuple(self.ids_of(self.line(row).key)) if zone else None

    def mousePressEvent(self, event):
        """按垃圾桶不換選到的列"""
        pressed = self._remember_press(event)
        if pressed and pressed.zone:
            self.setFocus(Qt.MouseFocusReason)
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        """按著移動就是拖"""
        if not self.drag(event, self._pressed, self._pressed is not None and not self._pressed.zone):
            super().mouseMoveEvent(event)
            row = self._row_at(event.position())
            is_trash = row >= 0 and self._zone_at(row, event.position()) == "trash"
            self.viewport().setCursor(Qt.PointingHandCursor if is_trash else Qt.ArrowCursor)

    def mouseReleaseEvent(self, event):
        """放下拖著的；沒有在拖的照清單（click）"""
        if not self.drop():
            self._clicked = self._pressed.zone if self._pressed else ""
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        """連按兩下只算一次：第一下可能拿掉了那一列，第二下會按到往上移的那一列"""
        event.accept()

    def click(self, row: int, place: QPointF):
        """垃圾桶是拿掉，其他地方是選它"""
        if self._clicked:
            if self._zone_at(row, place) == self._clicked:
                self.removing.emit(self.ids_of(self.line(row).key))
        else:
            self.pick(row)

    def pick(self, row: int):
        """選這一列；本來就選著的也送：右邊可能是從譜庫挑，點它就是回到那一首"""
        if self.line(row).key == self.chosen():
            self.settle()
            self.picked.emit(self.chosen())
        else:
            super().pick(row)

    def keyPressEvent(self, event):
        """Delete 拿掉，按著 Alt 上下換位置；選到的剛被別台拿掉、移到下一列時不做，說一聲"""
        key = self.current_key()
        if key is not None and self.refuses(event) or self.carry_key(event, key):
            return
        if key is not None and event.key() in REMOVES:
            if not event.isAutoRepeat():
                self.removing.emit(self.ids_of(key))
        else:
            super().keyPressEvent(event)
