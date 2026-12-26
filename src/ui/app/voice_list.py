# -*- coding: utf-8 -*-
"""
樂器表：譜庫中間那一欄，打開的那一首有哪些聲部

最上面是曲名、作曲家、幾個聲部、缺幾份；下面第一列是總譜，之後照總譜的順序，一個聲部組一段。缺譜的標「缺」。
"""
import itertools
from dataclasses import dataclass
from typing import List, Optional
from PySide6.QtCore import QRectF, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QSizePolicy, QWidget
from core.catalog_view import PieceView, VoiceEntry
from core.locale import phrase, t, written
from core.sections import section_label
from ui.app import look
from ui.app.parts import ShortText, Words, band, beside, column, panel
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState, badge, pill

# 總譜那一列認它用的；聲部認分譜的編號
_SCORE = "score"


@dataclass(frozen=True)
class _Heading:
    """一段的標題：聲部組（未設定的是空字串），與這一段有幾個聲部"""
    section: str
    count: int

    def words(self) -> str:
        """照介面語言寫：「吹管　5」"""
        section = section_label(self.section) if self.section else phrase("library.section.unset")
        return written(beside(section, str(self.count)))


def voice_words(voice: VoiceEntry) -> Words:
    """這一列叫什麼：聲部名稱，總譜寫「總譜」"""
    return voice.name if voice.number else phrase("library.score")


class _VoicePainter(RowPainter):
    """總譜、一個聲部，或一段的標題"""

    radius = look.CONTROL_RADIUS

    def height(self, data) -> int:
        """標題矮一點"""
        return look.HEADING_ROW if isinstance(data, _Heading) else look.VOICE_ROW

    def texts(self, data, box: QRectF, state: RowState) -> List[Drawn]:
        """編號、名稱，缺譜的在右邊標「缺」"""
        left = box.left() + look.INSET - 2
        name = box.adjusted(left - box.left() + look.BADGE_ROOM, 0, -look.INSET, 0)
        if isinstance(data, _Heading):
            return [Drawn(data.words(), name.adjusted(0, 2, 0, 0), "muted", look.CAPTION_SIZE, QFont.DemiBold, short=True)]
        middle = box.center().y()
        texts = [badge(str(data.number) if data.number else t("library.score.badge"), left, middle)]
        if data.missing:
            lacking = pill(t("library.lacking"), name.right(), middle, self.font())
            texts.append(lacking)
            name.setRight(lacking.box.left() - look.GAP)
        color = "muted" if data.missing else "on_selected" if state.chosen else "text"
        return [*texts, Drawn(written(voice_words(data)), name, color, weight=QFont.Medium, short=True)]


class _Summary(ShortText):
    """曲名下面那一行；放不下時先不寫有幾個聲部"""

    def __init__(self):
        """一開始是空的"""
        self._full = self._brief = ""
        super().__init__("", "muted")

    def show_piece(self, piece: PieceView):
        """寫這一首的作曲家、幾個聲部、缺幾份"""
        composer = piece.composer or phrase("library.no_composer")
        missing = phrase("library.missing", count=piece.missing) if piece.missing else ""
        self._full = beside(composer, phrase("library.voices", count=len(piece.voices)) if piece.voices else "", missing)
        self._brief = beside(composer, missing)
        self._fit()

    def resizeEvent(self, event):
        """欄寬變了，重新看放不放得下"""
        super().resizeEvent(event)
        self._fit()

    def changeEvent(self, event):
        """換語言之後字長變了，重新看放不放得下"""
        super().changeEvent(event)
        self._fit()

    def _fit(self):
        """放得下就全寫"""
        room = self.fontMetrics().horizontalAdvance(written(self._full)) <= self.width()
        words = self._full if room else self._brief
        if written(words) != self.text():
            self.set_words(words)


class VoiceList(QWidget):
    """樂器表那一欄"""

    picked = Signal(object)  # 換了一列：VoiceEntry

    def __init__(self, *buttons: QWidget):
        """
        Args:
            buttons: 曲名右邊的按鈕，由左到右
        """
        super().__init__()
        self._piece: Optional[PieceView] = None
        self._title, self._summary = ShortText("", "title"), _Summary()
        names = QWidget()
        lines = column(2)
        lines.addStretch(1)
        lines.addWidget(self._title)
        lines.addWidget(self._summary)
        lines.addStretch(1)
        names.setLayout(lines)
        names.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._list = DrawnList(phrase("library.sheet"), _VoicePainter, follow=True)
        self._list.picked.connect(lambda _key: self.picked.emit(self.voice()))
        inside = column()
        inside.addWidget(band(names, *buttons, ground="base"))
        inside.addWidget(self._list, 1)
        whole = column()
        whole.addWidget(panel("base", inside))
        self.setLayout(whole)

    def show_piece(self, piece: PieceView):
        """寫上這一首；同一首時留在原本那一列，換一首或那一列不在了就到總譜"""
        kept = self._list.chosen() if self._piece and self._piece.id == piece.id else _SCORE
        self._piece = piece
        self._title.set_words(piece.full_title)
        self._summary.show_piece(piece)
        lines = [Line(_SCORE, piece.score, phrase("library.score"))]
        for section, voices in itertools.groupby(piece.voices, key=lambda voice: voice.section):
            voices = list(voices)
            heading = _Heading(section, len(voices))
            lines.append(Line(None, heading, heading.words, heading=True))
            lines += [Line(voice.part_id, voice, voice.name) for voice in voices]
        self._list.fill(lines, kept if any(line.key == kept for line in lines) else _SCORE)

    def focus_list(self):
        """焦點放到選到的那一列；不用 focusProxy：這一欄有它時，按 Tab 會跳過上面的按鈕"""
        self._list.setFocus()

    def pick(self, part_id: str):
        """選到分譜的這一列，跟人點的一樣；沒有這一列時不動"""
        if self._piece is not None and any(voice.part_id == part_id for voice in self._piece.voices):
            self._list.choose(part_id)
            self.picked.emit(self.voice())

    def voice(self) -> Optional[VoiceEntry]:
        """選到的那一列；還沒有打開哪一首時為 None"""
        if self._piece is None:
            return None
        chosen = self._list.chosen()
        return next((voice for voice in self._piece.voices if voice.part_id == chosen), self._piece.score)
