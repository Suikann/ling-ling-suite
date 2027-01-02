# -*- coding: utf-8 -*-
"""
樂器表那一欄：譜庫中間，打開的那一首有哪些聲部，在這裡就能改

最上面是曲名、換樂章與版本的選單（ui/app/place_menus.py）、作曲家、幾個聲部、缺幾份；中間是每一列（ui/app/voice_rows.py）；最下面打字按 Enter 就加一個聲部，還沒有
樂器表時上面多一顆「用預設的」。人做了什麼由訊號交出去，改的是 ui/app/sheet_editor.py。
"""
from typing import Callable, Iterable, Optional, Sequence
from PySide6.QtCore import QEvent, QPoint, Signal
from PySide6.QtWidgets import QBoxLayout, QSizePolicy, QWidget
from core.catalog_view import PieceView, VoiceEntry
from core.locale import phrase, written
from core.preset_sheets import PRESET_SHEETS, PresetSheet
from ui.app import look
from ui.app.parts import Field, PushButton, ShortText, band, beside, column, open_menu, panel, row, suggest_voices
from ui.app.place_menus import PlaceMenus
from ui.app.seen import Sight
from ui.app.voice_rows import SCORE, VoiceRows, place_of


class _Summary(ShortText):
    """曲名下面那一行；放不下時先不寫有幾個聲部"""

    def __init__(self):
        """一開始是空的"""
        self._full = self._brief = ""
        super().__init__("", "muted")

    def show_piece(self, piece: PieceView):
        """寫這一首的作曲家、幾個聲部、缺幾份、不可外借"""
        composer = piece.composer or phrase("library.no_composer")
        missing = phrase("library.missing", count=piece.missing) if piece.missing else ""
        loan = phrase("loans.closed") if piece.not_for_loan else ""
        self._full = beside(composer, phrase("library.voices", count=len(piece.voices)) if piece.voices else "", missing, loan)
        self._brief = beside(composer, missing, loan)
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

    picked = Signal(object)          # 換了一列：VoiceEntry
    adding = Signal(str)             # 打了一個聲部名稱，按了 Enter
    preset_chosen = Signal(object)   # 選了一套預設的：PresetSheet
    copying = Signal()               # 按了「從別首複製」

    def __init__(
        self, candidates: Callable[[], Sequence[str]], ways: Callable[[str], Iterable[str]], is_started: Callable[[str], bool],
        sight: Sight, *buttons: QWidget,
    ):
        """
        Args:
            candidates: 打聲部名稱時的建議
            ways: 一個建議另外還會寫成什麼
            is_started: 這一份合併譜（分譜的編號）切到一半
            sight: 記下人看到的是哪一首
            buttons: 曲名右邊的按鈕，由左到右
        """
        super().__init__()
        self._sight = sight
        self._piece: Optional[PieceView] = None
        self._number = 0  # 選到的是第幾個聲部；它不在了就選接著的那一個
        self._title, self._summary = ShortText("", "title"), _Summary()
        names = QWidget()
        lines = column(2)
        lines.addStretch(1)
        lines.addWidget(self._title)
        lines.addWidget(self._summary)
        lines.addStretch(1)
        names.setLayout(lines)
        names.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.rows = VoiceRows(candidates, ways, is_started)
        self.rows.picked.connect(self._pick)
        self._presets = PushButton(phrase("library.preset"), self._open_presets)
        self._copy = PushButton(phrase("pick.copy"), self.copying.emit)
        for button in (self._copy, self._presets):
            button.watch(lambda: self._sight.of_piece(lambda: self._piece))
        self._adder = Field(phrase("library.voice.add"), lambda _words: None, phrase("library.voice.add.hint"))
        self._adder.returnPressed.connect(self._add)
        suggest_voices(self._adder, candidates, ways)
        presets, adder = row(self._copy, self._presets, None, margin=look.PAD), row(self._adder, margin=look.PAD)
        presets.setContentsMargins(look.PAD, look.GAP, look.PAD, 0)
        self._starts = presets
        adder.setContentsMargins(look.PAD, look.GAP, look.PAD, look.PAD)
        inside = column()
        inside.addWidget(band(names, *buttons, ground="base"))
        self.places = PlaceMenus()
        inside.addWidget(self.places)
        inside.addWidget(self.rows, 1)
        inside.addLayout(presets)
        inside.addLayout(adder)
        self._panel, whole = panel("base", inside), column()
        whole.addWidget(self._panel)
        self.setLayout(whole)

    def show_piece(self, piece: PieceView, can_copy: bool = False):
        """寫上這一首；還是這一首時留在原本那一列，那一列不在了就到接著的一列；換一首、換一個樂章時到總譜

        Args:
            piece: 打開的這一首
            can_copy: 還沒有樂器表時，有沒有別首的可以抄
        """
        is_same = self._piece is not None and place_of(self._piece) == place_of(piece)
        voices = {voice.part_id: voice for voice in (*piece.combined, *piece.voices)}
        kept = self.rows.chosen() if is_same else SCORE
        if kept != SCORE and kept not in voices:
            kept = piece.voices[max(0, min(self._number, len(piece.voices)) - 1)].part_id if piece.voices else SCORE
        self._piece = piece
        self._number = voices[kept].number if kept in voices else 0
        self._title.set_words(piece.title if len(piece.places) > 1 else piece.full_title)
        self.places.show_piece(piece)
        self._summary.show_piece(piece)
        self._presets.setVisible(not piece.voices)
        self._copy.setVisible(not piece.voices and can_copy)
        for place, share in enumerate((can_copy, can_copy, not can_copy)):  # 兩顆時平分這一排，右緣才跟下面的欄位對齊
            self._starts.setStretch(place, int(share))
        self._fit_starts()
        self.rows.show_piece(piece, kept)

    def resizeEvent(self, event):
        """欄寬變了，重新看兩顆按鈕放不放得下"""
        super().resizeEvent(event)
        self._fit_starts()

    def event(self, event) -> bool:
        """裡面的字變長變短（換語言、換字型）時重新看放不放得下"""
        handled = super().event(event)
        if event.type() == QEvent.LayoutRequest:
            self._fit_starts()
        return handled

    def _fit_starts(self):
        """「從別首複製」「用預設的」平分一排，放不下時一顆一排"""
        widest = max(self._copy.full_width(), self._presets.full_width())
        is_wide = 2 * widest + look.GAP <= self.width() - 2 * look.PAD
        direction = QBoxLayout.LeftToRight if is_wide else QBoxLayout.TopToBottom
        if direction != self._starts.direction():
            self._starts.setDirection(direction)
            for each in (self._panel, self):
                each.layout().activate()  # 馬上排好，不等下一輪：拖著視窗邊時才不會截字

    def focus_list(self):
        """焦點放到選到的那一列；不用 focusProxy：這一欄有它時，按 Tab 會跳過上面的按鈕"""
        self.rows.setFocus()

    def pick(self, part_id: str):
        """選到分譜的這一列，跟人點的一樣；沒有這一列時不動"""
        self.rows.settle()
        if self.rows.row_there(part_id) is not None:
            self.rows.reveal(part_id)
            self._pick(part_id)

    @property
    def piece(self) -> Optional[PieceView]:
        """打開的那一首"""
        return self._piece

    def voice(self) -> Optional[VoiceEntry]:
        """選到的那一列；還沒有打開哪一首時為 None"""
        if self._piece is None:
            return None
        return self.rows.row_there(self.rows.chosen()) or self._piece.score

    def _pick(self, _key: object):
        """換了一列"""
        self._number = self.voice().number
        self.picked.emit(self.voice())

    def _add(self):
        """按了 Enter：交出打的名稱，欄位清空等下一個"""
        name = self._adder.text().strip()
        if name:
            self._adder.setText("")
            self._adder.completer().popup().hide()
            self.adding.emit(name)

    def _open_presets(self):
        """「用預設的」的選單：每一套有幾個聲部"""
        def entry(preset: PresetSheet):
            """選單的一項"""
            words = beside(phrase(f"library.preset.{preset.key}"), phrase("library.voices", count=len(preset.voices)))
            return words, lambda: self.preset_chosen.emit(preset)
        entries = [entry(preset) for preset in PRESET_SHEETS]
        open_menu(self._presets, QPoint(0, self._presets.height() + 4), entries, self._sight.of_piece(lambda: self._piece))
