# -*- coding: utf-8 -*-
"""
看譜那一欄：譜庫最右邊，樂器表選到的那一份

上面一排是哪一份、幾頁與「收起譜」；下面是譜（ui/app/score_view.py）。沒有譜可看時寫出原因，三種分得出來：缺譜、這台電腦上還沒有
（例如還沒下載）、打不開。
"""
from typing import Any, Callable, Optional, Tuple
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QSizePolicy, QStackedWidget, QWidget
from core.catalog_view import VoiceEntry
from core.constants import CompressionProblem
from core.locale import Phrase, phrase
from services.page_drawer import PageDrawer
from services.pdf_service import PdfDefect
from ui.app import look
from ui.app.parts import PushButton, ShortText, Text, Words, band, beside, column, panel, row
from ui.app.score_view import ScoreView
from ui.app.voice_list import voice_words


class ScorePane(QWidget):
    """看譜那一欄"""

    def __init__(self, path_of: Callable[[str], str], drawer: PageDrawer, fold: Callable[[], Any]):
        """
        Args:
            path_of: 一份譜（md5）在這台電腦的哪裡；不在時是空字串
            drawer: 畫譜的行程
            fold: 按「收起譜」時做什麼
        """
        super().__init__()
        self._path_of = path_of
        self._voice: Optional[VoiceEntry] = None
        self._showing: Optional[Tuple[str, str]] = None  # 現在看的：分譜的編號與檔案
        self._name, self._pages = ShortText("", "strong"), Text("", "muted")
        self._name.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)  # 頁數緊接在名稱後面
        self._fold = PushButton(phrase("score.hide"), fold, icon_name="panel")
        self._view = ScoreView(phrase("score.view"), drawer)
        self._view.opened.connect(lambda count: self._pages.set_words(phrase("score.pages", count=count)))
        self._view.failed.connect(self._tell_unreadable)
        self._reason = _Reason()
        self._body = QStackedWidget()
        self._body.addWidget(self._view)
        middle = row(None, self._reason, None)
        middle.setAlignment(self._reason, Qt.AlignVCenter)
        self._body.addWidget(panel("canvas", middle))
        whole = column()
        whole.addWidget(band(self._name, self._pages, None, self._fold, ground="base"))
        whole.addWidget(self._body, 1)
        self.setLayout(whole)

    def show_voice(self, voice: VoiceEntry):
        """換成樂器表的這一列；還是同一份時留在原本的地方"""
        self._voice = voice
        self._name.set_words(voice_words(voice))
        path = "" if voice.missing else self._path_of(voice.md5)
        if path and self._showing == (voice.part_id, path):
            return
        self._showing = (voice.part_id, path) if path else None
        self._pages.set_words("")
        if path:
            self._body.setCurrentIndex(0)
            self._view.show_score(path, skip_cover=not voice.number)
        else:
            self._view.clear()
            self._tell(self._about("score.missing" if voice.missing else "score.not_here"), framed=voice.missing)

    def focus_fold(self):
        """焦點放到「收起譜」"""
        self._fold.setFocus()

    def resizeEvent(self, event):
        """很窄時不寫頁數，按鈕只留字"""
        super().resizeEvent(event)
        roomy = self.width() >= look.VIEW_ROOM
        self._pages.setVisible(roomy)
        self._fold.show_icon(roomy)

    def _tell_unreadable(self, defect: PdfDefect):
        """這份打不開：寫出原因"""
        encrypted = defect.problem is CompressionProblem.ENCRYPTED
        reason = phrase("score.encrypted") if encrypted else beside(phrase("score.damaged"), defect.detail)
        self._tell(self._about("score.unreadable"), reason)

    def _about(self, key: str) -> Phrase:
        """說現在這一份怎麼了；總譜沒有聲部名稱，另有一句"""
        return phrase(key, name=self._voice.name) if self._voice.number else phrase(f"{key}.score")

    def _tell(self, title: Words, reason: Words = "", framed: bool = False):
        """譜的位置改寫一句話

        Args:
            title: 怎麼了
            reason: 為什麼；說不出來時為空字串
            framed: 加虛線框：缺譜的位置
        """
        self._reason.write(title, reason, framed)
        self._body.setCurrentIndex(1)


class _Reason(QFrame):
    """譜的位置正中間寫的：怎麼了，與為什麼"""

    def __init__(self):
        """一開始是空的"""
        super().__init__()
        self._title, self._why = Text("", "strong"), Text("", "muted")
        lines = column(look.GAP, (look.PAD,) * 4)
        lines.addStretch(1)
        for line in (self._title, self._why):
            line.setAlignment(Qt.AlignCenter)
            line.setWordWrap(True)
            lines.addWidget(line)
        lines.addStretch(1)
        self.setLayout(lines)
        self.setFixedWidth(look.GAP_BOX_WIDTH)
        self.setMinimumHeight(look.GAP_BOX_HEIGHT)

    def write(self, title: Words, why: Words, framed: bool):
        """寫上去

        Args:
            title: 怎麼了
            why: 為什麼；沒有時為空字串
            framed: 加虛線框
        """
        self._title.set_words(title)
        self._why.set_words(why)
        self._why.setVisible(bool(self._why.text()))
        self.setProperty("ground", "gap" if framed else "")
        self.style().unpolish(self)
        self.style().polish(self)
