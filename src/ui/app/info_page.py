# -*- coding: utf-8 -*-
"""
曲目資訊那一頁：改了就存，下面直接寫出節目單、華夏與檔名會變成什麼樣子

離開欄位或按 Enter 就存，沒有「儲存」（ui/app/parts.py 的 Field）。分成三塊：整套共用的、這個樂章的、這個版本的；哪一欄改哪些由譜庫核心決定
（core/piece_edits.py）；改不行的說為什麼，欄位回到原本的，寫不進這台電腦時打的字留著。每一欄記著自己寫的是哪一首的哪個樂章、哪個版本，換到
別首、背後收進別的改動時，打到一半的字都存到原本那一首去，不會寫到別首；正在打的欄位不會被背後收進的蓋掉，存的時候也不蓋掉別處改的，列成要人選的。

預覽下面是「外借」（ui/app/loan_card.py），之後的卡片以 add_section 接著放，「刪除這首」固定在最下面。
"""
from typing import Any, Callable, Dict, Optional, Sequence, TYPE_CHECKING, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QWidget

from core.catalog_view import CatalogView
from core.locale import Phrase, phrase
from core.piece_edits import BadInfo
from core.piece_info import InfoField, PieceInfo, Preview
from services.catalog_core import CatalogCore
from ui.app import look
from ui.app.loan_card import LoanCard
from ui.app.parts import Card, Field, Page, PickField, PushButton, ShortText, Text, column
from ui.app.sheet_editor import SheetEditor

if TYPE_CHECKING:
    from ui.app.window import AppWindow

# 三塊，每一塊由上到下一排一排；一排分成左右兩半（只有一半的佔滿），三塊的邊才對得齊，半邊裡可以再分：整套共用的、樂章的、版本的
_SHARED = (
    ((InfoField.TITLE,), (InfoField.FORM,)), ((InfoField.COMPOSER,), (InfoField.ARRANGER,)),
    ((InfoField.GENRE,), (InfoField.LEVEL,)), ((InfoField.NOTES,),),
)
_MOVEMENT = (((InfoField.MOVEMENT,), (InfoField.NUMBER, InfoField.DURATION)),)
_EDITION = (((InfoField.EDITION,), (InfoField.PUBLISHER, InfoField.YEAR)),)
_HINTED = (
    InfoField.FORM, InfoField.NUMBER, InfoField.MOVEMENT, InfoField.ARRANGER, InfoField.GENRE, InfoField.DURATION, InfoField.EDITION,
)
_Place = Tuple[str, str, str]  # 曲目、樂章、版本


class _Typing:
    """一欄寫的是哪一首的"""

    def __init__(self, field: Field):
        """
        Args:
            field: 哪一個欄位
        """
        self.field = field
        self.place: Optional[_Place] = None

    def show(self, view: CatalogView, place: _Place, text: str) -> None:
        """寫上 place 的這一欄；正在打那一首的這一欄、寫不進這台電腦還沒存成的留著，不蓋掉"""
        if self.place == place and self.field.is_changed:
            self.field.wait(text, view)
            return
        self.place = place
        if isinstance(self.field, PickField):
            self.field.owner = place
        self.field.keep(text, view)


class InfoPage(Page):
    """曲目資訊"""

    done = Signal()        # 按了「完成」
    moved = Signal(object)  # 填了第幾樂章，那一首成為樂章（或改回整首）：現在是哪個樂章

    def __init__(self, core: CatalogCore, window: "AppWindow", editor: SheetEditor, deleting: PushButton):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；要跟人說的話經它的 say
            editor: 改的時候說原因的，跟樂器表同一個
            deleting: 「刪除這首」，放在最下面
        """
        self._core, self._window, self._editor = core, window, editor
        self._info: Optional[PieceInfo] = None
        done = PushButton(phrase("info.done"), self._leave, kind="main")
        super().__init__(phrase("info.title"), done)
        self._fields: Dict[InfoField, _Typing] = {}
        self._about = {block: Text("", "strong") for block in ("shared", "movement", "edition")}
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
        self._loans = LoanCard(core, window, editor)
        self.add_section(self._loans)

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
            view = self._core.view
            info = view.info(*place) or info
        self._info = info
        for name, typing in self._fields.items():
            typing.show(view, place, info.values[name])
        piece = view.piece(*place)
        self._loans.show_piece(piece)
        has_editions = len(piece.all_editions) > 1
        has_movements = len(info.movements) > 1
        self._about["shared"].set_words(phrase("info.about.shared" if has_movements or has_editions else "info.about.piece"))
        self._about["movement"].set_words(phrase("info.about.this_movement" if has_movements else "library.movement"))
        self._about["edition"].set_words(phrase("info.about.this_edition" if has_editions else "library.edition"))
        self._fields[InfoField.EDITION].field.set_hint(phrase("info.hint.edition.several" if has_editions else "info.hint.edition"))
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

    def save(self) -> bool:
        """把打到一半的都存好：要換到別首、離開這一頁、復原之前。都存好了才回傳 True，沒存成的已經說了"""
        return all([self._save(name) for name in self._fields])

    def may_leave(self) -> bool:
        """要換到別首、別頁了：打到一半的先存好。寫不進這台電腦的還在欄位裡，焦點放回去，回傳 False；原因已經在上方說了"""
        self.save()
        left = next((typing.field for typing in self._fields.values() if typing.field.is_changed), None)
        if left is not None:
            left.setFocus()
        return left is None

    def _leave(self):
        """按了「完成」"""
        if self.may_leave():
            self.done.emit()

    def _left(self, name: InfoField):
        """離開一欄、按了 Enter：存好；離開了的看得到開頭"""
        self._save(name)
        field = self._fields[name].field
        if self.window().focusWidget() is not field:
            field.home(False)

    def _save(self, name: InfoField) -> bool:
        """存一欄；沒有改的不做。改不行的說為什麼，回到原本的；寫不進這台電腦的留著打的字。回傳有沒有存成"""
        typing = self._fields[name]
        if typing.place is None or not typing.field.is_changed:
            return True
        place, seen, before = typing.place, typing.field.seen, self._core.view.info(*typing.place)

        def saved(movement_id: str):
            """存好了；成為樂章的換到那個樂章"""
            if movement_id != place[1] and place == self.place:
                self.moved.emit(movement_id)

        def change(words: str) -> Optional[bool]:
            """存下打的字（Field.save_with）"""
            try:
                return self._editor.do(lambda: self._core.set_info(*place, name, words, seen), saved, "thrown.gone")
            except BadInfo as error:
                self._window.say(self._refusal(error, words))
                return None
        is_saved = typing.field.save_with(change)
        if not (typing.place == place and typing.field.is_changed):  # 寫不進這台電腦的，打的字留著
            self._rewrite(name, place, before)
        return is_saved

    def _rewrite(self, name: InfoField, place: _Place, before: Optional[PieceInfo]):
        """存過之後照譜庫寫的寫上（「第四樂章」成為「Ⅳ」）；沒有存成的回到原本的，那一首已經不在時留著原本寫的"""
        typing, view = self._fields[name], self._core.view
        now = view.info(*place)
        found = now if now is not None and (now.piece_id, now.movement_id, now.edition_id) == place else None
        if typing.place == place:
            typing.field.keep((found or before).values[name] if found or before else typing.field.kept, view)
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
        """欄位：整套共用的、樂章的、版本的，每一塊上面寫改的是哪一個"""
        lines = column(look.PAD)
        for title, block in zip(self._about.values(), (_SHARED, _MOVEMENT, _EDITION)):
            inside = column(look.CAPTION_GAP)
            inside.addWidget(title)
            for names in block:
                inside.addLayout(self._line(names))
            lines.addLayout(inside)
        form = QWidget()
        form.setLayout(lines)
        return form

    def _line(self, halves: Sequence[Sequence[InfoField]]) -> QHBoxLayout:
        """一排：左右兩半一樣寬，每一欄名稱在上，欄位在下

        Args:
            halves: 每一半是哪幾欄
        """
        line = QHBoxLayout()
        line.setSpacing(look.SECTION_GAP)
        for names in halves:
            half = QWidget()
            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(look.SECTION_GAP)
            grid.setVerticalSpacing(look.CAPTION_GAP)
            grid.setRowMinimumHeight(0, look.LABEL_HEIGHT)
            for side, name in enumerate(names):
                field = self._field(name)
                self._fields[name] = _Typing(field)
                label = Text(phrase(f"info.field.{name.value}"), "caption")
                label.setBuddy(field)
                grid.addWidget(label, 0, side)
                grid.addWidget(field, 1, side)
                grid.setColumnStretch(side, 1)
            half.setLayout(grid)
            half.setMinimumWidth(1)
            line.addWidget(half, 1)
        return line

    def _field(self, name: InfoField) -> Field:
        """一欄"""
        words = phrase(f"info.field.{name.value}")
        hint = phrase(f"info.hint.{name.value}") if name in _HINTED else ""
        typed: Callable[[str], Any] = lambda _words: self._preview()
        saves = lambda: self._left(name)
        if name is InfoField.GENRE:
            field: Field = PickField(words, typed, lambda: self._core.view.genres, hint, saves)
            field.picked.connect(saves)
        else:
            field = Field(words, typed, hint, saves)
        field.setMinimumWidth(0)
        return field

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
