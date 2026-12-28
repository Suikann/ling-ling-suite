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
from typing import Any, Callable, List, NamedTuple, Optional, Sequence, Tuple, Type, Union
from PySide6.QtCore import (
    QAbstractListModel, QEvent, QItemSelectionModel, QModelIndex, QPoint, QPointF, QRect, QRectF, QSize, QTimer, Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QListView, QScrollArea, QStyle, QStyledItemDelegate, QToolTip,
)
from core.locale import phrase, written
from ui.app import look
from ui.app.icons import pixmap
from ui.app.parts import SearchField, Words

# 兩行字離列的上下緣，上面、下面那一行各多高；說明與後面的警示隔多遠，說明至少留多寬才寫
_LINE_EDGE, _NAME_LINE, _BELOW_LINE = 6, 21, 18
_ASIDE, _LEAST = 12, 40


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
        kept: 截短時留著的結尾，前面的字先讓：聲部的編號「 II」；words 以它結尾
        ground: 字底下鋪的顏色的用途；不鋪時為空字串
        radius: 鋪的圓角
        pad: 字離 box 左右多遠
        icon: 改畫這個圖示（ui/app/icons.py）在 box 的正中間，words 是它叫什麼；畫字時為空字串
        icon_size: 圖示多大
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
    icon_size: int = look.ICON
    kept: str = ""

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

    def shown(self, base: QFont) -> str:
        """畫出來的字：放不下時截短，留著 kept"""
        if not self.short or not self.is_cut(base):
            return self.words
        metrics, room = QFontMetricsF(self.font(base)), self.room().width()
        kept = self.kept if metrics.horizontalAdvance(f"…{self.kept}") < room else ""
        head = self.words.removesuffix(kept) + ("…" if kept else "")  # 前面只差一點點放得下時也要看得出截短了
        return metrics.elidedText(head, Qt.ElideRight, room + 0.5 - metrics.horizontalAdvance(kept)) + kept

    def draw(self, painter: QPainter, base: QFont) -> None:
        """畫出來；放不下時截短"""
        if self.ground:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(getattr(look.colors(), self.ground)))
            painter.drawRoundedRect(self.box, self.radius, self.radius)
        if self.icon:
            place = QRectF(0, 0, self.icon_size, self.icon_size)
            place.moveCenter(self.box.center())
            color = getattr(look.colors(), self.color)
            painter.drawPixmap(place.topLeft(), pixmap(self.icon, self.icon_size, color, painter.device().devicePixelRatioF()))
            return
        font, room = self.font(base), self.room()
        painter.setFont(font)
        painter.setPen(QColor(getattr(look.colors(), self.color)))
        painter.drawText(room, self.align | Qt.AlignVCenter, self.shown(base))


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


def check_words(is_checked: Optional[bool]) -> Words:
    """勾選的方塊現在怎麼樣，給螢幕閱讀器；None 是底下的只勾了一部分"""
    return phrase("window.check.partly" if is_checked is None else "window.check.on" if is_checked else "window.check.off")


def check_box(is_checked: Optional[bool], left: float, middle: float, is_locked: bool = False) -> Drawn:
    """勾選的方塊：勾了是實心的，沒勾是空框，底下的只勾了一部分是一條橫線；名稱從方塊左緣往右 look.CHECK_ROOM 開始寫

    Args:
        is_checked: 勾了沒有；None 是底下的只勾了一部分
        left: 左緣
        middle: 上下的中間在哪裡
        is_locked: 現在改不得，顏色跟按不下去的按鈕一樣淡
    """
    box, words = QRectF(left, middle - look.CHECK / 2, look.CHECK, look.CHECK), written(check_words(is_checked))
    if is_checked is False:
        return Drawn(words, box, "muted", icon="box", icon_size=look.CHECK_ICON)
    color, ground = ("muted", "field") if is_locked else ("on_accent", "accent")
    return Drawn(
        words, box, color, ground=ground, radius=look.CHECK_RADIUS, icon="minus" if is_checked is None else "tick",
        icon_size=look.CHECK,
    )


def two_lines(left: float, right: float, box: QRectF) -> Tuple[QRectF, QRectF]:
    """兩行字的一列（look.TWO_LINE_ROW）：上面那一行的名稱、下面那一行的說明各在哪裡

    Args:
        left: 字的左緣
        right: 字最多到哪裡
        box: 這一列
    """
    return (
        QRectF(left, box.top() + _LINE_EDGE, right - left, _NAME_LINE),
        QRectF(left, box.bottom() - _LINE_EDGE - _BELOW_LINE, right - left, _BELOW_LINE),
    )


def about_and_warning(
    about: str, warning: str, box: QRectF, base: QFont, share: float = 0, color: str = "warn",
) -> List[Drawn]:
    """說明，後面接著警示，寫在同一行；放不下時說明先縮，警示留著

    Args:
        about: 說明；沒有時是空字串
        warning: 警示；沒有時是空字串
        box: 這一行
        base: 清單的字型
        share: 說明也要看得到的（跟警示一樣是一串名稱），放不下時至少分到這一行的幾成；省略時可以縮到不見
        color: 警示的顏色；只是要留著、不是警示的給 muted
    """
    if not warning:
        return [Drawn(about, box, "muted", look.CAPTION_SIZE, short=True)] if about else []
    needed = width_of(about, base, look.CAPTION_SIZE)
    room = max(box.width() - width_of(warning, base, look.CAPTION_SIZE) - _ASIDE, box.width() * share - _ASIDE)
    used = 0 if not about or room < min(needed, _LEAST) else min(needed, room) + _ASIDE
    texts = [Drawn(warning, box.adjusted(used, 0, 0, 0), color, look.CAPTION_SIZE, short=True)]
    if used:
        place = QRectF(box.left(), box.top(), used - _ASIDE, box.height())
        texts.append(Drawn(about, place, "muted", look.CAPTION_SIZE, short=True))
    return texts


def button_width(words: str, base: QFont) -> float:
    """清單上的一顆按鈕要多寬"""
    return width_of(words, base) + 2 * look.BUTTON_PAD


def button(words: str, right: float, middle: float, base: QFont, lit: bool, width: float = 0) -> Drawn:
    """清單上的一顆按鈕：跟一般的按鈕一樣大，上下疊著才對得齊

    Args:
        words: 按鈕上的字
        right: 右緣
        middle: 上下的中間在哪裡
        base: 清單的字型
        lit: 這一列亮著；底色深一點，才看得出是按鈕
        width: 多寬；每一列的字不同時給最寬的那一種（button_width），省略時照字
    """
    width = width or button_width(words, base)
    return Drawn(
        words, QRectF(right - width, middle - look.CONTROL_HEIGHT / 2, width, look.CONTROL_HEIGHT), align=Qt.AlignHCenter,
        ground="button_hover" if lit else "button", radius=look.CONTROL_RADIUS,
    )


class RowPainter(QStyledItemDelegate):
    """畫一種清單的每一列；子類別寫 height 與 texts"""

    radius = look.CARD_RADIUS  # 選到與滑過的底，圓角多大
    pad = look.PAD             # 選到與滑過的底，離清單左右多遠
    marks_chosen = True        # 選到的那一列要不要鋪底；選到只是打字打在那裡的不必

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

    def tiles(self, _data: Any, _box: QRectF) -> List[Tuple[QRectF, str, int]]:
        """底下鋪的方塊，上面有好幾段字（日期方塊）；只有一段字的寫在那段字的 ground

        Returns:
            每一塊：在哪裡、顏色的用途（look.Colors 的欄位）、圓角
        """
        return []

    def font(self) -> QFont:
        """清單的字型，量字寬用"""
        return self.parent().font()

    def sizeHint(self, option, index) -> QSize:
        """列高；寬度跟著清單"""
        return QSize(0, self.height(self.parent().line(index.row()).data))

    def paint(self, painter: QPainter, option, index):
        """底色、每一段字，鍵盤走到時加外框"""
        view, line = self.parent(), self.parent().line(index.row())
        box, state = view.box(option.rect), view.state_of(index.row(), bool(option.state & QStyle.State_MouseOver))
        ground = box.intersected(QRectF(view.viewport().rect()))  # 有捲軸時停在捲軸前面，右邊的圓角才完整
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        is_chosen = state.chosen and self.marks_chosen
        if (is_chosen or state.lit) and not line.heading:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(look.colors().selected if is_chosen else look.colors().hover))
            painter.drawRoundedRect(ground, self.radius, self.radius)
        painter.setPen(Qt.NoPen)
        for place, color, radius in self.tiles(line.data, box):
            painter.setBrush(QColor(getattr(look.colors(), color)))
            painter.drawRoundedRect(place, radius, radius)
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
    """滑鼠左鍵按下去的那一刻：哪一列（key，不記第幾列：放開之前清單可能重寫）、在清單的哪裡、哪一塊，那一列本來就選到了，與那一塊寫的是什麼"""
    key: Any
    place: QPointF
    zone: str
    was_chosen: bool
    promise: Any = None


class _Lines(QAbstractListModel):
    """DrawnList 的每一列，給 Qt 問的

    內容只留在 Python 這邊，不替每一列建 QListWidgetItem：清單常常整份重寫，那種物件由 Qt 與 Python 一起管，整份刪掉時
    當掉過一次。
    """

    def __init__(self, view: "DrawnList"):
        """
        Args:
            view: 哪一份清單
        """
        super().__init__(view)
        self.lines: List[Line] = []
        self._names: List[str] = []

    def replace(self, lines: Sequence[Line]) -> None:
        """整份換成 lines"""
        self.beginResetModel()
        self.lines, self._names = list(lines), [line.spoken for line in lines]
        self.endResetModel()

    def rename(self) -> None:
        """換了介面語言：叫法變了的那幾列通知 Qt；沒變的不通知，免得那一列正在打的字被換回原本的"""
        before, self._names = self._names, [line.spoken for line in self.lines]
        for row, (old, new) in enumerate(zip(before, self._names)):
            if old != new:
                self.dataChanged.emit(self.index(row), self.index(row), [Qt.AccessibleTextRole])

    def rowCount(self, parent=QModelIndex()) -> int:
        """幾列"""
        return 0 if parent.isValid() else len(self.lines)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Optional[str]:
        """只有給螢幕閱讀器的名稱；畫的由 RowPainter 直接拿 Line"""
        return self._names[index.row()] if role == Qt.AccessibleTextRole and index.isValid() else None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        """走不走得到：標題走不到，除非 reachable"""
        line = self.lines[index.row()] if index.isValid() else None
        is_reachable = line is not None and (line.reachable or not line.heading)
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable if is_reachable else Qt.NoItemFlags


class DrawnList(QListView):
    """自己畫每一列的清單

    count 到 editItem 的名稱照 QListWidget 的；一列的「項目」是它在清單的位置（QModelIndex），重寫清單之後就不算數，不要留著。
    """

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
        self._last: Any = None  # 滑鼠最近一次按的是哪一列（key），左右鍵都算
        self._lines, self._painter = _Lines(self), painter(self)
        self.setModel(self._lines)
        self.setItemDelegate(self._painter)
        self.setAccessibleName(written(name))
        self.setFrameShape(QFrame.NoFrame)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.selectionModel().currentChanged.connect(self._moved)

    # --- 每一列 ---

    def count(self) -> int:
        """有幾列"""
        return len(self._lines.lines)

    def item(self, row: int) -> Optional[QModelIndex]:
        """第幾列的項目；沒有那一列時為 None"""
        return self._lines.index(row) if 0 <= row < self.count() else None

    def row(self, item: QModelIndex) -> int:
        """項目在第幾列"""
        return item.row()

    def itemAt(self, place: QPoint) -> Optional[QModelIndex]:
        """清單的這裡是哪一項；沒有時為 None"""
        return self.item(self.indexAt(place).row())

    def visualItemRect(self, item: Optional[QModelIndex]) -> QRect:
        """一項在清單的哪裡；None 是空的範圍"""
        return self.visualRect(item) if item else QRect()

    def scrollToItem(self, item: QModelIndex) -> None:
        """捲到看得到這一項"""
        self.scrollTo(item)

    def editItem(self, item: QModelIndex) -> None:
        """在原地打開欄位改這一項（RowPainter 的 createEditor）"""
        self.edit(item)

    def currentRow(self) -> int:
        """鍵盤走到第幾列；沒有時為 -1"""
        return self.currentIndex().row()

    def currentItem(self) -> Optional[QModelIndex]:
        """鍵盤走到的那一項；沒有時為 None"""
        return self.item(self.currentRow())

    def setCurrentRow(self, row: int) -> None:
        """鍵盤走到第幾列；-1 是哪一列都不在"""
        self.selectionModel().setCurrentIndex(self._lines.index(row), QItemSelectionModel.NoUpdate)

    # --- 內容 ---

    def fill(self, lines: Sequence[Line], chosen: Any = None):
        """換上每一列；捲到哪裡、鍵盤走到哪一列都留著

        Args:
            lines: 由上到下的每一列
            chosen: 選到的是哪一列（key）；沒有時為 None
        """
        place, current = self.verticalScrollBar().value(), self.current_key()
        self._filling = True
        self.selectionModel().clear()  # 正在改的那一格先照打好的交出去，換掉之後就找不到是哪一列了
        self._lines.replace(lines)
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
        return self.line(self.currentRow()).key if self.currentItem() else None

    def line(self, row: int) -> Line:
        """第幾列的內容"""
        if row < 0:
            raise IndexError(row)  # Python 的 -1 是最後一列，這裡是沒有
        return self._lines.lines[row]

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
        """在按下的那一列放開才算點了它；按著的時候清單重寫過，同一個地方可能已經是別列，或寫的已經是別件事"""
        pressed, self._pressed = self._pressed, None
        super().mouseReleaseEvent(event)
        if pressed and event.button() == Qt.LeftButton and self._is_at(pressed.key, event.position()):
            row = self._row_at(event.position())
            if self._promise(row, pressed.zone) == pressed.promise:
                self.click(row, event.position())

    def mouseDoubleClickEvent(self, event):
        """連按兩下的第二下：還是剛剛按的那一列才算，中間清單可能重寫過"""
        if self._is_at(self._last, event.position()):
            super().mouseDoubleClickEvent(event)

    def _remember_press(self, event) -> Optional[Press]:
        """記住滑鼠按在哪一列；回傳的是左鍵的，按的是別的鍵、或那裡沒有列時為 None"""
        row, place = self._row_at(event.position()), event.position()
        self._pressed, self._last = None, self.line(row).key if row >= 0 else None
        if event.button() == Qt.LeftButton and row >= 0:
            zone = self._zone_at(row, place)
            self._pressed = Press(self._last, place, zone, self._last == self._chosen, self._promise(row, zone))
        return self._pressed

    def _promise(self, _row: int, _zone: str) -> Any:
        """按這一列的這一塊說好會做什麼：放開時說的不一樣了就不算；怎麼變都是同一件事的，例如選它，是 None"""
        return None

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
            self._lines.rename()
        self.viewport().update()

    def event(self, event) -> bool:
        """鍵盤外框出現與消失時重畫"""
        handled = super().event(event)
        if event.type() == QEvent.DynamicPropertyChange:
            self.viewport().update()
        return handled

    def _moved(self, item: QModelIndex, _before: QModelIndex):
        """鍵盤或滑鼠走到另一列"""
        if self._follow and not self._filling and item.isValid():
            self.pick(item.row())


class WholeList(DrawnList):
    """有幾列就多高的清單，放在一張卡片裡：捲的是外面整頁，用鍵盤走到的那一列要看得到"""

    def __init__(self, name: Words, painter: Type[RowPainter]):
        """
        Args:
            name: 清單叫什麼（給螢幕閱讀器）
            painter: 一列怎麼畫；每一列都是一行（look.LINE_ROW）
        """
        super().__init__(name, painter)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def fill(self, lines: Sequence[Line], chosen: Any = None):
        """換成這幾列，跟著變高變矮"""
        super().fill(lines, chosen)
        self.setFixedHeight(max(len(lines), 1) * look.LINE_ROW)

    def focusInEvent(self, event):
        """用鍵盤走進來：外面整頁捲到走到的那一列"""
        super().focusInEvent(event)
        QTimer.singleShot(0, self, self._show_current)

    def _moved(self, item: QModelIndex, before: QModelIndex):
        """走到另一列"""
        super()._moved(item, before)
        self._show_current()

    def _show_current(self):
        """清單有幾列就多高，捲的是外面整頁：用鍵盤走到的那一列要看得到"""
        page = self.parentWidget()
        while page is not None and not isinstance(page, QScrollArea):
            page = page.parentWidget()
        if page is not None and self.hasFocus() and self.currentItem():
            place = self.visualItemRect(self.currentItem())
            middle = self.viewport().mapTo(page.widget(), place.center())
            page.ensureVisible(middle.x(), middle.y(), 0, place.height())


def search_in(field: SearchField, drawn: DrawnList, write: Callable[[], Any], best: Callable[[], int] = lambda: 0) -> None:
    """把找東西的欄位接上底下的清單

    打一個字就重寫清單，最像的在最上面；清掉就捲回選到的那一列。按 Enter 等於按最上面那一列，按下鍵走進清單：
    打了字時到最上面那一列，沒打字時到選到的那一列。

    Args:
        field: 找東西的欄位
        drawn: 底下的清單
        write: 照 field 的文字以 drawn.fill 重寫每一列，最像的在最上面
        best: 按 Enter 等於按第幾列；省略時是最上面那一列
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
            drawn.press(best())

    def go_down():
        """按了下鍵"""
        if drawn.count():
            drawn.go_to(drawn.line(0).key if field.text().strip() else drawn.chosen())
            drawn.setFocus(Qt.TabFocusReason)
    field.typed.connect(typed)
    field.returnPressed.connect(enter)
    field.down.connect(go_down)
