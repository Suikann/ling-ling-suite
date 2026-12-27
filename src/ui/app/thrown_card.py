# -*- coding: utf-8 -*-
"""
設定的「刪掉和換掉的，留 30 天」：一列一件，新的在前，刪掉的按「拿回來」；換掉的按「換回…」先去看過

使用範例：
    card = ThrownCard(lambda: catalogs.core, window, tools)
    card.looking.connect(look_at)
    card.refresh()
"""
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Sequence, Tuple

from PySide6.QtCore import QEvent, QModelIndex, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QScrollArea, QWidget

from core.catalog_constants import KEPT_DAYS, SHEET_CONCERTS, SHEET_EDITIONS, SHEET_PIECES
from core.catalog_take_back import OldScore, ThrownEntry
from core.disk_words import why_not_stored
from core.locale import Phrase, phrase, written
from core.typed_date import day_text
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from services.score_actions import Fetched
from ui.app import look
from ui.app.messages import Notice
from ui.app.parts import Card, PushButton, Text, Words, beside, row
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState, button, button_width, width_of
from ui.app.score_tools import exact_time, failure_words, gone_words
from ui.app.sheet_editor import NOT_STORED

if TYPE_CHECKING:
    from ui.app.window import AppWindow

# 先列幾件，其他的按了才列
_FIRST = 6


def _what(entry: ThrownEntry) -> Words:
    """是什麼：曲名、樂章、版本、聲部、那個聲部的譜、還沒切的合併譜，或演出名稱"""
    if entry.sheet == SHEET_CONCERTS:
        return entry.name or phrase("concerts.unnamed")
    if entry.sheet == SHEET_EDITIONS:
        return phrase("thrown.edition", name=entry.name) if entry.name else phrase("thrown.edition.unnamed")
    if entry.is_combined:
        return beside(phrase("library.combined"), entry.name)
    name = entry.name or phrase("library.score")
    return phrase("thrown.score", name=entry.name) if entry.is_score and entry.name else name


@dataclass(frozen=True)
class _ThrownRow:
    """清單的一列"""
    entry: ThrownEntry
    now: Callable[[], datetime]

    @property
    def when(self) -> Phrase:
        """什麼時候；開著過了半夜，「今天」也跟著變「昨天」"""
        return exact_time(self.entry, self.now())

    @property
    def where(self) -> Words:
        """在哪一首，有好幾個版本時連同哪個版本；曲目自己的寫「曲目」，演出的寫哪一天"""
        if self.entry.sheet == SHEET_CONCERTS:
            return phrase("thrown.concert.on", date=day_text(self.entry.title)) if self.entry.title else phrase("thrown.concert")
        return phrase("thrown.piece") if self.entry.sheet == SHEET_PIECES else beside(self.entry.title, self.entry.edition)

    @property
    def action(self) -> Words:
        """右邊的按鈕"""
        return phrase("thrown.compare" if self.entry.is_replaced else "thrown.take_back")

    def spoken(self) -> str:
        """給螢幕閱讀器"""
        return " ".join(map(written, (self.when, _what(self.entry), self.where, self.action)))


class _ThrownPainter(RowPainter):
    """一件：什麼時候、是什麼、在哪裡，右邊的按鈕"""

    pad = look.PAD - look.INSET  # 內容自己貼齊對齊線，底色往外多一點

    def height(self, _data: _ThrownRow) -> int:
        """都是一行"""
        return look.LINE_ROW

    def action(self, data: _ThrownRow, box: QRectF, lit: bool = False) -> Drawn:
        """右邊的按鈕，右緣貼著對齊線；上下相疊，照最寬的那一種一樣寬"""
        width = self.parent().button_width
        return button(written(data.action), box.right() - look.INSET, box.center().y(), self.font(), lit, width)

    def texts(self, data: _ThrownRow, box: QRectF, state: RowState) -> List[Drawn]:
        """由左到右；放不下時在哪裡先縮，再來是什麼"""
        pressed, left = self.action(data, box, state.lit), box.left() + look.INSET
        when = QRectF(left, box.top(), self.parent().when_width, box.height())
        room = pressed.box.left() - look.GAP - when.right()
        what, where = written(_what(data.entry)), written(data.where)
        wide = min(width_of(what, self.font(), weight=QFont.Medium) + 1, room)
        texts = [
            Drawn(written(data.when), when, "muted", look.SMALL_SIZE),
            Drawn(what, QRectF(when.right(), box.top(), wide, box.height()), weight=QFont.Medium, short=True), pressed,
        ]
        rest = room - wide - look.ROW_GAP
        if rest > look.CONTROL_HEIGHT:
            place = QRectF(when.right() + wide + look.ROW_GAP, box.top(), rest, box.height())
            texts.append(Drawn(where, place, "muted", look.SMALL_SIZE, short=True))
        return texts


class _ThrownList(DrawnList):
    """每一件；按那一列的按鈕，或走到那一列按 Enter"""

    pressed = Signal(object)  # ThrownEntry

    def __init__(self):
        """還沒有東西"""
        self.when_width = self.button_width = 0.0  # 每一列的時間一樣寬，按鈕也是
        super().__init__(phrase("thrown.title", days=KEPT_DAYS), _ThrownPainter)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)  # 有幾列就多高，捲的是整頁

    def press(self, row: int):
        """用鍵盤按這一列"""
        self.pressed.emit(self.line(row).data.entry)

    def click(self, row: int, place):
        """點到按鈕才算"""
        data = self.line(row).data
        if self.itemDelegate().action(data, self.box(self.visualItemRect(self.item(row)))).box.contains(place):
            self.pressed.emit(data.entry)

    def _promise(self, row: int, _zone: str) -> Any:
        """按鈕寫的：「拿回來」按著的時候那個聲部補上了，變成「換回…」，就不算按過"""
        return self.line(row).data.action

    def show_entries(self, entries: Sequence[ThrownEntry], now: Callable[[], datetime]):
        """換成這幾件；now 是現在幾點"""
        found = [_ThrownRow(entry, now) for entry in entries]
        self.fill([Line(each.entry.mark, each, each.spoken) for each in found])
        self.setFixedHeight(max(len(entries), 1) * look.LINE_ROW)
        self._measure()

    def _measure(self):
        """時間與按鈕各要多寬：最寬的那一種；半夜「今天」變「昨天」也放得下"""
        times = {written(self.line(row).data.when) for row in range(self.count())} | {
            written(phrase(key, time="00:00")) for key in ("elsewhere.when.today", "elsewhere.when.yesterday")
        }
        self.when_width = max(width_of(words, self.font(), look.SMALL_SIZE) for words in times) + look.GAP
        self.button_width = max(button_width(written(phrase(key)), self.font()) for key in ("thrown.take_back", "thrown.compare"))

    def changeEvent(self, event):
        """換語言、換字型之後字長不一樣"""
        super().changeEvent(event)
        if event.type() in (QEvent.LanguageChange, QEvent.FontChange):
            self._measure()

    def focusInEvent(self, event):
        """用鍵盤走進來：整份清單比看得到的高時，捲到走到的那一列"""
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


class ThrownCard(Card):
    """設定裡的那張卡片"""

    looking = Signal(object)  # 換掉的要先去看過：ThrownEntry

    def __init__(self, core: Callable[[], CatalogCore], window: "AppWindow", bring: Callable[[ThrownEntry, Callable[[Fetched], Any]], Any]):
        """
        Args:
            core: 現在用的譜庫
            window: 主視窗；要跟人說的話經它的 say
            bring: 讓一件的內容都在這台電腦上，再在主執行緒呼叫（ui/app/score_tools.py）
        """
        super().__init__(phrase("thrown.title", days=KEPT_DAYS))
        self._core, self._window, self._bring = core, window, bring
        self._entries: Tuple[ThrownEntry, ...] = ()
        self._is_all = False  # 按過「再看 N 個」
        self._asking: Dict[str, object] = {}  # 正在向 Google 要的（ThrownEntry.mark）是哪一次按的；只認最後一次的結果
        self._list, self._none = _ThrownList(), Text(phrase("thrown.none"), "muted")
        self._list.pressed.connect(self._press)
        self._rest = PushButton("", self._show_all)
        self._below = QWidget()
        self._below.setLayout(row(self._rest, None))
        self.add(self._none)
        self.add_list(self._list)
        self.add(self._below)

    def refresh(self):
        """照現在的譜庫重寫；看不到的時候不必"""
        if self.isVisible():
            self._write()

    def showEvent(self, event):
        """打開設定時重寫"""
        super().showEvent(event)
        self._write()

    def _write(self):
        """跟現在列的一樣時不動"""
        entries = self._core().thrown
        shown = entries if self._is_all else entries[:_FIRST]
        if entries != self._entries or self._list.count() != len(shown):
            self._entries = entries
            self._list.show_entries(shown, lambda: self._core().now())
        rest = len(entries) - len(shown)
        self._none.setVisible(not entries)
        self._list.setVisible(bool(entries))
        self._below.setVisible(rest > 0)
        self._rest.set_words(phrase("thrown.rest", count=rest))

    def _show_all(self):
        """「再看 N 個」"""
        self._is_all = True
        self._write()
        self._list.setFocus()

    def _press(self, entry: ThrownEntry):
        """「拿回來」，或去看換掉的那一份"""
        if entry.is_replaced:
            self.looking.emit(entry)
            return
        core, asked = self._core(), object()
        self._asking[entry.mark] = asked  # 要到一半重新登入時沒有結果，所以再按一次就再要一次

        def came(fetched: Fetched):
            """有結果了；換了譜庫的不算"""
            if self._asking.get(entry.mark) is asked and self._core() is core:
                del self._asking[entry.mark]
                self._take_back(entry, fetched)
        self._bring(entry, came)

    def _take_back(self, entry: ThrownEntry, fetched: Fetched):
        """內容要到了：拿回來；都沒有了的講明，等的時候那個聲部放上別的譜了的不換掉它"""
        trouble = failure_words(fetched, _what(entry))
        if trouble is not None:
            self._window.say(trouble)
            return
        now = self._core().thrown_entry(entry.mark)
        if now is not None and now.is_replaced:
            self._window.say(phrase("thrown.filled", name=entry.name or phrase("library.score")))
            return
        lost: Sequence[OldScore] = fetched.lost
        if entry.is_only_score and lost:
            self._window.say(phrase("score.old.lost"))
            return
        try:
            self._core().take_back(entry.mark, lost)
        except NotThere:
            self._window.say(gone_words(entry, self._core().now()))
            self._write()
        except OSError as error:
            self._window.set_notice(NOT_STORED, Notice(phrase("library.not_stored", error=why_not_stored(error)), urgent=True))
        else:
            self._window.set_notice(NOT_STORED, None)
            name = written(_what(entry))
            is_inside = entry.title and entry.sheet != SHEET_CONCERTS
            words = phrase("thrown.back.in", title=entry.title, name=name) if is_inside else phrase("thrown.back", name=name)
            self._window.say(beside(words, phrase("thrown.back.lacking", count=len(lost)) if lost else ""), undoable=True)
