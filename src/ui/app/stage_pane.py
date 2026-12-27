# -*- coding: utf-8 -*-
"""
演出右邊那一欄：曲目單選到的一首（或一項）在這場的指揮、獨奏與每個聲部幾個人

使用範例：
    pane = StagePane(open_piece)
    pane.show_stages([view.concerts.stage(row_id)], is_past=False)
    pane.rows.counted.connect(core.set_stage_headcount)
"""
from typing import Any, Callable, Optional, Sequence

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QGridLayout, QWidget

from core.concert_view import StageView
from core.locale import phrase
from core.stage_headcounts import needed
from ui.app import look
from ui.app.kept_field import KeptField
from ui.app.parts import PushButton, ShortText, Text, Words, band, column, panel, row
from ui.app.stage_rows import StageColumns, StageRows, headcount_words


class StagePane(QWidget):
    """一首在這場"""

    credited = Signal(str, str, str)  # 演出紀錄的編號，conductor 或 soloist，改成什麼

    def __init__(self, open_piece: Callable[[], Any]):
        """
        Args:
            open_piece: 「開這首的譜」做什麼
        """
        super().__init__()
        self._stages: Sequence[StageView] = ()
        self._assigned: Optional[int] = None
        self._is_past = False
        self._title = ShortText("", "title")
        self._open = PushButton(phrase("concerts.open_piece"), open_piece, icon_name="catalog")
        self.conductor = KeptField(phrase("concerts.conductor"), phrase("concerts.conductor"))
        self.soloist = KeptField(phrase("concerts.soloist"), phrase("concerts.soloist"))
        self.conductor.changed.connect(lambda row_id, words: self.credited.emit(row_id, "conductor", words))
        self.soloist.changed.connect(lambda row_id, words: self.credited.emit(row_id, "soloist", words))
        self._people = Text("", "muted")
        self._why = Text("", "muted")
        self._columns, self.rows = StageColumns(), StageRows()
        self._names = Text(phrase("concerts.conductor"), "muted"), Text(phrase("concerts.soloist"), "muted")
        self._credits, self._is_wide = QGridLayout(), None
        self._credits.setContentsMargins(look.PAD, 0, look.PAD, 0)
        self._credits.setHorizontalSpacing(look.GAP)
        self._credits.setVerticalSpacing(look.GAP)
        self._below = row(None, margin=look.PAD)  # 放不下時幾個人寫在底下
        inside = column()
        top = band(self._title, self._open, ground="canvas")
        top.layout().setStretch(0, 1)
        inside.addWidget(top)
        inside.addLayout(self._credits)
        inside.addLayout(self._below)
        inside.addSpacing(look.GAP)
        inside.addLayout(row(self._why, None, margin=look.PAD))
        inside.addWidget(self._columns)
        inside.addWidget(self.rows, 1)
        whole = column()
        whole.addWidget(panel("canvas", inside))
        self.setLayout(whole)

    def show_stages(self, stages: Sequence[StageView], is_past: bool):
        """寫上選到的那一首，或那一項的每個樂章

        Args:
            stages: 每一列；至少一列
            is_past: 這一場已經演過
        """
        if [each.row.id for each in stages] != [each.row.id for each in self._stages]:
            self._assigned = None
        self._stages, self._is_past = tuple(stages), is_past
        first, item = stages[0], stages[0].item
        self._title.set_words((first.row.full_title if len(stages) == 1 else item.text) or phrase("concerts.piece.gone"))
        owner = item.rows[0].id  # 一項一個：認第一個樂章
        self.conductor.show_value(owner, item.conductor)
        self.soloist.show_value(owner, item.soloist)
        self._open.setEnabled(not first.row.is_gone)
        has_voices = any(stage.voices for stage in stages)
        self._why.set_words("" if has_voices else phrase("concerts.piece.deleted" if first.row.is_gone else "concerts.no_voices"))
        self._why.setVisible(not has_voices)
        self._columns.setVisible(has_voices)
        self.rows.show_voices(stages)
        self._write_people()

    def commit(self):
        """收好指揮與獨奏打到一半的"""
        self.conductor.commit()
        self.soloist.commit()

    def show_assigned(self, count: Optional[int]):
        """已經排了幾個人；還不知道時為 None

        Args:
            count: 華夏上這一首排了幾個人
        """
        self._assigned = count
        self._write_people()

    def _write_people(self):
        """「已排 18／37 人」；還沒發過的寫還沒排人"""
        count = headcount_words(needed([voice for stage in self._stages for voice in stage.voices]))
        is_sent = any(stage.row.is_sent for stage in self._stages)
        words: Words = ""
        if self._assigned is not None:
            words = phrase("concerts.assigned", assigned=self._assigned, count=count) if count else phrase(
                "concerts.assigned.only", assigned=self._assigned,
            )
        elif is_sent or self._is_past:
            words = phrase("concerts.needed", count=count) if count else ""
        else:
            words = phrase("concerts.unassigned", count=count) if count else phrase("concerts.unassigned.only")
        self._people.set_words(words)

    def resizeEvent(self, event):
        """寬的時候指揮、獨奏與幾個人寫成一排，放不下就一排一個"""
        super().resizeEvent(event)
        self._open.show_icon(self.width() >= look.VIEW_ROOM)
        is_wide = self.width() >= look.CREDITS_ROOM
        if is_wide is not self._is_wide:
            self._is_wide = is_wide
            self._lay_credits()

    def _lay_credits(self):
        """排指揮、獨奏與幾個人"""
        fields = self.conductor, self.soloist
        for item in (*self._names, *fields, self._people):
            self._credits.removeWidget(item)
        self._below.removeWidget(self._people)
        for place, (name, field) in enumerate(zip(self._names, fields)):
            line, left = (0, 2 * place) if self._is_wide else (place, 0)
            self._credits.addWidget(name, line, left)
            self._credits.addWidget(field, line, left + 1)
            field.setMaximumWidth(look.CREDIT_WIDTH if self._is_wide else look.CONTENT_WIDTH)
        if self._is_wide:
            self._credits.addWidget(self._people, 0, 5)
        else:
            self._below.insertWidget(0, self._people)
        self._below.setContentsMargins(look.PAD, 0 if self._is_wide else look.GAP, look.PAD, 0)
        for place in range(6):
            self._credits.setColumnStretch(place, int(place == (4 if self._is_wide else 1)))
