# -*- coding: utf-8 -*-
"""
設定的「樂器」：每種樂器的全名、英文、譜上也會寫成什麼、聲部組，一個聲部組一段，照總譜由上往下

離開欄位或按 Enter 就存，選了聲部組馬上換，都說出有幾首曲目一起換、附「復原」；不能用的名稱說為什麼，回到原本的，幾個寫法裡有不能用的
只有那幾個不收。

一列以是哪種樂器（連同哪種樂團）認，不記第幾列：背後收進別的時只換有變的，焦點與打到一半的字留著，人在用的那一列在畫面上不動。正在找的時候
改得對不上了也留著，換了找的字才重找，還沒存成的一直留著。看不到這一頁時不重算；一百多種時先擺好看得到的，其他的接著擺，打開這一頁才不會停住。

使用範例：
    card = InstrumentCard(lambda: catalogs.core, window)
    card.refresh()
    card.bring(instrument_id)        # 捲到那一列
"""
from contextlib import contextmanager
from functools import partial
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Tuple, TYPE_CHECKING

from PySide6.QtCore import QEvent, QPoint, QTimer, Qt
from PySide6.QtWidgets import QApplication, QGridLayout, QScrollArea, QSizePolicy, QWidget

from core.catalog_view import CatalogView
from core.constants import OrchestraType
from core.instrument_book import InstrumentEntry, PassedOver
from core.instrument_edits import BadName, Changed, InstrumentField, NoInstrument
from core.instrument_groups import InstrumentGroup, found_in
from core.locale import phrase
from services.catalog_core import CatalogCore, CatalogReadOnly
from ui.app import look
from ui.app.parts import Card, Choice, Field, SearchField, ShortText, Text, Words, beside, column
from ui.app.voice_rows import section_words

if TYPE_CHECKING:
    from ui.app.window import AppWindow

Key = Tuple[OrchestraType, str]  # 哪種樂團，樂器對照的編號或聲部組

# 每一列由左到右的欄位，與欄位叫什麼（字串鍵 instrument.field.<它>）
_FIELDS = {InstrumentField.NAME: "name", InstrumentField.ENGLISH: "english", InstrumentField.ALIASES: "aliases"}
# 超過這麼多種才要找
_FIND_FROM = 30
# 一次擺幾列
_AT_ONCE = 20


class InstrumentCard(Card):
    """樂器對照"""

    def __init__(self, core: Callable[[], CatalogCore], window: "AppWindow"):
        """
        Args:
            core: 現在用的譜庫；換了譜庫之後是另一個
            window: 主視窗；要跟人說的話經它的 say，寫進這台電腦經它的 store
        """
        super().__init__(phrase("instruments.title"))
        self._core, self._window = core, window
        self._owner: Optional[CatalogCore] = None  # 列的是哪一個譜庫的
        self._groups: Tuple[InstrumentGroup, ...] = ()
        self._rows: Dict[Key, _InstrumentRow] = {}
        self._heads: Dict[Key, List[Text]] = {}
        self._shape: Optional[Tuple] = None        # 現在由上到下擺了哪幾段、哪幾列；拿掉過、要重擺時為 None
        self._sought = ""                          # 列的是找哪個字的
        self._kept: Set[Key] = set()               # 找這個字以來列過的，對不上了也留著
        self._unstored: Set[Key] = set()           # 其中找之前就在、還沒存成才留著的
        self._find = SearchField(phrase("instruments.find"))
        self._find.typed.connect(lambda _words: self._fill())
        self._find.down.connect(self._go_down)
        self._empty = Text("", "muted")
        self._orchestras = {each: Text(phrase(f"instruments.orchestra.{each.value}"), "strong") for each in OrchestraType}
        self._is_told_apart = False                # 兩種樂團都有，上面多一層寫是哪一種
        self._passed_over: Tuple[PassedOver, ...] = ()
        self._notes, self._note_lines = QWidget(), column(look.NOTE_GAP)
        self._notes.setLayout(self._note_lines)
        self._grid = QGridLayout()
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(look.ROW_GAP)
        self._grid.setVerticalSpacing(look.LIBRARY_GAP)
        self._grid.setColumnMinimumWidth(0, look.NAME_WIDTH)
        self._grid.setColumnStretch(1, 2)
        self._grid.setColumnStretch(2, 3)
        self._body = body = QWidget()
        body.setLayout(self._grid)
        for each in (self._find, self._notes, self._empty, body):
            self.add(each)
        for each in self._orchestras.values():
            each.setParent(body)
            each.hide()
        self._rest = QTimer(self)  # 還沒擺的接著擺
        self._rest.setSingleShot(True)
        self._rest.timeout.connect(self._arrange_rest)

    def refresh(self):
        """照現在的譜庫重寫；看不到時等看得到才做"""
        if self.isVisible():
            self._fill()

    def bring(self, instrument_id: str, orchestra: str = ""):
        """捲到一種樂器那一列；正在找別的時先不找

        Args:
            instrument_id: 哪種樂器
            orchestra: 在哪種樂團的那一段（OrchestraType 的值）；空字串時是第一個
        """
        def key() -> Optional[Key]:
            """是哪一列"""
            keys = [each for _head, rows in self._wanted() for each in rows if each[1] == instrument_id]
            return next((each for each in keys if each[0].value == orchestra), keys[0] if keys else None)
        if key() is None and self._find.text():
            self._find.clear()
            self._fill()
        found = key()
        if found is not None:
            while found not in self._rows:
                self._arrange_more()
            self._look_at(self._rows[found])
            if self.window().focusWidget() in (None, self.window()):  # 用鍵盤按了下方的「復原」：下一個就是這一段
                self._head_of(found).setFocus()

    def showEvent(self, event):
        """看得到了才算有哪些樂器"""
        super().showEvent(event)
        self._fill()

    def changeEvent(self, event):
        """換語言時，聲部組也換成那個語言的"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange and self._owner is not None:
            self._forget([], list(self._heads))
            self._tell_passed_over(())
            self.refresh()

    def save(self) -> bool:
        """打到一半的存下來；回傳是不是都存成了，沒有改的也算"""
        return all([entry_row.save_all() for entry_row in list(self._rows.values())])

    def may_leave(self) -> bool:
        """同 InfoPage.may_leave"""
        self.save()
        left = next((box for entry_row in self._rows.values() for box in entry_row.changed), None)
        if left is not None and self._owner is self._core():
            left.setFocus()
            return False
        return True

    # --- 每一列用的 ---

    def change(self, action: Callable[[], Any]) -> Tuple[bool, Any]:
        """改一件事：做不成的說出來

        Returns:
            （寫進這台電腦了沒有，action 的回傳值）；不能改成那樣時後面是 None
        """
        try:
            return self._window.store(action)
        except BadName as error:
            self._window.say(_problem(error))
        except NoInstrument:
            self._window.say(phrase("instruments.gone.now"))
        except CatalogReadOnly:
            pass
        return True, None

    def tell(self, words: Words, undoable: bool = True):
        """說改好了什麼，附「復原」"""
        self._window.say(words, undoable=undoable)

    def is_here(self, entry_row: "_InstrumentRow", name: str) -> bool:
        """這一列還在，列的也還是現在用的譜庫；背後被拿掉的說一聲

        Args:
            entry_row: 哪一列
            name: 那種樂器叫什麼
        """
        if self._owner is not self._core():
            return False
        is_there = entry_row in self._rows.values()
        if not is_there:
            self._window.say(phrase("instruments.gone", instrument=name))
        return is_there

    # --- 擺 ---

    def _wanted(self) -> Tuple[Tuple[Key, Tuple[Key, ...]], ...]:
        """由上到下要有哪幾段、每一段有哪幾列"""
        return tuple(
            ((group.orchestra, group.section), tuple((group.orchestra, entry.id) for entry in group.entries)) for group in self._groups
        )

    def _fill(self):
        """每一段、每一列換成現在的；有變的才動，人在用的那一列在畫面上不動"""
        with self._row_in_place():
            self._fill_now()

    def _fill_now(self):
        """同 _fill，不管捲到哪裡"""
        core = self._core()
        if core is not self._owner:
            self._forget(list(self._rows), list(self._heads))
            self._owner = core
            self._find.clear()
        groups = core.view.instruments
        count = len({entry.id for group in groups for entry in group.entries})
        self._find.setVisible(count > _FIND_FROM or bool(self._find.text()))
        self._groups = self._found(groups)
        self._empty.set_words(phrase("instruments.not_found" if groups else "instruments.none"))
        self._empty.setVisible(not self._kept - self._unstored)
        self._tell_passed_over(tuple(core.view.book.passed_over))
        wanted = self._wanted()
        keys = {key for _head, rows in wanted for key in rows}
        focus = self._focus_going([key for key in self._rows if key not in keys])
        for group in self._groups:
            for entry in group.entries:
                if (group.orchestra, entry.id) in self._rows:
                    self._rows[group.orchestra, entry.id].show(entry, group, core.view)
        self._arrange_more(only_there=len(self._rows) >= _AT_ONCE)
        if focus is not None:
            focus()

    def _found(self, groups: Sequence[InstrumentGroup]) -> Tuple[InstrumentGroup, ...]:
        """找得到的，連同找這個字以來列過的：在這裡改了名稱、別處改了，都不會在人面前不見。換了找的字就重找，只有還沒存成的留著"""
        words = self._find.text()
        found = found_in(groups, words)
        matching = _keys_of(found)
        if words != self._sought:
            self._sought, self._kept = words, {key for key, entry_row in self._rows.items() if entry_row.changed}
            self._unstored = set(self._kept)
        self._unstored -= matching
        if not self._kept <= matching:
            found = found_in(groups, words, self._kept)
        self._kept = _keys_of(found)
        return found

    @contextmanager
    def _row_in_place(self) -> Iterator[None]:
        """這一段裡換了內容、重排過，人在用的那一列（有焦點、選單開著）捲回畫面上原本的地方，接著打的字才看得到"""
        area, used = self._area(), next((each for each in self._rows.values() if each.is_in_use), None)

        def place() -> int:
            """那一列在畫面上多高的地方"""
            return used.widgets[0].mapTo(area.viewport(), QPoint(0, 0)).y()
        before = place() if area is not None and used is not None else 0
        yield
        if area is not None and used in self._rows.values():
            QApplication.sendPostedEvents(None, QEvent.LayoutRequest)   # 每一層現在就排好，不等下一輪，才量得到
            QApplication.sendEvent(area, QEvent(QEvent.LayoutRequest))  # 捲動區照新的高度換大小
            bar = area.verticalScrollBar()
            bar.setValue(bar.value() + place() - before)

    def _tell_passed_over(self, found: Tuple[PassedOver, ...]):
        """舊的聲部組對照上，同一種樂器寫了兩列、沒有照的那一列；人選過聲部組就不再說"""
        self._notes.setVisible(bool(found))
        if found != self._passed_over:
            self._passed_over = found
            while self._note_lines.count():
                self._note_lines.takeAt(0).widget().deleteLater()
            for each in found:
                self._note_lines.addWidget(
                    ShortText(phrase("instruments.passed_over", words=each.words, section=section_words(each.section)), "muted"),
                )

    def _focus_going(self, gone: List[Key]) -> Optional[Callable[[], Any]]:
        """要拿掉的列裡有焦點、或選單正開著：說一聲；交出拿掉之後焦點放哪裡，留在附近，不是跳到別的欄位裡，免得接著打的字改到別種"""
        lost = next((key for key in gone if self._rows[key].is_in_use), None)
        order = [key for _head, rows in self._shape or () for key in rows]
        focus = None
        if lost is not None:
            is_choosing = self._rows[lost].is_choosing
            if is_choosing or not self._rows[lost].changed:  # 打到一半的，存的時候會說
                self._window.say(phrase("instruments.gone", instrument=self._rows[lost].name))
            place = order.index(lost) if lost in order else 0
            near = [key for key in (*order[place + 1:], *reversed(order[:place])) if key not in gone]

            def focus():
                """選聲部組的留在旁邊那一種的；打字的留在欄名上"""
                key = near[0] if near else None
                if key in self._rows and is_choosing:
                    self._rows[key].widgets[-1].setFocus()
                else:
                    (self._head_of(key) if key in self._rows else self).setFocus()
        if gone:
            self._forget(gone, [])
        return focus

    def _head_of(self, key: Key) -> QWidget:
        """一列上面的那個段名"""
        return next(self._heads[head][0] for head, rows in self._wanted() if key in rows)

    def _forget(self, keys: List[Key], heads: List[Key]):
        """拿掉幾列與幾段的欄名"""
        self._shape = None
        gone = [widget for key in keys for widget in self._rows.pop(key).widgets]
        for widget in (*gone, *(text for head in heads for text in self._heads.pop(head))):
            self._grid.removeWidget(widget)
            widget.hide()
            widget.deleteLater()

    def _arrange_rest(self):
        """還沒擺的接著擺，人在用的那一列在畫面上不動"""
        with self._row_in_place():
            self._arrange_more()

    def _arrange_more(self, only_there: bool = False):
        """照先後擺好已經有的，再多擺幾列；還有沒擺的等一下接著擺

        Args:
            only_there: 只擺已經有的：打開之後又收進別的，不必停下來等
        """
        wanted, room = self._wanted(), 0 if only_there else _AT_ONCE
        entries = {(group.orchestra, entry.id): (entry, group) for group in self._groups for entry in group.entries}
        lacking = [key for _head, rows in wanted for key in rows if key not in self._rows]
        self._grid.setEnabled(False)  # 擺好之前不排：顯示一個元件 Qt 就把整張重排一次，一百多列要好幾秒
        for key in lacking[:room]:
            self._rows[key] = _InstrumentRow(self, self._owner, key[0])
            self._rows[key].show(*entries[key], self._owner.view)
            self._put_in(self._rows[key].widgets)
        shape = tuple(
            (head, there) for head, rows in wanted if (there := tuple(key for key in rows if key in self._rows))
        )
        if shape != self._shape:
            before, self._is_told_apart = self._is_told_apart, len({head[0] for head, _rows in shape}) > 1
            is_same = before is self._is_told_apart  # 上面多了、少了一層，段名的樣子不同
            self._forget([], [head for head in self._heads if not is_same or head not in {head for head, _rows in shape}])
            self._shape = shape
            self._arrange()
        self._grid.setEnabled(True)
        self._body.updateGeometry()
        if len(lacking) > room:
            self._rest.start(0)

    def _put_in(self, widgets: Iterable[QWidget]):
        """排進格線之前先顯示；排進去才顯示的，要等格線又開始排"""
        for widget in widgets:
            widget.setParent(self._body)
            widget.show()

    def _arrange(self):
        """照先後擺好，鍵盤也照這個先後走"""
        while self._grid.count():
            self._grid.takeAt(0)
        line, before, orchestra = 0, self._find, None
        for each in self._orchestras.values():
            each.setVisible(self._is_told_apart)
        for head, rows in self._shape:
            is_first = not line
            if self._is_told_apart and head[0] is not orchestra:
                orchestra, is_first = head[0], True
                self._orchestras[orchestra].setContentsMargins(0, look.PAD if line else 0, 0, 0)
                self._grid.addWidget(self._orchestras[orchestra], line, 0, 1, -1)
                line += 1
            for place, text in enumerate(self._head(head)):
                text.setContentsMargins(0, 0 if is_first else look.PAD, 0, 0)
                self._grid.addWidget(text, line, place)
            QWidget.setTabOrder(before, self._heads[head][0])  # 焦點放到段名時，下一個是這一段的第一列
            before = self._heads[head][0]
            line += 1
            for key in rows:
                for place, widget in enumerate(self._rows[key].widgets):
                    self._grid.addWidget(widget, line, place)
                    QWidget.setTabOrder(before, widget)
                    before = widget
                line += 1

    def _head(self, key: Key) -> List[Text]:
        """一段最上面那一列：聲部組，與每一欄叫什麼；上面還有是哪種樂團時，粗的是樂團"""
        if key not in self._heads:
            self._heads[key] = [Text(section_words(key[1]), "" if self._is_told_apart else "strong"), *(
                Text(phrase(f"instruments.column.{name}"), "caption") for name in ("english", "aliases", "section")
            )]
            self._put_in(self._heads[key])
            self._heads[key][0].setFocusPolicy(Qt.ClickFocus)  # 鍵盤不停在這裡，但焦點放得上去，排在先後裡
        return self._heads[key]

    def _go_down(self):
        """從「找樂器」按下鍵：到第一列"""
        if self._shape:
            self._rows[self._shape[0][1][0]].widgets[0].setFocus(Qt.TabFocusReason)

    def look_at(self, entry_row: "_InstrumentRow"):
        """換了組之後捲到那一列；已經不在時不動"""
        if entry_row in self._rows.values():
            self._look_at(entry_row)

    def _area(self) -> Optional[QScrollArea]:
        """放著這張卡片、捲得動的那一塊；還沒放好時為 None"""
        area = self.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        return area

    def _look_at(self, entry_row: "_InstrumentRow"):
        """捲到看得到那一列"""
        area = self._area()
        if area is None:
            return

        def scroll():
            """新的位置要等排好"""
            if entry_row in self._rows.values():
                area.ensureWidgetVisible(entry_row.widgets[0], 0, look.PAD + look.CONTROL_HEIGHT)
        QTimer.singleShot(0, self, scroll)


class _InstrumentRow:
    """一種樂器的一列：三個欄位與聲部組的選單"""

    def __init__(self, card: InstrumentCard, core: CatalogCore, orchestra: OrchestraType):
        """
        Args:
            card: 放在哪張卡片
            core: 哪一個譜庫的
            orchestra: 聲部組是哪種樂團的
        """
        self._card, self._core, self._orchestra = card, core, orchestra
        self._entry: Optional[InstrumentEntry] = None
        self._fields = {field: Field("", lambda _words: None, saves=partial(self._save, field)) for field in _FIELDS}
        for box in self._fields.values():
            box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)  # 多寬由欄決定，第一欄跟上面那張卡片對齊
        self._section = Choice("", ((None, ""),), None)
        self._section.chosen.connect(self._choose)

    @property
    def widgets(self) -> Tuple[QWidget, ...]:
        """由左到右"""
        return (*self._fields.values(), self._section)

    @property
    def name(self) -> str:
        """這種樂器的全名"""
        return self._entry.name

    @property
    def is_choosing(self) -> bool:
        """焦點在聲部組，或它的選單開著"""
        return self._section.hasFocus() or self._section.view().isVisible()

    @property
    def changed(self) -> List[Field]:
        """打了還沒存的欄位"""
        return [box for box in self._fields.values() if box.is_changed]

    @property
    def is_in_use(self) -> bool:
        """焦點在這一列；換到別的程式看一下也算"""
        return self.is_choosing or self._section.window().focusWidget() in self.widgets

    def show(self, entry: InstrumentEntry, group: InstrumentGroup, view: CatalogView):
        """換成現在的；打到一半的字留著

        Args:
            entry: 這種樂器
            group: 在哪一段
            view: 現在的譜庫
        """
        self._entry = entry
        is_locked = self._core.trouble is not None and self._core.trouble.read_only
        now = {
            InstrumentField.NAME: entry.name, InstrumentField.ENGLISH: entry.english, InstrumentField.ALIASES: "、".join(entry.aliases),
        }
        for field, box in self._fields.items():
            (box.wait if box.is_changed else box.keep)(now[field], view)
            box.set_name(phrase(f"instruments.field.{_FIELDS[field]}", instrument=entry.name))
            box.setEnabled(not is_locked)
        choices = group.choices if group.section else (*group.choices, "")
        self._section.set_name(phrase("instruments.field.section", instrument=entry.name))
        self._section.offer([(section, section_words(section)) for section in choices], group.section)
        self._section.setEnabled(not is_locked)

    def save_all(self) -> bool:
        """三個欄位打到一半的都存；回傳是不是都存成了"""
        return all([self._save(field) for field in _FIELDS])

    def _save(self, field: InstrumentField) -> bool:
        """改了就存（Field.save_with）；回傳有沒有存成，沒有改的也算"""
        box, name, turns = self._fields[field], self._entry.name, self._core.turns
        if not box.is_changed or not self._card.is_here(self, name):
            return True
        told: List[Words] = []

        def change(words: str) -> Optional[bool]:
            """存下打的字"""
            is_stored, done = self._card.change(
                lambda: self._core.set_instrument(self._entry.id, field, words, box.seen),
            )
            if not is_stored or done is None:
                return None if is_stored else False
            if self._core.turns != turns:
                told.append(_told(field, name, " ".join(words.split()), done))
            told.extend(map(_problem, done.refused))
            return True
        is_saved = box.save_with(change)
        if is_saved:
            self._card.refresh()
            if told:
                self._card.tell(beside(*told), undoable=self._core.turns != turns)
        return is_saved

    def _choose(self, section: str):
        """換聲部組"""
        name, instrument_id = self._entry.name, self._entry.id
        if not self._card.is_here(self, name):
            return
        turns = self._core.turns
        _is_stored, count = self._card.change(lambda: self._core.set_instrument_section(instrument_id, self._orchestra, section))
        self._card.refresh()
        if count is not None and self._core.turns != turns:
            key = "instruments.moved" if count else "library.section.moved"
            self._card.tell(phrase(key, instrument=name, section=section_words(section), count=count))
            self._card.look_at(self)


def _keys_of(groups: Iterable[InstrumentGroup]) -> Set[Key]:
    """這幾段裡的每一列"""
    return {(group.orchestra, entry.id) for group in groups for entry in group.entries}


def _problem(error: BadName) -> Words:
    """名稱為什麼不能用"""
    return phrase(f"instruments.problem.{error.problem.value}", words=error.words, owner=error.owner)


def _told(field: InstrumentField, name: str, words: str, done: Changed) -> Words:
    """改好了一欄說什麼

    Args:
        field: 哪一欄
        name: 原本的全名
        words: 改成什麼
        done: 改好了什麼
    """
    key = f"instruments.told.{_FIELDS[field]}" + (".everywhere" if done.pieces else "")
    return phrase(key, instrument=name, words=words, count=done.pieces)
