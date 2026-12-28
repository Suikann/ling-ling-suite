# -*- coding: utf-8 -*-
"""
幾張卡片，一張幾列，每一列裡有按鈕、欄位：內容換了只換有變的那幾列，其他的留在原地

背後隨時會收進別的，人可能正要按、正在打字、捲到一半。每一列以自己的鍵（CardRow.key）認：同一個鍵而樣子（shown）沒變的不動，
所以焦點、打到一半的字與捲到哪裡都跟著那一列。按錯的代價很高的一頁靠它守住：

    - 剛出現、剛換了內容的那一列，半秒內按了不算（連按兩下、背後剛好換了內容時，人還沒看過它）；剛移了位置的，滑鼠按了不算，
      鍵盤的焦點跟著那一列走，照樣算
    - 按過、做好的那一列（finish）留在原地寫「選好了」，別列不會補到滑鼠底下；滑鼠離開清單、焦點也到別處之後才收走
    - 人正看著（滑鼠在清單上，或焦點在那一列）而背後沒有了的，一樣留在原地，寫「已經變了」

使用範例：
    cards = KeptCards(now, phrase("elsewhere.done.changed"), phrase("elsewhere.empty"))
    cards.show_cards([RowCard(phrase("elsewhere.card.unread"), [CardRow(item.place, item, partial(draw, item)) for item in items])])
    cards.finish(button, phrase("elsewhere.done.chosen"))      # 做好了，下一次 show_cards 就算沒有它也還留著
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Collection, Dict, List, Optional, Sequence, Type
from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QHideEvent
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget
from core.locale import Phrase
from ui.app import look
from ui.app.parts import Card, Choice, Field, PushButton, Text, Words, column

# 一段文字設了這個屬性的，那一列做好之後就不寫：例如選之前「現在用的」是哪一個
WHILE_OPEN = "while_open"
# 剛換過、剛移了位置的一列，幾秒內按了不算
_JUST_CHANGED = 0.5
_PRESSES = (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick)
_PRESS_KEYS = (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Select)


@dataclass(frozen=True)
class CardRow:
    """一列

    Attributes:
        key: 認得出是同一列，一頁裡不重複；一模一樣的兩列照先後分開算
        shown: 畫出來的樣子由什麼決定；跟上次相等就不重畫
        draw: 畫出這一列；按鈕用 PushButton，欄位用 Field 與 Choice
    """
    key: str
    shown: Any
    draw: Callable[[], QWidget]


@dataclass(frozen=True)
class RowCard:
    """一張卡片；沒有列的不出現

    Attributes:
        title: 標題
        rows: 由上到下的每一列
        gap: 兩列之間空多少
    """
    title: Words
    rows: Sequence[CardRow] = ()
    gap: int = look.LIBRARY_GAP


class _Row(QWidget):
    """畫著的一列"""

    def __init__(self, key: str):
        """
        Args:
            key: 哪一列
        """
        super().__init__()
        self.key, self.shown = key, None
        self.is_done = False                       # 做好了、變了，留在原地而已
        self.changed_at: Optional[datetime] = None  # 什麼時候出現、換了內容
        self.moved_at: Optional[datetime] = None    # 什麼時候移了位置
        self._inside: Optional[QWidget] = None
        self.setLayout(column())

    def fill(self, row: CardRow):
        """換上這個樣子；焦點本來在這一列裡的，換到同一個位置的那一個"""
        stops = self.stops()
        place = next((number for number, each in enumerate(stops) if each.hasFocus()), None)
        old, self._inside = self._inside, row.draw()
        self.shown, self.is_done = row.shown, False
        if old is not None:
            self.layout().removeWidget(old)  # 先不佔位置：新的一出現，外面每一層就照現在的高度排一次
        self.layout().addWidget(self._inside)
        self._inside.show()
        if place is not None:
            now = [each for each in self.stops() if self._inside.isAncestorOf(each)]  # 舊的還看得到，焦點給了它，藏起來時會跳到下一列
            (now[min(place, len(now) - 1)] if now else self).setFocus()
        if old is not None:
            old.hide()
            old.deleteLater()

    def stops(self) -> List[QWidget]:
        """鍵盤到得了的，依先後"""
        return [
            each for each in self.findChildren(QWidget) if isinstance(each, (PushButton, Field, Choice)) and each.isVisibleTo(self)
        ]

    def close_with(self, words: Phrase, pressed: Optional[PushButton] = None):
        """不能再按了，寫上怎麼了；其他的樣子不動，也不改變大小

        Args:
            words: 寫什麼，寫在按的那一顆的位置
            pressed: 人按的那一顆；沒有時是有焦點的、第一顆的那一排最右邊的，跟別列寫的對齊
        """
        buttons = [each for each in self.stops() if isinstance(each, PushButton)]
        if pressed is None and buttons:
            line = next((each for each in buttons if each.hasFocus()), buttons[0]).parentWidget()
            pressed = [each for each in buttons if each.parentWidget() is line][-1]
        if pressed is not None and QApplication.focusWidget() in self.stops():
            pressed.setFocus()
        for each in self.stops():
            if each is pressed:
                each.set_words(words)
                each.setProperty("kind", "done")
                each.setCursor(Qt.ArrowCursor)
                each.style().unpolish(each)
                each.style().polish(each)
            elif isinstance(each, PushButton):
                policy = each.sizePolicy()
                policy.setRetainSizeWhenHidden(True)
                each.setSizePolicy(policy)
                each.hide()
            else:
                each.setEnabled(False)
        for each in self.findChildren(Text):
            if each.property(WHILE_OPEN):
                each.set_words("")
        self.is_done = True

    def has_focus(self) -> bool:
        """焦點在這一列裡"""
        focused = QApplication.focusWidget()
        return focused is not None and (focused is self or self.isAncestorOf(focused))


class _Section(Card):
    """一張卡片與它的每一列；靠右的按鈕一樣寬"""

    def __init__(self, title: Words):
        """
        Args:
            title: 標題
        """
        super().__init__(title)
        self.rows: List[_Row] = []
        self._title: Words = title
        self._list = column(look.LIBRARY_GAP)
        lines = QWidget()
        lines.setLayout(self._list)
        self.add(lines)

    def dress(self, card: RowCard):
        """換上標題與空多少；沒有列、只剩留在原地的時標題照舊"""
        if card.rows and card.title != self._title:
            self._title = card.title
            self.set_title(card.title)
        self._list.setSpacing(card.gap)

    def arrange(self, rows: Sequence[_Row]):
        """排成這幾列，由上到下，連同留在原地的；沒有的就不出現"""
        for gone in [each for each in self.rows if each not in rows]:
            self._list.removeWidget(gone)
            gone.hide()
            gone.deleteLater()
        for number, each in enumerate(rows):
            at = self._list.itemAt(number)
            if at is None or at.widget() is not each:
                self._list.insertWidget(number, each)
                each.show()
        self.rows = list(rows)
        self.setVisible(bool(rows))
        self._even()

    def event(self, event: QEvent) -> bool:
        """按鈕的字長變了（換了一列、換語言、換字型）"""
        handled = super().event(event)
        if event.type() in (QEvent.LanguageChange, QEvent.StyleChange, QEvent.LayoutRequest):
            self._even()
        return handled

    def _even(self):
        """按鈕都照最寬的那一顆；做好的那幾列不再變，才不會動到旁邊的字"""
        done = [each for row in self.rows if row.is_done for each in row.findChildren(PushButton)]
        buttons = [each for row in self.rows if not row.is_done for each in row.findChildren(PushButton)]
        for each in buttons:
            each.ensurePolished()
        widest = max((look.LINE_BUTTON_WIDTH, *(each.minimumWidth() for each in done), *(each.sizeHint().width() for each in buttons)))
        for each in buttons:
            if each.minimumWidth() != widest:
                each.setMinimumWidth(widest)


class KeptCards(QWidget):
    """幾張卡片；內容換了只換有變的那幾列"""

    def __init__(self, now: Callable[[], datetime], changed: Phrase, empty: Phrase):
        """
        Args:
            now: 現在幾點
            changed: 人正看著的一列在背後沒有了，寫什麼
            empty: 一列都沒有時寫什麼
        """
        super().__init__()
        self._now, self._changed = now, changed
        self._sections: List[_Section] = []
        self._guarded: List[PushButton] = []            # 清單外面、一樣要守的
        self._changed_at: Optional[datetime] = None     # 上次有列出現、換了內容
        self._stack, self._empty = column(look.PAD), Text(empty, "muted")
        self._stack.addWidget(self._empty)
        self.setLayout(self._stack)
        self._leaving = QTimer(self)                    # 滑鼠或焦點剛離開：等到了別處再看要不要收
        self._leaving.setSingleShot(True)
        self._leaving.setInterval(0)
        self._leaving.timeout.connect(self._sweep)

    def guard(self, button: PushButton):
        """清單外面的一顆按鈕，清單剛換過內容時按了也不算：例如「看過了」，剛收進來的人還沒看到"""
        self._guarded.append(button)
        button.installEventFilter(self)

    def show_cards(self, cards: Sequence[RowCard]):
        """換成這些；每次都給同樣幾張、同樣的先後，沒有的那張 rows 是空的

        Args:
            cards: 由上到下的每一張
        """
        while len(self._sections) < len(cards):
            self._sections.append(_Section(cards[len(self._sections)].title))
            self._stack.addWidget(self._sections[-1])
        places, held = self._places(), self._rows_to_hold()
        drawn = [row for section, card in zip(self._sections, cards) for row in self._show_card(section, card)]
        self._settle(places, held)
        for button in (each for row in drawn for each in row.findChildren(PushButton)):
            button.installEventFilter(self)
        if drawn:
            self._set_tab_order()

    def drop(self, keys: Collection[str]):
        """這幾列是人自己收起來的：馬上不見，不留在原地

        Args:
            keys: 哪幾列；接著的 show_cards 也不會再有它們
        """
        for section in self._sections:
            rows = [row for row in section.rows if row.key not in keys]
            if rows != section.rows:
                section.arrange(rows)

    def finish(self, button: PushButton, words: Phrase, also: Sequence[str] = ()):
        """按了這一顆的那一列做好了：留在原地寫上怎麼了，不能再按

        Args:
            button: 按的那一顆
            words: 例如「選好了」
            also: 跟它一起做好的其他列（鍵）
        """
        for row in self._rows():
            if row.isAncestorOf(button):
                row.close_with(words, button)
            elif row.key in also and not row.is_done:
                row.close_with(words)

    def focus_on(self, key: str, kind: Type[QWidget]) -> Optional[QWidget]:
        """焦點放到一列裡的第一個欄位或按鈕

        Args:
            key: 哪一列
            kind: Field 或 PushButton

        Returns:
            焦點在哪一個；沒有這一列時為 None
        """
        found = next((each for row in self._rows() if row.key == key for each in row.stops() if isinstance(each, kind)), None)
        if found is not None:
            found.setFocus()
        return found

    # --- 換內容 ---

    def _rows(self) -> List[_Row]:
        """每一列，由上到下"""
        return [row for section in self._sections for row in section.rows]

    def _show_card(self, section: _Section, card: RowCard) -> List[_Row]:
        """一張卡片換成這幾列，回傳新畫的"""
        known, rows, count, drawn = {row.key: row for row in section.rows}, [], {}, []
        for wanted in card.rows:
            count[wanted.key] = count.get(wanted.key, 0) + 1
            key = wanted.key if count[wanted.key] == 1 else f"{wanted.key}#{count[wanted.key]}"
            row = known.pop(key, None) or _Row(key)
            if row.is_done or row.shown != wanted.shown:
                row.fill(wanted)
                row.changed_at = self._changed_at = self._now()
                drawn.append(row)
            rows.append(row)
        for before, row in zip((None, *section.rows), section.rows):
            if row.key in known and self._is_watched(row):
                if not row.is_done:
                    row.close_with(self._changed)
                rows.insert(rows.index(before) + 1 if before in rows else 0, row)
        section.dress(card)
        if rows != section.rows or drawn or not rows:
            section.arrange(rows)
        return drawn

    def _is_watched(self, row: _Row) -> bool:
        """人正看著：收走的話，別列會補到滑鼠底下，或焦點會跳到別列"""
        return self.underMouse() or row.has_focus()

    def _sweep(self):
        """做好了的、變了的，人不看了就收走"""
        if not any(row.is_done and not self._is_watched(row) for row in self._rows()):
            return
        places, held = self._places(), self._rows_to_hold()
        for section in self._sections:
            rows = [row for row in section.rows if not row.is_done or self._is_watched(row)]
            if rows != section.rows:
                section.arrange(rows)
        self._settle(places, held)

    def leaveEvent(self, event: QEvent):
        """滑鼠離開清單了"""
        super().leaveEvent(event)
        self._leaving.start()

    def hideEvent(self, event: QHideEvent):
        """換到別頁：留在原地的不必再留；視窗縮到最小時照舊"""
        super().hideEvent(event)
        if not event.spontaneous():
            self.drop([row.key for row in self._rows() if row.is_done])

    # --- 捲到哪裡、誰移了位置 ---

    def _scroll(self) -> Optional[QScrollArea]:
        """外面捲動的那一塊"""
        outer = self.parentWidget()
        while outer is not None and not isinstance(outer, QScrollArea):
            outer = outer.parentWidget()
        return outer

    def _places(self) -> Dict[_Row, int]:
        """每一列現在在畫面上多高的地方；沒有顯示的時候是空的"""
        scroll = self._scroll()
        if scroll is None or not self.isVisible():
            return {}
        return {row: row.mapTo(scroll.viewport(), QPoint(0, 0)).y() for row in self._rows()}

    def _rows_to_hold(self) -> List[_Row]:
        """換內容時哪一列在畫面上不動，還在的裡面取最前面的：滑鼠底下的，再來是有焦點的，再來是看得到的由上到下。
        停在最上面時是空的，新的才看得到"""
        scroll = self._scroll()
        if scroll is None or not self.isVisible() or scroll.verticalScrollBar().value() == 0:
            return []
        height = scroll.viewport().height()
        seen = [row for row, place in self._places().items() if 0 <= place < height]
        return sorted(seen, key=lambda row: (not row.underMouse(), not row.has_focus()))

    def _settle(self, places: Dict[_Row, int], held: Sequence[_Row]):
        """馬上排好，該不動的那一列捲回原位，移了位置的記下

        Args:
            places: 換之前每一列在哪裡
            held: 哪一列在畫面上不動，前面的還在就是它；空的是照現在捲到的地方
        """
        self._empty.setVisible(not self._rows())
        scroll = self._scroll()
        if not places or scroll is None:
            return
        self._lay_out(scroll)
        now = self._places()
        kept = next((row for row in held if row in now), None)
        if kept is not None and now[kept] != places[kept]:
            bar = scroll.verticalScrollBar()
            bar.setValue(bar.value() + now[kept] - places[kept])
            now = self._places()
        for row, place in now.items():
            if place != places.get(row, place):
                row.moved_at = self._now()

    def _lay_out(self, scroll: QScrollArea):
        """每一層現在就排好，不等下一輪，才量得到最後在哪裡

        由裡到外自己排，不靠已經排進去等的：電腦忙的時候，外面的可能先排進去，量到的就是排到一半的位置。
        """
        outer, inside = self, [*reversed(self.findChildren(QWidget)), self]  # findChildren 先列外面的
        while outer is not scroll.widget():
            outer = outer.parentWidget()
            inside.append(outer)
        for each in inside:
            if each.layout() is not None:
                each.layout().activate()
        QApplication.sendEvent(scroll, QEvent(QEvent.LayoutRequest))  # 捲動區照新的高度換大小

    def _set_tab_order(self):
        """Tab 照畫面上的先後走：後來才出現的列，Qt 會排到最後"""
        before: QWidget = self
        for row in self._rows():
            for each in row.stops():
                QWidget.setTabOrder(before, each)
                before = each

    # --- 按了算不算 ---

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """剛換過的、已經做好的，按了不算"""
        kind = event.type()
        if kind in _PRESSES or kind == QEvent.KeyPress and event.key() in _PRESS_KEYS:
            if watched in self._guarded:
                return self._is_recent(self._changed_at)
            row = next((each for each in self._rows() if each.isAncestorOf(watched)), None)
            return row is not None and (
                row.is_done or self._is_recent(row.changed_at) or kind in _PRESSES and self._is_recent(row.moved_at)
            )
        if kind == QEvent.FocusOut:
            self._leaving.start()
        return super().eventFilter(watched, event)

    def _is_recent(self, at: Optional[datetime]) -> bool:
        """不到半秒前；時鐘往回撥的不算"""
        return at is not None and 0 <= (self._now() - at).total_seconds() < _JUST_CHANGED
