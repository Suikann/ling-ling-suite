# -*- coding: utf-8 -*-
"""
演出右邊那一欄：曲目單選到的一首（或一項）在這場的指揮、獨奏與每個聲部幾個人

使用範例：
    pane = StagePane(open_piece, set_credit)
    pane.show_stages([view.concerts.stage(row_id)], is_past=False, view=view)
    pane.rows.counted.connect(core.set_stage_headcount)
"""
from functools import partial
from typing import Any, Callable, Optional, Sequence, Tuple

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtWidgets import QGridLayout, QWidget

from core.catalog_view import CatalogView
from core.concert_view import Gone, StageView
from core.locale import phrase
from core.stage_headcounts import needed
from ui.app import look
from ui.app.kept_field import KeptField
from ui.app.parts import PushButton, ShortText, Text, Words, band, column, panel, row
from ui.app.stage_rows import StageColumns, StageRows, headcount_words


class StagePane(QWidget):
    """一首在這場"""

    def __init__(self, open_piece: Callable[[], Any], credit: Callable[[str, str, str, CatalogView], bool]):
        """
        Args:
            open_piece: 「開這首的譜」做什麼
            credit: 改指揮或獨奏：conductor 或 soloist、演出紀錄的編號、改成什麼、開始打字時看到的譜庫；寫不進這台電腦時回傳 False
        """
        super().__init__()
        self._stages: Sequence[StageView] = ()
        self._item: Tuple[str, ...] = ()  # 寫著的那一項是哪幾列
        self._assigned: Optional[int] = None
        self._is_past = False
        self._title = ShortText("", "title")
        self.open_button = PushButton(phrase("concerts.open_piece"), open_piece, icon_name="catalog")
        self.conductor = KeptField(phrase("concerts.conductor"), partial(credit, "conductor"), phrase("concerts.conductor"))
        self.soloist = KeptField(phrase("concerts.soloist"), partial(credit, "soloist"), phrase("concerts.soloist"))
        self._people = Text("", "muted")
        self._why = Text("", "muted")
        self.rows = StageRows()
        self._columns = StageColumns(self.rows)
        self._names = Text(phrase("concerts.conductor"), "muted"), Text(phrase("concerts.soloist"), "muted")
        self._credits, self._is_wide = QGridLayout(), None
        self._credits.setContentsMargins(look.PAD, 0, look.PAD, 0)
        self._credits.setHorizontalSpacing(look.GAP)
        self._credits.setVerticalSpacing(look.GAP)
        self._below = row(None, margin=look.PAD)  # 放不下時幾個人寫在底下
        inside = self._inside = column()
        self._top = band(self._title, self.open_button, ground="canvas")
        self._top.layout().setStretch(0, 1)
        inside.addWidget(self._top)
        inside.addLayout(self._credits)
        inside.addLayout(self._below)
        inside.addSpacing(look.GAP)
        inside.addLayout(row(self._why, None, margin=look.PAD))
        inside.addWidget(self._columns)
        inside.addWidget(self.rows, 1)
        whole = column()
        whole.addWidget(panel("canvas", inside))
        self.setLayout(whole)

    def show_stages(self, stages: Sequence[StageView], is_past: bool, view: CatalogView):
        """寫上選到的那一首，或那一項的每個樂章

        Args:
            stages: 每一列；至少一列
            is_past: 這一場已經演過
            view: 現在的譜庫，見 KeptField.show_value
        """
        if [each.row.id for each in stages] != [each.row.id for each in self._stages]:
            self._assigned = None
        self._stages, self._is_past = tuple(stages), is_past
        first, item = stages[0], stages[0].item
        self._title.set_words((first.row.full_title if len(stages) == 1 else item.text) or phrase("concerts.piece.gone"))
        owner = item.rows[0].id  # 一項一個：認第一個樂章
        for field, words in ((self.conductor, item.conductor), (self.soloist, item.soloist)):
            if set(item.ids) & set(self._item) and owner != self._item[0]:
                field.hand_to(owner)  # 還是這一項，只是第一個樂章被別台拿掉、換了先後
            field.show_value(owner, words, view)
        self._item = item.ids
        self.open_button.setEnabled(first.row.gone is not Gone.PIECE)
        has_voices = any(stage.voices for stage in stages)
        gone = next((stage.row.gone for stage in stages if stage.row.gone), None)
        self._why.set_words("" if has_voices else phrase(f"concerts.{gone.value}.deleted" if gone else "concerts.no_voices"))
        self._why.setVisible(not has_voices)
        self._columns.setVisible(has_voices)
        self.rows.show_voices(stages)
        self._write_people()

    def commit(self) -> bool:
        """收好指揮與獨奏打到一半的；寫不進這台電腦時回傳 False"""
        return all([self.conductor.commit(), self.soloist.commit()])

    def show_assigned(self, count: Optional[int]):
        """已經排了幾個人；還不知道時為 None

        Args:
            count: 華夏上這一首排了幾個人
        """
        self._assigned = count
        self._write_people()

    def _write_people(self):
        """「已排 18／37 人」；還沒發過的寫還沒排人"""
        count = headcount_words(needed(stage.voices for stage in self._stages))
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
        self._fit()

    def resizeEvent(self, event):
        """寬度變了，重新看放不放得下"""
        super().resizeEvent(event)
        self.open_button.show_icon(self.width() >= look.VIEW_ROOM)
        self._top.layout().activate()  # 馬上排好，不等下一輪：拖著視窗邊時字才不會截掉
        self._fit()

    def changeEvent(self, event):
        """換語言、換字型之後字長變了"""
        super().changeEvent(event)
        if event.type() in (QEvent.LanguageChange, QEvent.FontChange):
            QTimer.singleShot(0, self, self._fit)

    def _fit(self):
        """指揮、獨奏與幾個人放得下就寫成一排，放不下就一排一個"""
        words = [each.sizeHint().width() for each in (*self._names, self._people)]
        # 兩個欄位、五塊之間，最後空一塊把幾個人推到右邊
        needs = sum(words) + 2 * look.CREDIT_WIDTH + 5 * look.GAP + 2 * look.PAD
        is_wide = self.width() >= needs
        if is_wide is not self._is_wide:
            self._is_wide = is_wide
            self._lay_credits()
            self._inside.invalidate()  # 正在換大小的時候換了位置，Qt 不會自己再排一次
            self._inside.activate()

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
            field.setMaximumWidth(look.CREDIT_WIDTH if self._is_wide else look.NO_LIMIT)
        if self._is_wide:
            self._credits.addWidget(self._people, 0, 5)
        else:
            self._below.insertWidget(0, self._people)
        self._below.setContentsMargins(look.PAD, 0 if self._is_wide else look.GAP, look.PAD, 0)
        for place in range(6):
            self._credits.setColumnStretch(place, int(place == (4 if self._is_wide else 1)))
