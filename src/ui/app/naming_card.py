# -*- coding: utf-8 -*-
"""
設定的「寫法」：聲部名稱寫中文或英文，與檔名格式，整個譜庫一套；語言選了就換，格式邊打邊寫出會變成什麼樣子，離開這一塊就存

欄位底下的按鈕把一個變數插在游標的地方。按那幾顆按鈕不算離開，打到一半的格式不會先存。
"""
from typing import Callable, Optional, Sequence, TYPE_CHECKING

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QGridLayout, QWidget

from core.club_settings import BadFormat
from core.constants import LOCALE_EN, LOCALE_ZH_TW
from core.file_name_format import FORMAT_PARTS, format_in, format_problem, name_file
from core.locale import Phrase, get_locale, phrase
from services.catalog_core import CatalogCore, CatalogReadOnly
from ui.app import look
from ui.app.parts import Card, Choice, Field, PushButton, ShortText, Text, column, row

if TYPE_CHECKING:
    from ui.app.window import AppWindow


class NamingCard(Card):
    """聲部名稱的語言與檔名格式"""

    def __init__(self, core: Callable[[], CatalogCore], window: "AppWindow"):
        """
        Args:
            core: 現在用的譜庫；換了譜庫之後是另一個
            window: 主視窗；要跟人說的話經它的 say 與 set_notice
        """
        super().__init__(phrase("settings.naming"))
        self._core, self._window = core, window
        self._owner: Optional[CatalogCore] = None  # 寫的是哪一個譜庫的
        name = phrase("settings.naming.file")
        self._field = Field(name, lambda _words: self._preview(), saves=self._left)
        self._parts = [PushButton("", lambda place=place: self._insert(place)) for place in range(len(FORMAT_PARTS))]
        self._example, self._note = ShortText("", "strong"), ShortText("", "muted")
        lines = QGridLayout()
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setHorizontalSpacing(look.ROW_GAP)
        lines.setVerticalSpacing(look.ROW_GAP)
        lines.setColumnMinimumWidth(0, look.NAME_WIDTH)
        lines.setColumnStretch(1, 1)
        voices = phrase("settings.naming.voices")
        self._language = Choice(
            voices, [(language, phrase(f"settings.naming.voices.{language}")) for language in (LOCALE_ZH_TW, LOCALE_EN)], LOCALE_ZH_TW,
        )
        self._language.chosen.connect(self._choose_language)
        lines.addWidget(Text(voices), 0, 0)
        self._renames = ShortText("", "muted")
        language = row(self._language, self._renames)
        language.setStretchFactor(self._renames, 1)
        lines.addLayout(language, 0, 1)
        lines.addWidget(Text(name), 1, 0)
        lines.addWidget(self._field, 1, 1)
        told = column(look.NOTE_GAP)
        told.addWidget(self._example)
        told.addWidget(self._note)
        lines.addLayout(row(*self._parts, None), 2, 1)
        lines.addLayout(told, 3, 1)
        body = QWidget()
        body.setLayout(lines)
        self.add(body)
        QApplication.instance().focusChanged.connect(self._focus_moved)
        self.refresh()

    def refresh(self):
        """照現在的譜庫重寫；打到一半的留著"""
        core = self._core()
        for button, name in zip(self._parts, self._names()):
            button.set_words(name)
        now = format_in(core.view.file_format, get_locale())
        if self._owner is core and self._field.is_changed:
            self._field.wait(now, core.view)
        else:
            self._owner = core
            self._field.keep(now, core.view)
        self._language.set_value(core.view.book.language)
        count = core.view.files_in_another_language if self.isVisible() else 0  # 要把整個譜庫的檔名取一遍，看不到時不算
        self._renames.set_words(phrase("settings.naming.voices.renames", count=count) if count else "")
        for each in (self._language, self._field):
            each.setEnabled(not (core.trouble is not None and core.trouble.read_only))
        self._preview()

    def showEvent(self, event):
        """看得到了才數有幾份譜會改名"""
        super().showEvent(event)
        self.refresh()

    def changeEvent(self, event):
        """換語言時，格式裡的變數也換成那個語言的寫法"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange and self._owner is not None:
            self.refresh()

    def save(self) -> bool:
        """改了就存；不能用的說為什麼，回到原本的，寫不進這台電腦的留著打的字。回傳有沒有存成，沒有改的也算"""
        if self._owner is not self._core():
            return True
        is_saved = self._field.save_with(self._save)
        if not self._field.is_changed:
            self.refresh()
        return is_saved

    def _save(self, words: str) -> Optional[bool]:
        """存檔名格式（Field.save_with）"""
        try:
            return self._change(lambda: self._owner.set_file_format(words, self._field.seen), phrase("settings.naming.saved"))
        except BadFormat as error:
            self._window.say(phrase(f"settings.naming.problem.{error.problem.value}"))
        except CatalogReadOnly:
            pass
        return None

    def may_leave(self) -> bool:
        """同 InfoPage.may_leave"""
        self.save()
        if self._field.is_changed and self._owner is self._core():
            self._field.setFocus()
            return False
        return True

    @staticmethod
    def _names() -> Sequence[str]:
        """每個變數在現在的介面語言叫什麼，就是寫在格式裡的那個字"""
        return [format_in(f"{{{zh}}}", get_locale()).strip("{}") for zh, _en, _field in FORMAT_PARTS]

    def _choose_language(self, language: str):
        """聲部名稱寫哪種語言"""
        try:
            self._change(lambda: self._core().set_voice_language(language), phrase(f"settings.naming.voices.told.{language}"))
        except CatalogReadOnly:
            pass
        self.refresh()

    def _change(self, action: Callable[[], None], told: Phrase) -> bool:
        """改一件事，說改好了什麼；回傳寫進這台電腦了沒有"""
        is_stored, _done = self._window.store(action)
        if is_stored:
            self._window.say(told, undoable=True)
        return is_stored

    def _insert(self, place: int):
        """把一個變數插在游標的地方，回到欄位接著打"""
        self._field.insert(f"{{{self._names()[place]}}}")
        self._field.setFocus(Qt.OtherFocusReason)
        self._preview()

    def _left(self):
        """離開欄位、按了 Enter；去按插入變數的按鈕不算離開"""
        if QApplication.focusWidget() not in self._parts:
            self.save()

    def _focus_moved(self, old: QWidget, now: QWidget):
        """從插入變數的按鈕離開了這一塊也存；換到別的程式不算"""
        if now is not None and old in self._parts and not self._is_here(now):
            self.save()

    def _is_here(self, widget: QWidget) -> bool:
        """是欄位或插入變數的按鈕"""
        return widget is self._field or widget in self._parts

    def _preview(self):
        """例子：譜庫裡第一首有樂器表的；改了之後有幾份譜跟著改名，或為什麼不能用"""
        core, words = self._core(), self._field.text()
        problem = format_problem(words)
        if problem is not None:
            is_from_sheet = not self._field.is_changed
            self._example.set_words(phrase(f"settings.naming.problem.{problem.value}"))
            self._note.set_words(phrase("settings.naming.unused") if is_from_sheet else "")
        else:
            self._example.set_words(phrase("settings.naming.example", name=name_file(words, core.view.example_naming)))
            count = core.view.files_on_drive if self._field.is_changed else 0
            self._note.set_words(phrase("settings.naming.renames", count=count) if count else "")
        self._note.setVisible(bool(self._note.text()))
