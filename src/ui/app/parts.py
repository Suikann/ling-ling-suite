# -*- coding: utf-8 -*-
"""
新視窗共用的元件：文字、按鈕、選單、卡片、標題列與捲動區

每一頁都用這裡的元件排，不直接建 QLabel、QPushButton、QComboBox，這樣每個元件都：
    - 切換介面語言時自己換文字（給 phrase("…")；曲名這類資料直接給字串）
    - 換外觀時自己換圖示的顏色
    - 用鍵盤移到時才畫外框，Enter 與空白鍵都按得下去

使用範例：
    from ui.app.parts import Card, Choice, PushButton, Text, band
    page.addWidget(band(Text(phrase("window.settings"), "title"), None, PushButton(phrase("…"), save, kind="main")))
"""
from typing import Any, Callable, Optional, Sequence, Tuple, Union
from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout, QPushButton, QScrollArea, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)
from core.locale import Phrase
from ui.app import look
from ui.app.icons import icon, pixmap

# 畫面上的一段文字：介面文字是 Phrase，換語言時重寫；曲名這類資料是字串
Words = Union[str, Phrase]

_KEYBOARD_REASONS = (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
# 焦點只是暫時離開：切到別的視窗、打開自己的選單。回來時外框照舊
_PASSING_REASONS = (Qt.ActiveWindowFocusReason, Qt.PopupFocusReason, Qt.MenuBarFocusReason)
# 卡片裡項目名稱那一欄至少多寬，各張卡片的欄位才對得齊
_NAME_WIDTH = 120


def written(words: Words) -> str:
    """照現在的介面語言寫出來"""
    return words.text if isinstance(words, Phrase) else words


class _Pressable:
    """按得到的元件共用：用鍵盤移到時畫外框，按 Enter 等於按下去"""

    def focusInEvent(self, event):
        """以鍵盤移過來時畫外框；滑鼠點的、程式移過來的不畫"""
        super().focusInEvent(event)
        if event.reason() not in _PASSING_REASONS:
            self._outline(event.reason() in _KEYBOARD_REASONS)

    def focusOutEvent(self, event):
        """移走時拿掉外框"""
        super().focusOutEvent(event)
        if event.reason() not in _PASSING_REASONS:
            self._outline(False)

    def mousePressEvent(self, event):
        """改用滑鼠時拿掉外框"""
        self._outline(False)
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        """Enter 等於按下去（Qt 只認空白鍵）"""
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._press()
        else:
            super().keyPressEvent(event)

    def _press(self):
        """按 Enter 時做什麼"""
        self.click()

    def _outline(self, shown: bool):
        """畫上或拿掉外框"""
        if bool(self.property("tabbed")) != shown:
            self.setProperty("tabbed", shown)
            self.style().unpolish(self)
            self.style().polish(self)


class Text(QLabel):
    """一段文字"""

    def __init__(self, words: Words, role: str = ""):
        """
        Args:
            words: 文字
            role: 樣式表的 role：title、strong、muted、caption；空字串是內文
        """
        super().__init__(written(words))
        self.setTextFormat(Qt.PlainText)
        self.setProperty("role", role)
        self._words = words

    def set_words(self, words: Words):
        """換一段文字"""
        self._words = words
        self.setText(written(words))

    def changeEvent(self, event):
        """換語言時重寫"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange:
            self.set_words(self._words)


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


class PushButton(_Pressable, QPushButton):
    """有字的按鈕"""

    def __init__(self, words: Words, action: Callable[[], Any], kind: str = "plain"):
        """
        Args:
            words: 按鈕上的字
            action: 按了做什麼
            kind: 樣式表的 kind：plain、main（這一頁最主要的那顆）、danger（會刪掉東西）、toast
        """
        super().__init__(written(words))
        self.setProperty("kind", kind)
        self.setCursor(Qt.PointingHandCursor)
        self._words = words
        self.clicked.connect(lambda: action())

    def changeEvent(self, event):
        """換語言時重寫"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange:
            self.setText(written(self._words))


class RailButton(_Pressable, QToolButton):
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
        self._icon_name, self._words = icon_name, words
        self.setText(written(words))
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
        """換語言時重寫，換外觀時圖示重新上色"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange:
            self.setText(written(self._words))
        elif event.type() == QEvent.StyleChange:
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


def panel(ground: str, layout: Optional[QLayout] = None) -> QFrame:
    """一塊底色

    Args:
        ground: 樣式表的 ground
        layout: 裡面怎麼排
    """
    frame = QFrame()
    frame.setProperty("ground", ground)
    if layout is not None:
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
        ground: 底色
    """
    frame = panel(ground, row(*items, margin=look.PAD))
    frame.setFixedHeight(look.TOP)
    return frame


class Scroll(QScrollArea):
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
        self._lines.setColumnMinimumWidth(0, _NAME_WIDTH)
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
