# -*- coding: utf-8 -*-
"""
新視窗的清單：一列一件事，每一列自己畫

DrawnList 是清單本身：哪一列選到了、滑過、鍵盤走到哪裡、換外觀與語言時重畫。每一列寫什麼、寫在哪裡由 RowPainter 的
子類別以 texts 列出來（Drawn），畫的與測試量的（tests/page_layout.py）是同一份。

選到的（chosen）與鍵盤走到的（current）分開：follow 的清單走到就是選到，其他的按 Enter 或空白鍵才算。

清單上面有找東西的欄位時用 search_in 接起來：打字、清掉、Enter 與下鍵都照它。

使用範例：
    class PiecePainter(RowPainter):
        def height(self, data): return look.PIECE_ROW
        def texts(self, data, box, state): return [Drawn(data.title, box, short=True)]
    pieces = DrawnList(phrase("library.pieces"), PiecePainter)
    pieces.fill([Line(entry.id, entry, entry.title) for entry in view.pieces], chosen="p1")
    pieces.picked.connect(open_piece)     # 送出那一列的 key
"""
from dataclasses import dataclass
from typing import Any, Callable, List, NamedTuple, Optional, Sequence, Type, Union
from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate, QToolTip,
)
from core.locale import written
from ui.app import look
from ui.app.icons import pixmap
from ui.app.parts import SearchField, Words

_LINE = Qt.UserRole + 1


@dataclass(frozen=True)
class Line:
    """清單的一列

    Attributes:
        key: 認得出是哪一列；重新填過之後照它找回選到的
        data: 交給 RowPainter 畫的內容
        name: 這一列叫什麼（給螢幕閱讀器）；要照介面語言組出來的給函式，換語言時再問一次
        heading: 是一段的標題，選不到
        reachable: 標題也走得到，按了做什麼由清單決定；例如收起來的一段，要走得到才打得開
    """
    key: Any
    data: Any
    name: Union[Words, Callable[[], str]]
    heading: bool = False
    reachable: bool = False

    @property
    def spoken(self) -> str:
        """照現在的介面語言叫什麼"""
        return self.name() if callable(self.name) else written(self.name)


@dataclass(frozen=True)
class RowState:
    """一列現在的樣子：選到了沒有、是不是亮著（滑鼠在上面，或鍵盤走到這裡）"""
    chosen: bool = False
    lit: bool = False


@dataclass(frozen=True)
class Drawn:
    """一列裡的一段字

    Attributes:
        words: 字
        box: 寫在哪裡
        color: 顏色的用途（look.Colors 的欄位）
        size: 字級
        weight: 粗細
        align: 在 box 裡靠哪邊
        short: 放不下時截短，停在上面看得到全文；不是時一定要放得下
        ground: 字底下鋪的顏色的用途；不鋪時為空字串
        radius: 鋪的圓角
        pad: 字離 box 左右多遠
        icon: 改畫這個圖示（ui/app/icons.py）在 box 的正中間，words 是它叫什麼；畫字時為空字串
    """
    words: str
    box: QRectF
    color: str = "text"
    size: int = look.BODY_SIZE
    weight: QFont.Weight = QFont.Normal
    align: Qt.AlignmentFlag = Qt.AlignLeft
    short: bool = False
    ground: str = ""
    radius: int = 0
    pad: int = 0
    icon: str = ""

    def font(self, base: QFont) -> QFont:
        """照清單的字型，換成這段的字級與粗細"""
        font = QFont(base)
        font.setPixelSize(self.size)
        font.setWeight(self.weight)
        return font

    def room(self) -> QRectF:
        """字可以用的範圍"""
        return self.box.adjusted(self.pad, 0, -self.pad, 0)

    def is_cut(self, base: QFont) -> bool:
        """字比範圍寬"""
        return not self.icon and QFontMetricsF(self.font(base)).horizontalAdvance(self.words) > self.room().width() + 0.5

    def draw(self, painter: QPainter, base: QFont) -> None:
        """畫出來；放不下時截短"""
        if self.ground:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(getattr(look.colors(), self.ground)))
            painter.drawRoundedRect(self.box, self.radius, self.radius)
        if self.icon:
            place = QRectF(0, 0, look.ICON, look.ICON)
            place.moveCenter(self.box.center())
            color = getattr(look.colors(), self.color)
            painter.drawPixmap(place.topLeft(), pixmap(self.icon, look.ICON, color, painter.device().devicePixelRatioF()))
            return
        font, room = self.font(base), self.room()
        painter.setFont(font)
        painter.setPen(QColor(getattr(look.colors(), self.color)))
        shown = QFontMetricsF(font).elidedText(self.words, Qt.ElideRight, room.width() + 0.5) if self.short else self.words
        painter.drawText(room, self.align | Qt.AlignVCenter, shown)


def width_of(words: str, base: QFont, size: int = look.BODY_SIZE, weight: QFont.Weight = QFont.Normal) -> float:
    """這段字畫出來多寬"""
    return QFontMetricsF(Drawn(words, QRectF(), size=size, weight=weight).font(base)).horizontalAdvance(words)


def badge(words: str, left: float, middle: float) -> Drawn:
    """清單上的編號方塊

    Args:
        words: 編號，或「總」這種一個字的
        left: 左緣
        middle: 上下的中間在哪裡
    """
    return Drawn(
        words, QRectF(left, middle - look.BADGE / 2, look.BADGE, look.BADGE), "muted", look.BADGE_SIZE, QFont.DemiBold,
        Qt.AlignHCenter, ground="field", radius=look.BADGE_RADIUS,
    )


def pill(words: str, right: float, middle: float, base: QFont) -> Drawn:
    """「缺」這種標記

    Args:
        words: 標什麼
        right: 右緣
        middle: 上下的中間在哪裡
        base: 清單的字型
    """
    width = width_of(words, base, look.CAPTION_SIZE, QFont.DemiBold) + 2 * look.PILL_PAD
    return Drawn(
        words, QRectF(right - width, middle - look.PILL_HEIGHT / 2, width, look.PILL_HEIGHT), "warn", look.CAPTION_SIZE,
        QFont.DemiBold, Qt.AlignHCenter, ground="warn_ground", radius=look.PILL_HEIGHT // 2,
    )


def button(words: str, right: float, middle: float, base: QFont, lit: bool) -> Drawn:
    """清單上的一顆按鈕：跟一般的按鈕一樣大，上下疊著才對得齊

    Args:
        words: 按鈕上的字
        right: 右緣
        middle: 上下的中間在哪裡
        base: 清單的字型
        lit: 這一列亮著；底色深一點，才看得出是按鈕
    """
    width = width_of(words, base) + 2 * look.BUTTON_PAD
    return Drawn(
        words, QRectF(right - width, middle - look.CONTROL_HEIGHT / 2, width, look.CONTROL_HEIGHT), align=Qt.AlignHCenter,
        ground="button_hover" if lit else "button", radius=look.CONTROL_RADIUS,
    )


class RowPainter(QStyledItemDelegate):
    """畫一種清單的每一列；子類別寫 height 與 texts"""

    radius = look.CARD_RADIUS  # 選到與滑過的底，圓角多大
    pad = look.PAD             # 選到與滑過的底，離清單左右多遠

    def height(self, data: Any) -> int:
        """這一列多高"""
        raise NotImplementedError

    def texts(self, data: Any, box: QRectF, state: RowState) -> List[Drawn]:
        """這一列的每一段字

        Args:
            data: 這一列的內容（Line.data）
            box: 這一列的底色範圍，左右貼齊清單的對齊線
            state: 選到了沒有、是不是亮著
        """
        raise NotImplementedError

    def font(self) -> QFont:
        """清單的字型，量字寬用"""
        return self.parent().font()

    def sizeHint(self, option, index) -> QSize:
        """列高；寬度跟著清單"""
        return QSize(0, self.height(index.data(_LINE).data))

    def paint(self, painter: QPainter, option, index):
        """底色、每一段字，鍵盤走到時加外框"""
        view, line = self.parent(), index.data(_LINE)
        box, state = view.box(option.rect), view.state_of(index.row(), bool(option.state & QStyle.State_MouseOver))
        ground = box.intersected(QRectF(view.viewport().rect()))  # 有捲軸時停在捲軸前面，右邊的圓角才完整
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if (state.chosen or state.lit) and not line.heading:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(look.colors().selected if state.chosen else look.colors().hover))
            painter.drawRoundedRect(ground, self.radius, self.radius)
        for text in self.texts(line.data, box, state):
            text.draw(painter, view.font())
        if view.outlined_row() == index.row():
            inside = look.FOCUS_WIDTH / 2
            painter.setPen(QPen(QColor(look.colors().accent_text), look.FOCUS_WIDTH))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(ground.adjusted(inside, inside, -inside, -inside), self.radius, self.radius)
        painter.restore()

    def helpEvent(self, event, view, option, index) -> bool:
        """停在截短的字上面時寫出全文"""
        if event.type() == QEvent.ToolTip and index.isValid():
            for text in view.texts_in(index.row()):
                if text.box.contains(QPointF(event.pos())) and text.is_cut(view.font()):
                    QToolTip.showText(event.globalPos(), text.words, view)
                    return True
        QToolTip.hideText()
        return True


class Press(NamedTuple):
    """滑鼠左鍵按下去的那一刻：哪一列（key，不記第幾列：放開之前清單可能重寫）、在清單的哪裡、哪一塊，那一列本來就選到了"""
    key: Any
    place: QPointF
    zone: str
    was_chosen: bool


class DrawnList(QListWidget):
    """自己畫每一列的清單"""

    picked = Signal(object)  # 人選了一列：它的 key；choose 選的不送

    def __init__(self, name: Words, painter: Type[RowPainter], follow: bool = False):
        """
        Args:
            name: 這份清單叫什麼（給螢幕閱讀器）
            painter: 怎麼畫每一列
            follow: 鍵盤走到就是選到；不是時按 Enter 或空白鍵才選
        """
        super().__init__()
        self._name, self._follow, self._chosen, self._filling = name, follow, None, False
        self._pressed: Optional[Press] = None
        self._painter = painter(self)
        self.setItemDelegate(self._painter)
        self.setAccessibleName(written(name))
        self.setFrameShape(QFrame.NoFrame)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.currentItemChanged.connect(self._moved)

    # --- 內容 ---

    def fill(self, lines: Sequence[Line], chosen: Any = None):
        """換上每一列；捲到哪裡、鍵盤走到哪一列都留著

        Args:
            lines: 由上到下的每一列
            chosen: 選到的是哪一列（key）；沒有時為 None
        """
        place, current = self.verticalScrollBar().value(), self.current_key()
        self._filling = True
        self.clear()
        for line in lines:
            item = QListWidgetItem()
            item.setData(_LINE, line)
            item.setData(Qt.AccessibleTextRole, line.spoken)
            is_reachable = line.reachable or not line.heading
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable if is_reachable else Qt.NoItemFlags)
            self.addItem(item)
        self._chosen = chosen
        self.setCurrentRow(self._row_of(chosen if self._follow or self._row_of(current) < 0 else current))
        self._filling = False
        self.verticalScrollBar().setValue(place)

    def choose(self, key: Any):
        """選到這一列並捲到看得到，不算人選的"""
        self._chosen = key
        self.go_to(key)
        self.viewport().update()

    def go_to(self, key: Any):
        """鍵盤走到這一列並捲到看得到，不算人選的"""
        self._filling = True
        self.setCurrentRow(self._row_of(key))
        self._filling = False
        if self.currentItem():
            self.scrollToItem(self.currentItem())

    def chosen(self) -> Any:
        """選到的那一列的 key；沒有時為 None"""
        return self._chosen

    def current_key(self) -> Any:
        """鍵盤走到的那一列的 key；沒有時為 None"""
        item = self.currentItem()
        return item.data(_LINE).key if item else None

    def line(self, row: int) -> Line:
        """第幾列"""
        return self.item(row).data(_LINE)

    def _row_of(self, key: Any) -> int:
        """這個 key 在第幾列；沒有時為 -1"""
        return next((row for row in range(self.count()) if key is not None and self.line(row).key == key), -1)

    # --- 給 RowPainter 與量版面的 ---

    def box(self, rect: QRect) -> QRectF:
        """一列的底色範圍：貼齊清單的左右兩條線，不管有沒有捲軸"""
        pad = self._painter.pad
        return QRectF(pad, rect.top() + 1, self.width() - 2 * pad, rect.height() - 2)

    def state_of(self, row: int, hovered: bool = False) -> RowState:
        """第幾列現在的樣子"""
        chosen = self._chosen is not None and self.line(row).key == self._chosen
        return RowState(chosen, hovered or self.outlined_row() == row)

    def texts_in(self, row: int) -> List[Drawn]:
        """第幾列畫出來的每一段字與位置"""
        return self._painter.texts(self.line(row).data, self.box(self.visualItemRect(self.item(row))), self.state_of(row))

    def outlined_row(self) -> int:
        """鍵盤外框畫在第幾列；不是用鍵盤移到這裡時為 -1"""
        return self.currentRow() if self.property("tabbed") else -1

    # --- 人的操作 ---

    def keyPressEvent(self, event):
        """Enter 與空白鍵選鍵盤走到的那一列，按著不放只算一次；其他的（上下、翻頁）照清單本來的"""
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            if self.currentItem() and not event.isAutoRepeat():
                self.press(self.currentRow())
        else:
            super().keyPressEvent(event)

    def press(self, row: int):
        """用鍵盤按這一列；預設是選它"""
        self.pick(row)

    def click(self, row: int, _place: QPointF):
        """用滑鼠點這一列；預設是選它

        Args:
            row: 第幾列
            _place: 點在清單的哪裡
        """
        self.pick(row)

    def pick(self, row: int):
        """選這一列；選到的就是它時不再送一次，標題選不到"""
        key = self.line(row).key
        if self.line(row).heading:
            return
        if key != self._chosen or not self._follow:
            self._chosen = key
            self.viewport().update()
            self.picked.emit(key)

    def mousePressEvent(self, event):
        """記住按的是哪一列"""
        self._remember_press(event)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        """在按下的那一列放開才算點了它；按著的時候清單重寫過，同一個地方可能已經是別列"""
        pressed, self._pressed = self._pressed, None
        super().mouseReleaseEvent(event)
        if pressed and event.button() == Qt.LeftButton and self._is_at(pressed.key, event.position()):
            self.click(self._row_at(event.position()), event.position())

    def _remember_press(self, event) -> Optional[Press]:
        """記住滑鼠左鍵按在哪裡；按的是別的鍵，或那裡沒有列時為 None"""
        row, place = self._row_at(event.position()), event.position()
        self._pressed = None
        if event.button() == Qt.LeftButton and row >= 0:
            key = self.line(row).key
            self._pressed = Press(key, place, self._zone_at(row, place), key == self._chosen)
        return self._pressed

    def _is_at(self, key: Any, place: QPointF) -> bool:
        """清單的這裡現在是這一列"""
        row = self._row_at(place)
        return row >= 0 and self.line(row).key == key

    def _row_at(self, place: QPointF) -> int:
        """清單的這裡是第幾列；沒有時為 -1"""
        item = self.itemAt(place.toPoint())
        return self.row(item) if item else -1

    def _zone_at(self, _row: int, _place: QPointF) -> str:
        """點在這一列的哪一塊；整列都一樣時是空字串"""
        return ""

    def focusInEvent(self, event):
        """還沒有走到哪一列時從第一列開始，看得出現在在哪裡"""
        super().focusInEvent(event)
        if not self.currentItem():
            self._filling = True
            self.setCurrentRow(next((row for row in range(self.count()) if not self.line(row).heading), -1))
            self._filling = False

    def changeEvent(self, event):
        """換語言時重寫名稱；換外觀時整份重畫"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange:
            self.setAccessibleName(written(self._name))
            for row in range(self.count()):
                self.item(row).setData(Qt.AccessibleTextRole, self.line(row).spoken)
        self.viewport().update()

    def event(self, event) -> bool:
        """鍵盤外框出現與消失時重畫"""
        handled = super().event(event)
        if event.type() == QEvent.DynamicPropertyChange:
            self.viewport().update()
        return handled

    def _moved(self, item: Optional[QListWidgetItem], _before: Optional[QListWidgetItem]):
        """鍵盤或滑鼠走到另一列"""
        if self._follow and not self._filling and item:
            self.pick(self.row(item))


def search_in(field: SearchField, drawn: DrawnList, write: Callable[[], Any]) -> None:
    """把找東西的欄位接上底下的清單

    打一個字就重寫清單，最像的在最上面；清掉就捲回選到的那一列。按 Enter 等於按最上面那一列，按下鍵走進清單：
    打了字時到最上面那一列，沒打字時到選到的那一列。

    Args:
        field: 找東西的欄位
        drawn: 底下的清單
        write: 照 field 的文字以 drawn.fill 重寫每一列，最像的在最上面
    """
    def typed(words: str):
        """打了一個字，或清掉"""
        write()
        if words.strip():
            drawn.scrollToTop()
        else:
            drawn.choose(drawn.chosen())

    def enter():
        """按了 Enter"""
        if field.text().strip() and drawn.count():
            drawn.press(0)

    def go_down():
        """按了下鍵"""
        if drawn.count():
            drawn.go_to(drawn.line(0).key if field.text().strip() else drawn.chosen())
            drawn.setFocus(Qt.TabFocusReason)
    field.typed.connect(typed)
    field.returnPressed.connect(enter)
    field.down.connect(go_down)
