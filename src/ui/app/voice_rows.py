# -*- coding: utf-8 -*-
"""
樂器表的清單：總譜與每個聲部一列，一個聲部組一段；在列上就能改

    - 第一次點是選起來看譜；選到的那一列，名稱與人數畫成欄位，再點就在原地改（F2 改名稱，Tab 改下一個聲部的同一格）
    - 滑過與選到的列有垃圾桶；鍵盤是 Delete
    - 拖動換位置，過了界線就到那個聲部組；鍵盤按著 Alt 用上下鍵，放開才算，跟放開滑鼠一樣，Esc 不移
    - 聲部組的標題點了收合；鍵盤在聲部上按左鍵收起它那一組，走到收起來的標題按 Enter 打開

這裡只管看得到什麼、人做了什麼，要改的由訊號交出去。改到一半、拖到一半時背後換了內容，等人做完才換上（hold）。

使用範例：
    rows = VoiceRows(lambda: core.view.voice_names)
    rows.show_piece(piece, chosen="t2")
    rows.renamed.connect(core.rename_voice)     # 分譜的編號，打的名稱
"""
import itertools
from collections import Counter
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, List, NamedTuple, Optional, Sequence, Set, Tuple
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QContextMenuEvent, QFont, QPainter, QPen, QValidator
from PySide6.QtWidgets import QAbstractItemDelegate, QApplication, QWidget
from core.catalog_view import PieceView, VoiceEntry
from core.locale import phrase, t, written
from core.models import Headcount
from core.sections import section_label
from core.voice_edits import may_go_to, typed_headcount
from ui.app import look
from ui.app.parts import Field, Words, beside, suggest_voices
from ui.app.rows import Drawn, DrawnList, Line, Press, RowPainter, RowState, badge, pill, width_of

# 總譜那一列認它用的；聲部認分譜的編號，聲部組的標題認（_SECTION，哪一組，這一組的第幾段）：同一組可能分成兩段
SCORE = "score"
_SECTION = "section"
# 垃圾桶的邊長、人數那一格的高與至少多寬，標記之間
_TRASH, _PEOPLE_HEIGHT, _PEOPLE_WIDTH, _MARK_GAP = 26, 24, 50, 4
# 人數那一格的右緣離底色的右緣、裡面的字離那一格
_PEOPLE_EDGE, _PEOPLE_PAD = 6, 4
# 拖到離上下緣這麼近時自己捲，每次捲多少、隔多久（毫秒）
_SCROLL_EDGE, _SCROLL_STEP, _SCROLL_EVERY = 24, 12, 30


class Cell(Enum):
    """一列上可以改的"""
    NAME = "name"
    PEOPLE = "people"


class Gap(NamedTuple):
    """兩列之間：放在哪個聲部（分譜的編號，最前面是空字串）後面、算在哪個聲部組，線畫在第幾列底下"""
    follows: str
    section: str
    row: int


@dataclass(frozen=True)
class _Heading:
    """一段的標題：聲部組（未設定的是空字串）、這一段有幾個聲部、收起來沒有、第一個與最後一個聲部（分譜的編號）"""
    section: str
    count: int
    is_folded: bool
    first: str
    last: str

    def words(self) -> str:
        """照介面語言寫：「吹管　5」"""
        return written(beside(section_words(self.section), str(self.count)))


class _Zones(NamedTuple):
    """一列的幾塊：名稱可以用到哪裡、垃圾桶、人數"""
    name: QRectF
    trash: QRectF
    people: QRectF


def place_of(piece: PieceView) -> Tuple[str, str, str]:
    """打開的是哪一首、哪個樂章、哪個版本的樂器表；整首的樂章是空字串"""
    return piece.id, piece.movement.id if piece.movement else "", piece.edition_id


def section_words(section: str) -> Words:
    """聲部組在介面上的名稱；空字串是「未設定」"""
    return section_label(section) if section else phrase("library.section.unset")


def voice_words(voice: VoiceEntry) -> Words:
    """這一列叫什麼：聲部名稱，總譜寫「總譜」，還沒切的寫「合併譜」，有好幾份時接著寫是哪一份"""
    if voice.is_combined:
        return beside(phrase("library.combined"), voice.name)
    return voice.name if voice.number else phrase("library.score")


def people_words(headcount: Headcount) -> str:
    """幾個人：「1–2 人」「2↑ 人」；沒填的是空字串"""
    return t("library.people", count=headcount.text().replace("-", "–")) if headcount.filled else ""


class _VoicePainter(RowPainter):
    """總譜、一個聲部，或一段的標題"""

    radius = look.CONTROL_RADIUS

    def height(self, data) -> int:
        """標題矮一點"""
        return look.HEADING_ROW if isinstance(data, _Heading) else look.VOICE_ROW

    def zones(self, box: QRectF) -> _Zones:
        """一列的名稱、垃圾桶與人數在哪裡；每一列的人數一樣寬，上下才對得齊"""
        middle, width = box.center().y(), self.parent().people_width
        people = QRectF(box.right() - _PEOPLE_EDGE - width, middle - _PEOPLE_HEIGHT / 2, width, _PEOPLE_HEIGHT)
        trash = QRectF(people.left() - 2 - _TRASH, middle - _TRASH / 2, _TRASH, _TRASH)
        left = box.left() + look.INSET - 2 + look.BADGE_ROOM - look.INLINE_PAD
        height = look.INLINE_FIELD_HEIGHT
        return _Zones(QRectF(left, middle - height / 2, trash.left() - _MARK_GAP - left, height), trash, people)

    def texts(self, data, box: QRectF, state: RowState) -> List[Drawn]:
        """編號、名稱、「重名」與「缺」、垃圾桶、人數"""
        if isinstance(data, _Heading):
            return self._heading(data, box)
        if data.is_combined:
            return self._combined(data, box, state)
        zones, middle = self.zones(box), box.center().y()
        is_voice = bool(data.number)
        texts = [badge(str(data.number) if is_voice else t("library.score.badge"), box.left() + look.INSET - 2, middle)]
        people = people_words(data.headcount) or (t("library.people.unset") if is_voice and (state.chosen or state.lit) else "")
        name = QRectF(zones.name)
        marks = self._marks(data, name, middle)
        if marks:
            name.setRight(marks[-1].box.left() - _MARK_GAP)
        color = "muted" if data.missing else "on_selected" if state.chosen else "text"
        field = {"ground": "field", "radius": look.INLINE_FIELD_RADIUS} if is_voice and state.chosen else {}
        texts.append(Drawn(written(voice_words(data)), name, color, weight=QFont.Medium, short=True, pad=look.INLINE_PAD, **field))
        texts += reversed(marks)
        if is_voice and (state.chosen or state.lit):
            texts.append(Drawn(t("library.voice.remove"), zones.trash, "muted", icon="trash"))
        if people:
            texts.append(Drawn(
                people, zones.people, "muted", look.CAPTION_SIZE, align=Qt.AlignRight, pad=_PEOPLE_PAD, **field,
            ))
        return texts

    def _combined(self, data: VoiceEntry, box: QRectF, state: RowState) -> List[Drawn]:
        """還沒切的合併譜：右邊寫切到哪裡了，滑過與選到時前面有垃圾桶"""
        words, trash = self._how_far(data), self.combined_trash(data, box)
        across = width_of(words, self.font(), look.CAPTION_SIZE) + 1
        left, right = box.left() + look.INSET - 2, QRectF(box.right() - look.INSET - across, box.top(), across, box.height())
        name = QRectF(left + look.BADGE_ROOM, box.top(), trash.left() - _MARK_GAP - left - look.BADGE_ROOM, box.height())
        texts = [
            badge(t("library.combined.badge"), left, box.center().y()),
            # 有好幾份時只寫是哪一份：前面的方塊已經說是合併譜，窄的時候才看得到不一樣的那幾個字
            Drawn(
                data.name or t("library.combined"), name, "on_selected" if state.chosen else "text", weight=QFont.Medium, short=True,
            ),
            Drawn(words, right, "muted", look.CAPTION_SIZE),
        ]
        if state.chosen or state.lit:
            texts.insert(2, Drawn(t("library.combined.remove"), trash, "muted", icon="trash"))
        return texts

    def combined_trash(self, data: VoiceEntry, box: QRectF) -> QRectF:
        """合併譜那一列的垃圾桶：跟聲部的對齊，右邊的字比較長時往左讓"""
        zone, across = self.zones(box).trash, width_of(self._how_far(data), self.font(), look.CAPTION_SIZE) + 1
        return zone.translated(min(0.0, box.right() - look.INSET - across - _MARK_GAP - zone.right()), 0)

    def _how_far(self, data: VoiceEntry) -> str:
        """合併譜切到哪裡了"""
        return t("library.combined.started" if self.parent().is_started(data.part_id) else "library.combined.uncut")

    def _heading(self, data: _Heading, box: QRectF) -> List[Drawn]:
        """收合的箭頭與「吹管　5」"""
        left, middle = box.left() + look.INSET - 2, box.center().y() + 1
        arrow = QRectF(left, middle - look.BADGE / 2, look.BADGE, look.BADGE)
        name = QRectF(left + look.BADGE_ROOM, box.top() + 2, box.right() - look.INSET - left - look.BADGE_ROOM, box.height() - 2)
        fold = t("library.section.unfold" if data.is_folded else "library.section.fold")
        return [
            Drawn(fold, arrow, "muted", icon="right" if data.is_folded else "down"),
            Drawn(data.words(), name, "muted", look.CAPTION_SIZE, QFont.DemiBold, short=True),
        ]

    def _marks(self, voice: VoiceEntry, room: QRectF, middle: float) -> List[Drawn]:
        """「缺」與「重名」，由右到左，固定在垃圾桶左邊，滑過與選到時不會動

        Args:
            voice: 哪個聲部
            room: 名稱與標記一共可以用到哪裡
            middle: 上下的中間在哪裡

        Returns:
            名稱先寫完整，剩下的地方放得下才寫：先不寫「缺」（名稱的顏色與看譜那邊都看得出來），再不行才不寫「重名」
        """
        words = [t("library.lacking")] * voice.missing + [t("library.repeated")] * voice.repeated
        needed = width_of(written(voice_words(voice)), self.font(), weight=QFont.Medium) + 2 * look.INLINE_PAD
        while words:
            marks, right = [], room.right()
            for each in words:
                marks.append(pill(each, right, middle, self.font()))
                right = marks[-1].box.left() - _MARK_GAP
            if right - room.left() >= needed:
                return marks
            words.pop(0)
        return []

    # --- 在原地變成欄位 ---

    def createEditor(self, parent: QWidget, _option, index) -> Field:
        """改名稱或人數的欄位；名稱有建議，看不懂的人數按 Enter 不會收"""
        rows = self.parent()
        is_name = rows.editing is Cell.NAME
        editor = Field(phrase("library.voice.name" if is_name else "library.voice.people"), lambda _words: None)
        editor.setProperty("inline", True)
        editor.setParent(parent)
        if is_name:
            suggest_voices(editor, rows.candidates)
            editor.returnPressed.connect(lambda: self._finish(editor))  # 建議打開著時，Enter 不經過 eventFilter
        else:
            editor.setValidator(_PeopleValidator(editor))
        return editor

    def setEditorData(self, editor: Field, index):
        """填上現在的，全選"""
        voice = self.parent().line(index.row()).data
        editor.setText(voice.name if self.parent().editing is Cell.NAME else voice.headcount.text())
        editor.selectAll()

    def setModelData(self, editor: Field, _model, index):
        """按 Enter 或點別處：交出打的；清單要換成別首時也走這裡，看不懂的人數不收"""
        if editor.hasAcceptableInput():
            self.parent().hand_over(self.parent().line(index.row()).key, editor.text())
        else:
            self.parent().misread.emit(editor.text())

    def updateEditorGeometry(self, editor: Field, option, _index):
        """欄位就在那一格的位置；沒填人數的從右邊往左放寬，看得到打了什麼"""
        zones = self.zones(self.parent().box(option.rect))
        editor.setGeometry((zones.name if self.parent().editing is Cell.NAME else zones.people.adjusted(-_TRASH, 0, 0, 0)).toRect())

    def eventFilter(self, editor, event) -> bool:
        """Enter 收好，Tab 收好再改下一個聲部的同一格；看不懂的人數不收，說一聲"""
        if not isinstance(editor, Field):
            return super().eventFilter(editor, event)
        if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._finish(editor)
            return True
        if event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Tab, Qt.Key_Backtab):
            self._finish(editor, 1 if event.key() == Qt.Key_Tab else -1)
            return True
        if event.type() == QEvent.FocusOut and event.reason() != Qt.PopupFocusReason and not editor.hasAcceptableInput():
            self.parent().misread.emit(editor.text())
        return super().eventFilter(editor, event)

    def _finish(self, editor: Field, step: int = 0):
        """收好一格

        Args:
            editor: 改的那一格
            step: 收好之後接著改下一個（1）或上一個（-1）聲部的同一格；不接著改是 0
        """
        if not editor.hasAcceptableInput():
            self.parent().misread.emit(editor.text())
            return
        if step:
            self.parent().edit_next(step)
        self.commitData.emit(editor)
        self.closeEditor.emit(editor, QAbstractItemDelegate.NoHint)


class _PeopleValidator(QValidator):
    """看得懂的人數才收；打到一半的不擋"""

    def validate(self, words: str, place: int):
        """看不看得懂"""
        try:
            typed_headcount(words)
        except ValueError:
            return QValidator.Intermediate, words, place
        return QValidator.Acceptable, words, place


class VoiceRows(DrawnList):
    """樂器表的每一列"""

    renamed = Signal(str, str)            # 改名稱：分譜的編號，打的
    counted = Signal(str, str)            # 改人數：同上，看得懂的才送
    misread = Signal(str)                 # 打的人數看不懂
    removing = Signal(str)                # 刪聲部，或還沒切的合併譜
    moved = Signal(str, str, str)         # 換位置：分譜的編號，移到哪個聲部後面（最前面是空字串），哪個聲部組
    menu_wanted = Signal(str, QPoint)     # 開選單：分譜的編號，在清單的哪裡
    vanished = Signal()                   # 人要改的那個聲部已經被別台刪掉，沒有做

    def __init__(self, candidates: Callable[[], Sequence[str]], is_started: Callable[[str], bool]):
        """
        Args:
            candidates: 打聲部名稱時的建議
            is_started: 這一份合併譜（分譜的編號）切到一半
        """
        super().__init__(phrase("library.sheet"), _VoicePainter, follow=True)
        self.candidates, self.is_started = candidates, is_started
        self.editing = Cell.NAME
        self.people_width = float(_PEOPLE_WIDTH)
        self._piece: Optional[PieceView] = None
        self._folded: Set[str] = set()
        self._waiting: Any = None                              # 改到一半時背後換了內容，做完要重寫；選到的不在了就到這一列
        self._called = ""                                      # 同樣改到一半時有人要帶到這個聲部（復原），做完再去
        self._next: Optional[Tuple[str, Cell]] = None          # 收好這一格之後接著改哪一格
        self._is_astray = self._is_refused = False             # 見 is_meant；按著不放的那個鍵剛剛沒有做
        self._clicking: Optional[Press] = None                 # 正在放開的這一下，是從哪裡按的
        self._asked: Any = None                                # 右鍵按在哪一列；選單開了就不留
        self._carried, self._gaps, self._gap = "", [], 0       # 拿起來的聲部、放得下的地方、現在在第幾個
        self._homes: Set[int] = set()                          # 其中放下去等於沒有動的
        self._pointer = QPointF()
        self._scroller = QTimer(self)
        self._scroller.setInterval(_SCROLL_EVERY)
        self._scroller.timeout.connect(self._scroll)

    # --- 內容 ---

    def show_piece(self, piece: PieceView, chosen: Any):
        """寫上這一首的每一列；同一首改到一半、拖到一半時，先留著原本的，做完才換

        Args:
            piece: 打開的那一首
            chosen: 選到哪一列（SCORE 或分譜的編號）
        """
        is_same = self._piece is not None and place_of(self._piece) == place_of(piece)
        self._piece = piece
        self._is_astray = is_same and (self._is_astray or self.chosen() != SCORE and self.row_there(self.chosen()) is None)
        if is_same and self._is_busy():
            self._waiting = chosen
        else:
            self._write(chosen)

    def _is_busy(self) -> bool:
        """人正拿著一列，或有一格正在改：做完之前清單不重寫，不然放下的地方、打的字都不對"""
        return bool(self._carried) or self._is_editing()

    def _write(self, chosen: Any):
        """照現在的這一首重寫每一列；拿著的不算了，記的地方是重寫之前的"""
        self._let_go()
        self._waiting, self._called = None, ""
        piece = self._piece
        self._measure()
        lines = [Line(SCORE, piece.score, phrase("library.score")), *(
            Line(each.part_id, each, voice_words(each)) for each in piece.combined
        )]
        above, times = None, Counter()  # 選到的收起來時，它在哪個標題底下；每一組出現過幾段
        for section, voices in itertools.groupby(piece.voices, key=lambda voice: voice.section):
            voices, is_folded = list(voices), section in self._folded
            heading = _Heading(section, len(voices), is_folded, voices[0].part_id, voices[-1].part_id)
            lines.append(Line((_SECTION, section, times[section]), heading, heading.words, heading=True, reachable=is_folded))
            times[section] += 1
            if any(voice.part_id == chosen for voice in voices):
                above = lines[-1].key
            if not is_folded:
                lines += [Line(voice.part_id, voice, lambda voice=voice: self._spoken(voice)) for voice in voices]
        self.fill(lines, chosen)
        if self.currentRow() < 0 and self.voice(chosen):  # 選到的在收起來的那一段裡
            self.go_to(above)

    def _measure(self):
        """人數那一格要多寬：照最寬的那一個，每一列一樣寬"""
        written_there = {t("library.people.unset"), *(people_words(voice.headcount) for voice in self._piece.voices)}
        widest = max(width_of(words, self.font(), look.CAPTION_SIZE) for words in written_there)
        self.people_width = max(_PEOPLE_WIDTH, widest + 2 * _PEOPLE_PAD + 1)

    @staticmethod
    def _spoken(voice: VoiceEntry) -> str:
        """給螢幕閱讀器的：名稱、人數，與標了什麼"""
        marks = [t("library.repeated")] if voice.repeated else []
        marks += [t("library.lacking")] if voice.missing else []
        return written(beside(voice.name, people_words(voice.headcount), *marks))

    def changeEvent(self, event):
        """換語言、換字型之後人數的寬度不一樣；只重量、重畫，不在這裡重填每一列：Qt 還在通知每個元件"""
        super().changeEvent(event)
        if event.type() in (QEvent.LanguageChange, QEvent.FontChange) and self._piece is not None:
            self._measure()
            self.viewport().update()

    def voice(self, part_id: Any) -> Optional[VoiceEntry]:
        """分譜的編號是這個的聲部；總譜與不在的是 None"""
        return next((voice for voice in self._piece.voices if voice.part_id == part_id), None) if self._piece else None

    def row_there(self, part_id: Any) -> Optional[VoiceEntry]:
        """選得到的這一列：聲部，或還沒切的合併譜；總譜與不在的是 None"""
        combined = self._piece.combined if self._piece else ()
        return self.voice(part_id) or next((each for each in combined if each.part_id == part_id), None)

    def is_meant(self) -> bool:
        """選到的是不是人選的那一個：原本的被別台刪掉、自己移到下一個時，第一次問不是，並說一聲（vanished）；看過了就算"""
        is_astray, self._is_astray = self._is_astray, False
        if is_astray:
            self.vanished.emit()
        return not is_astray

    def settle(self):
        """選到的那一個是這台電腦做了什麼才不見的，或已經說過了：接著的那一個就算人選的"""
        self._is_astray = False

    def pick(self, row: int):
        """人選了這一列"""
        self._is_astray = False
        super().pick(row)

    def reveal(self, part_id: str):
        """選到這一列，它那一組收著就打開；人正拿著一列或改到一半時，做完再去"""
        if self._is_busy():
            self._called = part_id
            return
        voice = self.voice(part_id)
        if voice is not None and voice.section in self._folded:
            self._folded.discard(voice.section)
            self._write(part_id)
        self.choose(part_id if self.row_there(part_id) is not None else SCORE)

    def _toggle(self, section: str):
        """收起或打開一段；人從哪裡按的，就留在那裡"""
        self._folded ^= {section}
        self._write(self.chosen())

    # --- 在列上改 ---

    def edit_cell(self, part_id: str, cell: Cell):
        """打開一格來改；那一列不在時不做"""
        self.reveal(part_id)
        if self.voice(part_id) is not None and not self._is_busy():
            self.editing = cell
            self.setFocus()
            self.editItem(self.currentItem())

    def edit_next(self, step: int):
        """收好這一格之後，接著改下一個（step 是 1）或上一個（-1）聲部的同一格；沒有了就不改"""
        parts = [voice.part_id for voice in self._piece.voices]
        place = parts.index(self.chosen()) + step if self.chosen() in parts else -1
        self._next = (parts[place], self.editing) if 0 <= place < len(parts) else None

    def hand_over(self, part_id: str, words: str):
        """改好了一格，交出去；名稱空著的當成沒改"""
        if self.editing is Cell.PEOPLE:
            self.counted.emit(part_id, words)
        elif words.strip():
            self.renamed.emit(part_id, words.strip())

    def _catch_up(self):
        """改到一半時背後換過內容的，現在換上，看譜那邊跟著：有人要帶到哪一列就到那裡；沒有時留在人點的那一列，
        它不在了才到接著的一列"""
        if self._waiting is None and not self._called:
            return
        before = self.chosen()
        wanted = (self._called, before, self._waiting)
        chosen = next((key for key in wanted if key == SCORE or self.row_there(key) is not None), SCORE)
        self._write(chosen)
        self.reveal(chosen)  # 改了名稱可能移到別的地方去了
        if chosen != before:
            self.picked.emit(chosen)

    def _is_editing(self) -> bool:
        """有一格正在改"""
        return self.state() == self.State.EditingState

    def closeEditor(self, editor: QWidget, hint: QAbstractItemDelegate.EndEditHint):
        """一格收起來了，等欄位真的收好再接著做；Qt 換到別列時也直接叫這個，不經過 RowPainter 的 closeEditor"""
        super().closeEditor(editor, hint)
        QTimer.singleShot(0, self, self._close_edit)

    def _close_edit(self):
        """一格收起來了：背後換過內容的現在換上，要接著改的打開；一收好就去拖別列的，放下才換"""
        if self._is_busy():
            return
        self._catch_up()
        if self._next is not None:
            (part_id, cell), self._next = self._next, None
            if self.voice(part_id) is not None:
                self.pick(self._row_of(part_id)) if self._row_of(part_id) >= 0 else None
                self.edit_cell(part_id, cell)

    # --- 滑鼠 ---

    def mousePressEvent(self, event):
        """按標題與垃圾桶不換選到的列"""
        pressed = self._remember_press(event)
        self._asked = self._last if event.button() == Qt.RightButton else None
        if pressed and (pressed.zone == "trash" or self.line(self._row_at(pressed.place)).heading):
            self.setFocus(Qt.MouseFocusReason)
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        """按著移動就是拖；其他時候游標看得出哪裡按得到"""
        if event.buttons() & Qt.LeftButton:
            pressed = self._pressed
            if pressed and not self._carried and pressed.zone != "trash" and self.voice(pressed.key):
                far = (event.position() - pressed.place).manhattanLength() >= QApplication.startDragDistance()
                if far and self._is_at(pressed.key, pressed.place):
                    self._pick_up(pressed.key)
                    self.viewport().setCursor(Qt.ClosedHandCursor)
                    self._scroller.start()
            if self._carried:
                self._pointer = event.position()
                self._aim()
            return
        super().mouseMoveEvent(event)
        self._point_at(event.position())

    def mouseReleaseEvent(self, event):
        """放下拖著的；沒有在拖的照清單（click）"""
        if self._carried:
            self._pressed = None
            self._put_down()
            self._point_at(event.position())
            return
        self._clicking = self._pressed
        super().mouseReleaseEvent(event)

    def click(self, row: int, place: QPointF):
        """點了一列：標題是收合，垃圾桶是刪掉；剛選起來的只是看譜，本來就選到的再點名稱或人數才是改"""
        line, zone, pressed = self.line(row), self._zone_at(row, place), self._clicking
        if line.heading:
            self._toggle(line.data.section)
        elif pressed.zone == "trash":
            if zone == "trash":
                self.removing.emit(line.key)
        elif pressed.was_chosen and zone in ("name", "people"):
            self.edit_cell(line.key, Cell(zone))
        else:
            self.pick(row)

    def contextMenuEvent(self, event: QContextMenuEvent):
        """右鍵或鍵盤的選單鍵；鍵盤的開在那一列底下。Windows 放開右鍵才開，那裡已經不是按的那一列時不開"""
        is_keyboard = event.reason() == QContextMenuEvent.Keyboard
        asked, self._asked = self._asked, None
        row = self.currentRow() if is_keyboard else self._row_at(QPointF(self.viewport().mapFromGlobal(event.globalPos())))
        if row < 0 or self.row_there(self.line(row).key) is None:
            return
        if not self.is_meant() if is_keyboard else asked not in (None, self.line(row).key):
            return
        self.setCurrentRow(row)
        place = self.visualItemRect(self.item(row)).bottomLeft() + QPoint(look.PAD + look.BADGE_ROOM, 0) if is_keyboard else (
            self.viewport().mapFromGlobal(event.globalPos())
        )
        self.menu_wanted.emit(self.line(row).key, self.viewport().mapTo(self, place))

    def mouseDoubleClickEvent(self, event):
        """連按兩下等於再按一下；中間換成別列的不算，垃圾桶也不算"""
        place = event.position()
        if self._is_at(self._last, place) and self._zone_at(self._row_at(place), place) != "trash":
            self.mousePressEvent(event)

    def _zone_at(self, row: int, place: QPointF) -> str:
        """點在這一列的哪一塊：name、trash、people，合併譜只有 trash；其他地方，與總譜、標題是空字串"""
        there = self.row_there(self.line(row).key)
        if there is not None and there.is_combined:
            is_trash = self._painter.combined_trash(there, self.box(self.visualItemRect(self.item(row)))).contains(place)
            return "trash" if is_trash else ""
        if there is None:
            return ""
        zones = self._painter.zones(self.box(self.visualItemRect(self.item(row))))
        return next((name for name, zone in zones._asdict().items() if zone.contains(place)), "")

    def _promise(self, row: int, zone: str) -> Any:
        """垃圾桶刪的是這時看到的這一份：按著的時候補上了、換過了就不刪"""
        voice = self.line(row).data
        return (voice.name, voice.md5, voice.has_score) if zone == "trash" else None

    def _point_at(self, place: QPointF):
        """游標的樣子：欄位上是打字的，按得下去的是手指"""
        row, shape = self._row_at(place), Qt.ArrowCursor
        if row >= 0:
            zone = self._zone_at(row, place)
            if self.line(row).heading or zone == "trash":
                shape = Qt.PointingHandCursor
            elif zone and self.line(row).key == self.chosen():
                shape = Qt.IBeamCursor
        self.viewport().setCursor(shape)

    # --- 鍵盤 ---

    def keyPressEvent(self, event):
        """F2 改名稱、Delete 刪掉、左右收合、按著 Alt 上下換位置；拿著的時候只認上下與 Esc（放回原處）"""
        row, key = self.currentRow(), event.key()
        voice, is_moving = self.voice(self.current_key()), event.modifiers() & Qt.AltModifier and key in (Qt.Key_Up, Qt.Key_Down)
        there = self.row_there(self.current_key())
        if there and not self._carried and (is_moving or key in (Qt.Key_F2, Qt.Key_Delete, Qt.Key_Backspace)):
            self._is_refused = event.isAutoRepeat() and self._is_refused or not self.is_meant()
            if self._is_refused:
                return
        if self._carried and key == Qt.Key_Escape:
            self._drop_carried()
        elif voice and is_moving:
            if not self._carried:
                self._pick_up(voice.part_id)
            self._step(1 if key == Qt.Key_Down else -1)
            self.scrollToItem(self.item(self._gaps[self._gap].row))
            self.viewport().update()
        elif self._carried:
            return
        elif voice and key == Qt.Key_F2:
            self.edit_cell(voice.part_id, Cell.NAME)
        elif there and key in (Qt.Key_Delete, Qt.Key_Backspace):
            if not event.isAutoRepeat():  # 按著不放只刪一個
                self.removing.emit(there.part_id)
        elif voice and key == Qt.Key_Left:
            self._toggle(voice.section)
        elif row >= 0 and self.line(row).heading and key == Qt.Key_Right:
            self._unfold(row)
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        """放開 Alt：放下拿起來的"""
        if self._carried and event.key() == Qt.Key_Alt:
            self._put_down()
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        """焦點走了，拿起來的放回原處"""
        super().focusOutEvent(event)
        self._drop_carried()

    def press(self, row: int):
        """按 Enter：收起來的標題打開"""
        if self.line(row).heading:
            self._unfold(row)
        else:
            super().press(row)

    def _unfold(self, row: int):
        """打開收起來的一段，走到它的第一個聲部"""
        heading = self.line(row).data
        self._toggle(heading.section)
        self.setCurrentRow(self._row_of(heading.first))

    # --- 拿起來、放下 ---

    def nudge(self, part_id: str, step: int):
        """往上（-1）或往下（1）移一格，跟按一下 Alt 加上下鍵一樣；在收起來的那一組裡就打開"""
        self.reveal(part_id)
        self._pick_up(part_id)
        self._step(step)
        self._put_down()

    def _pick_up(self, part_id: str):
        """拿起清單上的一個聲部：列出放得下的地方，一開始在原處"""
        self._next = None
        row = self._row_of(part_id)
        section = self.line(row).data.section
        self._carried, self._gaps = part_id, [gap for gap in self._all_gaps() if may_go_to(section, gap.section)]
        # 它自己底下，與上一列底下：上一列是同一組的聲部，或這一段的標題
        self._homes = {place for place, gap in enumerate(self._gaps) if gap.row in (row - 1, row)}
        self._gap = next(place for place in self._homes if self._gaps[place].row == row)

    def _step(self, step: int):
        """鍵盤移一格：放下去等於沒有動的只停在原處那一個"""
        place = self._gap + step
        while place in self._homes and self._gaps[place].follows != self._carried:
            place += step
        if 0 <= place < len(self._gaps):
            self._gap = place

    def _is_away(self) -> bool:
        """滑鼠拖到清單外面了：這時放開是不移"""
        return self._scroller.isActive() and not QRectF(self.viewport().rect()).contains(self._pointer)

    def _all_gaps(self) -> List[Gap]:
        """每一處放得下的：每個標題底下、每個聲部底下；收起來的一段放在它的最後

        照清單上看得到的算，不照 _piece：名稱剛打好就去拖別列時，_piece 已經是新的，清單要等放下才重寫。
        """
        gaps, last = [], ""
        for row in range(self.count()):
            line = self.line(row)
            if line.heading:
                gaps.append(Gap(line.data.last if line.data.is_folded else last, line.data.section, row))
                last = line.data.last
            elif line.key != SCORE:
                gaps.append(Gap(line.key, line.data.section, row))
        return gaps

    def _aim(self):
        """拖著的放在離滑鼠最近的那一處"""
        def away(place: int) -> float:
            """這一處的線離滑鼠多遠"""
            return abs(self._line_of(self._gaps[place]) - self._pointer.y())
        self._gap = min(range(len(self._gaps)), key=away)
        self.viewport().update()

    def _line_of(self, gap: Gap) -> float:
        """一處的線畫在哪個高度"""
        return self.visualItemRect(self.item(gap.row)).bottom() + 0.5

    def _scroll(self):
        """拖到上下緣時自己捲"""
        height, y = self.viewport().height(), self._pointer.y()
        step = -_SCROLL_STEP if y < _SCROLL_EDGE else _SCROLL_STEP if y > height - _SCROLL_EDGE else 0
        if step:
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() + step)
            self._aim()

    def _put_down(self):
        """放在現在那一處；就是原處、或拖到清單外面時沒有事（換聲部組是全社團共用的，不能不小心）"""
        part_id, gap, is_home = self._carried, self._gaps[self._gap], self._gap in self._homes or self._is_away()
        self._drop_carried()
        if not is_home and self.voice(part_id) is not None:
            self.moved.emit(part_id, gap.follows, gap.section)

    def _let_go(self):
        """不拿了"""
        self._carried, self._gaps = "", []
        self._scroller.stop()
        self.viewport().setCursor(Qt.ArrowCursor)
        self.viewport().update()

    def _drop_carried(self):
        """不拿了；背後換過內容的現在換上"""
        self._let_go()
        if not self._is_editing():
            self._catch_up()

    def paintEvent(self, event):
        """每一列；拿著聲部時畫出會放在哪裡"""
        super().paintEvent(event)
        if self._carried and self._gap not in self._homes and not self._is_away():
            y = self._line_of(self._gaps[self._gap])
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor(look.colors().accent_text), look.FOCUS_WIDTH, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(look.PAD + 1, y), QPointF(self.width() - look.PAD - 1, y))
            painter.end()
