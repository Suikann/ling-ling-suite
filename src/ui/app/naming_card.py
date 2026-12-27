# -*- coding: utf-8 -*-
"""
設定的「寫法」：檔名格式，整個譜庫一套；邊打邊寫出會變成什麼樣子，離開這一塊就存

欄位底下的按鈕把一個變數插在游標的地方。按那幾顆按鈕不算離開，打到一半的格式不會先存。聲部名稱用哪種語言之後也放在這張卡片。
"""
from typing import Callable, TYPE_CHECKING

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QGridLayout, QWidget

from core.club_settings import BadFormat
from core.file_name_format import FORMAT_PARTS, format_in, format_problem, name_file
from core.locale import get_locale, phrase, written
from services.catalog_core import CatalogCore, CatalogReadOnly
from ui.app import look
from ui.app.messages import Notice
from ui.app.parts import Card, Field, PushButton, ShortText, Text, column, row
from ui.app.sheet_editor import NOT_STORED

if TYPE_CHECKING:
    from ui.app.window import AppWindow


class NamingCard(Card):
    """檔名格式"""

    def __init__(self, core: Callable[[], CatalogCore], window: "AppWindow"):
        """
        Args:
            core: 現在用的譜庫；換了譜庫之後是另一個
            window: 主視窗；要跟人說的話經它的 say 與 set_notice
        """
        super().__init__(phrase("settings.naming"))
        self._core, self._window = core, window
        self._shown = ""  # 欄位原本寫什麼
        self._owner = None  # 寫的是哪一個譜庫的
        name = phrase("settings.naming.file")
        self._field = Field(name, lambda _words: self._preview())
        self._field.returnPressed.connect(self.save)
        self._parts = [
            PushButton(phrase(f"settings.naming.part.{field}"), lambda place=place: self._insert(place))
            for place, (_zh, _en, field) in enumerate(FORMAT_PARTS)
        ]
        self._example, self._note = ShortText("", "strong"), ShortText("", "muted")
        lines = QGridLayout()
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setHorizontalSpacing(look.ROW_GAP)
        lines.setVerticalSpacing(look.ROW_GAP)
        lines.setColumnMinimumWidth(0, look.NAME_WIDTH)
        lines.setColumnStretch(1, 1)
        lines.addWidget(Text(name), 0, 0)
        lines.addWidget(self._field, 0, 1)
        told = column(look.NOTE_GAP)
        told.addWidget(self._example)
        told.addWidget(self._note)
        lines.addLayout(row(*self._parts, None), 1, 1)
        lines.addLayout(told, 2, 1)
        body = QWidget()
        body.setLayout(lines)
        self.add(body)
        QApplication.instance().focusChanged.connect(self._focus_moved)
        self.refresh()

    def refresh(self):
        """照現在的譜庫重寫；打到一半的留著"""
        core = self._core()
        format_now = format_in(core.view.file_format, get_locale())
        is_typing = self._owner is core and self._field.text() != self._shown and self._is_here(QApplication.focusWidget())
        self._shown, self._owner = format_now, core
        if not is_typing and self._field.text() != format_now:
            self._field.setText(format_now)
        self._field.setEnabled(not (core.trouble is not None and core.trouble.read_only))
        self._preview()

    def changeEvent(self, event):
        """換語言時，格式裡的變數也換成那個語言的寫法"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange and self._owner is not None:
            self.refresh()

    def save(self):
        """改了就存；不能用的說為什麼，回到原本的"""
        words, core = self._field.text().strip(), self._owner
        if core is not self._core() or words == self._shown:
            return
        before, self._shown = self._shown, words
        try:
            core.set_file_format(words)
        except (BadFormat, CatalogReadOnly) as error:
            self._shown = before
            self._field.setText(before)
            if isinstance(error, BadFormat):
                self._window.say(phrase(f"settings.naming.problem.{error.problem.value}"))
        except OSError as error:
            self._shown = before
            self._window.set_notice(NOT_STORED, Notice(phrase("library.not_stored", error=str(error)), urgent=True))
        else:
            self._window.set_notice(NOT_STORED, None)
            self._window.say(phrase("settings.naming.saved"), undoable=True)
        self.refresh()

    def _insert(self, place: int):
        """把一個變數插在游標的地方，回到欄位接著打"""
        self._field.insert(f"{{{written(phrase(f'settings.naming.part.{FORMAT_PARTS[place][2]}'))}}}")
        self._field.setFocus(Qt.OtherFocusReason)
        self._preview()

    def _focus_moved(self, old: QWidget, now: QWidget):
        """焦點離開了這一塊就存；換到別的程式不算"""
        if now is not None and self._is_here(old) and not self._is_here(now):
            self.save()

    def _is_here(self, widget: QWidget) -> bool:
        """是欄位或插入變數的按鈕"""
        return widget is self._field or widget in self._parts

    def _preview(self):
        """例子：譜庫裡第一首有樂器表的；改了之後有幾份譜跟著改名，或為什麼不能用"""
        core, words = self._core(), self._field.text()
        problem = format_problem(words)
        if problem is not None:
            is_from_sheet = words == self._shown
            self._example.set_words(phrase(f"settings.naming.problem.{problem.value}"))
            self._note.set_words(phrase("settings.naming.unused") if is_from_sheet else "")
        else:
            self._example.set_words(phrase("settings.naming.example", name=name_file(words, core.view.example_naming)))
            count = core.view.files_on_drive if words != self._shown else 0
            self._note.set_words(phrase("settings.naming.renames", count=count) if count else "")
        self._note.setVisible(bool(self._note.text()))
