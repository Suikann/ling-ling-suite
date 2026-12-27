# -*- coding: utf-8 -*-
"""
看譜那一欄：譜庫最右邊，樂器表選到的那一份

上面一排是哪一份、幾頁與「收起譜」，選到的樂器還沒分組時在這裡選；下面是譜（ui/app/score_view.py）。沒有譜可看時寫出原因，三種分得出來：缺譜、這台電腦上還沒有
（例如還沒下載）、打不開。
"""
from typing import Any, Callable, Optional, Sequence, Tuple, Union
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QSizePolicy, QStackedWidget, QWidget
from core.catalog_view import VoiceEntry
from core.constants import CompressionProblem
from core.locale import Phrase, phrase
from core.sections import section_label
from services.page_drawer import PageDrawer, Stopped
from services.pdf_service import PdfDefect
from ui.app import look
from ui.app.parts import Choice, EmptyPlace, PushButton, ShortText, Text, Words, band, beside, column
from ui.app.score_view import ScoreView
from ui.app.voice_rows import voice_words

# 還沒分組的
_UNSET = ""


class ScorePane(QWidget):
    """看譜那一欄"""

    grouped = Signal(str, str)  # 人替還沒分組的樂器選了聲部組：分譜的編號，聲部組
    cutting = Signal(object)    # 按了「切譜」：樂器表的這一列（VoiceEntry）

    def __init__(
        self, path_of: Callable[[str], str], drawer: PageDrawer, fold: Callable[[], Any],
        is_started: Callable[[str], bool] = lambda _part_id: False,
    ):
        """
        Args:
            path_of: 一份譜（md5）在這台電腦的哪裡；不在時是空字串
            drawer: 畫譜的行程
            fold: 按「收起譜」時做什麼
            is_started: 這一列（分譜的編號）的切法改到一半
        """
        super().__init__()
        self._path_of, self._is_started = path_of, is_started
        self._voice: Optional[VoiceEntry] = None
        self._showing: Optional[Tuple[str, str]] = None  # 現在看的：分譜的編號與檔案
        self._name, self._pages = ShortText("", "strong"), Text("", "muted")
        self._name.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)  # 頁數緊接在名稱後面
        self._cut = PushButton(phrase("cut.start"), self._start_cut, icon_name="cut")
        self._cut.pressed.connect(self._remember_pressed)
        self._pressed_on = ""  # 按下「切譜」時看的是樂器表的哪一列
        self._cut.hide()
        self._fold = PushButton(phrase("score.hide"), fold, icon_name="panel")
        self._fold.setFocusPolicy(Qt.TabFocus)  # 滑鼠點了不搶，樂器表的上下鍵照樣能用
        self._ungrouped = Text(phrase("score.ungrouped"), "muted")
        self._group = Choice(phrase("library.section"), ((_UNSET, phrase("library.section.unset")),), _UNSET)
        self._group.chosen.connect(lambda section: self.grouped.emit(self._voice.part_id, section))
        self._view = ScoreView(phrase("score.view"), drawer)
        self._view.opened.connect(lambda count: self._pages.set_words(phrase("score.pages", count=count)))
        self._view.failed.connect(self._tell_unreadable)
        self._reason = EmptyPlace()
        self._body = QStackedWidget()
        self._body.addWidget(self._view)
        self._body.addWidget(self._reason)
        whole = column()
        whole.addWidget(band(
            self._name, self._pages, self._ungrouped, self._group, None, self._cut, self._fold, ground="base",
        ))
        whole.addWidget(self._body, 1)
        self.setLayout(whole)

    def show_voice(self, voice: VoiceEntry, sections: Sequence[str]):
        """換成樂器表的這一列；還是同一份時留在原本的地方

        Args:
            voice: 樂器表的一列
            sections: 這種樂團有哪幾個聲部組
        """
        self._voice = voice
        self._name.set_words(voice_words(voice))
        self._group.offer([(_UNSET, phrase("library.section.unset")), *(
            (section, section_label(section)) for section in sections
        )], _UNSET)
        path = "" if voice.missing else self._path_of(voice.md5)
        self._cut.setVisible(bool(path))
        self._cut.set_kind("main" if voice.is_combined else "plain")  # 還沒切的合併譜，切譜就是這時該做的事
        self._cut.set_words(phrase("cut.resume" if path and self._is_started(voice.part_id) else "cut.start"))
        self._fit()
        if path and self._showing == (voice.part_id, path):
            return
        self._showing = (voice.part_id, path) if path else None
        self._pages.set_words("")
        if path:
            self._body.setCurrentIndex(0)
            self._view.show_score(path, skip_cover=not voice.number and not voice.is_combined)
        else:
            self._view.clear()
            self._tell(self._about("score.missing" if voice.missing else "score.not_here"), framed=voice.missing)

    def _remember_pressed(self):
        """按下「切譜」了；放開之前這一列在別處刪掉，看的會換成別列"""
        self._pressed_on = self._voice.part_id

    def _start_cut(self):
        """放開「切譜」：看的還是按下時的那一列才算"""
        if self._pressed_on == self._voice.part_id:
            self.cutting.emit(self._voice)

    def focus_fold(self):
        """焦點放到「收起譜」"""
        self._fold.setFocus()

    def resizeEvent(self, event):
        """很窄時不寫頁數，按鈕只留字"""
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        """這個寬度寫得下什麼；選聲部組的在樂器表的右鍵選單裡也有"""
        roomy = self.width() >= look.VIEW_ROOM
        is_ungrouped = self._voice is not None and bool(self._voice.number) and not self._voice.section
        self._pages.setVisible(roomy)
        self._ungrouped.setVisible(roomy and is_ungrouped)
        self._group.setVisible(roomy and is_ungrouped)
        self._cut.show_icon(roomy)
        self._fold.show_icon(roomy)

    def _tell_unreadable(self, why: Union[PdfDefect, Stopped]):
        """這份打不開：寫出原因，是檔案的問題還是畫譜的行程跑不起來"""
        if isinstance(why, Stopped):
            reason = beside(phrase("score.stopped"), why.detail)
        elif why.problem is CompressionProblem.ENCRYPTED:
            reason = phrase("score.encrypted")
        else:
            reason = beside(phrase("score.damaged"), why.detail)
        self._tell(self._about("score.unreadable"), reason)

    def _about(self, key: str) -> Phrase:
        """說現在這一份怎麼了；總譜沒有聲部名稱，另有一句"""
        is_score = not self._voice.number and not self._voice.is_combined
        return phrase(f"{key}.score") if is_score else phrase(key, name=voice_words(self._voice))

    def _tell(self, title: Words, reason: Words = "", framed: bool = False):
        """譜的位置改寫一句話

        Args:
            title: 怎麼了
            reason: 為什麼；說不出來時為空字串
            framed: 加虛線框：缺譜的位置
        """
        self._reason.write(title, reason, "missing" if framed else "")
        self._body.setCurrentIndex(1)
