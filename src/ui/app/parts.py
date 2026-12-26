# -*- coding: utf-8 -*-
"""
新視窗共用的元件：文字、按鈕、欄位、選單、卡片、標題列與一整頁

每一頁都用這裡的元件排（清單在 ui/app/rows.py），不直接建 QLabel、QPushButton、QLineEdit、QMenu，這樣每個元件都：
    - 切換介面語言時自己換文字（給 phrase("…")；曲名這類資料直接給字串）
    - 換外觀時自己換圖示的顏色
    - Enter 與空白鍵都按得下去

使用範例：
    from ui.app.parts import Card, Page, Text
    page = Page(phrase("window.settings"))
    page.add(Text(phrase("window.upload.only_here"), "muted"))
"""
from typing import Any, Callable, Optional, Sequence, Tuple, Union
from PySide6.QtCore import QEvent, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout, QLineEdit, QMenu, QPushButton, QScrollArea, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)
from core.locale import Phrase, phrase, written
from ui.app import look
from ui.app.icons import icon, pixmap

# 畫面上的一段文字：介面文字是 Phrase，換語言時重寫；曲名這類資料是字串
Words = Union[str, Phrase]

# Qt 替選單算的寬度跟字剛好一樣寬，有的字型還少一兩點，多留一些
_SPARE = QSize(4, 0)


def beside(*facts: Words) -> Words:
    """幾件事寫成一行，中間空開：「18 份分譜　總譜」；空字串的略過"""
    line, *rest = [fact for fact in facts if fact != ""] or [""]
    for fact in rest:
        line = phrase("window.beside", left=line, right=fact)
    return line


class _Worded:
    """寫著字的元件共用：切換介面語言時自己重寫"""

    def set_words(self, words: Words):
        """換上這段文字"""
        self._words = words
        self.setText(written(words))

    def changeEvent(self, event):
        """換語言時重寫"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange:
            self.set_words(self._words)


class _Pressable:
    """按得到的元件共用：按 Enter 等於按下去（Qt 只認空白鍵）"""

    def keyPressEvent(self, event):
        """Enter 按下去；按著不放只算一次"""
        if event.key() not in (Qt.Key_Return, Qt.Key_Enter):
            super().keyPressEvent(event)
        elif not event.isAutoRepeat():
            self._press()

    def _press(self):
        """按 Enter 時做什麼"""
        self.click()


class Text(_Worded, QLabel):
    """一段文字"""

    def __init__(self, words: Words, role: str = ""):
        """
        Args:
            words: 文字
            role: 樣式表的 role：title、strong、muted、caption；空字串是內文
        """
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        self.setProperty("role", role)
        self.set_words(words)


class ShortText(Text):
    """放不下時截短、停在上面看得到全文，不把旁邊的按鈕擠出去；給長度不一定的資料用"""

    def set_words(self, words: Words):
        """換一段文字，全文也放進提示"""
        super().set_words(words)
        self.setToolTip(self.text())

    def minimumSizeHint(self) -> QSize:
        """可以縮到完全沒有寬度"""
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, event):
        """畫放得下的那一段，後面接刪節號"""
        painter = QPainter(self)
        shown = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.contentsRect().width())
        self.style().drawItemText(
            painter, self.contentsRect(), self.alignment(), self.palette(), self.isEnabled(), shown, QPalette.WindowText,
        )


class PushButton(_Worded, _Pressable, QPushButton):
    """有字的按鈕"""

    def __init__(self, words: Words, action: Callable[[], Any], kind: str = "plain", icon_name: str = ""):
        """
        Args:
            words: 按鈕上的字
            action: 按了做什麼
            kind: 樣式表的 kind：plain、main（這一頁最主要的那顆）、danger（會刪掉東西）、toast
            icon_name: 字左邊的圖示（icons 的名稱）；沒有時為空字串
        """
        super().__init__()
        self._icon_name = icon_name
        if icon_name:
            self.setIconSize(QSize(look.ICON, look.ICON))
            self.setIcon(icon(icon_name, look.ICON))
        self.setProperty("kind", kind)
        self.setCursor(Qt.PointingHandCursor)
        self.set_words(words)
        self.clicked.connect(lambda: action())

    def changeEvent(self, event):
        """換外觀時圖示重新上色"""
        super().changeEvent(event)
        if event.type() == QEvent.StyleChange and self._icon_name:
            self.setIcon(icon(self._icon_name, look.ICON))


class RailButton(_Worded, _Pressable, QToolButton):
    """最左欄的按鈕：圖示在上、字在下"""

    def __init__(self, icon_name: str, words: Words, action: Callable[[], Any], checkable: bool = False):
        """
        Args:
            icon_name: icons 的圖示名稱
            words: 圖示下面的字
            action: 按了做什麼
            checkable: 是不是一個地方（人在那裡時亮著）
        """
        super().__init__()
        self._icon_name = icon_name
        self.set_words(words)
        self.setIcon(icon(icon_name, look.RAIL_ICON))
        self.setIconSize(QSize(look.RAIL_ICON, look.RAIL_ICON))
        self.setProperty("kind", "rail")
        self.setCheckable(checkable)
        self.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(look.RAIL_BUTTON_HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.clicked.connect(lambda: action())

    def changeEvent(self, event):
        """換外觀時圖示重新上色"""
        super().changeEvent(event)
        if event.type() == QEvent.StyleChange:
            self.setIcon(icon(self._icon_name, look.RAIL_ICON))


class Choice(_Pressable, QComboBox):
    """幾個裡面選一個"""

    chosen = Signal(object)  # 人選了另一個時送出它的值；set_value 換的不送

    def __init__(self, name: Words, options: Sequence[Tuple[Any, Words]], value: Any):
        """
        Args:
            name: 這一欄叫什麼（給螢幕閱讀器）
            options: 依顯示順序列出（值，顯示的字）
            value: 一開始選的值
        """
        super().__init__()
        self._name, self._options, self._value = name, tuple(options), value
        for _value, words in self._options:
            self.addItem(written(words))
        self.set_value(value)
        self.setAccessibleName(written(name))
        self.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.setMinimumWidth(look.CHOICE_WIDTH)
        self.setCursor(Qt.PointingHandCursor)
        self.activated.connect(self._choose)

    def value(self) -> Any:
        """現在選的值"""
        return self._value

    def set_value(self, value: Any):
        """換成某個值，不算人選的"""
        self._value = value
        self.setCurrentIndex([option for option, _words in self._options].index(value))

    def changeEvent(self, event):
        """換語言時每一項重寫"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange:
            self.setAccessibleName(written(self._name))
            for index, (_value, words) in enumerate(self._options):
                self.setItemText(index, written(words))

    def sizeHint(self) -> QSize:
        """放得下最長的那一項"""
        return super().sizeHint() + _SPARE

    def minimumSizeHint(self) -> QSize:
        """同 sizeHint：字不截短"""
        return super().minimumSizeHint() + _SPARE

    def wheelEvent(self, event):
        """滾輪留給整頁捲動，經過時不會改到值"""
        event.ignore()

    def paintEvent(self, event):
        """右邊畫一個向下的箭頭（樣式表的箭頭只收檔案，不能跟著外觀換顏色）"""
        super().paintEvent(event)
        arrow = pixmap("down", look.ICON, look.colors().muted, self.devicePixelRatioF())
        QPainter(self).drawPixmap(self.width() - look.ICON - look.INSET, (self.height() - look.ICON) // 2, arrow)

    def _press(self):
        """按 Enter 打開選單"""
        self.showPopup()

    def _choose(self, index: int):
        """人選了一項；跟原本的一樣時不算"""
        value = self._options[index][0]
        if value != self._value:
            self._value = value
            self.chosen.emit(value)


class Field(QLineEdit):
    """打字的欄位；叫什麼寫在上面或左邊，另外給 Text"""

    def __init__(self, name: Words, typed: Callable[[str], Any], hint: Words = ""):
        """
        Args:
            name: 這一欄叫什麼（給螢幕閱讀器）
            typed: 人每打一個字就以整段文字呼叫；程式 setText 的不算
            hint: 空著時的提示
        """
        super().__init__()
        self._name, self._hint = name, hint
        self.setAcceptDrops(False)  # 拖進視窗的檔案交給主視窗，不當成文字貼進來
        self.textEdited.connect(typed)
        self._write()

    def keyPressEvent(self, event):
        """Enter 到這裡為止，不讓外面的清單再當成按了那一列"""
        super().keyPressEvent(event)
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            event.accept()

    def changeEvent(self, event):
        """換語言時重寫名稱與提示"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange:
            self._write()

    def _write(self):
        """照現在的語言寫名稱與提示"""
        self.setAccessibleName(written(self._name))
        self.setPlaceholderText(written(self._hint))


def open_menu(owner: QWidget, place: QPoint, entries: Sequence[Optional[Tuple[Words, Callable[[], Any]]]]) -> None:
    """在一個地方打開選單，選了或點別處就收起來

    Args:
        owner: 從哪個元件打開；關掉後焦點回到它
        place: 左上角在 owner 裡的哪裡
        entries: 由上到下的每一項：（字，選了做什麼）；None 是分隔線
    """
    menu = QMenu(owner)
    menu.setAttribute(Qt.WA_TranslucentBackground)  # 圓角外面透明
    menu.setWindowFlags(menu.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
    for entry in entries:
        if entry is None:
            menu.addSeparator()
        else:
            words, action = entry
            menu.addAction(written(words)).triggered.connect(lambda _checked=False, action=action: action())
    menu.aboutToHide.connect(menu.deleteLater)
    menu.popup(owner.mapToGlobal(place))


def panel(ground: str, layout: QLayout) -> QFrame:
    """一塊底色

    Args:
        ground: 樣式表的 ground
        layout: 裡面怎麼排
    """
    frame = QFrame()
    frame.setProperty("ground", ground)
    frame.setLayout(layout)
    return frame


def row(*items: Optional[QWidget], margin: int = 0) -> QHBoxLayout:
    """由左到右排一列，之間留 GAP

    Args:
        items: 元件；None 是把後面的推到右邊的空白
        margin: 左右的邊距
    """
    line = QHBoxLayout()
    line.setSpacing(look.GAP)
    line.setContentsMargins(margin, 0, margin, 0)
    for item in items:
        if item is None:
            line.addStretch(1)
        else:
            line.addWidget(item)
    return line


def column(spacing: int = 0, margins: Tuple[int, int, int, int] = (0, 0, 0, 0)) -> QVBoxLayout:
    """由上到下排

    Args:
        spacing: 之間留多少
        margins: 左、上、右、下的邊距
    """
    stack = QVBoxLayout()
    stack.setSpacing(spacing)
    stack.setContentsMargins(*margins)
    return stack


def band(*items: Optional[QWidget], ground: str = "side") -> QFrame:
    """每一欄最上面那一排：高度與左右邊距都一樣，隔著欄看過去是一直線

    Args:
        items: 同 row
        ground: 樣式表的 ground；整欄同一個底色的，跟著那一欄
    """
    frame = panel(ground, row(*items, margin=look.PAD))
    frame.setFixedHeight(look.TOP)
    return frame


class _Scroll(QScrollArea):
    """一頁的內容：靠左，太長時上下捲；視窗很寬時停在 CONTENT_WIDTH，不把一行拉得太長"""

    def __init__(self, body: QWidget):
        """
        Args:
            body: 內容
        """
        super().__init__()
        self.setWidgetResizable(True)
        self.setAlignment(Qt.AlignLeft)
        self.setFocusPolicy(Qt.NoFocus)  # 用鍵盤移到裡面的元件時自己會捲過去
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWidget(body)

    def resizeEvent(self, event):
        """只比上限寬一點點時放滿，右緣才不會跟上面那排差一點點"""
        room = self.viewport().width()
        self.widget().setMaximumWidth(room if room <= look.CONTENT_WIDTH + 2 * look.PAD else look.CONTENT_WIDTH)
        super().resizeEvent(event)


class Card(QFrame):
    """一張卡片：標題，底下一列一項，左邊是名稱、右邊是控制項；控制項上下對齊、一樣寬"""

    def __init__(self, title: Words):
        """
        Args:
            title: 標題
        """
        super().__init__()
        self.setProperty("ground", "card")
        self._lines = QGridLayout()
        self._lines.setHorizontalSpacing(look.ROW_GAP)
        self._lines.setVerticalSpacing(look.ROW_GAP)
        self._lines.setColumnMinimumWidth(0, look.NAME_WIDTH)
        self._lines.setColumnStretch(2, 1)
        inside = column(look.SECTION_GAP, (look.PAD,) * 4)
        inside.addWidget(Text(title, "strong"))
        inside.addLayout(self._lines)
        self.setLayout(inside)

    def add_line(self, name: Words, control: QWidget):
        """加一列

        Args:
            name: 左邊的名稱
            control: 右邊的控制項
        """
        line = self._lines.count() // 2
        self._lines.addWidget(Text(name), line, 0)
        self._lines.addWidget(control, line, 1)


class Page(QWidget):
    """只有一欄的一頁：上面是標題列，下面的內容由上到下排，太長時捲動"""

    def __init__(self, title: Words):
        """
        Args:
            title: 標題
        """
        super().__init__()
        self._contents = column(look.PAD, (look.PAD,) * 4)
        self._contents.addStretch(1)
        whole = column()
        whole.addWidget(band(Text(title, "title"), None))
        whole.addWidget(_Scroll(panel("canvas", self._contents)), 1)
        self.setLayout(whole)

    def add(self, content: QWidget):
        """在最下面加一段內容，例如一張卡片"""
        self._contents.insertWidget(self._contents.count() - 1, content)
