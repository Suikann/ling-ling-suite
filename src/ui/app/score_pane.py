# -*- coding: utf-8 -*-
"""
看譜那一欄：譜庫最右邊，樂器表選到的那一份

上面一排是哪一份、幾頁、能對它做什麼（「切譜」，其他的由 add_tool 加，例如「更多」）與「收起譜」，選到的樂器還沒分組時在這裡選；下面是譜
（ui/app/score_view.py）。沒有譜可看時寫出原因，三種分得出來：缺譜（拖一份 PDF 進來就補上）、這台電腦上還沒有（例如還沒下載）、打不開。

看以前的譜時（show_old）上面多一條（ui/app/old_score.py），會動到現在那份的按鈕都收起來。
"""
from dataclasses import dataclass
from typing import Any, Callable, List, NamedTuple, Optional, Sequence, Tuple, Union
from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtWidgets import QApplication, QSizePolicy, QStackedWidget, QWidget
from core.catalog_take_back import ThrownEntry
from core.catalog_view import VoiceEntry
from core.constants import CompressionProblem
from core.locale import Phrase, phrase
from core.sections import section_label
from services.page_drawer import PageDrawer, Stopped
from services.pdf_service import PdfDefect
from ui.app import look
from ui.app.old_score import OldScoreBar
from ui.app.parts import Choice, EmptyPlace, PushButton, ShortText, Text, Words, band, beside, column
from ui.app.score_view import ScoreView
from ui.app.seen import Seen
from ui.app.voice_rows import voice_words

# 還沒分組的
_UNSET = ""


@dataclass(frozen=True)
class Tool:
    """看譜上方的一顆按鈕

    Attributes:
        button: 按鈕
        fits: 看樂器表的這一列時有沒有它
        can_wait: 看這一列時，太窄放不下就先收起來：它做的事在「更多」裡，或在樂器表那一列上也有
    """
    button: PushButton
    fits: Callable[[VoiceEntry], bool] = lambda _voice: True
    can_wait: Callable[[VoiceEntry], bool] = lambda _voice: False


class _Old(NamedTuple):
    """正在看的以前的一份，與它在這台電腦的哪裡"""
    entry: ThrownEntry
    path: str


class ScorePane(QWidget):
    """看譜那一欄"""

    grouped = Signal(str, str)  # 人替還沒分組的樂器選了聲部組：分譜的編號，聲部組
    cutting = Signal(object)    # 按了「切譜」：樂器表的這一列（VoiceEntry）
    restoring = Signal(object)  # 看過以前的譜，按了「換回以前的」：ThrownEntry
    left = Signal()             # 人去看別的了：換了一列、換了一份以前的、不看以前的了，或看不到這一欄了

    def __init__(
        self, path_of: Callable[[str], str], drawer: PageDrawer, fold: Callable[[], Any], is_started: Callable[[str], bool],
        seen: Callable[[VoiceEntry, Callable[[], Any]], Seen],
    ):
        """
        Args:
            path_of: 一份譜（md5）在這台電腦的哪裡；不在時是空字串
            drawer: 畫譜的行程
            fold: 按「收起譜」時做什麼
            is_started: 這一列（分譜的編號）的切法改到一半
            seen: 記下人看到的是樂器表的哪一列，與除了它還看到什麼（Sight.of_rows）
        """
        super().__init__()
        self._path_of, self._is_started, self._look = path_of, is_started, seen
        self._voice: Optional[VoiceEntry] = None
        self._is_here = False                            # 這一列有譜，也在這台電腦上
        self._is_lit = False                             # 拖著一份 PDF 經過，放下就補上
        self._present = ""                               # 這一列現在的譜在這台電腦的哪裡；還沒有時是空字串
        self._showing: Optional[Tuple[str, str]] = None  # 現在看的：分譜的編號與檔案
        self._name, self._pages = ShortText("", "strong"), Text("", "muted")
        self._name.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)  # 頁數緊接在名稱後面
        self._cut_words = phrase("cut.start")  # 切到一半的寫「接著切」
        self._cut = PushButton(self._cut_words, self._start_cut, icon_name="cut")
        self._tools: List[Tool] = []
        self._old: Optional[_Old] = None  # 正在看的以前的譜；看現在的時為 None
        self._old_bar = OldScoreBar(self._turn, self.leave_old, lambda: self.restoring.emit(self._old.entry), self.seen)
        self._old_bar.hide()
        self._fold = PushButton(phrase("score.hide"), fold, icon_name="panel")
        self._fold.setFocusPolicy(Qt.TabFocus)  # 滑鼠點了不搶，樂器表的上下鍵照樣能用
        self._ungrouped = Text(phrase("score.ungrouped"), "muted")
        self._group = Choice(phrase("library.section"), ((_UNSET, phrase("library.section.unset")),), _UNSET)
        self._group.chosen.connect(lambda section: self.grouped.emit(self._voice.part_id, section))
        self._view = ScoreView(phrase("score.view"), drawer)
        self._view.opened.connect(self._tell_pages)
        self._view.failed.connect(self._tell_unreadable)
        self._reason = EmptyPlace()
        self._body = QStackedWidget()
        self._body.addWidget(self._view)
        self._body.addWidget(self._reason)
        self._top = band(self._name, self._pages, self._ungrouped, self._group, None, self._fold, ground="base")
        whole = column()
        whole.addWidget(self._top)
        whole.addWidget(self._old_bar)
        whole.addWidget(self._body, 1)
        self.setLayout(whole)
        self.add_tool(Tool(self._cut, lambda _voice: self._is_here, lambda voice: not voice.is_combined))
        self._cut.setFocusPolicy(Qt.StrongFocus)  # 按了就離開這一頁：正在改的名稱先收下

    def add_tool(self, tool: "Tool"):
        """上方多一顆按鈕，排在「收起譜」左邊、先加的在左；看以前的譜時跟其他的一起收起來，因為它們動的是現在那份

        按著的時候看的換成別份了，放開就不算，按鈕自己不必再核對。

        Args:
            tool: 哪一顆，什麼時候有
        """
        tool.button.setFocusPolicy(Qt.TabFocus)  # 同「收起譜」
        tool.button.watch(self.seen)
        before = self._tools[-1].button if self._tools else self._group
        self._tools.append(tool)
        self._top.layout().insertWidget(self._top.layout().count() - 1, tool.button)
        QWidget.setTabOrder(before, tool.button)  # 按 Tab 由左到右
        QWidget.setTabOrder(tool.button, self._fold)
        self._fit()

    @property
    def voice(self) -> Optional[VoiceEntry]:
        """現在看的是樂器表的哪一列"""
        return self._voice

    def seen(self) -> Seen:
        """記下現在看的是哪一份，連同正在看以前的哪一份"""
        return self._look(self._voice, lambda: (self._voice.part_id, self._old.entry.mark if self._old is not None else ""))

    def show_voice(self, voice: VoiceEntry, sections: Sequence[str]):
        """換成樂器表的這一列；還是同一份時留在原本的地方

        Args:
            voice: 樂器表的一列
            sections: 這種樂團有哪幾個聲部組
        """
        is_other = self._voice is None or (voice.part_id, voice.md5) != (self._voice.part_id, self._voice.md5)
        if self._old is not None and is_other:
            self._close_old()
        if is_other:
            self.light(False)  # 拖著的是要給剛剛那一份的
        if self._voice is not None and voice.part_id != self._voice.part_id:
            self.left.emit()
        self._voice = voice
        self._name.set_words(voice_words(voice))
        self._group.offer([(_UNSET, phrase("library.section.unset")), *(
            (section, section_label(section)) for section in sections
        )], _UNSET)
        path = self._present = "" if voice.missing else self._path_of(voice.md5)
        self._is_here = bool(path)
        self._cut.set_kind("main" if voice.is_combined else "plain")  # 還沒切的合併譜，切譜就是這時該做的事
        self._cut_words = phrase("cut.resume" if path and self._is_started(voice.part_id) else "cut.start")
        self._cut.set_words(self._cut_words)
        self._fit()
        if self._old is not None:
            self._old_bar.offer_compare(bool(path))  # 剛抄下來的，現在可以切換著比了
            return
        if path and self._showing == (voice.part_id, path):
            return
        self._showing = (voice.part_id, path) if path else None
        self._pages.set_words("")
        if path:
            self._body.setCurrentIndex(0)
            self._view.show_score(path, skip_cover=not voice.number and not voice.is_combined)
        else:
            self._view.clear()
            self._show_nothing()

    def _show_nothing(self):
        """沒有譜可看：缺譜的說可以拖進來補上，其他是還沒抄下來"""
        if self._voice.has_score:
            self._tell(self._about("score.not_here"))
        else:
            title = self._about("score.missing") if self._voice.missing else phrase("score.none")
            self._tell(title, phrase("score.missing.drop"), "missing_lit" if self._is_lit else "missing")

    # --- 拖一份 PDF 進來補上 ---

    def takes_drop(self, place: QPoint) -> bool:
        """螢幕上這個地方是不是缺譜的看譜區

        Args:
            place: 滑鼠在螢幕的哪裡
        """
        return self.covers(place) and self._voice is not None and not self._voice.has_score and self._old is None

    def covers(self, place: QPoint) -> bool:
        """螢幕上這個地方在這一欄裡，不管看的是什麼"""
        return self.isVisible() and self.rect().contains(self.mapFromGlobal(place))

    def light(self, lit: bool):
        """拖著一份 PDF 經過：放下就補上，整欄都收，所以整欄變色"""
        if lit != self._is_lit:
            self._is_lit = lit
            for part, ground in ((self._top, "base"), (self._reason, "canvas")):
                part.setProperty("ground", "lit" if lit else ground)
                part.style().unpolish(part)
                part.style().polish(part)
            if self._voice is not None and not self._voice.has_score and self._old is None:
                self._show_nothing()

    # --- 看以前的譜 ---

    def show_old(self, entry: ThrownEntry, words: Phrase, path: str, pages: int, is_late: bool):
        """看以前的一份：捲動的位置不動，切換著看得出差在哪

        Args:
            entry: 哪一份，要換回來時交出它
            words: 哪一天換掉或刪掉的
            path: 它在這台電腦的哪裡
            pages: 幾頁
            is_late: 等了一陣子才要到，人可能正在打字：焦點不動；它原本在的按鈕收起來時到「取消」，不到「換回以前的」
        """
        focused = QApplication.focusWidget()
        is_losing = focused is not None and self._top.isAncestorOf(focused)
        self._old = _Old(entry, path)
        self._old_bar.show_old(words, pages, can_compare=bool(self._present))
        self._old_bar.show()
        self._fit()
        self._turn(True)
        if not is_late:
            self._old_bar.focus_restore()
        elif is_losing:
            self._old_bar.focus_cancel()

    def leave_old(self):
        """不看以前的了，回到現在的"""
        self._close_old()
        self._fit()
        self.focus_fold()
        self.left.emit()
        if self._present:
            self._showing = (self._voice.part_id, self._present)
            self._body.setCurrentIndex(0)
            self._view.compare(self._present)
        else:
            self._view.clear()
            self._pages.set_words("")
            self._show_nothing()

    def _close_old(self):
        """收起上方那一條"""
        self._old = None
        self._old_bar.hide()

    @property
    def is_old(self) -> bool:
        """正在看以前的一份"""
        return self._old is not None

    def hideEvent(self, event):
        """去別頁、收起來了；視窗縮到工作列不算"""
        super().hideEvent(event)
        if not event.spontaneous():
            self.left.emit()

    def _turn(self, old: bool):
        """切換看以前的或現在的"""
        self._body.setCurrentIndex(0)
        self._view.compare(self._old.path if old else self._present)

    @property
    def waiting_cut(self) -> Optional[Words]:
        """這個寬度放不下「切譜」、收進「更多」時，那一項寫什麼；看得到或這一列沒有它時為 None"""
        return self._cut_words if self._is_here and self._old is None and self._cut.isHidden() else None

    def _start_cut(self):
        """按了「切譜」"""
        self.cutting.emit(self._voice)

    def focus_fold(self):
        """焦點放到「收起譜」"""
        self._fold.setFocus()

    def resizeEvent(self, event):
        """很窄時不寫頁數，按鈕只留字"""
        super().resizeEvent(event)
        self._fit()

    def event(self, event) -> bool:
        """上面那一排的字變長變短（換語言、換字型）時重新看放得下什麼"""
        handled = super().event(event)
        if event.type() == QEvent.LayoutRequest:
            self._fit()
        return handled

    def refit(self):
        """這一列能做的變了，例如以前的譜滿 30 天了：重新看有哪幾顆按鈕"""
        self._fit()

    def _fit(self):
        """這個寬度寫得下什麼：按鈕都要在，名稱看得到開頭，剩下的依序是頁數、選聲部組的（樂器表的右鍵選單裡也有）與它前面那句話"""
        roomy, now = self.width() >= look.VIEW_ROOM, self._old is None
        tools = [tool for tool in self._tools if now and self._voice is not None and tool.fits(self._voice)]
        buttons = [*([self._fold] if now else []), *(tool.button for tool in tools)]
        self._old_bar.set_narrow(not roomy)
        for each in (self._name, self._pages, self._group, self._ungrouped, *buttons):
            each.ensurePolished()  # 還沒出現過的不知道自己的字級與內距
        left = self.width() - 2 * (look.PAD + look.GAP) - min(self._name.sizeHint().width(), look.NAME_ROOM)
        left -= sum(button.full_width() + look.GAP for button in buttons)
        for button in buttons:
            button.show_icon(roomy and left >= 0)
        spare = [tool.button for tool in tools if tool.can_wait(self._voice)]
        room = self.width() - 2 * look.PAD - look.GAP - min(self._name.sizeHint().width(), look.NAME_ROOM)
        while spare and sum(button.sizeHint().width() + look.GAP for button in buttons) > room:
            buttons.remove(spare.pop(0))
        for button in (self._fold, *(tool.button for tool in self._tools)):
            button.setVisible(button in buttons)  # 看定了才一次開關：先開再關，這一排會一直以為又變了
        is_ungrouped = now and self._voice is not None and bool(self._voice.number) and not self._voice.section
        for each, wanted in ((self._pages, now), (self._group, is_ungrouped), (self._ungrouped, is_ungrouped)):
            needed = max(each.sizeHint().width(), each.minimumSizeHint().width(), each.minimumWidth()) + 2 * look.GAP
            shown = wanted and roomy and left >= needed
            each.setVisible(shown)
            left -= needed if shown else 0
        for each in (self._top, self._old_bar, self):
            each.layout().activate()  # 馬上排好，不等下一輪：拖著視窗邊時才不會疊在一起

    def _tell_pages(self, count: int):
        """打開了，寫上有幾頁"""
        self._pages.set_words(phrase("score.pages", count=count))
        self._fit()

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

    def _tell(self, title: Words, reason: Words = "", ground: str = ""):
        """譜的位置改寫一句話

        Args:
            title: 怎麼了
            reason: 為什麼；說不出來時為空字串
            ground: 缺譜的位置是虛線框，樣式表的 ground
        """
        self._reason.write(title, reason, ground)
        self._body.setCurrentIndex(1)
