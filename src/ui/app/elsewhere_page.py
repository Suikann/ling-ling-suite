# -*- coding: utf-8 -*-
"""
「別處改的」一頁：試算表上改的、別台電腦改的

要選的在最上面，兩邊各一行，看得出現在用的是哪個；看不懂、沒有收進來的寫出打了什麼，按「去改」就在那裡重打；已經收進來的在下面，
改錯可以改回去。資料是譜庫核心交出來的 Elsewhere（core/catalog_elsewhere.py），這裡只照著寫、把人按的交回去。

這一頁的選擇會移除曲目、蓋掉別人的改動，所以人沒看過的一定按不到：背後隨時收進別的，都由 KeptCards 只換有變的那幾列，
做好的留在原地（ui/app/kept_cards.py）。打到一半的字記在 _drafts，換頁、那一列重畫都還在，選好、改好或按 Esc 才拿掉。

上方的提示（notice）與最左欄的狀態帶人到這一頁；人已經在這一頁時不提示。
"""
from dataclasses import replace
from functools import partial
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QWidget
from core.catalog_columns import SheetTrouble
from core.catalog_decisions import ChoiceField
from core.catalog_elsewhere import Elsewhere, Option, ToChoose, Unread
from core.catalog_models import LeftFile
from core.catalog_status import StatusKind
from core.catalog_taken_items import FOLD, TakenItem, kept_together
from core.day_and_time import day_and_time
from core.locale import Phrase, phrase
from core.score_edits import OnHuaXia
from services.catalog_core import Choosing
from services.catalogs import Catalogs
from ui.app import look
from ui.app.kept_cards import WHILE_OPEN, CardRow, KeptCards, RowCard
from ui.app.messages import Notice, left_words
from ui.app.parts import Choice, Field, Page, PushButton, ShortText, Text, Words, beside, column, row
from ui.app.piece_menu import on_huaxia_words
from ui.app.status_panel import sheet_trouble

# 連不上時，按了要等連上才做的：說一聲
_WAITING_KINDS = (StatusKind.OFFLINE, StatusKind.EXPIRED, StatusKind.SIGNED_OUT)
# 看不懂的一格重打時，記在 _drafts 的欄位鍵
_TYPED = "typed"


def notice(elsewhere: Elsewhere, see: Callable[[], Any]) -> Optional[Notice]:
    """上方提示寫什麼；沒有人還沒看過的時為 None

    Args:
        elsewhere: 別處改的
        see: 按「看改了什麼」做什麼
    """
    if not elsewhere.is_new:
        return None
    asked, unread, taken = elsewhere.new_to_choose, len(elsewhere.new_unread), elsewhere.changed_to_tell
    if len(asked) == 1 and asked[0].is_between:
        words = phrase(f"elsewhere.notice.{asked[0].clash.value}")
    elif asked:
        words = phrase("elsewhere.notice.choose", count=len(asked))
    elif taken and unread:
        where = "somewhere" if elsewhere.somewhere else "sheet"
        words = phrase(f"elsewhere.notice.{where}_unread", count=taken + unread, unread=unread)
    elif taken:
        words = phrase(f"elsewhere.notice.{'somewhere' if elsewhere.somewhere else 'sheet'}", count=taken)
    elif unread:
        words = phrase("elsewhere.notice.unread", count=unread)
    else:
        words = phrase("elsewhere.notice.left", count=len(elsewhere.left))
    return Notice(words, ((phrase("elsewhere.see"), see),), urgent=bool(asked or unread or elsewhere.left), rank=20)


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
        self._done.pressed.connect(self._remember_shown)
        self._catalogs, self._window = catalogs, window
        self._core = catalogs.core
        self._shown = Elsewhere()                         # 畫著的是哪一刻的
        self._pressed_on = self._shown                    # 按下「看過了」時畫著的
        self._unfolded: set = set()                       # 拆開來看的（TakenItem.key），離開之前少到不必併了也還在
        self._wholes: Dict[str, TakenItem] = {}           # 拆開來的每一列（CardRow.key）現在是哪一項的
        self._drafts: Dict[Tuple[str, str], str] = {}     # 打到一半的：（哪一列，哪一個欄位）→ 字
        self._is_doing = False                            # 正在做人按的那一件：做完才照新的換
        self._cards = KeptCards(catalogs.now, phrase("elsewhere.done.changed"), phrase("elsewhere.empty"))
        self._cards.guard(self._done)
        self.add(self._cards)

    def open(self):
        """到這一頁了；上次按了「去改」而沒有打什麼的，不必還開著"""
        for item in self._core.elsewhere.unread:
            if self._drafts.get((item.place, _TYPED)) == item.typed:
                self._forget(item.place)
        self.to_top()
        self.refresh()
        self._done.setFocus()

    def showEvent(self, event):
        """離開的時候收進的，回來才畫；拆開來看的一組少到不必併了的，回來時各自一項"""
        super().showEvent(event)
        if not event.spontaneous():
            now = self._core.elsewhere
            self._unfolded &= {each.key for each in (*now.new_undone, *now.on_sheet, *now.on_computer) if each.parts}
        self.refresh()

    def refresh(self):
        """照現在的換；不在這一頁時等回來再說"""
        if not self.isVisible() or self._is_doing:
            return
        if self._catalogs.core is not self._core:  # 換了一個譜庫
            self._core = self._catalogs.core
            self._unfolded.clear()
            self._drafts.clear()
        elsewhere = self._shown = self._core.elsewhere
        stopped = [each for each in self._catalogs.status.troubles if each.is_page]
        between = all(each.is_between for each in elsewhere.to_choose)
        self._wholes.clear()
        self._cards.show_cards((
            RowCard(
                phrase("elsewhere.card.between" if between else "elsewhere.card.choose"),
                [CardRow(each.place, each, partial(self._question, each)) for each in elsewhere.to_choose], look.SECTION_GAP,
            ),
            RowCard(phrase("elsewhere.card.unread"), [self._unread_row(each) for each in elsewhere.unread], look.SECTION_GAP),
            RowCard(phrase("elsewhere.card.left"), [CardRow(each.file_id, each, partial(_left, each)) for each in elsewhere.left]),
            RowCard(phrase("elsewhere.card.stopped"), [CardRow(each.sheet, each, partial(_stopped, each)) for each in stopped]),
            RowCard(phrase("elsewhere.card.undone"), self._taken_rows("undone", elsewhere.new_undone)),
            RowCard(phrase("elsewhere.card.sheet"), self._taken_rows("sheet", elsewhere.on_sheet)),
            RowCard(phrase("elsewhere.card.somewhere"), self._taken_rows("somewhere", elsewhere.somewhere)),
            RowCard(phrase("elsewhere.card.computer"), self._taken_rows("computer", elsewhere.on_computer)),
        ))

    # --- 要選的 ---

    def _question(self, item: ToChoose) -> QWidget:
        """要選的一處：曲名與哪一格，底下一邊一行"""
        title = ShortText(item.title, "strong", look.TITLE_LEAST)
        lines = [_line(title, *([_wrapped(item.what, "strong")] if item.what else ()))]
        if item.why is not None:
            lines.append(_wrapped(item.why, "muted"))
        if item.now is not None:
            lines.append(_line(_who(phrase("elsewhere.library_now")), _value(item.now)))
        return _lines(*lines, *(self._option(item, number, option) for number, option in enumerate(item.options)))

    def _option(self, item: ToChoose, number: int, option: Option) -> QWidget:
        """一邊：誰、什麼時候、是什麼，與按鈕；要填的填好才按得下去"""
        fields = [(field, self._field(item, field)) for field in option.fields]
        button = PushButton(option.button, lambda: self._choose(item, number, button, {
            field.key: _written_in(widget) for field, widget in fields
        }))

        def look_whether_filled(_value: Any = None):
            """填好了才按得下去；打到哪裡先記著"""
            for field, widget in fields:
                self._drafts[(item.place, field.key)] = _written_in(widget)
            button.setEnabled(all(field.accepts(_written_in(widget)) for field, widget in fields))
        for _field, widget in fields:
            (widget.chosen if isinstance(widget, Choice) else widget.textChanged).connect(look_whether_filled)
        look_whether_filled()
        value: QWidget = _value(option.value, 0 if fields else look.VALUE_LEAST)
        told: List[QWidget] = [] if option.who is None else [_who(self._who_when(option))]
        if option.notes:
            value = _lines(value, *(_wrapped(each, "muted") for each in option.notes), gap=0)
        in_use = [Text(phrase("elsewhere.in_use"), "muted").level()] if option.is_in_use else []
        for each in in_use:
            each.setProperty(WHILE_OPEN, True)
        return _line(*told, value, *(widget for _field, widget in fields), *in_use, button, grows=fields[-1][1] if fields else value)

    def _who_when(self, option: Option) -> Words:
        """「這台電腦，今天 14:02」；不知道什麼時候的只寫誰"""
        when = day_and_time(option.at, self._catalogs.now())
        return option.who if when is None else phrase("elsewhere.who_when", who=option.who, when=when)

    def _field(self, item: ToChoose, field: ChoiceField) -> QWidget:
        """選了要填的一格：從幾個裡面挑，或自己打；打到一半的還在"""
        draft = self._drafts.get((item.place, field.key), "")
        if field.options:
            options = [("", field.hint), *((each, each) for each in field.options)]
            return Choice(field.label, options, draft if draft in field.options else "")
        typed = Field(field.label, lambda _text: None, field.hint)
        typed.setText(draft)
        typed.setMinimumWidth(look.NEW_NAME_WIDTH)
        return typed

    def _choose(self, item: ToChoose, number: int, button: PushButton, values: Dict[str, str]):
        """選好一處"""
        option = item.options[number]
        done = self._do(
            button, phrase("elsewhere.done.chosen"), lambda: self._core.choose(item, number, values),
            lambda done: done is not Choosing.GONE,
        )
        if done is None:
            return
        self._forget(item.place)
        if done is Choosing.DONE:
            self._window.say(option.told, undoable=True)
        elif done is Choosing.WAITING:
            self._say_sent(option.told, "elsewhere.said.picked")
        else:
            self._window.say(phrase("elsewhere.said.not_put_back"))

    # --- 看不懂的 ---

    def _unread_row(self, item: Unread) -> CardRow:
        """看不懂的一格；正在重打的是另一個樣子"""
        is_fixing = (item.place, _TYPED) in self._drafts and item.source is not None
        return CardRow(item.place, (item, is_fixing), partial(self._fixing if is_fixing else self._unread, item))

    def _unread(self, item: Unread) -> QWidget:
        """哪一首、打了什麼；按「去改」就在這裡重打"""
        title = _title(item.title)
        if item.source is None:
            return _line(title, _value(phrase("elsewhere.gone", what=item.what, typed=item.typed)))
        words = _value(phrase("elsewhere.typed", what=item.what, typed=item.typed))
        return _with_hint(item, _line(title, words, PushButton(phrase("elsewhere.fix"), lambda: self._start_fixing(item))))

    def _fixing(self, item: Unread) -> QWidget:
        """正在重打：打字的欄位與「改好」"""
        draft = item.place, _TYPED
        field = Field(item.what, lambda text: self._drafts.update({draft: text}), item.hint)
        field.setText(self._drafts[draft])
        field.setFixedWidth(look.NEW_NAME_WIDTH)
        field.installEventFilter(self)
        field.setProperty("fixing", item.place)
        button = PushButton(phrase("elsewhere.fixed"), lambda: self._fix(item, field, button))
        field.returnPressed.connect(lambda: self._fix(item, field, button))
        return _with_hint(item, _line(_title(item.title), _value(item.what, 0), field, button))

    def _start_fixing(self, item: Unread):
        """按了「去改」：換成打字的欄位，原本打的先放著"""
        self._drafts[(item.place, _TYPED)] = item.typed
        self.refresh()
        field = self._cards.focus_on(item.place, Field)
        if field is not None:
            field.selectAll()

    def _stop_fixing(self, place: str):
        """不改了；焦點由 KeptCards 換到同一列的「去改」"""
        self._forget(place)
        self.refresh()

    def _fix(self, item: Unread, field: Field, button: PushButton):
        """打好了，交出去；沒有改的、清成空白的當成不改了"""
        text = field.text().strip()
        if text in ("", item.typed):
            self._stop_fixing(item.place)
            return
        done = self._do(button, phrase("elsewhere.done.fixed"), lambda: self._core.retype(item, text) or True)
        if done is not None:
            self._forget(item.place)
            told = phrase("elsewhere.said.retyped", title=item.title, what=item.what)
            if isinstance(item.source, str):  # 社團設定直接改在這台電腦上
                self._window.say(told, undoable=True)
            else:
                self._say_sent(told, "elsewhere.said.fixed")

    def eventFilter(self, watched, event) -> bool:
        """正在重打時按 Esc：不改了"""
        if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape and watched.property("fixing"):
            self._stop_fixing(watched.property("fixing"))
            return True
        return super().eventFilter(watched, event)

    def _forget(self, place: str):
        """這一列打到一半的不要了"""
        for key in [key for key in self._drafts if key[0] == place]:
            del self._drafts[key]

    # --- 收進來的 ---

    def _taken_rows(self, card: str, items: Sequence[TakenItem]) -> List[CardRow]:
        """收進來的每一項；拆開來看的，底下接著每一項，曲名不加粗，改回去幾項之後少到不必併了也照樣在一起

        Args:
            card: 哪一張卡片：同一格在兩張卡片都有時分得開
            items: 每一項
        """
        rows = []
        for item in kept_together(items, self._unfolded):
            is_open = item.key in self._unfolded
            rows.append(CardRow(f"{card}/{item.key}", (item, is_open), partial(self._taken, card, item, is_open)))
            for part in item.parts if is_open else ():
                rows.append(CardRow(f"{card}/{part.key}", (part, ""), partial(self._taken, card, part, False, role="")))
                self._wholes[rows[-1].key] = item
        return rows

    def _taken(self, card: str, item: TakenItem, is_open: bool, role: str = "strong") -> QWidget:
        """收進來的一項：哪一首、改了什麼、原本與現在的；併成一項的可以分開看，少到不必併了的收不起來"""
        def turn():
            """分開看，或收起來"""
            if is_open:
                self._cards.drop(self._parts_of(card, item))
            self._unfolded ^= {item.key}
            self.refresh()
        words: Words = item.what
        if item.before is not None and item.after is not None:
            words = beside(item.what, phrase("elsewhere.change", before=item.before, after=item.after))
        parts = [PushButton(phrase("elsewhere.fold" if is_open else "elsewhere.unfold"), turn)] if len(item.parts) >= FOLD else []
        put_back = PushButton(phrase("elsewhere.put_back"), lambda: self._put_back(card, item, put_back))
        return _line(_title(item.title, role), _value(words), *parts, put_back)

    @staticmethod
    def _parts_of(card: str, item: TakenItem) -> List[str]:
        """拆開來的每一項是哪幾列（CardRow.key）"""
        return [f"{card}/{part.key}" for part in item.parts]

    def _put_back(self, card: str, item: TakenItem, button: PushButton):
        """收進來的改回去；併成一項的，拆開來的每一項也都做好了，拆開來的最後一項做好了，那一整項也是"""
        also, whole = self._parts_of(card, item), self._wholes.get(f"{card}/{item.key}")
        if whole is not None and len(whole.parts) == 1:
            also.append(f"{card}/{whole.key}")
        done = self._do(
            button, phrase("elsewhere.done.put_back"), lambda: self._core.put_back(item), lambda done: done.is_changed, also=also,
        )
        if done is None:
            return
        if not done.is_changed:
            self._window.say(beside(phrase("elsewhere.said.not_put_back"), left_words(replace(done, skipped=0))))
            return
        self._window.say(beside(item.back, left_words(done)), undoable=True)

    # --- 做完之後 ---

    def _remember_shown(self):
        """按下「看過了」了；放開之前又收進的，人還沒看到"""
        self._pressed_on = self._shown

    def _finish(self):
        """看過了：按下去的時候畫著的那些"""
        self._core.mark_seen(self._pressed_on)
        self.left.emit()

    def _do(
        self, button: PushButton, words: Phrase, action: Callable[[], Any], is_done: Callable[[Any], bool] = lambda _done: True,
        also: Sequence[str] = (),
    ) -> Any:
        """做一件人按的事，做好的那一列留在原地寫上 words；寫不進這台電腦時在上方說，譜還在華夏上不能刪的在下方說，回傳 None

        Args:
            button: 按的那一顆
            words: 做好了寫什麼
            action: 做什麼，回傳不是 None 的結果
            is_done: 看結果說真的做了沒有；沒有做的那一列照新的換
            also: 跟著一起做好的其他列
        """
        self._is_doing = True
        try:
            is_stored, done = self._window.store(action)
            if is_stored and is_done(done):
                self._cards.finish(button, words, also)
            return done
        except OnHuaXia as error:
            self._window.say(on_huaxia_words(error))
            return None
        finally:
            self._is_doing = False
            self.refresh()

    def _say_sent(self, told: Words, waiting: str):
        """記下了、跟著送出做的，說做了什麼；連不上 Google 時說連上才做。都不能復原

        Args:
            told: 連得上時說的
            waiting: 連不上時說的（字串鍵）
        """
        is_waiting = self._catalogs.status.kind in _WAITING_KINDS
        self._window.say(phrase(waiting) if is_waiting else told, final=True)


def _written_in(widget: QWidget) -> str:
    """填了什麼"""
    return widget.value() if isinstance(widget, Choice) else widget.text()


def _stopped(trouble: SheetTrouble) -> QWidget:
    """停止更新的一頁"""
    return _wrapped(sheet_trouble(trouble))


def _left(file: LeftFile) -> QWidget:
    """留在 Drive 上、沒有收進來的一個檔：檔名，與在哪個資料夾"""
    return _line(_title(file.name), _value(phrase("elsewhere.left", folder=file.folder)))


def _with_hint(item: Unread, line: QWidget) -> QWidget:
    """看不懂的一格，底下寫譜庫現在的與該怎麼寫"""
    hints = beside(phrase("elsewhere.kept", kept=item.kept) if item.kept else "", item.hint)
    return _lines(line, _wrapped(hints, "muted")) if hints else line


# --- 排版 ---


def _lines(*lines: QWidget, gap: int = look.LIBRARY_GAP) -> QWidget:
    """同一件事的幾行"""
    whole, stack = QWidget(), column(gap)
    for each in lines:
        stack.addWidget(each)
    whole.setLayout(stack)
    return whole


def _line(*items: QWidget, grows: Optional[QWidget] = None) -> QWidget:
    """一排，第一行對齊；折行的那一段吃剩下的寬度

    Args:
        items: 由左到右
        grows: 哪一個吃剩下的；省略時是折行的那一段，都沒有時空在最後一個前面，只有一個時空在它後面
    """
    line, layout = QWidget(), row(*items)
    grows = grows or next((each for each in items if isinstance(each, Text) and each.wordWrap()), None)
    for each in items:
        layout.setAlignment(each, Qt.AlignTop)
    if grows is None:
        layout.insertStretch(max(len(items) - 1, 1), 1)
    else:
        layout.setStretchFactor(grows, 1)
    line.setLayout(layout)
    return line


def _title(words: Words, role: str = "strong") -> Text:
    """曲名：太長時才截短，後面的內容再長也看得到"""
    return ShortText(words, role, look.TITLE_LEAST).level()


def _who(words: Words) -> Text:
    """一邊是誰、什麼時候改的；兩邊一樣寬，值才對得齊"""
    who = ShortText(words, "muted").level()
    who.setFixedWidth(look.WHO_WIDTH)
    return who


def _value(words: Words, least: int = look.VALUE_LEAST) -> Text:
    """改了什麼、是什麼：跟按鈕同一排，放不下時折成幾行，看得到全部

    Args:
        words: 文字
        least: 再擠也留多寬；後面接著欄位的是 0，照字的寬度
    """
    value = _wrapped(words).level() if least else Text(words).level()
    value.setMinimumWidth(least)
    return value


def _wrapped(words: Words, role: str = "") -> Text:
    """放不下時折成幾行"""
    text = Text(words, role)
    text.setWordWrap(True)
    return text
