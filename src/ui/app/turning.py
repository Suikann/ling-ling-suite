# -*- coding: utf-8 -*-
"""
旋轉：「更多」裡打開，看譜的位置換成每一頁排在一起（ui/app/turn_sheet.py），上面多一條「整份」左轉、右轉與「完成」

按了馬上看到，由譜庫核心記著（CatalogCore.rotating）；離開那一份、按「完成」、去別頁、關視窗，或停手一陣子才存成一份新的譜。
點樂器表的下一份接著轉，按「完成」或點到沒有譜的聲部才結束。

使用範例：
    turning = Turning(core, window, pane, drawer, lit)
    turning.start()
    turning.save()        # 要離開、要關閉了
"""
from typing import TYPE_CHECKING, Any, Callable, Optional, Sequence, Tuple

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QFrame

from core.catalog_constants import SHEET_PARTS
from core.catalog_view import VoiceEntry
from core.disk_words import why_not_stored
from core.locale import phrase
from core.score_turns import TURN_LEFT, TURN_RIGHT
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from services.page_drawer import PageDrawer
from services.rotate_desk import CannotTurn
from ui.app import look
from ui.app.messages import Notice
from ui.app.parts import PushButton, Text, row
from ui.app.score_pane import Mode, ScorePane
from ui.app.turn_sheet import TurnSheet
from ui.app.voice_rows import score_words

if TYPE_CHECKING:
    from ui.app.window import AppWindow

# 上方提示的鍵：轉好的還沒存下來、關掉就不見了、檔案有問題轉不了
NOT_TURNED, _CLOSING, _BROKEN = "score.not_turned", "score.not_turned.closing", "score.cannot_turn"
# 停手幾秒就存：當掉不會少（每一下都記著），存早了一份譜會分成好幾份以前的譜，也就不能一下一下復原
SAVE_AFTER_SECONDS = 30


class Turning(QObject):
    """看譜那一欄的旋轉"""

    def __init__(
        self, core: CatalogCore, window: "AppWindow", pane: ScorePane, drawer: PageDrawer, lit: Callable[[bool], Any],
    ):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；要跟人說的話經它的 say 與 set_notice
            pane: 看譜那一欄
            drawer: 畫譜的行程
            lit: 開始（True）或結束了，「更多」跟著亮
        """
        super().__init__(pane)
        self._core, self._window, self._pane, self._lit = core, window, pane, lit
        self._not_stored = ""     # 上方說著還沒存下來的是哪一份（分譜的編號）
        self._is_closing = False  # 說過關掉就不見了，再按一次關閉就直接關
        self._broken: Optional[Tuple[str, str]] = None  # 上方說著轉不了的是哪一份：分譜的編號與內容（MD5）
        self._sheet = TurnSheet(drawer, pane.seen)
        self._sheet.turned.connect(self._turn)
        self._sheet.opened.connect(pane.tell_pages)
        self._sheet.failed.connect(self.finish)  # 打不開的，看譜那邊會說為什麼
        self._left = self._whole_button("turn.left", "turn.whole.left", TURN_LEFT)
        self._right = self._whole_button("turn.right", "turn.whole.right", TURN_RIGHT)
        self._done = PushButton(phrase("turn.done"), self.finish, "main")
        bar = QFrame()
        bar.setProperty("ground", "side")
        self._whole = Text(phrase("turn.whole"), "muted")
        line = row(self._whole, self._left, self._right, None, self._done, margin=look.PAD)
        line.setContentsMargins(look.PAD, look.SECTION_GAP, look.PAD, look.SECTION_GAP)  # 跟上面那一排按鈕分得開
        bar.setLayout(line)
        self._mode = Mode(bar, self._left, self.finish, self._sheet, keeps_tools=True, fit=self._fit)
        self._is_on = False
        self._rest = QTimer(self)
        self._rest.setSingleShot(True)
        self._rest.setInterval(SAVE_AFTER_SECONDS * 1000)
        self._rest.timeout.connect(self.save)
        pane.showing.connect(self._show)
        pane.left.connect(self._leave_page)

    def _whole_button(self, words: str, spoken: str, angle: int) -> PushButton:
        """整份一起轉的一顆

        Args:
            words: 上面的字
            spoken: 螢幕閱讀器唸什麼
            angle: 順時針幾度
        """
        icon_name = "turn_left" if angle == TURN_LEFT else "turn_right"
        button = PushButton(phrase(words), lambda: self._turn(self._sheet.pages, angle), icon_name=icon_name, spoken=phrase(spoken))
        button.watch(self._pane.seen)
        return button

    def _fit(self, narrow: bool, fold_width: int):
        """窄的時候只留字；「完成」跟正上方的「收起譜」一樣寬"""
        for button in (self._left, self._right):
            button.show_icon(not narrow)
        others = sum(each.sizeHint().width() + look.GAP for each in (self._whole, self._left, self._right))
        room = self._pane.width() - 2 * look.PAD - others  # 最窄的時候字很寬也放得下
        self._done.setFixedWidth(max(min(fold_width, room), self._done.minimumSizeHint().width()))

    @property
    def is_on(self) -> bool:
        """正在轉"""
        return self._is_on

    @property
    def sheet(self) -> TurnSheet:
        """排好的每一頁"""
        return self._sheet

    def start(self):
        """開始轉現在看的這一份"""
        self._is_on = True
        self._lit(True)
        self._pane.enter(self._mode)
        self._show(self._pane.voice, self._core.score_path(self._pane.voice.md5))

    def finish(self):
        """轉完了：存好，回到平常看譜。存不下來的留在這裡，轉好的樣子才還看得到"""
        if self._is_on and self.save():
            self._is_on = False
            self._rest.stop()
            self._lit(False)
            self._pane.leave_mode()
            self._sheet.clear()

    def save(self) -> bool:
        """轉到一半的存成一份新的譜；沒有要存的時什麼都不做

        Returns:
            沒有還沒存的了
        """
        desk = self._core.rotating
        self._rest.stop()
        if desk.on_desk and not desk.waiting:
            return True  # 按過的都復原掉了：沒有要存的，還能重做
        try:
            desk.save()
        except CannotTurn:
            pass  # refresh 會說
        except OSError as error:
            self._tell_not_stored(error)
            return False
        self.refresh()
        return True

    def is_safe(self) -> bool:
        """現在離開不會弄丟轉到一半的：存好了，或存不成、但記在這台電腦了，下次打開會接著存；都不行的在上方說了"""
        return self.save() or self._core.rotating.not_kept is None

    def may_close(self) -> bool:
        """視窗現在能不能關：轉到一半的關掉會不見時先留著，說是哪一份；再按一次關閉就直接關。系統要關機時不擋"""
        if self.is_safe() or self._is_closing or QGuiApplication.instance().isSavingSession():
            return True

        self._is_closing = True
        self._window.set_notice(NOT_TURNED, None)
        self._window.set_notice(_CLOSING, Notice(
            phrase("turn.closing", score=score_words(self._core.view, self._core.rotating.waiting)),
            ((phrase("window.leaving.now"), self._window.close),), urgent=True, dismissed=self._stop_closing,
        ))
        return False

    def stop(self):
        """不看這個譜庫了：存好，上方說的收走"""
        self.save()
        for key in (NOT_TURNED, _CLOSING, _BROKEN):
            self._window.set_notice(key, None)

    def refresh(self):
        """譜庫改了：沒存下來的後來存好了，提示就收走；轉不了的說是哪一份，換過了才收走"""
        if self._not_stored and self._core.rotating.waiting != self._not_stored:
            self._not_stored = ""
            self._window.set_notice(NOT_TURNED, None)
            self._stop_closing()
        for part_id in self._core.rotating.take_lost():  # 可能是接著改別的、背後換了同一份時才發現的
            self._broken = part_id, self._core.view.rows[SHEET_PARTS].get(part_id, {}).get("md5", "")
            words = phrase("turn.failed", score=score_words(self._core.view, part_id))
            self._window.set_notice(_BROKEN, Notice(words, urgent=True))
        if self._broken is not None and not self._core.is_current(*self._broken):
            self._broken = None
            self._window.set_notice(_BROKEN, None)

    def _tell_not_stored(self, error: OSError):
        """在上方說轉到一半的是哪一份、為什麼還沒存下來"""
        self._not_stored = self._core.rotating.waiting
        words = score_words(self._core.view, self._not_stored)
        self._window.set_notice(NOT_TURNED, Notice(phrase("turn.not_stored", score=words, error=why_not_stored(error)), urgent=True))

    def _stop_closing(self):
        """不關了，或關了也不會不見：下次要關時會不見的再說一次"""
        self._is_closing = False
        self._window.set_notice(_CLOSING, None)

    def _turn(self, pages: Sequence[int], angle: int):
        """按了轉

        Args:
            pages: 哪幾頁（從 0 起算）
            angle: 順時針幾度
        """
        voice, desk = self._pane.voice, self._core.rotating
        if not pages:
            return
        try:
            desk.turn(voice.part_id, voice.md5, pages, angle)
        except NotThere:
            self._window.say(phrase("score.changed"))
        except CannotTurn:
            pass  # 是上一份，refresh 會說
        except OSError as error:  # 上一份還存不下來，這一下沒有做
            self._tell_not_stored(error)
        else:
            self._rest.start()  # 從最後一下算起
            if desk.not_kept is not None:  # 轉了，只是現在當掉就不見了
                self._tell_not_stored(desk.not_kept)
            else:
                self._stop_closing()

    def _show(self, _voice: VoiceEntry, _path: str):
        """看譜那一欄重寫好了：換了一份就把上一份存好，接著轉這一份；沒有譜可轉就結束"""
        waiting = self._core.rotating.waiting
        if waiting and (not self._is_on or waiting != self._pane.voice.part_id):
            self.save()  # 存好會再重寫一次，以現在的為準
        if not self._is_on:
            return
        voice = self._pane.voice
        path = self._core.score_path(voice.md5)
        if not path:
            self.finish()
            return
        md5, angles = self._core.rotating.look(voice.part_id, voice.md5)
        source = self._core.score_path(md5)  # 存好的前後都從同一份畫，畫面才不會閃
        if source:
            self._sheet.show_score((voice.part_id, md5), source, dict(angles))
        else:
            self._sheet.show_score((voice.part_id, voice.md5), path, self._core.rotating.angles(voice.part_id))
        if self._core.rotating.waiting and not self._rest.isActive():  # 復原、重做的；背後改了別的不重新算
            self._rest.start()

    def _leave_page(self):
        """人去別頁了，或收起譜了"""
        if not self._pane.isVisible():
            self.save()
