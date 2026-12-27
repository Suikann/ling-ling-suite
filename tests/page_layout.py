# -*- coding: utf-8 -*-
"""
版面量測：給新視窗的一頁，在各種寬度下量出沒對齊、按鈕不同寬、截字與重疊的地方

新視窗的每一頁都要有一個測試套用它，亮暗不影響版面，中英文各量一次。自己畫的清單（ui/app/rows.py）連每一列裡面的字
一起量；其他自己畫的元件（例如看譜）量不到裡面，由那一頁自己的測試補，只量浮在它上面的按鈕。

layout_problems 每一種寬度量兩次：先用這台電腦的字型，再把字拉寬到 115%，問題後面寫「（寬字型）」。每台電腦的字型寬度
不一樣，剛好塞滿的那一排換一台就截字，這樣在自己的電腦上就看得到。放不下時先讓欄位縮、按鈕只留字或換到下一排，
用詞不要短到看不懂。

剛拉到那個寬度、Qt 還沒處理其他事件時也量，問題前面寫「剛拉到時」：拖著視窗邊的人看得到那一刻。換了排法就以
layout().activate() 馬上排好；換排只換位置，不換上層元件（換了會先藏起來，過一下才出現）。

使用範例：
    from tests.page_layout import layout_problems, out_of_keyboard_reach
    self.assertEqual(layout_problems(window.centralWidget()), [])
    self.assertEqual(out_of_keyboard_reach(window), [])
"""
import itertools
from contextlib import contextmanager
from typing import Iterable, Iterator, List, NamedTuple, Sequence

from PySide6.QtCore import QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QFont, QFontMetricsF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QAbstractScrollArea, QApplication, QComboBox, QFrame, QGridLayout, QLabel, QLayout,
    QLineEdit, QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QStyle, QStyleOptionComboBox, QStyleOptionFrame, QVBoxLayout,
    QWidget,
)

from ui.app import look
from ui.app.parts import Card, Choice, Field, ShortText, Switch
from ui.app.rows import DrawnList

WIDTHS = range(900, 1401, 20)
HEIGHT = 700
# 差不到這麼多的兩條邊，看起來是沒對齊，不是刻意錯開；同一種欄位、卡片不管差多少都要齊
NEAR = 12
# 量之前先等這麼久（毫秒）：選單的項目變動後 20 毫秒，Qt 會先把它縮成自己的寬度，再由版面撐回來
_SETTLING = 60
_SAME_WIDTH = (Card, QComboBox, QLineEdit, QAbstractItemView)
# 上下兩顆按鈕隔不到這麼多，看起來是疊在一起的
STACKED = 24
# QLineEdit 在樣式表的內縮之外，字的左右自己再留的
_FIELD_MARGIN = 2
_CONTROLS = (QAbstractButton, QComboBox, QLineEdit, QLabel, QAbstractItemView)
# 再量一次時，字拉寬到百分之幾
_WIDER = 115
# 會截短的文字，至少看得到前幾個字
_SEEN = 3


class _Block(NamedTuple):
    """量的單位：一個控制項、一段文字或一張卡片，與它在頁面上的位置"""
    widget: QWidget
    box: QRect

    @property
    def left(self) -> int:
        """左緣"""
        return self.box.left()

    @property
    def right(self) -> int:
        """右緣（不含）"""
        return self.box.left() + self.box.width()


def layout_problems(page: QWidget, widths: Iterable[int] = WIDTHS) -> List[str]:
    """把視窗拉成每一種寬度，從最上面量這一頁

    Args:
        page: 要量的一頁，已經顯示在視窗裡；給主視窗的 centralWidget 就連最左欄與上方的提示一起量
        widths: 視窗的寬度

    Returns:
        問題的清單，每一項寫出寬度、哪一個元件、怎麼了；沒有問題時是空的
    """
    for area in page.findChildren(QScrollArea):
        area.verticalScrollBar().setValue(0)  # 捲下去的時候，捲到上面去的內容位置跟標題列重疊，其實看不到
    widths = list(widths)
    for area in page.findChildren(QScrollArea):
        area.verticalScrollBar().setValue(0)  # 用鍵盤走過一輪會捲下去；捲到標題列後面的不是疊在一起
    found = _at_each_width(page, widths)
    with wider_letters(page.window()):
        found += [f"{problem}（寬字型）" for problem in _at_each_width(page, widths)]
    return found


@contextmanager
def wider_letters(window: QWidget, percent: int = _WIDER) -> Iterator[None]:
    """在這裡面，主視窗的字拉寬：剛好塞滿的，在字比較寬的電腦上會截掉

    Args:
        window: 主視窗
        percent: 拉寬到百分之幾
    """
    normal, dressed = QApplication.font(), window.styleSheet()
    wide = QFont(normal)
    wide.setStretch(percent)
    try:
        QApplication.setFont(wide)
        window.setStyleSheet(f"{dressed} ")  # 樣式表要重套一次，元件才換上拉寬的字；內容一樣時 Qt 不重套，所以多一格空白
        yield
    finally:
        QApplication.setFont(normal)
        window.setStyleSheet(dressed)


def _at_each_width(page: QWidget, widths: Iterable[int]) -> List[str]:
    """以現在的字型，每一種寬度下的問題"""
    window, found = page.window(), []
    QTest.qWait(_SETTLING)
    for width in widths:
        window.resize(width, HEIGHT)
        found += [f"{width}：剛拉到時{problem}" for problem in problems_now(page)]
        QApplication.processEvents()
        if window.width() != width:
            found.append(f"{width}：視窗縮不到這麼窄，停在 {window.width()}")
        found += [f"{width}：{problem}" for problem in problems_now(page)]
    return found


def panel_problems(panel: QWidget) -> List[str]:
    """小面板哪裡不對：截掉的字、太寬、底下多出空白；它自己一個視窗，不隨主視窗變寬"""
    labels = [label for label in panel.findChildren(QLabel) if label.isVisible()]
    wrong = [
        f"截掉：{label.text()}" for label in labels if not isinstance(label, ShortText) and (
            label.heightForWidth(label.width()) > label.height() if label.wordWrap() else label.sizeHint().width() > label.width()
        )
    ]
    if panel.width() > look.PANEL_WIDTH:
        wrong.append(f"太寬：{panel.width()}")
    shown = [each for each in (*labels, *panel.findChildren(QAbstractButton)) if each.isVisible()]
    bottom = max(each.mapTo(panel, QPoint(0, each.height())).y() for each in shown)
    if abs(panel.height() - bottom - look.PAD - look.PANEL_EDGE) > 1:
        wrong.append(f"底下留 {panel.height() - bottom}")
    return wrong


def out_of_keyboard_reach(window: QWidget) -> List[str]:
    """一直按 Tab 都到不了的按鈕、選單與欄位

    Args:
        window: 主視窗，已經顯示

    Returns:
        到不了的元件；都到得了時是空的
    """
    window.activateWindow()
    QTest.qWaitForWindowActive(window)
    wanted = [
        widget for widget in window.findChildren(QWidget)
        if isinstance(widget, (QAbstractButton, QComboBox, QLineEdit)) and widget.isVisible() and widget.isEnabled()
        and not isinstance(widget.parentWidget(), QComboBox)
    ]
    reached = set()
    for _step in range(2 * len(wanted) + 2):
        QTest.keyClick(QApplication.focusWidget() or window, Qt.Key_Tab)
        reached.add(QApplication.focusWidget())
    return [_name(widget) for widget in wanted if widget not in reached]


def problems_now(page: QWidget) -> List[str]:
    """這一刻畫出來會有的問題；不拉寬度，也不等 Qt 處理還沒送到的事件

    Args:
        page: 同 layout_problems；可以只給視窗的一部分
    """
    leaves = list(_leaves(page))
    blocks = [_Block(widget, _box(widget, page)) for widget in leaves]
    return [
        *_cut_off(blocks), *_spilling([*leaves, *_painted(page)], page), *_overlapping(blocks), *_uneven_buttons(blocks),
        *_ragged(page), *_inside_lists(blocks), *_uneven_in_lists(blocks),
    ]


# --- 找出要量的元件 ---


def _leaves(widget: QWidget) -> Iterator[QWidget]:
    """看得到的控制項與文字；控制項裡面的零件不算"""
    if isinstance(widget, QScrollArea):
        children = [widget.widget()] if widget.widget() else []
    elif _is_canvas(widget):
        children = [child for child in widget.children() if isinstance(child, QAbstractButton) or child.property("ground")]
    else:
        children = [child for child in widget.children() if isinstance(child, QWidget)]
    for child in children:
        if not child.isVisible() or child.isWindow():
            continue
        if isinstance(child, QLabel) and not child.text() and child.pixmap().isNull():
            continue
        inner = child.findChildren(QWidget)
        if isinstance(child, _CONTROLS) or (not inner and child.layout() is None):
            yield child
        else:
            yield from _leaves(child)


def _is_canvas(widget: QWidget) -> bool:
    """自己畫滿一整塊、捲得動的（看譜）；本來就貼到邊，不跟別的對齊"""
    return isinstance(widget, QAbstractScrollArea) and not isinstance(widget, (QScrollArea, QAbstractItemView))


def _box(widget: QWidget, page: QWidget) -> QRect:
    """元件在頁面上的位置；自己畫的清單看每一列貼齊的那兩條線，沒有底色的選單看字從哪裡開始"""
    size = QRect(QPoint(0, 0), widget.size())
    if isinstance(widget, DrawnList):
        size.adjust(look.PAD, 0, -look.PAD, 0)
    elif widget.property("quiet"):
        size.adjust(look.INSET, 0, 0, 0)
    return size.translated(widget.mapTo(page, QPoint(0, 0)))


def _name(widget: QWidget) -> str:
    """認得出是哪一個元件"""
    words = widget.currentText() if isinstance(widget, QComboBox) else getattr(widget, "text", lambda: "")()
    return f"{type(widget).__name__}「{words or widget.accessibleName() or widget.objectName() or widget.property('ground')}」"


# --- 截字、超出、重疊 ---


def _cut_off(blocks: Sequence[_Block]) -> Iterator[str]:
    """字放不下的；縮得窄的選單，與寬度由那一欄決定的欄位本來就會截短，不算；ShortText 至少看得到前幾個字才算"""
    for widget, _place in blocks:
        if isinstance(widget, ShortText):
            metrics, words = widget.fontMetrics(), widget.text()
            needed = min(metrics.horizontalAdvance(words), metrics.horizontalAdvance(f"{words[:_SEEN]}…"))
            if widget.contentsRect().width() < needed:
                yield f"{_name(widget)}看不到前 {_SEEN} 個字，只剩 {widget.width()} 寬"
            continue
        if _is_short(widget):
            continue
        if isinstance(widget, QComboBox):
            option = QStyleOptionComboBox()
            widget.initStyleOption(option)
            room = widget.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, widget).width()
            lacking = widget.fontMetrics().horizontalAdvance(widget.currentText()) - room
        elif isinstance(widget, QLineEdit):
            option = QStyleOptionFrame()
            widget.initStyleOption(option)
            room = widget.style().subElementRect(QStyle.SE_LineEditContents, option, widget).width() - 2 * _FIELD_MARGIN
            words = widget.displayText() or widget.placeholderText()
            lacking = widget.fontMetrics().horizontalAdvance(words) - room
        elif isinstance(widget, QLabel) and widget.wordWrap():
            lacking = widget.heightForWidth(widget.width()) - widget.height()
        elif isinstance(widget, (QLabel, QAbstractButton)):
            needed = widget.sizeHint()
            lacking = max(needed.width() - widget.width(), needed.height() - widget.height())
        else:
            continue
        if lacking > 0:
            yield f"{_name(widget)}的字被截掉，少 {lacking}"


def _is_short(widget: QWidget) -> bool:
    """本來就會截短、看得到全部的寫在哪裡"""
    if isinstance(widget, Field):
        return widget.sizePolicy().horizontalPolicy() is QSizePolicy.Ignored
    return isinstance(widget, Choice) and widget.shrinks


def _painted(page: QWidget) -> List[QWidget]:
    """看得到底色或框的每一塊；字放得下，框還是可能被切掉"""
    return [frame for frame in page.findChildren(QFrame) if frame.property("ground") and frame.isVisible()]


def _spilling(widgets: Iterable[QWidget], page: QWidget) -> Iterator[str]:
    """超出外面那一塊、因此看不到一部分的；可以捲動的方向不算"""
    for widget in widgets:
        inside, outer, part = widget, widget.parentWidget(), widget
        while inside is not page and outer is not None:
            place, scrolling = _box(part, outer), isinstance(outer.parentWidget(), QAbstractScrollArea)
            beyond = max(-place.left(), place.left() + place.width() - outer.width())
            if not scrolling:
                beyond = max(beyond, -place.top(), place.top() + place.height() - outer.height())
            if beyond > 0:
                yield f"{_name(widget)}超出 {beyond}"
                break
            part = outer if scrolling else part  # 捲到看不見的地方不算超出，再外面看的是捲動的那一塊
            inside, outer = outer, outer.parentWidget()


def _overlapping(blocks: Sequence[_Block]) -> Iterator[str]:
    """疊在一起的兩個元件"""
    for one, other in itertools.combinations(blocks, 2):
        if one.box.intersects(other.box):
            yield f"{_name(one.widget)}和{_name(other.widget)}疊在一起"


def _inside_lists(blocks: Sequence[_Block]) -> Iterator[str]:
    """自己畫的清單，每一列裡面：字放不下的、超出這一列的、疊在一起的"""
    for widget, _place in blocks:
        for row in range(widget.count()) if isinstance(widget, DrawnList) else ():
            area = widget.box(widget.visualItemRect(widget.item(row)))
            texts = widget.texts_in(row)
            for text in texts:
                if not text.short and text.is_cut(widget.font()):
                    yield f"{_name(widget)}第 {row + 1} 列的「{text.words}」放不下"
                if text.box.width() <= 0 or not area.adjusted(-1, -1, 1, 1).contains(text.box):
                    yield f"{_name(widget)}第 {row + 1} 列的「{text.words}」超出這一列"
            for one, other in itertools.combinations(texts, 2):
                if _written(one, widget).intersects(_written(other, widget)):
                    yield f"{_name(widget)}第 {row + 1} 列的「{one.words}」和「{other.words}」疊在一起"


def _uneven_in_lists(blocks: Sequence[_Block]) -> Iterator[str]:
    """自己畫的清單，每一列右邊的按鈕上下相疊，不一樣寬的"""
    for widget, _place in blocks:
        widths = {}
        for row in range(widget.count()) if isinstance(widget, DrawnList) else ():
            for text in widget.texts_in(row):
                if text.ground in ("button", "button_hover"):
                    widths.setdefault(round(text.box.right()), {})[round(text.box.width())] = text.words
        for found in widths.values():
            if len(found) > 1:
                yield f"{_name(widget)}的按鈕不一樣寬：" + "、".join(f"「{words}」{width}" for width, words in sorted(found.items()))


def _written(text, widget: DrawnList) -> QRectF:
    """清單上一段字真的佔到的範圍：有底色的是整塊，其他是字的寬度與高度"""
    if text.ground:
        return text.box
    metrics, room = QFontMetricsF(text.font(widget.font())), text.room()
    width, height = min(metrics.horizontalAdvance(text.words), room.width()), metrics.capHeight()
    left = {Qt.AlignRight: room.right() - width, Qt.AlignHCenter: room.center().x() - width / 2}.get(text.align, room.left())
    return QRectF(left, room.center().y() - height / 2, width, height)


# --- 對齊 ---


def _uneven_buttons(blocks: Sequence[_Block]) -> Iterator[str]:
    """上下相疊卻不同寬的按鈕：有一邊對齊，或窄的那顆有一半以上在另一顆的正上、正下方；開關沒有底色，不算按鈕"""
    buttons = [block for block in blocks if isinstance(block.widget, QAbstractButton) and not isinstance(block.widget, Switch)]
    for upper, lower in itertools.permutations(buttons, 2):
        gap = lower.box.top() - upper.box.top() - upper.box.height()
        lefts, rights = abs(upper.left - lower.left), abs(upper.right - lower.right)
        shared = min(upper.right, lower.right) - max(upper.left, lower.left)
        stacked = min(lefts, rights) <= NEAR or 2 * shared > min(upper.box.width(), lower.box.width())
        if 0 <= gap <= STACKED and stacked and max(lefts, rights) > 0:
            yield f"{_name(upper.widget)}和下面的{_name(lower.widget)}左邊差 {lefts}、右邊差 {rights}"


def _ragged(page: QWidget) -> Iterator[str]:
    """同一欄裡，左緣不在同一條線上、同一種欄位或卡片右緣不一樣，或右緣差一點點的"""
    for layout in _stacks(page):
        for rows in _columns(layout, page):
            lefts = {row[0].left: row[0] for row in rows if row[0] is not None}
            if len(lefts) > 1:
                yield "左緣不齊：" + "、".join(f"{_name(block.widget)}在 {left}" for left, block in sorted(lefts.items()))
            for kind in _SAME_WIDTH:
                ends = {row[1].right: row[1] for row in rows if row[1] is not None and isinstance(row[1].widget, kind)}
                if len(ends) > 1:
                    yield "右緣不齊：" + "、".join(f"{_name(block.widget)}在 {right}" for right, block in sorted(ends.items()))
            rights = sorted({row[1].right: row[1] for row in rows if row[1] is not None}.items())
            for (near, one), (far, other) in zip(rights, rights[1:]):
                if far - near <= NEAR:
                    yield f"右緣差 {far - near}：{_name(one.widget)}與{_name(other.widget)}"


def _stacks(widget: QWidget) -> Iterator[QLayout]:
    """元件裡由上到下排的每一欄，一層一層往裡面找"""
    for layout in _layouts_of(widget):
        yield from _stacks_in(layout)


def _stacks_in(layout: QLayout) -> Iterator[QLayout]:
    """一個 layout 自己與它裡面的每一欄"""
    if isinstance(layout, (QVBoxLayout, QGridLayout)):
        yield layout
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item.layout() is not None:
            yield from _stacks_in(item.layout())
        elif item.widget() is not None and item.widget().isVisible():
            yield from _stacks(item.widget())


def _layouts_of(widget: QWidget) -> List[QLayout]:
    """元件裡面怎麼排：捲動區看它捲動的內容，疊著的幾頁看現在那一頁，左右分開的（QSplitter）看每一邊；控制項不看裡面"""
    if isinstance(widget, _CONTROLS):
        return []
    if isinstance(widget, QScrollArea):
        return _layouts_of(widget.widget()) if widget.widget() else []
    if isinstance(widget, QStackedWidget):
        return _layouts_of(widget.currentWidget()) if widget.count() else []
    if isinstance(widget, QSplitter):
        return [layout for index in range(widget.count()) for layout in _layouts_of(widget.widget(index))]
    return [widget.layout()] if widget.layout() is not None else []


def _columns(layout: QLayout, page: QWidget) -> Iterator[list]:
    """一欄的每一列：（最左邊的，最右邊的）；格線的每一直行各是一欄，跨幾行的算在它開始的那一行"""
    if isinstance(layout, QGridLayout):
        places = sorted((*layout.getItemPosition(index)[:2], index) for index in range(layout.count()))
        for number in range(layout.columnCount()):
            yield [_ends(layout.itemAt(index), page) for _line, column, index in places if column == number]
    else:
        yield [_ends(layout.itemAt(index), page) for index in range(layout.count())]


def _ends(item, page: QWidget) -> tuple:
    """一列裡最左邊與最右邊的；左邊先留空白（靠右的一列）時沒有最左邊的，最右邊是文字時看不出右緣"""
    layouts = [item.layout()] if item.layout() is not None else _layouts_of(item.widget()) if item.widget() else []
    pushed = bool(layouts) and layouts[0].count() > 0 and layouts[0].itemAt(0).spacerItem() is not None
    blocks = list(_blocks(item, page))
    if not blocks:
        return None, None
    first, last = min(blocks, key=lambda block: block.left), max(blocks, key=lambda block: block.right)
    return None if pushed else first, None if isinstance(last.widget, QLabel) else last


def _blocks(item, page: QWidget) -> Iterator[_Block]:
    """一列裡看得到的控制項、文字與卡片；卡片是一整塊，不看裡面"""
    if item.layout() is not None:
        for index in range(item.layout().count()):
            yield from _blocks(item.layout().itemAt(index), page)
        return
    widget = item.widget()
    if isinstance(widget, QStackedWidget):
        widget = widget.currentWidget()
    if widget is None or not widget.isVisible() or _is_canvas(widget):
        return
    layouts = _layouts_of(widget)
    if isinstance(widget, Card) or not layouts:
        if not (isinstance(widget, QLabel) and not widget.text()):
            yield _Block(widget, _box(widget, page))
        return
    for layout in layouts:
        for index in range(layout.count()):
            yield from _blocks(layout.itemAt(index), page)
