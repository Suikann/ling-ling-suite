# -*- coding: utf-8 -*-
"""
曲目資訊那一頁：改了就存，下面直接寫出節目單、華夏與檔名會變成什麼樣子

離開欄位或按 Enter 就存，沒有「儲存」。哪一欄改哪些由譜庫核心決定（core/piece_edits.py）；改不行的說為什麼，欄位回到原本的。每一欄
記著自己寫的是哪一首的哪個樂章、哪個版本，換到別首、背後收進別的改動時，打到一半的字都存到原本那一首去，不會寫到別首；正在打的欄位
不會被背後收進的蓋掉。

「外借」與「演出」由之後的頁面以 add_section 放在預覽下面，「刪除這首」固定在最下面。
"""
from typing import Any, Callable, Dict, Optional, TYPE_CHECKING, Tuple

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QWidget

from core.catalog_view import CatalogView
from core.locale import Phrase, phrase
from core.piece_edits import BadInfo
from core.piece_info import InfoField, PieceInfo, Preview
from services.catalog_core import CatalogCore
from ui.app import look
from ui.app.parts import Card, Field, Page, PickField, PushButton, ShortText, Text, column

if TYPE_CHECKING:
    from ui.app.sheet_editor import SheetEditor
    from ui.app.window import AppWindow

# 兩欄一排，由上到下
_PAIRS = (
    (InfoField.TITLE, InfoField.FORM), (InfoField.NUMBER, InfoField.MOVEMENT), (InfoField.COMPOSER, InfoField.ARRANGER),
    (InfoField.GENRE, InfoField.DURATION), (InfoField.LEVEL, InfoField.NOTES),
)
# 版本的三欄一排，寬度比 2:2:1
_EDITION = ((InfoField.EDITION, 2), (InfoField.PUBLISHER, 2), (InfoField.YEAR, 1))
_HINTED = (
    InfoField.FORM, InfoField.NUMBER, InfoField.MOVEMENT, InfoField.ARRANGER, InfoField.GENRE, InfoField.DURATION, InfoField.EDITION,
)
_Place = Tuple[str, str, str]  # 曲目、樂章、版本


class _Typing:
    """一欄打到一半的字：開始打的時候是哪一首的，與原本寫什麼"""

    def __init__(self, field: Field):
        """
        Args:
            field: 哪一個欄位
        """
        self.field = field
        self.place: Optional[_Place] = None
        self.shown = ""

    @property
    def is_changed(self) -> bool:
        """打了還沒存"""
        return self.field.text() != self.shown

    def show(self, place: _Place, text: str) -> None:
        """寫上 place 的這一欄；正在打那一首的這一欄時留著，不蓋掉"""
        if self.place == place and self.is_changed and self.field.hasFocus():
            return
        self.place, self.shown = place, text
        if isinstance(self.field, PickField):
            self.field.owner = place
        if self.field.text() != text:
            self.field.setText(text)

    def restore(self) -> None:
        """回到原本的"""
        self.field.setText(self.shown)


class _UndoesTheLibrary(QWidget):
    """這一頁的欄位沒有自己打的可以復原時，復原的快捷鍵讓給譜庫的復原：改了就存，剛存好的要按得回來"""

    def eventFilter(self, watched, event) -> bool:
        """欄位先問要不要留著快捷鍵"""
        if event.type() == QEvent.ShortcutOverride:
            is_undo, is_redo = event.matches(QKeySequence.Undo), event.matches(QKeySequence.Redo)
            if is_undo and not watched.isUndoAvailable() or is_redo and not watched.isRedoAvailable():
                event.ignore()
                return True
        return super().eventFilter(watched, event)


class InfoPage(Page):
    """曲目資訊"""

    done = Signal()        # 按了「完成」
    moved = Signal(object)  # 填了第幾樂章，那一首成為樂章（或改回整首）：現在是哪個樂章

    def __init__(self, core: CatalogCore, window: "AppWindow", deleting: PushButton):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；要跟人說的話經它的 say
            deleting: 「刪除這首」，放在最下面
        """
        self._core, self._window = core, window
        self.editor: Optional["SheetEditor"] = None  # 改的時候說原因的，跟樂器表同一個；建好之後才有
        self._info: Optional[PieceInfo] = None
        done = PushButton(phrase("info.done"), self._leave, kind="main")
        super().__init__(phrase("info.title"), done)
        self._fields: Dict[InfoField, _Typing] = {}
        self._keys = _UndoesTheLibrary(self)
        self._keys.hide()
        self.add(self._form())
        self._lines = {name: ShortText("", "strong") for name in ("program", "huaxia", "file")}
        self.add(self._preview_card())
        bottom = QWidget()
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(deleting)
        line.addStretch(1)
        self._done_button = done
        bottom.setLayout(line)
        self._bottom = bottom
        self.add(bottom)

    def add_section(self, card: QWidget):
        """在預覽下面、「刪除這首」上面加一張卡片，先加的在上"""
        self._contents.insertWidget(self._contents.indexOf(self._bottom), card)

    # --- 打開哪一首 ---

    @property
    def place(self) -> Optional[_Place]:
        """打開的是哪一首、哪個樂章、哪個版本；還沒打開過時為 None"""
        return None if self._info is None else (self._info.piece_id, self._info.movement_id, self._info.edition_id)

    def show_piece(self, view: CatalogView, piece_id: str, movement_id: str, edition_id: str):
        """寫上一首；打到一半的先存到原本那一首

        Args:
            view: 現在的譜庫
            piece_id: 哪一首
            movement_id: 哪個樂章
            edition_id: 哪個版本
        """
        info = view.info(piece_id, movement_id, edition_id)
        if info is None:
            return
        place = info.piece_id, info.movement_id, info.edition_id
        if place != self.place:
            self.save()
            info = self._core.view.info(*place) or info
        self._info = info
        for name, typing in self._fields.items():
            typing.show(place, info.values[name])
        duration = self._fields[InfoField.DURATION].field
        duration.set_hint(phrase("info.duration.summed", minutes=info.summed) if info.summed else phrase("info.hint.duration"))
        self._preview()

    def focus_done(self):
        """焦點放在「完成」：不要停在曲名，免得一打字就改到；正在欄位裡的不動"""
        if not any(typing.field.hasFocus() for typing in self._fields.values()):
            self._done_button.setFocus()

    def pick(self, name: InfoField):
        """焦點放到一欄，選取原本的字，直接打就換掉"""
        field = self._fields[name].field
        field.setFocus(Qt.OtherFocusReason)
        field.selectAll()

    def save(self):
        """把打到一半的都存好：要換到別首、離開這一頁之前"""
        for name in self._fields:
            self._save(name)

    def _leave(self):
        """按了「完成」"""
        self.save()
        self.done.emit()

    def _save(self, name: InfoField):
        """存一欄；沒有改的不做。改不行的說為什麼，回到原本的"""
        typing = self._fields[name]
        if typing.place is None or not typing.is_changed:
            return
        place, words = typing.place, typing.field.text()
        typing.shown = words  # 存的時候畫面會重寫一次，不能再算成還沒存

        def saved(movement_id: str):
            """存好了；成為樂章的換到那個樂章"""
            typing.field.setText(typing.field.text())  # 存好了的不是自己的復原，Ctrl+Z 交給譜庫
            if movement_id != place[1] and place == self.place:
                self.moved.emit(movement_id)
        before = self._core.view.info(*place)
        try:
            self.editor.do(lambda: self._core.set_info(*place, name, words), saved, "thrown.gone")
        except BadInfo as error:
            self._window.say(self._refusal(error, words.strip()))
        self._rewrite(name, place, before)

    def _rewrite(self, name: InfoField, place: _Place, before: Optional[PieceInfo]):
        """存過之後照譜庫寫的寫上（「第四樂章」成為「Ⅳ」）；沒有存成的回到原本的，那一首已經不在時留著原本寫的"""
        typing, now = self._fields[name], self._core.view.info(*place)
        found = now if now is not None and (now.piece_id, now.movement_id, now.edition_id) == place else None
        text = (found or before).values[name] if found or before else typing.shown
        if typing.place == place:
            typing.shown = text
            typing.restore()
        self._preview()

    @staticmethod
    def _refusal(error: BadInfo, words: str) -> Phrase:
        """為什麼改不行"""
        return phrase(f"info.problem.{error.problem.value}", words=words)

    # --- 預覽 ---

    def _preview(self):
        """照現在打的寫三行"""
        if self._info is None:
            return
        typed = {name: typing.field.text() for name, typing in self._fields.items() if typing.place == self.place}
        preview: Preview = self._info.preview(typed)
        for name, line in self._lines.items():
            line.set_words(getattr(preview, name))

    # --- 版面 ---

    def _form(self) -> QWidget:
        """欄位：兩欄一排，版本的三欄一排"""
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(look.SECTION_GAP)
        grid.setVerticalSpacing(look.CAPTION_GAP)
        for pair, names in enumerate(_PAIRS):
            for side, name in enumerate(names):
                self._put(grid, pair * 2, side, name)
        editions = QGridLayout()
        editions.setHorizontalSpacing(look.SECTION_GAP)
        editions.setVerticalSpacing(look.CAPTION_GAP)
        for side, (name, share) in enumerate(_EDITION):
            self._put(editions, 0, side, name)
            editions.setColumnStretch(side, share)
        for side in range(2):
            grid.setColumnStretch(side, 1)
        lines = column(look.CAPTION_GAP)
        lines.addLayout(grid)
        lines.addLayout(editions)
        form = QWidget()
        form.setLayout(lines)
        return form

    def _put(self, grid: QGridLayout, line: int, side: int, name: InfoField):
        """放一欄：名稱在上，欄位在下"""
        words = phrase(f"info.field.{name.value}")
        hint = phrase(f"info.hint.{name.value}") if name in _HINTED else ""
        typed: Callable[[str], Any] = lambda _words: self._preview()
        if name is InfoField.GENRE:
            field: Field = PickField(words, typed, lambda: self._core.view.genres, hint)
            field.picked.connect(lambda: self._save(name))
        else:
            field = Field(words, typed, hint)
        field.setMinimumWidth(0)
        field.editingFinished.connect(lambda: self._save(name))
        field.setProperty("saves", True)
        field.installEventFilter(self._keys)
        self._fields[name] = _Typing(field)
        label = Text(words, "caption")
        label.setBuddy(field)
        grid.addWidget(label, line, side)
        grid.addWidget(field, line + 1, side)
        grid.setRowMinimumHeight(line, look.LABEL_HEIGHT)

    def _preview_card(self) -> QWidget:
        """節目單、華夏、檔名"""
        lines = QGridLayout()
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setHorizontalSpacing(look.PREVIEW_GAP)
        lines.setVerticalSpacing(look.ROW_GAP)
        lines.setColumnStretch(1, 1)
        for place, (name, line) in enumerate(self._lines.items()):
            lines.addWidget(Text(phrase(f"info.preview.{name}"), "muted"), place, 0)
            lines.addWidget(line, place, 1)
        card, body = Card(""), QWidget()
        body.setLayout(lines)
        card.add(body)
        return card
