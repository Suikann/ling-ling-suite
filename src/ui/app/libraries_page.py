# -*- coding: utf-8 -*-
"""
「換一個譜庫」：Google 上有哪些譜庫，選一個打開，或開一個新的

打開這一頁時在背景找，找到一個列一個。選好之後換譜庫由主視窗做（opened）。
"""
from datetime import datetime
from typing import List, Optional
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget
from core.catalog_errors import CatalogErrorKind, as_catalog_error
from core.catalog_models import FoundCatalog
from core.constants import CLOSE_WAIT_SECONDS
from core.locale import Phrase, phrase
from services.catalogs import Catalogs
from ui.app import look
from ui.app.parts import Card, Field, Page, PushButton, ShortText, Text, Words, beside, clear, column, row
from ui.app.sign_in import SignIn
from ui.background_task import BackgroundTask


class LibrariesPage(Page):
    """選一個譜庫"""

    opened = Signal(object, bool)  # 人選了一個（FoundCatalog），是不是剛開的
    cancelled = Signal()

    def __init__(self, catalogs: Catalogs, sign_in: SignIn):
        """
        Args:
            catalogs: 這台電腦上的譜庫
            sign_in: 登入 Google
        """
        cancel = PushButton(phrase("google.cancel"), lambda: self.cancelled.emit())
        super().__init__(phrase("google.page"), cancel)
        self._cancel, self._catalogs, self._sign_in = cancel, catalogs, sign_in
        self._finding: Optional[BackgroundTask] = None
        self._creating: Optional[BackgroundTask] = None
        self._found: List[FoundCatalog] = []
        self._hint = Text("", "muted")
        self._lines, self._list = QWidget(), column(look.LIBRARY_GAP)
        self._lines.setLayout(self._list)
        self._note, self._again = Text("", "muted"), PushButton(phrase("google.page.again"), self.find)
        self._name = Field(phrase("google.page.new_name"), lambda _words: self.refresh(), phrase("google.page.new_name"))
        self._name.setFixedWidth(look.NEW_NAME_WIDTH)
        self._name.returnPressed.connect(self._create)
        self._make = PushButton(phrase("google.page.create"), self._create)
        self._enter = PushButton(phrase("google.sign_in.google"), self._toggle_sign_in)
        self._card = Card(phrase("google.page.card"))
        self._card.add(self._hint)
        self._card.add(self._lines)
        self._looking = self._line(self._note, None, self._again)
        self._new = self._line(self._name, self._make, None)
        self._entering = self._line(self._enter, None)
        for line in (self._looking, self._new, self._entering):
            self._card.add(line)
        self.add(self._card)
        sign_in.changed.connect(self.refresh)

    @staticmethod
    def _line(*items: Optional[QWidget]) -> QWidget:
        """一排，可以整排藏起來"""
        line = QWidget()
        line.setLayout(row(*items))
        return line

    def open(self):
        """到這一頁了：登入著的話開始找"""
        self._name.clear()
        self.refresh()
        self.find()

    def refresh(self):
        """照登入了沒有、正在做什麼重寫"""
        signed_in, waiting = self._catalogs.signed_in, self._sign_in.waiting
        self._hint.set_words(phrase("google.waiting" if waiting else "google.page.hint" if signed_in else "google.page.signed_out"))
        self._entering.setVisible(not signed_in or waiting)
        self._enter.set_words(phrase("google.cancel" if waiting else "google.sign_in.google"))
        for each in (self._lines, self._new):
            each.setVisible(signed_in and not waiting)
        busy = self._creating is not None
        self._cancel.setEnabled(not busy)
        self._lines.setEnabled(not busy)
        self._name.setEnabled(not busy)
        self._make.setEnabled(not busy and bool(self._name.text().strip()))
        self._make.set_words(phrase("google.page.creating" if busy else "google.page.create"))
        self._looking.setVisible(signed_in and not waiting and (self._finding is not None or bool(self._note.text())))

    def stop(self):
        """視窗關了：正在開新的那一個先等它做完，找到一半的不等"""
        if self._finding is not None:
            self._finding.cancel()
            self._finding.abandon()
        if self._creating is not None:
            self._creating.wait(CLOSE_WAIT_SECONDS)
            self._creating.abandon()

    # --- 找 ---

    def find(self):
        """重新找一次；找到一半又按的從頭找"""
        if self._finding is not None:
            self._finding.cancel()
            self._finding.abandon()
            self._finding.deleteLater()
            self._finding = None
        clear(self._list)
        self._found = []
        if not self._catalogs.signed_in:
            return
        task = self._finding = BackgroundTask(
            lambda should_cancel, report: self._catalogs.find(report, should_cancel), self,
        )
        task.progressed.connect(self._show_found)
        task.finished.connect(lambda _nothing: self._stop_finding("" if self._list.count() else phrase("google.page.none")))
        task.failed.connect(lambda _message: self._stop_finding(why_not(task.error), again=True))
        self._say(phrase("google.page.looking"))
        task.start()

    def _stop_finding(self, words: Words, again: bool = False):
        """找完了，或找不下去"""
        self._finding.deleteLater()
        self._finding = None
        self._say(words, again)

    def _say(self, words: Words, again: bool = False):
        """清單底下寫一句：正在找、沒有，或找不下去的原因"""
        self._note.set_words(words)
        self._again.setVisible(again)
        self.refresh()

    def _show_found(self, found: FoundCatalog):
        """找到一個；跟前面的同名時，兩個都寫出分得出來的"""
        self._found.append(found)
        if sum(each.name == found.name for each in self._found) == 1:
            self._list_one(found)
            return
        clear(self._list)
        for each in self._found:
            self._list_one(each)

    def _list_one(self, found: FoundCatalog):
        """清單上的一個：名稱、有幾首、什麼時候改過，與「打開」或「現在這個」；同名的多寫試算表叫什麼、改過的時刻"""
        alike = sum(each.name == found.name for each in self._found) > 1
        current = found.spreadsheet_id == self._catalogs.spreadsheet_id
        choose = Text(phrase("google.page.current"), "muted") if current else PushButton(
            phrase("google.page.open"), lambda: self.opened.emit(found, False),
        )
        facts = Text(beside(phrase("google.page.pieces", count=found.pieces), _changed_on(found.modified, alike)), "muted")
        if not current:
            choose.setMinimumWidth(look.LINE_BUTTON_WIDTH)
        file_name = [ShortText(found.file_name, "muted")] if alike and found.file_name else []
        line = self._line(ShortText(found.name), *file_name, facts, None, choose)
        line.setMinimumHeight(look.CONTROL_HEIGHT)
        self._list.addWidget(line)

    # --- 開一個新的 ---

    def _create(self):
        """按了「開一個新的」；沒填名字時不做事"""
        name = self._name.text().strip()
        if not name or self._creating is not None:
            return
        task = self._creating = BackgroundTask(lambda _should_cancel, _report: self._catalogs.create(name), self)

        def settle():
            """做完了，不管成不成"""
            self._creating = None
            task.deleteLater()
            self.refresh()

        def finished(found: FoundCatalog):
            """開好了"""
            settle()
            self.opened.emit(found, True)

        def failed(_message: str):
            """沒開完；名字留著，再按一次接著開"""
            settle()
            self._say(phrase("google.page.not_created", why=why_not(task.error)))
        task.finished.connect(finished)
        task.failed.connect(failed)
        task.start()
        self.refresh()

    def _toggle_sign_in(self):
        """登入，或不等了"""
        if self._sign_in.waiting:
            self._sign_in.cancel()
        else:
            self._sign_in.start()


def why_not(error: Exception) -> Phrase:
    """Google 那邊做不成的原因"""
    return {
        CatalogErrorKind.OFFLINE: phrase("google.why.offline"), CatalogErrorKind.SIGN_IN: phrase("google.why.sign_in"),
        CatalogErrorKind.NO_PERMISSION: phrase("google.why.no_permission"),
        CatalogErrorKind.RATE_LIMITED: phrase("google.why.busy"),
    }.get(as_catalog_error(error).kind, phrase("google.why.no_answer"))


def _changed_on(modified: str, precise: bool = False) -> Words:
    """什麼時候改過，照這台電腦的時區寫月日，不是今年的連同年；看不懂時不寫

    Args:
        modified: DriveFile.modified
        precise: 連同幾點幾分
    """
    try:
        when = datetime.fromisoformat(modified.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return ""
    day = f"{when.month}/{when.day}"
    if when.year != datetime.now().year:
        day = f"{when.year}/{day}"
    if precise:
        day = f"{day} {when:%H:%M}"
    return phrase("google.page.changed", day=day)
