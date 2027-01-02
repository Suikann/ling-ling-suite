# -*- coding: utf-8 -*-
"""
新視窗共用的元件：文字、按鈕、欄位、選單、卡片、標題列與一整頁

每一頁都用這裡的元件排（清單在 ui/app/rows.py，左邊收得起來的那一欄在 ui/app/side_list.py），不直接建 QLabel、
QPushButton、QLineEdit、QMenu，這樣每個元件都：
    - 切換介面語言時自己換文字（給 phrase("…")；曲名這類資料直接給字串）
    - 換外觀時自己換圖示的顏色
    - Enter 與空白鍵都按得下去

使用範例：
    from ui.app.parts import Card, Page, Text
    page = Page(phrase("window.settings"))
    page.add(Text(phrase("google.signed_in.done"), "muted"))
"""
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Callable, Iterable, List, Optional, Sequence, Tuple, Union
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, QStringListModel, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QKeySequence, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractButton, QComboBox, QCompleter, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout, QLineEdit, QMenu, QPushButton,
    QScrollArea, QSizePolicy, QStyle, QStyleOptionComboBox, QStyleOptionFrame, QStylePainter, QToolButton, QVBoxLayout, QWidget,
)
from core.catalog_display import text_key
from core.locale import Phrase, phrase, written
from ui.app import look
from ui.app.icons import icon, pixmap
from ui.voice_completer import attach_voice_completer

if TYPE_CHECKING:
    from ui.app.seen import Seen

# 畫面上的一段文字：介面文字是 Phrase，換語言時重寫；曲名這類資料是字串
Words = Union[str, Phrase]

# Qt 替選單算的寬度跟字剛好一樣寬，有的字型還少一兩點，多留一些
_SPARE = QSize(4, 0)
# 按鈕的圖示離字多遠（Qt 固定的）
_ICON_GAP = 4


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
        self._is_level = False
        self.set_words(words)

    def set_role(self, role: str):
        """換成另一種字：同一行有時是說明、有時是出了什麼事"""
        if self.property("role") != role:
            self.setProperty("role", role)
            self.style().unpolish(self)
            self.style().polish(self)

    def level(self) -> "Text":
        """跟按鈕排在同一列、靠上對齊時用：第一行跟按鈕的字一樣高，折成幾行也是。回傳自己"""
        self._is_level = True
        self._make_level()
        return self

    def changeEvent(self, event):
        """換字型時重新對齊"""
        super().changeEvent(event)
        if self._is_level and event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._make_level()

    def _make_level(self):
        """上下各留多少，一行字才跟按鈕一樣高"""
        spare = max(look.CONTROL_HEIGHT - _line_height(self.font().key(), self.text().isascii()), 0)
        self.setContentsMargins(0, spare // 2, 0, spare - spare // 2)


@lru_cache(maxsize=64)
def _line_height(font: str, is_ascii: bool) -> int:
    """一行字多高；中文字常由另一個字型補上，比字型自己說的高

    Args:
        font: 字型（QFont.key）
        is_ascii: 只有英文、數字
    """
    written_in = QFont()
    written_in.fromString(font)
    return QFontMetrics(written_in).boundingRect(QRect(0, 0, 100, 100), Qt.TextSingleLine, "x" if is_ascii else "曲").height()


class ShortText(Text):
    """放不下時截短、停在上面看得到全文，不把旁邊的按鈕擠出去；給長度不一定的資料用"""

    def __init__(self, words: Words, role: str = "", least: int = 0, elide: Qt.TextElideMode = Qt.ElideRight):
        """
        Args:
            words: 文字
            role: 同 Text
            least: 再擠也留這麼寬，本來就比它短的留到放得下；0 是可以縮到完全沒有寬度，旁邊要有別的字說得清楚
            elide: 截掉哪一段；路徑的開頭與結尾都要看得到，截中間（Qt.ElideMiddle）
        """
        self._least, self._elide = least, elide
        super().__init__(words, role)

    def set_words(self, words: Words):
        """換一段文字，全文也放進提示"""
        super().set_words(words)
        self.setToolTip(self.text())

    def minimumSizeHint(self) -> QSize:
        """最窄縮到多少"""
        return QSize(min(self._least, self.sizeHint().width()), super().minimumSizeHint().height())

    def paintEvent(self, event):
        """畫放得下的那一段，截掉的地方是刪節號"""
        painter = QPainter(self)
        shown = self.fontMetrics().elidedText(self.text(), self._elide, self.contentsRect().width())
        self.style().drawItemText(
            painter, self.contentsRect(), self.alignment(), self.palette(), self.isEnabled(), shown, QPalette.WindowText,
        )


class PushButton(_Worded, _Pressable, QPushButton):
    """有字的按鈕"""

    def __init__(
        self, words: Words, action: Callable[[], Any], kind: str = "plain", icon_name: str = "", tip: Words = "", spoken: Words = "",
    ):
        """
        Args:
            words: 按鈕上的字；放大縮小的加減號是空字串，只有圖示
            action: 按了做什麼
            kind: 樣式表的 kind：plain、main（這一頁最主要的那顆）、opened（它打開的那一頁正開著）、danger（會刪掉東西）、toast、zoom
            icon_name: 字左邊的圖示（icons 的名稱）；沒有時為空字串
            tip: 停在上面時寫什麼；只有圖示時也是它的名稱（給螢幕閱讀器）。字說得清楚時為空字串
            spoken: 螢幕閱讀器唸的名稱：好幾顆寫著一樣的字、看位置才分得出來時給；省略時唸上面的字
        """
        super().__init__()
        self._icon_name, self._icon_shown, self._tip, self._spoken = icon_name, bool(icon_name), tip, spoken
        self.setIconSize(QSize(look.ICON, look.ICON))
        self.setProperty("kind", kind)
        self._watch: Optional[Callable[[], "Seen"]] = None
        self._seen: Optional["Seen"] = None  # 按下時人看到的
        self._draw_icon()
        self.setCursor(Qt.PointingHandCursor)
        self.set_words(words)
        self.pressed.connect(self._remember)
        self.clicked.connect(lambda: self._do(action))

    def watch(self, seen: Callable[[], "Seen"]):
        """按下與放開之間背後換了內容時不做，說一聲

        Args:
            seen: 按下的那一刻人看到的是什麼（ui/app/seen.py）
        """
        self._watch = seen

    def _remember(self):
        """按下去了；按著移出去又移回來，還是同一次按"""
        if self._watch is not None and self._seen is None:
            self._seen = self._watch()

    def _do(self, action: Callable[[], Any]):
        """放開了"""
        seen, self._seen = self._seen, None
        (seen.only(action) if seen is not None else action)()

    def mousePressEvent(self, event):
        """重新按一次"""
        self._seen = None
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        """重新按一次；按著不放的不算"""
        if not event.isAutoRepeat():
            self._seen = None
        super().keyPressEvent(event)

    def set_words(self, words: Words):
        """換上這段文字；提示照介面語言重寫"""
        super().set_words(words)
        self.setToolTip(written(self._tip))
        self.setAccessibleName(written(self._spoken) or ("" if self.text() else self.toolTip()))

    def set_kind(self, kind: str):
        """換成另一種按鈕，例如變成這時最該做的那顆（main）；圖示跟著換顏色"""
        if kind != self.property("kind"):
            self.setProperty("kind", kind)
            self.style().unpolish(self)
            self.style().polish(self)
            self._draw_icon()

    def full_width(self) -> int:
        """連圖示要多寬，不管現在有沒有寫出圖示"""
        hidden = self._icon_name and not self._icon_shown
        return self.sizeHint().width() + (look.ICON + _ICON_GAP if hidden else 0)

    def show_icon(self, shown: bool):
        """放不下時只留字"""
        if self._icon_name and shown != self._icon_shown:
            self._icon_shown = shown
            self._draw_icon()

    def changeEvent(self, event):
        """換外觀時圖示重新上色"""
        super().changeEvent(event)
        if event.type() == QEvent.StyleChange:
            self._draw_icon()

    def _draw_icon(self):
        """照現在的顏色畫圖示；沒有圖示時什麼都不放"""
        on_accent = self.property("kind") == "main"
        self.setIcon(icon(self._icon_name, look.ICON, on_accent=on_accent) if self._icon_shown else QIcon())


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
        self.setIconSize(QSize(look.RAIL_ICON, look.RAIL_ICON))
        self.show_as(icon_name, words)
        self.setProperty("kind", "rail")
        self.setCheckable(checkable)
        self.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(look.RAIL_BUTTON_HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.clicked.connect(lambda: action())

    def show_as(self, icon_name: str, words: Words, urgent: bool = False):
        """換圖示與字

        Args:
            icon_name: icons 的圖示名稱
            words: 圖示下面的字
            urgent: 出了事，用警示的顏色
        """
        self._icon_name, self._urgent = icon_name, urgent
        self.set_words(words)
        self.setProperty("urgent", urgent)
        self.style().unpolish(self)
        self.style().polish(self)
        self._draw_icon()

    def sizeHint(self) -> QSize:
        """放得下字就好；Qt 另外在兩邊各留一個空白，四個字的就會把整欄撐寬"""
        words = self.fontMetrics().horizontalAdvance(self.text())
        return QSize(words + 2 * look.RAIL_BUTTON_PAD, super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:
        """同 sizeHint：字不截短"""
        return self.sizeHint()

    def changeEvent(self, event):
        """換外觀時圖示重新上色"""
        super().changeEvent(event)
        if event.type() == QEvent.StyleChange:
            self._draw_icon()

    def _draw_icon(self):
        """照現在的顏色畫圖示"""
        self.setIcon(icon(self._icon_name, look.RAIL_ICON, self._urgent))


class Choice(_Pressable, QComboBox):
    """幾個裡面選一個"""

    chosen = Signal(object)  # 人選了另一個時送出它的值；set_value 換的不送

    def __init__(
        self, name: Words, options: Sequence[Tuple[Any, Words]], value: Any, quiet: bool = False, shrinks: bool = False,
    ):
        """
        Args:
            name: 這一欄叫什麼（給螢幕閱讀器）
            options: 依顯示順序列出（值，顯示的字）
            value: 一開始選的值
            quiet: 沒有底色，只有字與箭頭。字貼齊對齊線，滑過的底往左多 INSET，所以放的時候往左移 INSET
            shrinks: 寬度由放的地方給，字太長時截短；打開的清單照樣放得下
        """
        super().__init__()
        self._name, self._options, self._value = name, tuple(options), value
        self.shrinks, self._closed = shrinks, ""
        self._waiting: Optional[tuple] = None  # 清單開著時換的，等它收起來
        self.setProperty("quiet", quiet)
        for _value, words in self._options:
            self.addItem(written(words))
        self.set_value(value)
        self.setAccessibleName(written(name))
        self.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.setMinimumWidth(0 if quiet or shrinks else look.CHOICE_WIDTH)
        self.setCursor(Qt.PointingHandCursor)
        self.activated.connect(self._choose)

    def value(self) -> Any:
        """現在選的值"""
        return self._value

    def set_name(self, name: Words):
        """換這一欄叫什麼（給螢幕閱讀器）"""
        self._name = name
        self.setAccessibleName(written(name))

    def set_value(self, value: Any):
        """換成某個值，不算人選的"""
        self._value = value
        if self.shrinks:
            self.setToolTip(written(dict(self._options)[value]))
        self.setCurrentIndex([option for option, _words in self._options].index(value))

    def offer(self, options: Sequence[Tuple[Any, Words]], value: Any, closed: Words = ""):
        """換一組可以選的，選到其中一個值，不算人選的。清單正開著時等它收起來才換，人按的才是看到的那一項

        Args:
            options: 依顯示順序列出（值，顯示的字）
            value: 選到哪一個
            closed: 收著時寫什麼（只給 shrinks 的）；省略時跟選到的那一項一樣
        """
        if self.view().isVisible():
            self._waiting = options, value, closed
            return
        self._waiting, self._closed = None, closed
        if self._options != tuple(options):
            self._options = tuple(options)
            self.clear()
            for _value, words in self._options:
                self.addItem(written(words))
        self.set_value(value)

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

    def closed_words(self) -> str:
        """收著時寫的，沒有截短的"""
        return written(self._closed) or self.currentText()

    def _text_box(self) -> QRect:
        """字寫在哪裡"""
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        return self.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, self)

    def minimumSizeHint(self) -> QSize:
        """同 sizeHint：字不截短；縮得窄的沒有下限"""
        return QSize(0, super().minimumSizeHint().height()) if self.shrinks else super().minimumSizeHint() + _SPARE

    def wheelEvent(self, event):
        """滾輪留給整頁捲動，經過時不會改到值"""
        event.ignore()

    def paintEvent(self, event):
        """右邊畫一個向下的箭頭（樣式表的箭頭只收檔案，不能跟著外觀換顏色）；縮得窄的字自己畫，放不下時截短"""
        if self.shrinks:
            option = QStyleOptionComboBox()
            self.initStyleOption(option)
            option.currentText = self.fontMetrics().elidedText(self.closed_words(), Qt.ElideRight, self._text_box().width())
            painter = QStylePainter(self)
            painter.drawComplexControl(QStyle.CC_ComboBox, option)
            painter.drawControl(QStyle.CE_ComboBoxLabel, option)
        else:
            super().paintEvent(event)
        arrow = pixmap("down", look.ICON, look.colors().muted, self.devicePixelRatioF())
        QPainter(self).drawPixmap(self.width() - look.ICON - look.INSET, (self.height() - look.ICON) // 2, arrow)

    def showPopup(self):
        """沒有底色的，打開的選單左緣貼齊對齊線；縮得窄的，打開的清單放得下每一項"""
        if self.shrinks:
            widest = max(self.fontMetrics().horizontalAdvance(self.itemText(index)) for index in range(self.count()))
            self.view().setMinimumWidth(max(widest + 4 * look.INSET, look.CHOICE_LIST_WIDTH))
        super().showPopup()
        if self.property("quiet"):
            opened = self.view().window()
            opened.move(opened.x() + look.INSET, opened.y())

    def hidePopup(self):
        """收起來之後才換上等著的；Qt 先收清單、再說選了哪一項，所以等到下一輪"""
        super().hidePopup()
        QTimer.singleShot(0, self, self._offer_waiting)

    def _offer_waiting(self):
        """清單開著時換的"""
        if self._waiting is not None:
            self.offer(*self._waiting)

    def _press(self):
        """按 Enter 打開選單"""
        self.showPopup()

    def _choose(self, index: int):
        """人選了一項；跟原本的一樣時不算"""
        value = self._options[index][0]
        if value != self._value:
            self._value = value
            self.chosen.emit(value)


class Switch(_Worded, _Pressable, QAbstractButton):
    """一個開關：字在左、軌道在右，開著時亮起"""

    def __init__(self, words: Words, turned: Callable[[bool], Any]):
        """
        Args:
            words: 開著是什麼樣子
            turned: 人開或關之後呼叫，傳現在是不是開著
        """
        super().__init__()
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.set_words(words)
        self.toggled.connect(turned)

    def sizeHint(self) -> QSize:
        """字、間隔與軌道"""
        words = QFontMetrics(self._font()).horizontalAdvance(self.text())
        return QSize(words + look.INSET + look.SWITCH_WIDTH, look.CONTROL_HEIGHT)

    def paintEvent(self, event):
        """字、軌道與圓鈕；鍵盤移到時軌道加外框"""
        colors, painter, on = look.colors(), QPainter(self), self.isChecked()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(self._font())
        painter.setPen(QColor(colors.text if on else colors.muted))
        painter.drawText(self.rect(), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        track = QRectF(
            self.width() - look.SWITCH_WIDTH, (self.height() - look.SWITCH_HEIGHT) / 2, look.SWITCH_WIDTH, look.SWITCH_HEIGHT,
        )
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(colors.accent if on else colors.field))
        painter.drawRoundedRect(track, look.SWITCH_HEIGHT / 2, look.SWITCH_HEIGHT / 2)
        painter.setBrush(QColor(colors.on_accent if on else colors.muted))
        aside = look.SWITCH_HEIGHT / 2
        painter.drawEllipse(
            QPointF(track.right() - aside if on else track.left() + aside, track.center().y()), look.SWITCH_KNOB, look.SWITCH_KNOB,
        )
        if self.property("tabbed"):
            inside = look.FOCUS_WIDTH / 2
            painter.setPen(QPen(QColor(colors.text if on else colors.accent_text), look.FOCUS_WIDTH))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(track.adjusted(inside, inside, -inside, -inside), aside - inside, aside - inside)

    def _font(self) -> QFont:
        """次要文字的大小"""
        font = QFont(self.font())
        font.setPixelSize(look.SMALL_SIZE)
        return font


class Field(QLineEdit):
    """打字的欄位；叫什麼寫在上面或左邊，另外給 Text

    改了就存的（給了 saves）：離開或按 Enter 就存，換到別的程式不算離開；Esc 回到存好的（kept）；沒有自己打的可以復原時，復原與重做的快捷鍵
    讓給譜庫的，剛存好的才按得回來。放不下的停留時寫全部。
    """

    def __init__(self, name: Words, typed: Callable[[str], Any], hint: Words = "", saves: Optional[Callable[[], Any]] = None):
        """
        Args:
            name: 這一欄叫什麼（給螢幕閱讀器）
            typed: 人每打一個字就以整段文字呼叫；程式 setText 的不算
            hint: 空著時的提示
            saves: 改了就存的欄位，離開與按 Enter 時呼叫；沒有改時也會
        """
        super().__init__()
        self._name, self._hint, self._typed, self.saves = name, hint, typed, saves
        self.kept = ""  # 存好的，或畫面剛寫上的：人開始打字時看到的
        self.seen: Any = None  # 寫上 kept 的那一刻是什麼（譜庫的 view）
        self._behind: Optional[Tuple[str, Any]] = None  # 打字的時候背後換成了什麼
        self.setAcceptDrops(False)  # 拖進視窗的檔案交給主視窗，不當成文字貼進來
        self.textEdited.connect(typed)
        if saves is not None:
            self.returnPressed.connect(self._submit)
            self.textChanged.connect(self._tell_all)
        self._write()

    def set_name(self, name: Words):
        """換這一欄叫什麼（給螢幕閱讀器）"""
        self._name = name
        self._write()

    def set_hint(self, hint: Words):
        """換空著時的提示"""
        if hint != self._hint:
            self._hint = hint
            self._write()

    # --- 改了就存 ---

    @property
    def is_changed(self) -> bool:
        """打了還沒存"""
        return self.text() != self.kept

    def keep(self, text: str, seen: Any = None):
        """寫上存好的；之前打的不能再以這一欄自己的復原退回去

        Args:
            text: 寫什麼
            seen: 那一刻的譜庫，存的時候交給譜庫核心：打字的時候別處改了同一格才看得出來
        """
        self.kept, self.seen, self._behind = text, seen, None
        if self.is_changed or self.isUndoAvailable() or self.isRedoAvailable():
            self.setText(text)
        if self.window().focusWidget() is not self:
            self.home(False)

    def wait(self, text: str, seen: Any):
        """人正在打字的時候背後換了：先記著，沒有要改了（Esc、刪回原本的）才換上現在的"""
        self._behind = text, seen

    def _submit(self):
        """離開、按了 Enter：存；沒有改的換上現在的"""
        if not self.is_changed and self._behind is not None:
            self.keep(*self._behind)
        self.saves()

    def save_with(self, change: Callable[[str], Optional[bool]]) -> bool:
        """打了還沒存的，存下來；沒有改的不做

        Args:
            change: 以打的字（去掉前後空白）改：True 是存好了；False 是寫不進這台電腦，打的字留著，可以再試；None 是不能用，回到存好的（背後換過的是現在的）

        Returns:
            有沒有存成；沒有改的也算
        """
        if not self.is_changed:
            return True
        before, seen, self.kept = self.kept, self.seen, self.text()  # 存的時候畫面會重寫、欄位會再離開一次，不能再算成還沒存
        done = change(self.text().strip())
        if done:
            return True
        self.kept = before
        if done is None:
            self.keep(*(self._behind or (before, seen)))
        return False

    def paintEvent(self, event):
        """改了就存的，沒有在打字時放不下的截短、接刪節號"""
        room = self._room()
        if self.saves is None or self.hasFocus() or self.fontMetrics().horizontalAdvance(self.text()) <= room.width():
            super().paintEvent(event)
            return
        option = QStyleOptionFrame()
        self.initStyleOption(option)
        painter = QStylePainter(self)
        painter.drawPrimitive(QStyle.PE_PanelLineEdit, option)
        shown = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, room.width())
        painter.drawItemText(room, Qt.AlignLeft | Qt.AlignVCenter, self.palette(), self.isEnabled(), shown, QPalette.Text)

    def _room(self) -> QRect:
        """寫字的地方；左右各讓出 QLineEdit 自己留的 2"""
        option = QStyleOptionFrame()
        self.initStyleOption(option)
        return self.style().subElementRect(QStyle.SE_LineEditContents, option, self).adjusted(2, 0, -2, 0)

    def focusOutEvent(self, event):
        """離開就存；換到別的程式、打開選單不算離開"""
        super().focusOutEvent(event)
        if self.saves is not None and event.reason() not in (Qt.ActiveWindowFocusReason, Qt.PopupFocusReason):
            self._submit()

    def resizeEvent(self, event):
        """寬度變了，放不放得下也變了"""
        super().resizeEvent(event)
        self._tell_all()

    def _tell_all(self):
        """放不下的，停留時寫全部"""
        if self.saves is not None:
            self.setToolTip(self.text() if self.fontMetrics().horizontalAdvance(self.text()) > self._room().width() else "")

    # --- 按鍵 ---

    def event(self, event) -> bool:
        """空的欄位、改了就存的欄位沒有自己的可以復原、重做時，那個快捷鍵讓給譜庫的復原：連著新增聲部時欄位一直有焦點"""
        gives_way = self.saves is not None or not self.text() and not self.property("inline")
        if event.type() == QEvent.ShortcutOverride and gives_way:
            undoes, redoes = event.matches(QKeySequence.Undo), event.matches(QKeySequence.Redo)
            if undoes and not self.isUndoAvailable() or redoes and not self.isRedoAvailable():
                event.ignore()
                return True
        return super().event(event)

    def keyPressEvent(self, event):
        """Enter 到這裡為止，不讓外面的清單再當成按了那一列；Esc 回到存好的"""
        if event.key() == Qt.Key_Escape and self.saves is not None and self.is_changed:
            self.keep(*(self._behind or (self.kept, self.seen)))
            self._typed(self.kept)
            event.accept()
            return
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


class PickField(Field):
    """選一個，或自己打的欄位：右邊的箭頭或下鍵打開選單"""

    picked = Signal()  # 從選單選了一個，已經填進去

    def __init__(
        self, name: Words, typed: Callable[[str], Any], options: Callable[[], Sequence[str]], hint: Words = "",
        saves: Optional[Callable[[], Any]] = None,
    ):
        """
        Args:
            name: 這一欄叫什麼
            typed: 同 Field
            options: 有哪些可以選；每次打開時問
            hint: 空著時的提示
            saves: 同 Field
        """
        super().__init__(name, typed, hint, saves)
        self._options = options
        self.owner: Any = None  # 這一欄是誰的；選單開著時換了，選了不算
        self.setTextMargins(0, 0, look.ICON + look.GAP, 0)

    def mousePressEvent(self, event):
        """按在箭頭上打開選單"""
        if event.button() == Qt.LeftButton and event.position().x() >= self._arrow().left():
            self._open()
        else:
            super().mousePressEvent(event)

    def keyPressEvent(self, event):
        """下鍵打開選單"""
        if event.key() == Qt.Key_Down:
            self._open()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        """右邊畫一個向下的箭頭"""
        super().paintEvent(event)
        QPainter(self).drawPixmap(self._arrow().topLeft(), pixmap("down", look.ICON, look.colors().muted, self.devicePixelRatioF()))

    def _arrow(self) -> QRect:
        """箭頭在哪裡"""
        return QRect(self.width() - look.ICON - look.INSET, (self.height() - look.ICON) // 2, look.ICON, look.ICON)

    def _open(self):
        """打開選單"""
        owner = self.owner
        open_menu(self, QPoint(0, self.height() + look.MENU_GAP), [
            (option, lambda option=option: self._pick(option, owner)) for option in self._options()
        ])

    def _pick(self, option: str, owner: Any):
        """選了一個"""
        if owner == self.owner:
            self.setText(option)
            self.picked.emit()


class SearchField(Field):
    """找東西的欄位：打字時底下的清單跟著變；接上清單用 rows.search_in"""

    typed = Signal(str)  # 人每打一個字，整段文字；清掉是空字串
    down = Signal()      # 按了下鍵，要到清單去

    def __init__(self, name: Words):
        """
        Args:
            name: 找什麼；也是空著時的提示
        """
        super().__init__(name, lambda words: self.typed.emit(words), name)

    def keyPressEvent(self, event):
        """下鍵離開欄位"""
        if event.key() == Qt.Key_Down:
            self.down.emit()
        else:
            super().keyPressEvent(event)


def suggest_voices(field: Field, candidates: Callable[[], Sequence[str]], ways: Callable[[str], Iterable[str]]) -> None:
    """打聲部名稱的欄位，邊打邊列出建議；選了才填進去

    Args:
        field: 欄位
        candidates: 有哪些可以建議，先列的在前；每打一個字問一次
        ways: 一個建議另外還會寫成什麼（InstrumentBook.ways_of），打那些寫法也列得出它
    """
    def listed() -> List[str]:
        """有哪些"""
        dress()
        return list(candidates())
    dress = _dressed(attach_voice_completer(field, listed, ways).popup())


def suggest_names(field: Field, candidates: Callable[[], Sequence[str]]) -> None:
    """打名稱的欄位，邊打邊列出以前打過的（打的字在裡面就算）；選了才填進去

    Args:
        field: 欄位
        candidates: 以前打過的，先列的在前；每打一個字問一次
    """
    names = QStringListModel(field)
    completer = QCompleter(names, field)
    completer.setCompletionMode(QCompleter.UnfilteredPopupCompletion)
    field.setCompleter(completer)
    dress = _dressed(completer.popup())

    def relist(words: str):
        """照打的字重列；沒有時收起來"""
        typed = text_key(words)
        names.setStringList([name for name in candidates() if typed and typed in text_key(name) and name != words.strip()])
        if names.rowCount():
            dress()
            completer.complete()
        else:
            completer.popup().hide()
    field.textEdited.connect(relist)


def _dressed(popup: QWidget) -> Callable[[], None]:
    """建議清單另外是一個視窗，樣式表傳不過去：回傳每次打開之前要呼叫的，換過外觀就換上"""
    dressed = []
    popup.setProperty("ground", "suggestions")

    def dress():
        """換上現在的外觀"""
        if dressed != [look.colors()]:
            dressed[:] = [look.colors()]
            popup.setStyleSheet(look.stylesheet(look.colors()))
            popup.ensurePolished()  # Qt 打開之前就量每一項多高
    return dress


# 選單的一項：（字，選了做什麼）；做什麼的地方給另一串時是下一層的選單；None 是分隔線
MenuEntry = Optional[Tuple[Words, Union[Callable[[], Any], Sequence["MenuEntry"]]]]


def open_menu(owner: QWidget, place: QPoint, entries: Sequence[MenuEntry], seen: Optional["Seen"] = None) -> None:
    """在一個地方打開選單，選了或點別處就收起來；開在 owner 底下而螢幕放不下時，改開在它上面，不蓋住它

    Args:
        owner: 從哪個元件打開；關掉後焦點回到它
        place: 左上角在 owner 裡的哪裡
        entries: 由上到下的每一項
        seen: 打開時人看到的是什麼（ui/app/seen.py）；選的時候已經換過了就說一聲，哪一項都不做。對譜庫的內容做的都要給
    """
    menu = QMenu(owner)
    _fill_menu(menu, entries, seen.only if seen is not None else lambda action: action)
    menu.aboutToHide.connect(menu.deleteLater)
    menu.ensurePolished()
    height, corner = menu.sizeHint().height(), owner.mapToGlobal(place)
    if place.y() >= owner.height() and corner.y() + height > owner.screen().availableGeometry().bottom():
        corner.setY(owner.mapToGlobal(QPoint(0, owner.height() - place.y())).y() - height)
    menu.popup(corner)


def _fill_menu(menu: QMenu, entries: Sequence[MenuEntry], checked: Callable[[Callable[[], Any]], Callable[[], Any]]) -> None:
    """放上每一項，選了先經 checked 核對；下一層的選單長得一樣"""
    menu.setAttribute(Qt.WA_TranslucentBackground)  # 圓角外面透明
    menu.setWindowFlags(menu.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
    for entry in entries:
        if entry is None:
            menu.addSeparator()
            continue
        words, action = entry
        if callable(action):
            menu.addAction(written(words)).triggered.connect(lambda _checked=False, action=checked(action): action())
        else:
            _fill_menu(menu.addMenu(written(words)), action, checked)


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


def clear(layout: QLayout) -> None:
    """拿掉裡面全部的元件，馬上就看不到"""
    while layout.count():
        gone = layout.takeAt(0).widget()
        gone.hide()
        gone.deleteLater()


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
        """只比上限寬一點點時放滿，右緣才不會跟上面那排差一點點；放滿而有捲軸時，捲軸佔掉的從右邊的空白扣"""
        room = self.viewport().width()
        is_full = room <= look.CONTENT_WIDTH + 2 * look.PAD
        self.widget().setMaximumWidth(room if is_full else look.CONTENT_WIDTH)
        margins = self.widget().layout().contentsMargins()
        margins.setRight(max(look.PAD - (self.width() - room), 0) if is_full else look.PAD)
        self.widget().layout().setContentsMargins(margins)
        self.widget().layout().activate()
        super().resizeEvent(event)


class Card(QFrame):
    """一張卡片：標題，底下一列一項：左邊是名稱、右邊是控制項，控制項上下對齊、一樣寬；或整排的一段內容"""

    def __init__(self, title: Words):
        """
        Args:
            title: 標題；空字串是沒有標題
        """
        super().__init__()
        self.setProperty("ground", "card")
        self._lines = QGridLayout()
        self._lines.setHorizontalSpacing(look.ROW_GAP)
        self._lines.setVerticalSpacing(look.ROW_GAP)
        self._lines.setColumnMinimumWidth(0, look.NAME_WIDTH)
        self._lines.setColumnStretch(2, 1)
        self._lines.setContentsMargins(look.PAD, 0, look.PAD, 0)
        self._count = 0
        self._inside = column(look.SECTION_GAP, (0, look.PAD, 0, look.PAD))
        self._heading = Text(title, "strong")
        if title:
            self.add(self._heading)
        self.setLayout(self._inside)

    def set_title(self, title: Words):
        """換標題"""
        self._heading.set_words(title)

    def add_line(self, name: Words, control: QWidget, button: Optional[QWidget] = None):
        """加一列

        Args:
            name: 左邊的名稱
            control: 右邊的控制項，或寫現在是什麼的文字
            button: 靠右的按鈕，每一列的一樣寬；沒有時省略
        """
        if not self._count:
            self._inside.addLayout(self._lines)
        self._lines.addWidget(Text(name), self._count, 0)
        self._lines.addWidget(control, self._count, 1)
        if button is not None:
            self._lines.addWidget(button, self._count, 3)
        self._count += 1

    def add(self, content: QWidget):
        """加整排的一段內容"""
        self._inside.addLayout(row(content, margin=look.PAD))

    def add_list(self, content: QWidget):
        """加一份清單：它自己內縮，選到的底色才能比內容寬一點"""
        self._inside.addWidget(content)


class _Middle(QFrame):
    """EmptyPlace 正中間那一塊：放得下時 look.EMPTY_WIDTH 寬，放不下時跟著縮，字自己換行"""

    def __init__(self):
        """至少 look.EMPTY_HEIGHT 高"""
        super().__init__()
        self.setMinimumHeight(look.EMPTY_HEIGHT)

    def sizeHint(self) -> QSize:
        """放得下時多大"""
        return QSize(look.EMPTY_WIDTH, super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:
        """可以縮得比一行字窄"""
        return QSize(0, super().minimumSizeHint().height())


class EmptyPlace(QFrame):
    """一塊地方沒有東西可看時，正中間寫怎麼了、為什麼"""

    def __init__(self):
        """一開始是空的"""
        super().__init__()
        self.setProperty("ground", "canvas")
        self._title, self._why = Text("", "strong"), Text("", "muted")
        lines = column(look.GAP, (look.PAD,) * 4)
        lines.addStretch(1)
        for text in (self._title, self._why):
            text.setAlignment(Qt.AlignCenter)
            text.setWordWrap(True)
            lines.addWidget(text)
        lines.addStretch(1)
        self._middle = _Middle()
        self._middle.setLayout(lines)
        whole = row(None, self._middle, None, margin=look.PAD)
        whole.setAlignment(self._middle, Qt.AlignVCenter)
        self.setLayout(whole)

    def write(self, title: Words, why: Words = "", ground: str = ""):
        """寫上去

        Args:
            title: 怎麼了
            why: 為什麼；沒有時為空字串
            ground: 那一塊的樣子（樣式表的 ground），例如缺譜的虛線框 missing；沒有時為空字串
        """
        self._title.set_words(title)
        self._why.set_words(why)
        self._why.setVisible(bool(self._why.text()))
        self._middle.setProperty("ground", ground)
        self._middle.style().unpolish(self._middle)
        self._middle.style().polish(self._middle)


class Page(QWidget):
    """只有一欄的一頁：上面是標題列，下面的內容由上到下排，太長時捲動"""

    def __init__(self, title: Words, *buttons: QWidget):
        """
        Args:
            title: 標題
            buttons: 標題列右邊的按鈕
        """
        super().__init__()
        self._contents = column(look.PAD, (look.PAD,) * 4)
        self._contents.addStretch(1)
        whole, self._scrolled = column(), _Scroll(panel("canvas", self._contents))
        whole.addWidget(band(Text(title, "title"), None, *buttons))
        whole.addWidget(self._scrolled, 1)
        self.setLayout(whole)

    def to_top(self):
        """捲回最上面"""
        self._scrolled.verticalScrollBar().setValue(0)

    def add(self, content: QWidget):
        """在最下面加一段內容，例如一張卡片"""
        self._contents.insertWidget(self._contents.count() - 1, content)
