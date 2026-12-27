# -*- coding: utf-8 -*-
"""
「別處改的」一頁：試算表上改的、別台電腦改的

要選的在最上面，兩邊各一行，看得出現在用的是哪個；看不懂、沒有收進來的寫出打了什麼，按「去改」就在那裡重打；已經收進來的在下面，
改錯可以改回去。資料是譜庫核心交出來的 Elsewhere（core/catalog_elsewhere.py），這裡只照著寫、把人按的交回去。

上方的提示（notice）與最左欄的狀態帶人到這一頁；人已經在這一頁時不提示。背後收進別的時照現在的重畫，正在重打的那一格做完才換。
"""
from typing import Any, Callable, List, Optional, Sequence, Tuple
from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import QLayout, QWidget
from core.catalog_decisions import ChoiceField
from core.catalog_elsewhere import Elsewhere, Option, ToChoose, Unread
from core.catalog_status import CatalogStatus, StatusKind
from core.catalog_taken_items import TakenItem
from core.day_and_time import day_and_time
from core.locale import Phrase, phrase
from core.score_edits import OnHuaXia
from core.voice_edits import NotThere
from services.catalog_core import Choosing
from services.catalogs import Catalogs
from ui.app import look
from ui.app.messages import Notice
from ui.app.parts import Card, Choice, Field, Page, PushButton, ShortText, Text, Words, beside, clear, column, row
from ui.app.piece_menu import on_huaxia_words
from ui.app.sheet_editor import NOT_STORED
from ui.app.status_panel import sheet_trouble

# 連不上時，按了要等連上才做的：說一聲
_WAITING_KINDS = (StatusKind.OFFLINE, StatusKind.EXPIRED, StatusKind.SIGNED_OUT)


def notice(elsewhere: Elsewhere, see: Callable[[], Any]) -> Optional[Notice]:
    """上方提示寫什麼；沒有人還沒看過的時為 None

    Args:
        elsewhere: 別處改的
        see: 按「看改了什麼」做什麼
    """
    if not elsewhere.is_new:
        return None
    asked, unread, taken = len(elsewhere.new_to_choose), len(elsewhere.new_unread), elsewhere.changed_on_sheet
    if asked == 1 and elsewhere.new_to_choose[0].is_between:
        words = phrase(f"elsewhere.notice.{elsewhere.new_to_choose[0].clash.value}")
    elif asked:
        words = phrase("elsewhere.notice.choose", count=asked)
    elif taken and unread:
        words = phrase("elsewhere.notice.sheet_unread", count=taken + unread, unread=unread)
    else:
        words = phrase("elsewhere.notice.sheet", count=taken) if taken else phrase("elsewhere.notice.unread", count=unread)
    return Notice(words, ((phrase("elsewhere.see"), see),), urgent=bool(asked or unread), rank=20)


class _Lines(QWidget):
    """一張卡片裡的每一行，靠右的按鈕一樣寬；換語言、換字型之後重新排成一樣寬"""

    def __init__(self, layout: QLayout):
        """
        Args:
            layout: 排好的每一行
        """
        super().__init__()
        self.setLayout(layout)
        self._even()

    def event(self, event) -> bool:
        """按鈕的字長變了"""
        handled = super().event(event)
        if event.type() in (QEvent.LanguageChange, QEvent.StyleChange, QEvent.LayoutRequest):
            self._even()
        return handled

    def _even(self):
        """照最寬的那一顆"""
        buttons = self.findChildren(PushButton)
        for button in buttons:
            button.ensurePolished()
        widest = max((button.sizeHint().width() for button in buttons), default=0)
        for button in buttons:
            button.setMinimumWidth(max(widest, look.LINE_BUTTON_WIDTH))


class ElsewherePage(Page):
    """別處改的"""

    left = Signal()  # 看過了，回譜庫

    def __init__(self, catalogs: Catalogs, window):
        """
        Args:
            catalogs: 這台電腦上的譜庫
            window: 主視窗：在下方說一句、在上方提示
        """
        self._done = PushButton(phrase("elsewhere.seen"), self._finish, kind="main")
        super().__init__(phrase("elsewhere.title"), self._done)
        self._catalogs, self._window = catalogs, window
        self._shown: Optional[Tuple[Elsewhere, tuple]] = None
        self._unfolded: set = set()        # 拆開來看的（TakenItem.key）
        self._fixing: Optional[QWidget] = None  # 正在重打的那一格
        self._sections = column(look.PAD)
        body = QWidget()
        body.setLayout(self._sections)
        self.add(body)

    def open(self):
        """到這一頁了"""
        self._fixing = None
        self._shown = None
        self.refresh()
        self._done.setFocus()

    def refresh(self):
        """照現在的重畫；跟畫著的一樣、不在這一頁，或人正在重打一格時不動"""
        elsewhere, status = self._catalogs.core.elsewhere, self._catalogs.status
        stopped = tuple(each for each in status.troubles if each.is_page)
        if not self.isVisible() or self._fixing is not None or self._shown == (elsewhere, stopped):
            return
        self._shown = elsewhere, stopped
        place = self._focused_button()
        clear(self._sections)
        between = all(each.is_between for each in elsewhere.to_choose)
        self._list(
            phrase("elsewhere.card.between" if between else "elsewhere.card.choose"), elsewhere.to_choose, self._question,
            look.SECTION_GAP,
        )
        self._list(phrase("elsewhere.card.unread"), elsewhere.unread, self._unread)
        self._list(phrase("elsewhere.card.stopped"), stopped, lambda each: [_wrapped(Text(sheet_trouble(each)))])
        self._list(phrase("elsewhere.card.sheet"), elsewhere.on_sheet, self._taken)
        self._list(phrase("elsewhere.card.computer"), elsewhere.on_computer, self._taken)
        if not self._sections.count():
            self._sections.addWidget(Text(phrase("elsewhere.empty"), "muted"))
        if place is not None:
            QTimer.singleShot(0, lambda: self._focus_again(place))

    def showEvent(self, event):
        """離開的時候收進的，回來才畫"""
        super().showEvent(event)
        self.refresh()

    # --- 畫 ---

    def _list(
        self, title: Phrase, items: Sequence[Any], lines: Callable[[Any], List[QWidget]], gap: int = look.LIBRARY_GAP,
    ):
        """一張卡片，一項幾行；沒有的不放

        Args:
            title: 卡片的標題
            items: 每一項
            lines: 一項畫成哪幾行
            gap: 兩項之間空多少
        """
        if not items:
            return
        card, listed = Card(title), column(gap)
        for item in items:
            one = column(look.LIBRARY_GAP)
            for line in lines(item):
                one.addWidget(line)
            listed.addLayout(one)
        card.add(_Lines(listed))
        self._sections.addWidget(card)

    def _question(self, item: ToChoose) -> List[QWidget]:
        """要選的一處：曲名與哪一格，底下一邊一行"""
        lines = [_line(ShortText(item.title, "strong"), *([ShortText(item.what, "strong")] if item.what else []), None)]
        if item.why is not None:
            lines.append(_wrapped(Text(item.why, "muted")))
        for number, option in enumerate(item.options):
            lines.append(self._option(item, number, option))
            if option.notes:
                lines.append(_wrapped(Text(beside(*option.notes), "muted")))
        return lines

    def _option(self, item: ToChoose, number: int, option: Option) -> QWidget:
        """一邊：誰、什麼時候、是什麼，與按鈕；要填的填好才按得下去"""
        fields = [(field, self._field(field)) for field in option.fields]
        button = PushButton(
            option.button, lambda: self._choose(item, number, {field.key: _typed(widget) for field, widget in fields}),
        )

        def look_whether_filled(_value: Any = None):
            """填好了才按得下去"""
            button.setEnabled(all(field.accepts(_typed(widget)) for field, widget in fields))
        for _field, widget in fields:
            (widget.chosen if isinstance(widget, Choice) else widget.textChanged).connect(look_whether_filled)
        look_whether_filled()
        value = ShortText(option.value)
        items: List[Optional[QWidget]] = [value, *(widget for _field, widget in fields)]
        if option.who is not None:
            who = ShortText(self._who_when(option), "muted")
            who.setFixedWidth(look.WHO_WIDTH)
            items = [who, *items]
            if option.is_in_use:
                items.append(Text(phrase("elsewhere.in_use"), "muted"))
        return _line(*items, *(() if fields else (None,)), button)

    def _who_when(self, option: Option) -> Words:
        """「這台電腦，今天 14:02」；不知道什麼時候的只寫誰"""
        when = day_and_time(option.at, self._catalogs.now())
        return option.who if when is None else phrase("elsewhere.who_when", who=option.who, when=when)

    @staticmethod
    def _field(field: ChoiceField) -> QWidget:
        """選了要填的一格：從幾個裡面挑，或自己打"""
        if field.options:
            return Choice(field.label, [("", field.hint), *((each, each) for each in field.options)], "")
        typed = Field(field.label, lambda _text: None, field.hint)
        typed.setMinimumWidth(look.NEW_NAME_WIDTH)
        return typed

    def _unread(self, item: Unread) -> List[QWidget]:
        """看不懂的一格：哪一首、打了什麼；按「去改」換成打字的欄位"""
        if item.source is None:
            return [_line(ShortText(item.title, "strong"), ShortText(phrase("elsewhere.gone", what=item.what, typed=item.typed)), None)]
        words = ShortText(phrase("elsewhere.typed", what=item.what, typed=item.typed))
        field = Field(item.what, lambda _text: None, item.hint)
        field.setText(item.typed)
        field.setFixedWidth(look.NEW_NAME_WIDTH)
        field.hide()
        fix = PushButton(phrase("elsewhere.fix"), lambda: self._fix(item, words, field, fix))
        field.returnPressed.connect(lambda: self._fix(item, words, field, fix))
        field.installEventFilter(self)
        lines = [_line(ShortText(item.title, "strong"), words, field, None, fix)]
        hints = beside(phrase("elsewhere.kept", kept=item.kept) if item.kept else "", item.hint)
        return [*lines, _wrapped(Text(hints, "muted"))] if hints else lines

    def _taken(self, item: TakenItem, role: str = "strong") -> List[QWidget]:
        """收進來的一項：哪一首、改了什麼、原本與現在的；併成一項的可以分開看，拆開來的曲名不加粗"""
        def turn():
            """分開看，或收起來"""
            self._unfolded ^= {item.key}
            self._shown = None
            self.refresh()
        is_open = item.key in self._unfolded
        parts = [PushButton(phrase("elsewhere.fold" if is_open else "elsewhere.unfold"), turn)] if item.parts else []
        lines = [_line(
            ShortText(item.title, role), ShortText(_what_changed(item)), None, *parts,
            PushButton(phrase("elsewhere.put_back"), lambda: self._put_back(item)),
        )]
        return [*lines, *(line for each in item.parts for line in self._taken(each, role=""))] if is_open else lines

    # --- 人按的 ---

    def _choose(self, item: ToChoose, number: int, values: dict):
        """選好一處"""
        done = self._try(lambda: self._catalogs.core.choose(item, number, values))
        if done is Choosing.DONE:
            self._window.say(item.options[number].told, undoable=True)
        elif done is Choosing.WAITING:
            self._say_waiting("elsewhere.said.picked")

    def _put_back(self, item: TakenItem):
        """收進來的改回去"""
        done = self._try(lambda: self._catalogs.core.put_back(item))
        if done is None:
            return
        if not done.is_changed:
            self._window.say(phrase("elsewhere.said.not_put_back"))
            return
        left = phrase("window.undo.left", count=done.skipped) if done.skipped else ""
        self._window.say(beside(item.back, left), undoable=True)

    def _fix(self, item: Unread, words: ShortText, field: Field, button: PushButton):
        """按了「去改」：換成打字的欄位；打好了交出去"""
        if self._fixing is None:
            self._fixing = field
            words.set_words(item.what)
            field.show()
            button.set_words(phrase("elsewhere.fixed"))
            field.setFocus()
            field.selectAll()
            return
        if self._fixing is not field:
            return
        text = field.text().strip()
        self._fixing = None
        if text and text != item.typed and self._try(lambda: self._catalogs.core.retype(item, text) or True):
            self._say_waiting("elsewhere.said.fixed")
        self._shown = None
        self.refresh()

    def eventFilter(self, watched, event) -> bool:
        """正在重打時按 Esc：不改了"""
        if watched is self._fixing and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self._fixing, self._shown = None, None
            self.refresh()
            return True
        return super().eventFilter(watched, event)

    def _finish(self):
        """看過了"""
        self._catalogs.core.mark_seen()
        self._fixing = None
        self.left.emit()

    def _try(self, action: Callable[[], Any]) -> Any:
        """做一件會改譜庫的事；寫不進這台電腦時在上方說，譜還在華夏上、別台已經刪掉時在下方說，回傳 None"""
        try:
            done = action()
        except OnHuaXia as error:
            self._window.say(on_huaxia_words(error))
            return None
        except NotThere:
            self._window.say(phrase("thrown.gone"))
            return None
        except OSError as error:
            self._window.set_notice(NOT_STORED, Notice(phrase("library.not_stored", error=str(error)), urgent=True))
            return None
        self._window.set_notice(NOT_STORED, None)
        return done

    def _say_waiting(self, words: str):
        """連不上 Google 時說一聲連上才做；連得上的馬上就做好，不必說"""
        status: CatalogStatus = self._catalogs.status
        if status.kind in _WAITING_KINDS:
            self._window.say(phrase(words))

    # --- 焦點 ---

    def _focused_button(self) -> Optional[int]:
        """焦點在內容的第幾顆按鈕；不在按鈕上時為 None"""
        buttons = [each for each in self.findChildren(PushButton) if each is not self._done]
        return next((number for number, each in enumerate(buttons) if each.hasFocus()), None)

    def _focus_again(self, place: int):
        """按的那顆按鈕換掉了：焦點放到接著的那一顆，都沒有了放到「看過了」"""
        buttons = [each for each in self.findChildren(PushButton) if each is not self._done and each.isVisibleTo(self)]
        (buttons[min(place, len(buttons) - 1)] if buttons else self._done).setFocus()


def _typed(widget: QWidget) -> str:
    """填了什麼"""
    return widget.value() if isinstance(widget, Choice) else widget.text()


def _what_changed(item: TakenItem) -> Words:
    """「難度　空白 → 中等」；整列新增、刪掉的只寫改了什麼"""
    if item.before is None or item.after is None:
        return item.what
    return beside(item.what, phrase("elsewhere.change", before=item.before, after=item.after))


def _line(*items: Optional[QWidget]) -> QWidget:
    """一排：資料那一格吃剩下的寬度"""
    line, layout = QWidget(), row(*items)
    line.setLayout(layout)
    line.setMinimumHeight(look.CONTROL_HEIGHT if any(isinstance(each, PushButton) for each in items) else 0)
    return line


def _wrapped(text: Text) -> Text:
    """放不下時折成幾行"""
    text.setWordWrap(True)
    return text
