# -*- coding: utf-8 -*-
"""
這場人數的清單：一個聲部一列，譜上人數與這場人數並排；點一列就改這場人數

    - Enter、下鍵、Tab 收好再改下一個聲部，上鍵改上一個；選到一列時直接打字也是改
    - 清空或跟譜上一樣就回到沿用；0 是這場不用
    - 改過的粗體強調色，不用的整列變淡、寫「不用」
    - 缺譜的一定寫「缺」：名稱那一欄照最長的一個留寬，還是放不下時截短名稱、留著編號；剩不到幾個字時「缺」寫到名稱底下

使用範例：
    rows = StageRows()
    rows.show_voices([stage], chosen=None)
    rows.counted.connect(core.set_stage_headcount)     # 演出紀錄、分譜的編號，幾個人（None 是沿用樂譜的）
"""
from dataclasses import dataclass
from typing import Any, List, NamedTuple, Optional, Sequence

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QFont

from core.concert_view import StageView
from core.locale import phrase, t, written
from core.models import Headcount
from core.stage_headcounts import StageVoice, typed_stage_headcount
from core.voice_spelling import ending_of
from ui.app import look
from ui.app.edited_rows import EditedPainter, EditedRows, Understood
from ui.app.parts import Field, beside
from ui.app.rows import Drawn, DrawnList, Line, RowState, badge, pill, two_lines, width_of


class StageKey(NamedTuple):
    """清單的一列：哪一筆演出紀錄、哪個聲部（分譜的編號）；樂章的標題沒有聲部"""
    performance_id: str
    part_id: str = ""


class _Zones(NamedTuple):
    """一列的三欄"""
    name: QRectF
    written: QRectF
    stage: QRectF


@dataclass(frozen=True)
class _Heading:
    """一個樂章的標題；欄名那一列的 words 是空字串"""
    words: str


class _StagePainter(EditedPainter):
    """一個聲部、一個樂章的標題，或欄名"""

    marks_chosen = False
    pad = look.PAD - look.INSET  # 編號貼齊對齊線，底色往外多一點
    moves = {Qt.Key_Return: 1, Qt.Key_Enter: 1, Qt.Key_Down: 1, Qt.Key_Tab: 1, Qt.Key_Up: -1, Qt.Key_Backtab: -1}

    def height(self, data) -> int:
        """標題與欄名矮一點；「缺」寫在名稱底下的是兩行"""
        if isinstance(data, _Heading):
            return look.HEADING_ROW
        return look.TWO_LINE_ROW if data.missing and self.parent().is_below else look.STAGE_ROW

    def zones(self, box: QRectF) -> _Zones:
        """三欄在哪裡：兩欄數字緊跟在最長的名稱後面，不靠最右邊，才不會看錯行；放不下時名稱讓"""
        left, right = box.left() + look.INSET + look.MOVEMENT_INDENT - 2, box.right() - look.INSET
        numbers = look.WRITTEN_WIDTH + look.STAGE_GAP + look.STAGE_WIDTH
        name = QRectF(left, box.top(), min(self.parent().name_width(), right - numbers - look.GAP - left), box.height())
        counted = QRectF(name.right() + look.GAP, box.top(), look.WRITTEN_WIDTH, box.height())
        stage = QRectF(
            counted.right() + look.STAGE_GAP, box.center().y() - look.STAGE_FIELD_HEIGHT / 2, look.STAGE_WIDTH, look.STAGE_FIELD_HEIGHT,
        )
        return _Zones(name, counted, stage)

    def name_width(self, data: StageVoice) -> float:
        """名稱連同後面的「缺」整個寫出來要多寬"""
        return width_of(data.name, self.font(), weight=QFont.Medium) + 1 + (self.mark_room() if data.missing else 0)

    def mark_room(self) -> float:
        """名稱後面的「缺」要多寬，連同它前面空的"""
        return look.GAP + pill(t("library.lacking"), 0, 0, self.font()).box.width()

    def _name(self, data: StageVoice, box: QRectF, zone: QRectF) -> List[Drawn]:
        """名稱；缺譜的淡一點，後面或底下是「缺」

        Args:
            data: 哪個聲部
            box: 這一列
            zone: 名稱那一欄
        """
        name, marks = QRectF(zone), []
        if data.missing and self.parent().is_below:
            name, below = two_lines(zone.left(), zone.right(), box)
            below.setRight(zone.right() + 2 * look.GAP)  # 譜上人數寫在那一欄的中間，左邊還空著
            marks = [Drawn(t("library.lacking"), below, "warn", look.CAPTION_SIZE, QFont.DemiBold)]
        elif data.missing:
            right = min(zone.right(), zone.left() + self.name_width(data))
            name.setRight(right - self.mark_room())  # 放不下時名稱讓
            marks = [pill(t("library.lacking"), right, box.center().y(), self.font())]
        color = "muted" if data.is_unused or data.missing else "text"
        return [*marks, Drawn(data.name, name, color, weight=QFont.Medium, short=True, kept=ending_of(data.name))]

    def texts(self, data, box: QRectF, state: RowState) -> List[Drawn]:
        """編號、名稱、「缺」、譜上人數、這場人數"""
        zones = self.zones(box)
        if isinstance(data, _Heading):
            return self._heading(data, box, zones)
        stage = {"color": "accent_text", "weight": QFont.Bold} if data.is_changed and not data.is_unused else {
            "color": "muted" if data.is_unused else "text",
        }
        return [
            badge(str(data.number), box.left() + look.INSET, box.center().y()),
            *self._name(data, box, zones.name),
            Drawn(data.written.text(), zones.written, "muted", align=Qt.AlignHCenter),
            Drawn(self.cell_words(data), zones.stage, align=Qt.AlignHCenter, ground="field", radius=look.INLINE_FIELD_RADIUS, **stage),
        ]

    def _heading(self, data: _Heading, box: QRectF, zones: _Zones) -> List[Drawn]:
        """樂章的名稱，或三欄的欄名"""
        if data.words:
            whole = QRectF(box.left() + look.INSET, box.top(), box.width() - 2 * look.INSET, box.height())
            return [Drawn(data.words, whole, "muted", look.SMALL_SIZE, QFont.DemiBold, short=True)]
        names = (("concerts.column.voice", zones.name, Qt.AlignLeft), ("concerts.column.written", zones.written, Qt.AlignHCenter),
                 ("concerts.column.stage", zones.stage, Qt.AlignHCenter))
        texts = []
        for key, zone, align in names:
            place = QRectF(zone.left(), box.top(), zone.width(), box.height())
            if align == Qt.AlignHCenter:  # 欄名可以比數字那一格寬一點
                place.adjust(-look.STAGE_GAP / 2, 0, look.STAGE_GAP / 2, 0)
            texts.append(Drawn(t(key), place, "muted", look.CAPTION_SIZE, align=align))
        return texts

    def field(self) -> Field:
        """改這場人數的欄位"""
        editor = Field(phrase("concerts.column.stage"), lambda _words: None)
        editor.setAlignment(Qt.AlignHCenter)
        editor.setValidator(Understood(editor, typed_stage_headcount))
        return editor

    def cell_words(self, data: StageVoice) -> str:
        """這場人數：「3」「6-8」「不用」；沒有設也沒填的是空字串"""
        return t("concerts.unused") if data.is_unused else data.now.text()

    def cell_box(self, box: QRectF) -> QRectF:
        """這場人數那一格"""
        return self.zones(box).stage


class StageColumns(DrawnList):
    """三欄的欄名，在清單上面、不跟著捲"""

    def __init__(self, rows: "StageRows"):
        """
        Args:
            rows: 底下的清單；欄名跟它的三欄對齊
        """
        super().__init__(phrase("concerts.columns"), _StagePainter)
        self.name_width = rows.name_width
        rows.model().modelReset.connect(self.viewport().update)
        self.fill([Line("columns", _Heading(""), phrase("concerts.columns"), heading=True)])
        self.setFixedHeight(look.HEADING_ROW)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)


class StageRows(EditedRows):
    """一首（或一項的每個樂章）在這場的每個聲部"""

    counted = Signal(str, str, object)  # 演出紀錄、分譜的編號，幾個人；None 是沿用樂譜的
    is_below = False  # 「缺」寫在名稱底下
    _stages: Sequence[StageView] = ()
    _widest: float = look.STAGE_NAME_WIDTH

    def __init__(self):
        """還沒有打開哪一首"""
        super().__init__(phrase("concerts.column.stage"), _StagePainter)

    # --- 名稱那一欄 ---

    def name_width(self) -> float:
        """名稱那一欄要多寬：最長的一個連同「缺」整個寫得出來"""
        return self._widest

    def _measure(self) -> bool:
        """量最長的名稱，看「缺」寫在名稱後面還是底下；有哪一列高矮變了時回傳 True"""
        voices = [voice for stage in self._stages for voice in stage.voices]
        self._widest = max([look.STAGE_NAME_WIDTH, *map(self._painter.name_width, voices)])
        room, was_below = self._painter.zones(self.box(QRect())).name.width(), self.is_below
        self.is_below = room - self._painter.mark_room() < look.STAGE_NAME_LEAST and any(
            voice.missing and self._painter.name_width(voice) > room for voice in voices
        )
        return self.is_below != was_below

    def resizeEvent(self, event):
        """寬度變了，重新看「缺」寫在哪裡；馬上排好"""
        if self._measure():
            self.doItemsLayout()
        super().resizeEvent(event)

    def changeEvent(self, event):
        """換語言、換字型之後字長變了"""
        if self._stages and self._measure():
            self.scheduleDelayedItemsLayout()
        super().changeEvent(event)

    # --- 內容 ---

    def show_voices(self, stages: Sequence[StageView], chosen: Any = None):
        """列出聲部；同一首改到一半時，先留著原本的，做完才換

        Args:
            stages: 一首，或一項的每個樂章
            chosen: 選到哪一列；省略時照舊，換了一首就沒有
        """
        is_same = [each.row.id for each in stages] == [each.row.id for each in self._stages]
        self._stages = tuple(stages)
        chosen = chosen or (self.chosen() if is_same else None)
        if is_same and self.is_busy():
            self.wait(chosen)
        else:
            self.write(chosen)

    def write(self, chosen: Any):
        """照現在的內容重寫每一列；好幾處樂器表時，每一處前面寫是哪個樂章"""
        self.start_over()
        lines = []
        for stage in self._stages:
            above = stage.row.movement_text if len(self._stages) > 1 else ""
            if above:
                lines.append(Line(StageKey(stage.row.id), _Heading(above), above, heading=True))
            last = ""
            for voice in stage.voices:
                if voice.movement != last:
                    last = voice.movement
                    lines.append(Line(StageKey(stage.row.id, f"movement {last}"), _Heading(last), last, heading=True))
                key = StageKey(stage.row.id, voice.part_id)
                lines.append(Line(key, voice, lambda voice=voice: self._spoken(voice)))
        self._measure()
        self.fill(lines, chosen if self.voice(chosen) else None)

    @staticmethod
    def _spoken(voice: StageVoice) -> str:
        """給螢幕閱讀器的：名稱、譜上幾個人、這場幾個人"""
        now = t("concerts.unused") if voice.is_unused else voice.now.text()
        return written(beside(voice.name, voice.written.text(), now, t("library.lacking") if voice.missing else ""))

    def voice(self, key: Any) -> Optional[StageVoice]:
        """這一列的聲部；標題與不在的為 None"""
        return next((
            voice for stage in self._stages for voice in stage.voices if key == StageKey(stage.row.id, voice.part_id)
        ), None)

    def is_there(self, key: Any) -> bool:
        """這個聲部還在"""
        return self.voice(key) is not None

    # --- 改 ---

    def cell_keys(self) -> List[StageKey]:
        """每一個聲部"""
        return [StageKey(stage.row.id, voice.part_id) for stage in self._stages for voice in stage.voices]

    def hand_over(self, key: StageKey, words: str):
        """打好了一個；跟現在一樣的不送"""
        voice, count = self.voice(key), typed_stage_headcount(words)
        if voice is None:
            self.counted.emit(*key, count)  # 剛被別台刪掉：交給那一頁說
        elif (None if count == voice.written else count) != voice.chosen:
            self.counted.emit(*key, count)

    def click(self, row: int, _place: QPointF):
        """點一列上任何地方就改"""
        if not self.line(row).heading:
            self.edit_cell(self.line(row).key)

    def mouseDoubleClickEvent(self, event):
        """第二下不必再做：第一下已經在改了"""
        event.accept()

    def press(self, row: int):
        """按 Enter 或空白鍵也是改"""
        if not self.line(row).heading:
            self.edit_cell(self.line(row).key)

    def keyPressEvent(self, event):
        """選到一列時直接打字：開始改，換成打的"""
        key, words = self.current_key(), event.text()
        if self.is_there(key) and words.strip() and words.isprintable() and not event.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            if not event.isAutoRepeat():
                self.edit_cell(key)
                if self.is_editing():
                    self._painter.opened.setText(words)
        else:
            super().keyPressEvent(event)


def headcount_words(headcount: Headcount) -> str:
    """幾個人：「37」「30–37」「35↑」；都沒填時為空字串"""
    return headcount.text().replace("-", "–")
