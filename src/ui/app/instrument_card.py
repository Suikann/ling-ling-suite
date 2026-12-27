# -*- coding: utf-8 -*-
"""
設定的「樂器」：每種樂器的全名、英文、譜上也會寫成什麼、聲部組，一個聲部組一段，照總譜由上往下

離開欄位或按 Enter 就存，選了聲部組馬上換，都說出有幾首曲目一起換、附「復原」；不能用的名稱說為什麼，回到原本的。
一列以是哪種樂器（連同哪種樂團）認，不記第幾列：背後收進別的時只換有變的，焦點與打到一半的字留著。看不到這一頁時不重算。

使用範例：
    card = InstrumentCard(lambda: catalogs.core, window)
    card.refresh()
"""
from functools import partial
from typing import Any, Callable, Dict, List, Optional, Tuple, TYPE_CHECKING

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QGridLayout, QSizePolicy, QWidget

from core.constants import OrchestraType
from core.instrument_book import InstrumentEntry
from core.instrument_edits import BadName, InstrumentField
from core.instrument_groups import InstrumentGroup
from core.locale import phrase
from core.score_order import section_names
from services.catalog_core import CatalogCore, CatalogReadOnly
from ui.app import look
from ui.app.messages import Notice
from ui.app.parts import Card, Choice, Field, Text, Words
from ui.app.doing import NOT_STORED
from ui.app.voice_rows import section_words

if TYPE_CHECKING:
    from ui.app.window import AppWindow

Key = Tuple[OrchestraType, str]  # 哪種樂團，樂器對照的編號或聲部組

# 每一列由左到右的欄位，與欄位叫什麼（字串鍵 instrument.field.<它>）
_FIELDS = {InstrumentField.NAME: "name", InstrumentField.ENGLISH: "english", InstrumentField.ALIASES: "aliases"}


class InstrumentCard(Card):
    """樂器對照"""

    def __init__(self, core: Callable[[], CatalogCore], window: "AppWindow"):
        """
        Args:
            core: 現在用的譜庫；換了譜庫之後是另一個
            window: 主視窗；要跟人說的話經它的 say 與 set_notice
        """
        super().__init__(phrase("instruments.title"))
        self._core, self._window = core, window
        self._owner: Optional[CatalogCore] = None  # 列的是哪一個譜庫的
        self._rows: Dict[Key, _InstrumentRow] = {}
        self._heads: Dict[Key, List[Text]] = {}
        self._shape: Tuple = ()                    # 現在由上到下有哪幾段、哪幾列
        self._empty = Text(phrase("instruments.none"), "muted")
        self._grid = QGridLayout()
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(look.ROW_GAP)
        self._grid.setVerticalSpacing(look.LIBRARY_GAP)
        self._grid.setColumnMinimumWidth(0, look.NAME_WIDTH)
        self._grid.setColumnStretch(1, 1)
        self._grid.setColumnStretch(2, 1)
        body = QWidget()
        body.setLayout(self._grid)
        self.add(self._empty)
        self.add(body)

    def refresh(self):
        """照現在的譜庫重寫；看不到時等看得到才做"""
        if self.isVisible():
            self._fill()

    def showEvent(self, event):
        """看得到了才算有哪些樂器"""
        super().showEvent(event)
        self._fill()

    def changeEvent(self, event):
        """換語言時，聲部組也換成那個語言的"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange and self._owner is not None:
            self._forget([], list(self._heads))
            self.refresh()

    def save(self) -> bool:
        """打到一半的存下來；回傳是不是都存成了，沒有改的也算"""
        return all([entry_row.save_all() for entry_row in list(self._rows.values())])

    def change(self, action: Callable[[], Any]) -> Optional[int]:
        """改一件事：做不成的說出來

        Returns:
            有幾首曲目一起換；不能改成那樣時為 None

        Raises:
            OSError: 寫不進這台電腦，已經在上方說了
        """
        try:
            count = action()
        except BadName as error:
            self._window.say(phrase(f"instruments.problem.{error.problem.value}", words=error.words, owner=error.owner))
        except CatalogReadOnly:
            pass
        except OSError as error:
            self._window.set_notice(NOT_STORED, Notice(phrase("library.not_stored", error=str(error)), urgent=True))
            raise
        else:
            self._window.set_notice(NOT_STORED, None)
            return count
        return None

    def tell(self, words: Words):
        """說改好了什麼，附「復原」"""
        self._window.say(words, undoable=True)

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

    def _fill(self):
        """每一段、每一列換成現在的；有變的才動"""
        core = self._core()
        if core is not self._owner:
            self._forget(list(self._rows), list(self._heads))
            self._owner = core
        groups = core.view.instruments
        is_locked = core.trouble is not None and core.trouble.read_only
        self._empty.setVisible(not groups)
        shape = tuple(
            ((group.orchestra, group.section), tuple((group.orchestra, entry.id) for entry in group.entries)) for group in groups
        )
        if shape != self._shape:
            heads, keys = {head for head, _rows in shape}, {key for _head, rows in shape for key in rows}
            self._forget([key for key in self._rows if key not in keys], [head for head in self._heads if head not in heads])
        for group in groups:
            for entry in group.entries:
                key = group.orchestra, entry.id
                if key not in self._rows:
                    self._rows[key] = _InstrumentRow(self, core, group.orchestra)
                self._rows[key].show(entry, group, is_locked)
        if shape != self._shape:
            self._shape = shape
            self._arrange(groups)

    def _forget(self, keys: List[Key], heads: List[Key]):
        """拿掉幾列與幾段的欄名"""
        self._shape = ()
        gone = [widget for key in keys for widget in self._rows.pop(key).widgets]
        for widget in (*gone, *(text for head in heads for text in self._heads.pop(head))):
            self._grid.removeWidget(widget)
            widget.hide()
            widget.deleteLater()

    def _arrange(self, groups: Tuple[InstrumentGroup, ...]):
        """照先後擺好，鍵盤也照這個先後走"""
        while self._grid.count():
            self._grid.takeAt(0)
        line, before = 0, None
        for group in groups:
            for place, text in enumerate(self._head(group)):
                text.setContentsMargins(0, look.PAD if line else 0, 0, 0)
                self._grid.addWidget(text, line, place)
            line += 1
            for entry in group.entries:
                for place, widget in enumerate(self._rows[group.orchestra, entry.id].widgets):
                    self._grid.addWidget(widget, line, place)
                    if before is not None:
                        QWidget.setTabOrder(before, widget)
                    before = widget
                line += 1

    def _head(self, group: InstrumentGroup) -> List[Text]:
        """一段最上面那一列：聲部組，與每一欄叫什麼"""
        key = group.orchestra, group.section
        if key not in self._heads:
            self._heads[key] = [Text(_title(group), "strong"), *(
                Text(phrase(f"instruments.column.{name}"), "caption") for name in ("english", "aliases", "section")
            )]
        return self._heads[key]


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
        self._entry = InstrumentEntry("", "")
        self._fields = {field: Field("", lambda _words: None, saves=partial(self._save, field)) for field in _FIELDS}
        for box in self._fields.values():
            box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)  # 多寬由欄決定，第一欄跟上面那張卡片對齊
        self._section = Choice("", ((None, ""),), None)
        self._section.chosen.connect(self._choose)

    @property
    def widgets(self) -> Tuple[QWidget, ...]:
        """由左到右"""
        return (*self._fields.values(), self._section)

    def show(self, entry: InstrumentEntry, group: InstrumentGroup, is_locked: bool):
        """換成現在的；打到一半的字留著

        Args:
            entry: 這種樂器
            group: 在哪一段
            is_locked: 這次不能改譜庫
        """
        self._entry = entry
        now = {
            InstrumentField.NAME: entry.name, InstrumentField.ENGLISH: entry.english, InstrumentField.ALIASES: "、".join(entry.aliases),
        }
        for field, box in self._fields.items():
            if not box.is_typing:
                box.keep(now[field])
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
        """改了就存；不能用的回到原本的，寫不進這台電腦的留著打的字。回傳有沒有存成，沒有改的也算"""
        box, name = self._fields[field], self._entry.name
        words, before = box.text().strip(), box.kept
        if words == before or not self._card.is_here(self, name):
            return True
        box.kept = box.text()  # 接著說話、重寫時會再離開一次欄位，不存兩次
        try:
            count = self._card.change(lambda: self._core.set_instrument(name, field, words))
        except OSError:
            box.kept = before
            return False
        if count is None:
            box.keep(before)
            return False
        self._card.refresh()
        self._card.tell(_told(field, name, " ".join(words.split()), count))
        return True

    def _choose(self, section: str):
        """換聲部組"""
        name = self._entry.name
        if not self._card.is_here(self, name):
            return
        try:
            count = self._card.change(lambda: self._core.set_instrument_section(name, self._orchestra, section))
        except OSError:
            count = None
        self._card.refresh()
        if count is not None:
            key = "instruments.moved" if count else "library.section.moved"
            self._card.tell(phrase(key, instrument=name, section=section_words(section), count=count))


def _title(group: InstrumentGroup) -> Words:
    """一段叫什麼；西樂團的打擊、未設定跟國樂團的同名，標出來"""
    words = section_words(group.section)
    is_shared = group.section not in section_names(OrchestraType.WESTERN) or group.section in section_names(OrchestraType.CHINESE)
    return phrase("instruments.western", section=words) if group.orchestra is OrchestraType.WESTERN and is_shared else words


def _told(field: InstrumentField, name: str, words: str, count: int) -> Words:
    """改好了一欄說什麼

    Args:
        field: 哪一欄
        name: 原本的全名
        words: 改成什麼
        count: 有幾首曲目一起換
    """
    key = f"instruments.told.{_FIELDS[field]}" + (".everywhere" if count else "")
    return phrase(key, instrument=name, words=words, count=count)
