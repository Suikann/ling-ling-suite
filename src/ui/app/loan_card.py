# -*- coding: utf-8 -*-
"""
曲目資訊的「外借」：標不可外借、借出過的每一筆、記一筆、刪掉記錯的

都跟著打開的版本，同一個版本的樂章一起算。改了就存、都附「復原」。標了不可外借就沒有記一筆的那一排，舊的紀錄還看得到。背後收進新的時，
打到一半的字留著；換到別首、別的版本才清掉。

使用範例：
    card = LoanCard(core, window, editor)
    info_page.add_section(card)
    card.show_piece(core.view.piece("p1", "", "e2"))
"""
from dataclasses import dataclass
from typing import TYPE_CHECKING, List, Optional, Tuple

from PySide6.QtCore import QEvent, QRectF, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QWidget

from core.catalog_view import PieceView
from core.loan_view import LoanEntry
from core.loans import BadLoan, EditionNotForLoan
from core.locale import Phrase, phrase, written
from core.typed_date import day_text
from services.catalog_core import CatalogCore
from ui.app import look
from ui.app.kept_field import DateField
from ui.app.parts import Card, Field, PushButton, Switch, Text, Words, beside, row, suggest_names
from ui.app.rows import Drawn, Line, RowPainter, RowState, WholeList, button, button_width, width_of
from ui.app.seen import Seen
from ui.app.sheet_editor import SheetEditor

if TYPE_CHECKING:
    from ui.app.window import AppWindow


@dataclass(frozen=True)
class _LoanRow:
    """清單的一列"""
    entry: LoanEntry
    is_gone: bool = False  # 那個版本已經刪掉了

    @property
    def who(self) -> Words:
        """借給誰；試算表上沒有寫的說出來"""
        return self.entry.borrower or phrase("loans.nobody")

    @property
    def what(self) -> Words:
        """給了什麼，與人在試算表上寫的備註；版本已經刪掉的先寫是哪一個"""
        edition = self.entry.edition
        gone = phrase("loans.gone.edition", edition=edition) if edition else phrase("loans.gone.unnamed")
        return beside(gone if self.is_gone else "", self.entry.items, self.entry.notes)

    def spoken(self) -> str:
        """螢幕閱讀器唸的"""
        return " ".join(filter(None, (day_text(self.entry.date), written(self.who), written(self.what), written(phrase("loans.delete")))))


class _LoanPainter(RowPainter):
    """借出過的一筆：哪一天、借給誰、給了什麼，右邊「刪除」"""

    pad = look.PAD - look.INSET  # 內容自己貼齊對齊線，底色往外多一點

    def height(self, _data: _LoanRow) -> int:
        """都是一行"""
        return look.LINE_ROW

    def action(self, box: QRectF, lit: bool = False) -> Drawn:
        """「刪除」：跟下面的「記一筆」一樣寬，右緣對齊"""
        return button(
            written(phrase("loans.delete")), box.right() - look.INSET, box.center().y(), self.font(), lit, self.parent().button_width,
        )

    def texts(self, data: _LoanRow, box: QRectF, state: RowState) -> List[Drawn]:
        """由左到右；放不下時給了什麼先縮，再來是借給誰"""
        pressed, left = self.action(box, state.lit), box.left() + look.INSET
        when = QRectF(left, box.top(), self.parent().when_width, box.height())
        room = pressed.box.left() - look.GAP - when.right()
        who, what = written(data.who), written(data.what)
        wide = min(width_of(who, self.font(), weight=QFont.Medium) + 1, room)
        texts = [
            Drawn(day_text(data.entry.date), when, "muted", look.SMALL_SIZE, short=True),
            Drawn(who, QRectF(when.right(), box.top(), wide, box.height()), weight=QFont.Medium, short=True), pressed,
        ]
        rest = room - wide - look.ROW_GAP
        if what and rest > look.CONTROL_HEIGHT:
            place = QRectF(when.right() + wide + look.ROW_GAP, box.top(), rest, box.height())
            texts.append(Drawn(what, place, "muted", look.SMALL_SIZE, short=True))
        return texts


class _LoanList(WholeList):
    """借出過的每一筆；按那一列的「刪除」，或走到那一列按 Enter"""

    pressed = Signal(object)  # LoanEntry

    def __init__(self):
        """還沒有東西"""
        self.when_width = self.button_width = 0.0
        self._entries: Optional[Tuple[Tuple[LoanEntry, ...], Tuple[LoanEntry, ...]]] = None  # 這個版本的，刪掉的版本的
        super().__init__(phrase("loans.title"), _LoanPainter)

    def show_entries(self, entries: Tuple[LoanEntry, ...], gone: Tuple[LoanEntry, ...]):
        """換成這幾筆；跟現在列的一樣時不動

        Args:
            entries: 這個版本的
            gone: 同一首刪掉的版本的，排在後面
        """
        if (entries, gone) != self._entries:
            self._entries, found = (entries, gone), [*map(_LoanRow, entries), *(_LoanRow(entry, True) for entry in gone)]
            self.fill([Line(each.entry.id, each, each.spoken) for each in found])

    def press(self, row: int):
        """用鍵盤按這一列"""
        self.pressed.emit(self.line(row).data.entry)

    def click(self, row: int, place):
        """點到「刪除」才算"""
        if self.itemDelegate().action(self.box(self.visualItemRect(self.item(row)))).box.contains(place):
            self.pressed.emit(self.line(row).data.entry)

    def _promise(self, row: int, _zone: str) -> LoanEntry:
        """要刪的那一筆寫著什麼：按著的時候別處改了它，就不算按過"""
        return self.line(row).data.entry

    def measure(self, least: int):
        """日期與按鈕各要多寬

        Args:
            least: 按鈕至少多寬：「記一筆」的寬度
        """
        self.when_width = width_of("2026/12/28", self.font(), look.SMALL_SIZE) + look.PAD * 2
        self.button_width = max(least, button_width(written(phrase("loans.delete")), self.font()))
        self.viewport().update()


class LoanCard(Card):
    """曲目資訊裡的那張卡片"""

    def __init__(self, core: CatalogCore, window: "AppWindow", editor: SheetEditor):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；要跟人說的話經它的 say
            editor: 改的時候說原因的，跟樂器表同一個
        """
        super().__init__("")
        self._core, self._window, self._editor = core, window, editor
        self._piece: Optional[PieceView] = None
        self._day: Optional[str] = None  # 人改過的日期（「年-月-日」）；沒有改過的是 None，寫今天
        self._today = ""                 # 日期欄寫的今天；頁面開著過了半夜的，記的還是看到的那一天
        self._pressed: Optional[Seen] = None  # 按下開關時人看到的
        self._is_misread = False              # 剛說過日期看不懂，還沒再打別的
        self._closed = Switch(phrase("loans.closed"), self._turn)
        self._closed.pressed.connect(self._remember)
        self._list, self._none = _LoanList(), Text(phrase("loans.none"), "muted")
        self._list.pressed.connect(self._remove)
        self._date = DateField(phrase("loans.date"), self._set_day, lambda: core.today, lambda: (), looks_back=True)
        self._date.setFixedWidth(look.DATE_WIDTH)
        self._date.misread.connect(self._tell_misread)
        self._who = Field(phrase("loans.borrower"), lambda _words: None, phrase("loans.borrower"))
        self._what = Field(phrase("loans.given"), lambda _words: None, phrase("loans.given"))
        suggest_names(self._who, lambda: core.view.loans.borrowers)
        self._add = PushButton(phrase("loans.add"), self._record)
        self._add.watch(self._seen)
        for field in (self._who, self._what):
            field.setMinimumWidth(0)
        self._who.returnPressed.connect(self._enter)
        self._what.returnPressed.connect(self._add.click)
        for field in (self._date, self._who, self._what):
            field.textEdited.connect(self._typed)
        for field in (self._who, self._what):  # 開始打下一筆：昨天就開著的頁，今天跟著變
            field.textEdited.connect(lambda _words: self._write_day())
        self._entry = QWidget()
        line = row(self._date, self._who, self._what, self._add)
        line.setStretch(1, 1)
        line.setStretch(2, 1)
        self._entry.setLayout(line)
        heading = QWidget()
        heading.setLayout(row(Text(phrase("loans.title"), "strong"), None, self._closed))
        self.add(heading)
        self.add(self._none)
        self.add_list(self._list)
        self.add(self._entry)
        self._measure()

    # --- 現在的樣子 ---

    def show_piece(self, piece: PieceView):
        """寫上打開的那個版本的；換到別首、別的版本時，打到一半的不留"""
        if self._piece is None or _place(self._piece) != _place(piece):
            self._forget_typed()
        self._piece = piece
        self._write()

    def showEvent(self, event):
        """回到這一頁；過了半夜的，「今天」跟著變"""
        super().showEvent(event)
        if self._piece is not None:
            self._write()

    def changeEvent(self, event):
        """換語言、換字型之後字長不一樣"""
        super().changeEvent(event)
        if event.type() in (QEvent.LanguageChange, QEvent.FontChange) and hasattr(self, "_entry"):
            self._measure()

    def _write(self):
        """照譜庫重寫；打到一半的留著"""
        piece = self._piece
        self._closed.setChecked(piece.not_for_loan)
        loans = self._core.view.loans
        entries, gone = loans.of(piece.edition_id) if piece.edition_id else (), loans.gone(piece.id)
        self._list.show_entries(entries, gone)
        self._list.setVisible(bool(entries or gone))
        self._none.setVisible(not entries and not gone)
        self._entry.setVisible(not piece.not_for_loan)
        self._write_day()

    def _write_day(self):
        """寫上借出的日期：人改過的，或今天"""
        self._today = self._core.today.isoformat()
        self._date.show_date(_place(self._piece), self._day if self._day is not None else self._today)

    def _measure(self):
        """「記一筆」與每一列的「刪除」一樣寬"""
        self._add.setMinimumWidth(0)
        delete = int(button_width(written(phrase("loans.delete")), self.font())) + 1
        wide = max(look.LINE_BUTTON_WIDTH, self._add.sizeHint().width(), delete)
        self._add.setFixedWidth(wide)
        self._list.measure(wide)

    def _forget_typed(self):
        """打到一半的不留，日期回到今天"""
        self._day = None
        for field in (self._who, self._what):
            field.clear()

    # --- 不可外借 ---

    def _now(self) -> Tuple[Tuple[str, str], Optional[bool]]:
        """打開的是哪個版本，譜庫現在標了沒有；已經不在時是 None"""
        place = _place(self._piece)
        now = self._core.view.piece(place[0], "", place[1])
        return place, now.not_for_loan if now is not None and now.edition_id == place[1] else None

    def _seen(self) -> Seen:
        """人看到的是哪個版本、標了沒有"""
        def changed(found):
            """換過了：說一聲，寫上現在的"""
            self._window.say(phrase("thrown.gone" if found[1] is None else "loans.changed"))
        return Seen((_place(self._piece), self._piece.not_for_loan), self._now, changed)

    def _remember(self):
        """按下開關了；放開之前背後換過的不做"""
        self._pressed = self._seen()

    def _turn(self, closed: bool):
        """開關動了；照譜庫寫上的不算，人按的才存"""
        pressed = self._pressed
        if self._piece is None or pressed is None or closed == self._piece.not_for_loan:
            return
        self._pressed = None
        piece = self._piece

        def told(_result):
            """標好了"""
            several = piece.editions > 1
            words = phrase(
                f"loans.{'closed' if closed else 'opened'}.told{'.edition' if several else ''}", title=piece.title,
                edition=piece.edition or phrase("library.edition.unnamed"),
            )
            self._window.say(words, undoable=True)
        pressed.only(lambda: self._editor.do(
            lambda: self._core.set_not_for_loan(piece.id, piece.edition_id, closed), told, "thrown.gone",
        ))()
        self._closed.setChecked(bool(self._now()[1]))  # 沒有存成的，開關回到譜庫的

    # --- 記一筆、刪掉 ---

    def _set_day(self, owner: Tuple[str, str], day: str, _seen) -> bool:
        """改了日期（清空的是空字串）：先記著，記一筆時才用。已經換到別首的不留"""
        if owner == _place(self._piece):
            self._day = day
            self._date.show_date(owner, day)
        return True

    def _tell_misread(self, words: str):
        """日期看不懂：回到原本的，說一聲"""
        self._is_misread = True
        self._window.say(phrase("concerts.date.misread", words=words))

    def _typed(self, _words: str):
        """又打字了：看過說的那句了"""
        self._is_misread = False

    def _enter(self):
        """在「借給哪一團」按了 Enter：正從建議清單挑一個的，只填進去，還要填給了什麼、改日期；不是的就是「記一筆」"""
        popup = self._who.completer().popup()
        is_picking = popup.isVisible() and popup.selectionModel().hasSelection()
        popup.hide()
        if not is_picking:
            self._add.click()

    def _record(self):
        """按了「記一筆」，或在欄位裡按 Enter"""
        self._date.commit()
        if self._is_misread:  # 日期剛改回原本的，不照著記
            self._is_misread = False
            self._date.setFocus()
            return
        who, what, piece = self._who.text().strip(), self._what.text().strip(), self._piece
        if not who:
            self._window.say(phrase("loans.who_first"))
            self._who.setFocus()
            return
        day = self._day if self._day is not None else self._today

        def told(_loan_id: str):
            """記好了；可以接著記下一筆"""
            self._forget_typed()
            self._write()
            self._who.setFocus()
            self._window.say(phrase("loans.added", name=who), undoable=True)

        def lend():
            """記下來；剛好別處標了不可外借的說一聲"""
            try:
                return self._core.lend(piece.id, piece.edition_id, who, day, what)
            except (BadLoan, EditionNotForLoan):
                return ""
        self._editor.do(lend, lambda loan_id: told(loan_id) if loan_id else self._window.say(phrase("loans.changed")), "thrown.gone")

    def _remove(self, entry: LoanEntry):
        """刪掉一筆"""
        words: Phrase = phrase("loans.deleted", name=entry.borrower) if entry.borrower else phrase("loans.deleted.unnamed")
        self._editor.do(
            lambda: self._core.remove_loan(entry.id), lambda _done: self._window.say(words, undoable=True), "loans.gone",
        )


def _place(piece: PieceView) -> Tuple[str, str]:
    """哪一首的哪個版本"""
    return piece.id, piece.edition_id
