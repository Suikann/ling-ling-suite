# -*- coding: utf-8 -*-
"""
切譜那一頁：左邊是樂器表與每個聲部分到哪幾頁，右邊是合併譜的每一頁（cut_sheet.py）

點頁切開、接回；名稱照樂器表往下帶，順序不同時點左邊的聲部，或點右邊的名稱選，後面接著它帶。這份裡沒有的聲部標一下就不再帶到。
切法改了什麼只在這裡，按「切好」才交出去；離開時記下改到哪裡（CatalogCore.cuts），回來接著改，「取消」才不要。Ctrl+Z 在這裡是
復原切法的上一下。

使用範例：
    page = CutPage(core, drawer)
    page.accepted.connect(take_cut)          # CutDraft
    page.cancelled.connect(go_back)
    page.open(part_id, title, name)
"""
from dataclasses import replace
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple, Union

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QContextMenuEvent, QFont
from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QWidget

from core.catalog_cuts import CutDraft, CutVoice
from core.constants import CompressionProblem
from core.cutting import SCORE_VOICE, Cutting, Segment
from core.locale import Phrase, phrase, t, written
from core.voice_edits import NotThere
from core.voice_names import same_voice
from services.catalog_core import CatalogCore
from services.page_drawer import Answer, Job, Opened, OpenJob, PageDrawer, Stopped
from ui.app import look
from ui.app.cut_sheet import CardLabel, CutSheet
from ui.app.parts import (
    EmptyPlace, Field, PushButton, ShortText, Switch, Text, Words, band, beside, column, open_menu, panel, row, suggest_voices,
)
from ui.app.rows import Drawn, DrawnList, Line, Press, RowPainter, RowState, badge, width_of

# 停手幾毫秒才記下改到哪裡：一直點時不必每一下都寫檔
_KEEP_AFTER = 400


class _Voice(NamedTuple):
    """左邊的一列

    Attributes:
        voice: 哪個聲部；總譜的序號是 0
        pages: 分到哪幾頁；沒有的是空的
        is_absent: 標了這份裡沒有，不帶到它
        is_replacing: 收下會換掉它現在的譜，不是這一份切出來的
        is_scored: 沒有帶到它，是因為本來就有別處來的譜，不是人標的
        is_left: 切好之後換過譜，收下時留著，分到的頁不放進去
    """
    voice: CutVoice
    pages: Tuple[int, ...]
    is_absent: bool
    is_replacing: bool = False
    is_scored: bool = False
    is_left: bool = False

    @property
    def range(self) -> str:
        """「3–4」；中間丟掉的不另外寫"""
        if len(self.pages) < 2:
            return "".join(str(page + 1) for page in self.pages)
        return t("cut.range", first=self.pages[0] + 1, last=self.pages[-1] + 1)

    @property
    def result(self) -> str:
        """收下之後它的譜：「3–4」，會換掉現在的寫「換成 3–4」，之後換過、不放進去的寫「留著現在的譜」；沒有分到的是空字串；不帶到的
        寫原因，「已有譜」或人標的「這份裡沒有」"""
        if self.is_absent:
            return t("cut.has_score" if self.is_scored else "cut.absent")
        if self.is_left:
            return t("cut.left_alone")
        return t("cut.replacing", pages=self.range) if self.is_replacing else self.range


class _VoicePainter(RowPainter):
    """樂器表的一列：序號、名稱，右邊是分到的頁；滑過時換成「這份裡沒有」"""

    radius = look.CONTROL_RADIUS

    def height(self, _data) -> int:
        """跟平常的樂器表一樣高"""
        return look.VOICE_ROW

    def texts(self, data: _Voice, box: QRectF, state: RowState) -> List[Drawn]:
        """序號、名稱、右邊的字"""
        middle, is_score = box.center().y(), not data.voice.number
        right = self._right(data, box, state)
        left = box.left() + look.INSET - 2 + look.BADGE_ROOM
        color = "on_selected" if state.chosen else "text" if data.pages and not data.is_left else "muted"
        name = QRectF(left, box.top(), (right.box.left() if right else box.right() - look.INSET) - look.GAP - left, box.height())
        return [
            badge(t("library.score.badge") if is_score else str(data.voice.number), box.left() + look.INSET - 2, middle),
            Drawn(written(name_of(data.voice)), name, color, weight=QFont.Medium, short=True), *([right] if right else []),
        ]

    def _right(self, data: _Voice, box: QRectF, state: RowState) -> Optional[Drawn]:
        """右邊：分到的頁、不帶到的原因，或滑過時的按鈕"""
        if state.lit and data.voice.number:
            words = t("cut.mark_present" if data.is_absent else "cut.mark_absent")
            across, tall = width_of(words, self.font(), look.CAPTION_SIZE) + 2 * look.PILL_PAD, look.INLINE_FIELD_HEIGHT
            place = QRectF(box.right() - look.INSET - across, box.center().y() - tall / 2, across, tall)
            return Drawn(
                words, place, "text", look.CAPTION_SIZE, align=Qt.AlignHCenter, ground="button", radius=look.INLINE_FIELD_RADIUS,
            )
        words = data.result
        if not words:
            return None
        across = width_of(words, self.font(), look.CAPTION_SIZE) + 1
        place = QRectF(box.right() - look.INSET - across, box.top(), across, box.height())
        return Drawn(words, place, "warn" if data.is_replacing else "muted", look.CAPTION_SIZE)


class _Voices(DrawnList):
    """左邊的樂器表；選到的是正在切的那一份的聲部"""

    marked = Signal(str)  # 標成這份裡沒有，或拿掉記號
    vanished = Signal()   # 鍵盤走到的那個聲部在別處刪掉了，沒有做

    def __init__(self):
        """按 Enter 或空白鍵把正在切的那一份給它"""
        super().__init__(phrase("library.sheet"), _VoicePainter)
        self._clicking: Optional[Press] = None  # 正在放開的這一下，是從哪裡按的
        self._is_astray = False                 # 鍵盤走到的那個聲部不在了，還沒說過

    def fill(self, lines: Sequence[Line], chosen: Any = None):
        """換上每一列；鍵盤走到的那個聲部不在了時記著，接著按的不能算到別的聲部"""
        before = self.current_key()
        super().fill(lines, chosen)
        self._is_astray = before is not None and self.hasFocus() and (self._is_astray or self.current_key() != before)

    def _zone_at(self, row: int, place: QPointF) -> str:
        """點在這一列的按鈕上時是 mark；其他地方是空字串"""
        data: _Voice = self.line(row).data
        if not data.voice.number:
            return ""
        box = self.box(self.visualItemRect(self.item(row)))
        return "mark" if self._painter.texts(data, box, RowState(lit=True))[-1].box.contains(place) else ""

    def mouseReleaseEvent(self, event):
        """記住是從哪裡按的，click 用"""
        self._clicking = self._pressed
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        """連按兩下的第二下在按鈕上時不算：剛標好的又拿掉，看起來像沒有反應"""
        row = self._row_at(event.position())
        if row >= 0 and self._zone_at(row, event.position()) != "mark":
            super().mouseDoubleClickEvent(event)

    def click(self, row: int, place: QPointF):
        """點右邊的按鈕是標記，要在按鈕上按下也在按鈕上放開；點別的地方是把正在切的那一份給它"""
        zone = self._zone_at(row, place)
        if self._clicking.zone == "mark" and zone == "mark":
            self.marked.emit(self.line(row).key)
        elif not self._clicking.zone and not zone:
            self.pick(row)

    def keyPressEvent(self, event):
        """Delete 標成這份裡沒有，再按一次拿掉；走到的那個聲部剛在別處刪掉時，這一下不算，說一聲"""
        marks = event.key() in (Qt.Key_Delete, Qt.Key_Backspace)
        if marks or event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            is_astray, self._is_astray = self._is_astray, False
            if is_astray:
                self.vanished.emit()
                return
        if not marks:
            self._is_astray = False
            super().keyPressEvent(event)
        elif self.currentItem() and not event.isAutoRepeat() and self.line(self.currentRow()).data.voice.number:
            self.marked.emit(self.current_key())

    def contextMenuEvent(self, event: QContextMenuEvent):
        """右鍵與選單鍵：標記"""
        is_keyboard = event.reason() == QContextMenuEvent.Keyboard
        at = self.viewport().mapFromGlobal(event.globalPos())
        item = self.currentItem() if is_keyboard else self.itemAt(at)
        if item is None or not self.line(self.row(item)).data.voice.number:
            return
        data: _Voice = self.line(self.row(item)).data
        place = self.visualItemRect(item).bottomLeft() + QPoint(look.PAD + look.BADGE_ROOM, 0) if is_keyboard else at
        open_menu(self.viewport(), place, [
            (phrase("cut.mark_present" if data.is_absent else "cut.mark_absent"), lambda: self.marked.emit(data.voice.part_id)),
        ])


def name_of(voice: CutVoice) -> Words:
    """聲部叫什麼；總譜寫「總譜」"""
    return voice.name if voice.number else phrase("library.score")


class CutPage(QWidget):
    """切譜"""

    accepted = Signal(object)   # 按了「切好」：CutDraft
    cancelled = Signal(object)  # 按了「取消」：丟掉的切法（CutDraft），沒有改過時是 None
    vanished = Signal()         # 要切的已經不在了
    told = Signal(object)       # 要在下方說的一句
    changed = Signal()          # 改了切法：可不可以復原可能不一樣了
    _answered = Signal(object, object)  # 畫譜的行程打開了；在它的執行緒通知，經這裡回到主執行緒

    def __init__(self, core: CatalogCore, drawer: PageDrawer):
        """
        Args:
            core: 譜庫核心
            drawer: 畫譜的行程
        """
        super().__init__()
        self._core, self._drawer = core, drawer
        self._part_id, self._path = "", ""
        self._name: Words = ""
        self.title = ""                                 # 切的是哪一首
        self._draft: Optional[CutDraft] = None
        self._first: Optional[CutDraft] = None          # 打開時的樣子：沒有改就不必記
        self._was_started = self._is_kept = False       # 打開時就是改到一半的；這次記下過
        self._is_busy, self._replaced = False, 0        # 收下會換掉幾份別處來的譜
        self._left = 0                                  # 分到了頁，收下時留著換過的譜的有幾份
        self._voices: List[CutVoice] = []
        self._current = 0                               # 正在切的那一份的第一頁
        self._past: List[Tuple[CutDraft, int]] = []     # 復原用：改之前的切法，與那時正在切的
        self._later: List[Tuple[CutDraft, int]] = []
        self._title, self._source = ShortText("", "title"), Text("", "muted")
        self._whole = Switch(phrase("cut.whole"), self._show_whole)
        self._cancel = PushButton(phrase("cut.cancel"), self._give_up)
        self._accept = PushButton(phrase("cut.accept", count=0), self._take, "main")
        self._accept.pressed.connect(self._remember_pressed)
        self._pressed_on = ""                           # 按下「切好」時上面寫什麼
        self.sheet = CutSheet(drawer)
        self.sheet.toggled.connect(self._toggle)
        self.sheet.dropped.connect(lambda page: self._change(self._draft.cutting.with_dropped(page), held=page))
        self.sheet.naming.connect(self._open_names)
        self.sheet.walked.connect(self._walk)
        self.voices = _Voices()
        self.voices.picked.connect(lambda part_id: self._choose(self._current, part_id))
        self.voices.marked.connect(self._mark)
        self.voices.vanished.connect(lambda: self.told.emit(phrase("library.voice.gone")))
        self._adder = Field(phrase("cut.add"), lambda _words: None, phrase("library.voice.add"))
        self._adder.returnPressed.connect(self._add)
        suggest_voices(self._adder, lambda: core.view.voice_names, lambda name: core.view.book.ways_of(name))
        self._reason = EmptyPlace()
        self._keeping = QTimer(self)
        self._keeping.setSingleShot(True)
        self._keeping.setInterval(_KEEP_AFTER)
        self._keeping.timeout.connect(self.keep)
        self._answered.connect(self._opened)
        self._arrange()

    # --- 打開與離開 ---

    def open(self, part_id: str, title: str, name: Words):
        """打開一份來切；頁數問到了才看得到每一頁

        Args:
            part_id: 樂器表選到的那一列
            title: 曲名
            name: 切的是哪一份：合併譜，或哪個聲部的譜
        """
        self._part_id, self._path = part_id, self._core.cuts.source_path(part_id)
        self._draft = self._first = None
        self._was_started, self._is_kept = self._core.cuts.is_started(part_id), False
        self._past, self._later, self._name = [], [], name
        self.title = title
        self._title.set_words(title)
        self._source.set_words(name)
        self._whole.setChecked(False)
        self._adder.setText("")
        self._body.setCurrentWidget(self.sheet)
        self.sheet.show_score("", ())
        self.sheet.show_whole(False)
        self.voices.fill([])
        self.set_busy(False)
        self._drawer.want(self, [OpenJob(self._path)], self._answered.emit)

    def _opened(self, job: Job, answer: Answer):
        """打開了：放上切法，停在選到的那個聲部；打不開時寫原因"""
        if job.path != self._path or self._draft is not None:
            return
        if not isinstance(answer, Opened):
            self._reason.write(phrase("cut.unreadable", name=self._name), self._why(answer))
            self._body.setCurrentWidget(self._reason)
            return
        try:
            self._draft = self._first = self._core.cuts.open(self._part_id, len(answer.sizes))
            self._voices = self._core.cuts.voices(self._draft)
        except NotThere:
            self.vanished.emit()
            return
        self._source.set_words(phrase("cut.source", name=self._name, count=len(answer.sizes)))
        self.sheet.show_score(self._path, answer.sizes)
        segments = self._segments()
        self._current = next((each.start for each in segments if each.voice == self._part_id), segments[0].start)
        self._write()
        self.sheet.go_to(self._current)
        self.sheet.setFocus()
        self.changed.emit()

    @staticmethod
    def _why(answer: Union[Stopped, Any]) -> Words:
        """打不開的原因"""
        if isinstance(answer, Stopped):
            return beside(phrase("score.stopped"), answer.detail)
        if answer.problem is CompressionProblem.ENCRYPTED:
            return phrase("score.encrypted")
        return beside(phrase("score.damaged"), answer.detail)

    def voices_there(self) -> List[CutVoice]:
        """左邊的樂器表，連同切譜時新增的"""
        return list(self._voices)

    def keep(self):
        """記下改到哪裡；跟打開時一樣就不必記"""
        self._keeping.stop()
        if self._draft is None:
            return
        if self._draft != self._first or self._was_started:
            self._core.cuts.keep(self._draft)
            self._is_kept = True
        elif self._is_kept:
            self._core.cuts.drop(self._draft)
            self._is_kept = False

    def leave(self):
        """離開這一頁：記下改到哪裡，不再畫；正在收下的已經記過，收下了的不必再記"""
        if self._is_busy:
            self._keeping.stop()
        else:
            self.keep()
        self._draft, self._path = None, ""
        self._drawer.want(self, (), self._answered.emit)
        self.sheet.show_score("", ())

    def refresh(self):
        """譜庫改了：樂器表跟著換，每一份還是人看過的名稱；要切的已經不在了就說一聲"""
        if self._draft is None or self._is_busy:
            return
        draft = self._core.cuts.current(self._draft)
        if draft is None:
            self.vanished.emit()
            return
        if self._draft == self._first:
            self._first = draft  # 是別處改的，不是人改的
        self._draft, self._voices = draft, self._core.cuts.voices(draft)
        self._write()

    def set_busy(self, busy: bool):
        """正在切：每一樣都先按不下去"""
        self._is_busy = busy
        for each in (self.sheet, self.voices, self._adder, self._whole, self._cancel):
            each.setEnabled(not busy)
        self._write_accept()

    # --- 改切法 ---

    def _ids(self) -> List[str]:
        """樂器表的聲部，依順序"""
        return [voice.part_id for voice in self._voices]

    def _segments(self) -> Tuple[Segment, ...]:
        """現在切成的每一份"""
        return self._draft.cutting.segments(self._ids())

    def _change(self, cutting: Cutting, current: Optional[int] = None, held: int = -1, added: Optional[tuple] = None):
        """改切法，記下可以復原的

        Args:
            cutting: 改成這樣
            current: 之後正在切的是哪一份；不變時為 None
            held: 哪一頁留在畫面上原本的地方
            added: 切譜時新增的聲部；不變時為 None
        """
        if self._draft is None or self._is_busy:
            return  # 選單開著的時候，要切的在別處沒了
        self._past.append((self._draft, self._current))
        self._later.clear()
        self._draft = replace(
            self._draft, cutting=cutting, added=self._draft.added if added is None else added, voices=tuple(self._ids()),
        )
        self._current = self._current if current is None else current
        self._write(held)
        self._keeping.start()
        self.changed.emit()

    def _toggle(self, page: int):
        """從這一頁切開或接回；接著要選聲部的就是它"""
        if self._draft is None:
            return
        cutting = self._draft.cutting.toggled(page)
        self._change(cutting, max(start for start in cutting.starts if start <= page), page)

    def _choose(self, start: int, voice: str):
        """指定一份是哪個聲部，後面接著它帶；選單開著時那個聲部在別處刪掉了，說一聲、不做"""
        if self._draft is None:
            return
        if voice in ("", SCORE_VOICE, *self._ids()):
            self._change(self._draft.cutting.with_voice(start, voice), start)
        else:
            self.told.emit(phrase("library.voice.gone"))

    def _mark(self, voice: str):
        """標成這份裡沒有這個聲部，或拿掉記號"""
        if self._draft is not None:
            self._change(self._draft.cutting.with_absent(voice))

    def _walk(self, page: int):
        """用鍵盤走到哪一份，左邊選聲部、新增聲部改的就是哪一份"""
        if self._draft is None:
            return
        start = max(start for start in self._draft.cutting.starts if start <= page)
        if start != self._current:
            self._current = start
            self._write()

    def _add(self):
        """新增一個聲部，正在切的那一份就是它；樂器表已經有的不重複加"""
        name = self._adder.text().strip()
        if not name or self._draft is None:
            return
        self._adder.setText("")
        self._adder.completer().popup().hide()
        full = self._core.view.book.full  # 樂器表寫的是全名或英文，打的是哪一種寫法都要認得
        known = next((voice.part_id for voice in self._voices if same_voice(full(voice.name), full(name))), "")
        if known:
            self._choose(self._current, known)
            return
        here = next(each for each in self._segments() if each.start == self._current)
        above = [each.voice for each in self._segments() if each.start < here.start and each.voice in self._ids()]
        beside_it = above[-1] if above else self._ids()[-1] if self._voices else ""
        try:
            draft = self._core.cuts.with_new_voice(self._draft, name, beside_it)
            self._voices = self._core.cuts.voices(draft)
        except NotThere:  # 剛在別處沒了，還沒收到通知
            self.vanished.emit()
            return
        self._change(self._draft.cutting.with_voice(self._current, draft.added[-1].part_id), added=draft.added)

    # --- 復原 ---

    @property
    def can_undo(self) -> bool:
        """這一頁改過切法"""
        return bool(self._past) and not self._is_busy

    def undo(self) -> bool:
        """改回切法的上一下，回傳有沒有"""
        return self._travel(self._past, self._later)

    def redo(self) -> bool:
        """把剛剛復原的再做一次，回傳有沒有"""
        return self._travel(self._later, self._past)

    def _travel(self, steps: list, others: list) -> bool:
        """從一邊拿出一步，現在的放進另一邊"""
        if not steps or self._is_busy:
            return False
        draft, current = steps.pop()
        draft = self._core.cuts.current(draft)  # 那之後別處可能改了樂器表
        if draft is None:
            self.vanished.emit()
            return True
        others.append((self._draft, self._current))
        self._draft, self._current, self._voices = draft, current, self._core.cuts.voices(draft)
        self._write()
        self._keeping.start()
        self.changed.emit()
        return True

    # --- 收下 ---

    def _give_up(self):
        """「取消」：切法改回打開這一頁之前收下的樣子；丟掉的交出去，人按了「復原」還拿得回來"""
        self._keeping.stop()
        draft, self._draft = self._draft, None
        if draft is not None:
            self._core.cuts.drop(draft)
            if not draft.added and self._is_untouched(draft):
                draft = None
        self.cancelled.emit(draft)

    def _is_untouched(self, draft: CutDraft) -> bool:
        """再打開一次就是這個樣子，沒有東西好拿回來"""
        try:
            return self._core.cuts.open(draft.part_id, draft.cutting.page_count).cutting == draft.cutting
        except NotThere:
            return True

    def _remember_pressed(self):
        """按下「切好」了；放開之前別處改了樂器表，上面寫的份數可能就不一樣"""
        self._pressed_on = self._accept.text()

    def _take(self):
        """「切好」：還有沒選聲部的，捲過去說一聲，不收下；按下與放開之間寫的換了就不做"""
        if self._pressed_on != self._accept.text() or self._draft is None:
            return
        nameless = self._draft.cutting.nameless(self._ids())
        if nameless is not None:
            self._current = nameless.start
            self._write()
            self.sheet.go_to(nameless.start)
            self.told.emit(phrase("cut.nameless", page=nameless.start + 1))
            return
        self.keep()
        self.accepted.emit(self._draft)

    # --- 畫面 ---

    def _write(self, held: int = -1):
        """照現在的切法重寫兩邊

        Args:
            held: 哪一頁留在畫面上原本的地方；不必時是 -1
        """
        segments, voices = self._segments(), {voice.part_id: voice for voice in self._voices}
        if all(each.start != self._current for each in segments):
            self._current = max(each.start for each in segments if each.start <= self._current)
        self.sheet.show_segments(segments, {each.start: self._label(each, voices) for each in segments}, self._current, held)
        given, cutting = {each.voice: each.pages for each in segments if each.voice}, self._draft.cutting
        replaced, left = (each(self._draft, self._ids()) for each in (self._core.cuts.replaced, self._core.cuts.left_alone))
        listed = [
            _Voice(
                voice, given.get(voice.part_id, ()), voice.part_id in cutting.absent, voice.part_id in replaced,
                voice.has_score and voice.part_id in cutting.scored, voice.part_id in left,
            ) for voice in self._voices
        ]
        if SCORE_VOICE in given:  # 總譜多半另有一份：切給它的才列出來
            listed.insert(0, _Voice(
                CutVoice(SCORE_VOICE, 0, ""), given[SCORE_VOICE], False, SCORE_VOICE in replaced, is_left=SCORE_VOICE in left,
            ))
        chosen = next((each.voice for each in segments if each.start == self._current and each.voice), None)
        self.voices.fill([Line(each.voice.part_id, each, lambda each=each: self._spoken(each)) for each in listed], chosen)
        self._replaced, self._left = len(replaced), len(left)
        self._write_accept()

    @staticmethod
    def _spoken(voice: _Voice) -> str:
        """給螢幕閱讀器的：名稱與分到的頁，或不帶到的原因"""
        return str(written(beside(name_of(voice.voice), voice.result)))

    @staticmethod
    def _label(segment: Segment, voices: Dict[str, CutVoice]) -> CardLabel:
        """一張卡片左邊寫什麼"""
        if segment.voice == SCORE_VOICE:
            return CardLabel(phrase("library.score.badge"), phrase("library.score"), "text")
        if segment.voice:
            return CardLabel(str(voices[segment.voice].number), voices[segment.voice].name, "text")
        if segment.is_unwanted:
            return CardLabel("–", phrase("cut.unwanted"), "muted")
        return CardLabel("–", phrase("cut.choose"), "warn")

    def _write_accept(self):
        """「切好 18 份」，留著換過的譜的不算，會換掉別處來的譜時寫出幾份；一份都沒有、正在切時按不下去"""
        count = len(self._draft.cutting.kept(self._ids())) - self._left if self._draft else 0
        words = phrase("cut.accept", count=count)
        if self._replaced and count:
            words = phrase("cut.accept.replacing", count=count, replaced=self._replaced)
        self._accept.set_words(phrase("cut.accepting") if self._is_busy else words)
        self._accept.setEnabled(bool(count) and not self._is_busy)

    def _open_names(self, start: int, place: QPoint):
        """一份是哪個聲部的選單：用過的後面寫在第幾頁；最下面是不要"""
        taken = {each.voice: each.start for each in self._segments() if each.voice}

        def entry(voice: str, name: Words):
            """選單的一項"""
            is_taken = voice in taken and taken[voice] != start
            words = phrase("cut.taken", name=name, page=taken[voice] + 1) if is_taken else name
            return words, lambda: self._choose(start, voice)
        if start != self._current:
            self._current = start
            self._write()
        open_menu(self.sheet.viewport(), place, [
            entry(SCORE_VOICE, phrase("library.score")), *(entry(voice.part_id, voice.name) for voice in self._voices),
            None, (phrase("cut.unwanted"), lambda: self._choose(start, "")),
        ])

    def _show_whole(self, is_whole: bool):
        """「看整頁」"""
        self.sheet.show_whole(is_whole)

    def _arrange(self):
        """上面一排，底下左邊是樂器表、右邊是每一頁"""
        self._body = QStackedWidget()
        self._body.addWidget(self.sheet)
        self._body.addWidget(self._reason)
        adder = row(self._adder, margin=look.PAD)
        adder.setContentsMargins(look.PAD, look.GAP, look.PAD, look.PAD)
        inside = column()
        inside.setContentsMargins(0, look.ROW_GAP, 0, 0)
        inside.addWidget(self.voices, 1)
        inside.addLayout(adder)
        side = panel("side", inside)
        side.setFixedWidth(look.CUT_SIDE)
        below = QHBoxLayout()
        below.setContentsMargins(0, 0, 0, 0)
        below.setSpacing(0)
        below.addWidget(side)
        below.addWidget(self._body, 1)
        whole = column()
        whole.addWidget(band(self._title, self._source, None, self._whole, self._cancel, self._accept))
        whole.addLayout(below, 1)
        self.setLayout(whole)
