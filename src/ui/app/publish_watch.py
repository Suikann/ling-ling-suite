# -*- coding: utf-8 -*-
"""
在別頁時也看得到的發譜：發到一半停下來的在上方提示、發好了在下方說一句、關視窗前還在發的先留著

停下來的記在這台電腦（PublishDesk.unfinished），關掉再開還會提示；人已經在那一場的發譜頁時不重複。「先不理」是不接著發了。
主視窗建一個，換譜庫時以 use 換成新的那一個。
"""
from typing import Any, Callable, Dict, Optional, Tuple, TYPE_CHECKING

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication

from core.locale import phrase
from core.publish_state import Unfinished
from services.huaxia_trouble import Halt
from services.publish_desk import Ended, PublishDesk, Unnamed
from ui.app.doing import do
from ui.app.huaxia_sign_in import HuaXiaSignIn
from ui.app.huaxia_words import kept_words
from ui.app.messages import Notice
from ui.app.parts import Words

if TYPE_CHECKING:
    from ui.app.window import AppWindow

# 上方提示的鍵：每一場發到一半的、資料夾沒有寫進去的、還在發就要關視窗的
_UNFINISHED, _NOT_PLACED, _CLOSING = "distribute.unfinished.{}", "distribute.not_placed.{}", "distribute.closing"
_KEPT = "distribute.kept.{}"  # 別人在華夏上改過、先留著沒動的人數
# 發到一半的排在最前面
_RANK = 0


class PublishWatch(QObject):
    """看著現在這個譜庫的發譜"""

    changed = Signal()   # 讀好了、發好一首、停下來了；在主執行緒
    _told = Signal()     # 工作檯在哪個執行緒通知不一定，經它回到主執行緒

    def __init__(self, window: "AppWindow", sign_in: HuaXiaSignIn, open_concert: Callable[[str], Any]):
        """
        Args:
            window: 主視窗；要跟人說的話經它的 say 與 set_notice
            sign_in: 登入華夏
            open_concert: 到一場的發譜頁
        """
        super().__init__(window)
        self._window, self._sign_in, self._open_concert = window, sign_in, open_concert
        self._desk: Optional[PublishDesk] = None
        self._stop_listening: Callable[[], None] = lambda: None
        self._opened = ""              # 人在哪一場的發譜頁；不在時為空字串
        self._shown: Dict[str, Tuple] = {}  # 提示著的：哪一場 → 提示上寫的是什麼
        self._is_closing = self._is_waiting = False
        self._asked: Optional[bool] = None  # 問了要不要關的那一條，寫的是不是在等發完；沒有在問時為 None
        self._told.connect(self._look, Qt.QueuedConnection)

    def use(self, desk: PublishDesk):
        """看著另一個譜庫的"""
        self._stop_listening()
        for concert_id in self._shown:
            self._window.set_notice(_UNFINISHED.format(concert_id), None)
        self._shown.clear()
        self._desk = desk
        self._stop_listening = desk.subscribe(self._told.emit)
        self.show_unfinished()

    def leave(self):
        """視窗關了"""
        self._stop_listening()

    def stay_on(self, concert_id: str):
        """人到了一場的發譜頁，那一場不重複提示；離開時是空字串"""
        if concert_id != self._opened:
            self._opened = concert_id
            self.show_unfinished()

    # --- 上方與下方 ---

    def show_unfinished(self):
        """每一場發到一半的各一條；沒有變的不動，按到一半、焦點停著的按鈕才不會不見"""
        left = {
            each.concert_id: (each, self._desk.name_of(each.concert_id)) for each in self._desk.unfinished
            if each.concert_id != self._opened
        }
        for concert_id in self._shown.keys() - left.keys():
            self._window.set_notice(_UNFINISHED.format(concert_id), None)
        for concert_id, told in left.items():
            if self._shown.get(concert_id) != told:
                self._window.set_notice(_UNFINISHED.format(concert_id), self._notice(*told))
        self._shown = left

    def _notice(self, each: Unfinished, name: str) -> Notice:
        """一場發到一半的：為什麼停下來、還有幾首、可以怎麼辦；name 是演出名稱"""
        kind = {
            Halt.OFFLINE.value: "offline", Halt.SIGNED_OUT.value: "sign_in", Halt.EXPIRED.value: "sign_in",
            Halt.NOT_OFFICER.value: "look", Halt.NO_FUNCTION.value: "look", Halt.WRONG_VERSION.value: "look",
            Halt.REJECTED.value: "refused",
        }.get(each.why, "stopped")
        go_on = (phrase("distribute.go_on"), lambda: self._go_on(each.concert_id))
        action = {
            "sign_in": (phrase("distribute.sign_in_and_go_on"), lambda: self._sign_in_first(each.concert_id)),
            "look": (phrase("distribute.look"), lambda: self._open_concert(each.concert_id)),
            "refused": (phrase("distribute.look"), lambda: self._open_concert(each.concert_id)),
        }.get(kind, go_on)
        return Notice(
            phrase(f"distribute.unfinished.{kind}", name=name, count=len(each.left)), (action,), urgent=True,
            dismissed=lambda: self._desk.give_up(each.concert_id), rank=_RANK,
        )

    def _look(self):
        """工作檯有變了：發完的說一句，發到一半的提示，等著關的看能不能關"""
        ended = self._desk.take_ended()
        if ended is not None:
            self._say(ended)
        self.show_unfinished()
        if self._is_closing:
            self._show_closing()
        self.changed.emit()

    def _say(self, ended: Ended):
        """發完了"""
        if ended.trouble is None:
            words: Words = phrase("distribute.done", name=ended.name, count=ended.count) if ended.count else (
                phrase("distribute.updated") if ended.is_placed and not ended.failures else ""
            )
            if words:
                self._window.say(words)
        if ended.count or ended.kept:
            key = _KEPT.format(ended.concert_id)
            self._window.set_notice(key, None)  # 上次按過「先不理」的是另一件事
            self._window.set_notice(key, Notice(
                kept_words(ended.name, ended.kept), ((phrase("distribute.look"), lambda: self._look_at_kept(ended.concert_id)),),
            ) if ended.kept else None)
        key = _NOT_PLACED.format(ended.concert_id)
        is_missing = ended.trouble is None and not ended.is_placed
        self._window.set_notice(key, Notice(
            phrase("distribute.not_placed", name=ended.name), ((phrase("distribute.retry"), lambda: self._place_again(ended.concert_id)),),
            urgent=True,
        ) if is_missing else None)

    def _look_at_kept(self, concert_id: str):
        """到那一場的發譜頁選要照哪一邊"""
        self._window.set_notice(_KEPT.format(concert_id), None)
        self._open_concert(concert_id)

    # --- 接著發 ---

    def start(self, action: Callable[[], Any]):
        """開始發；正在發別場、沒取名、寫不進這台電腦時說原因

        Args:
            action: PublishDesk 的 start、go_on 或 place_again
        """
        if self._desk.run is not None:
            self._window.say(phrase("distribute.wait", name=self._desk.run.name))
            return
        try:
            do(self._window, action, lambda _nothing: None, "concerts.gone")
        except Unnamed:
            self._window.say(phrase("distribute.unnamed"))

    def _go_on(self, concert_id: str):
        """接著發"""
        self.start(lambda: self._desk.go_on(concert_id))

    def _place_again(self, concert_id: str):
        """只更新資料夾與公演行程"""
        self._window.set_notice(_NOT_PLACED.format(concert_id), None)
        self.start(lambda: self._desk.place_again(concert_id))

    def _sign_in_first(self, concert_id: str):
        """到那一場的發譜頁登入：看得到在等瀏覽器、停得下來，沒登入成的原因也在那裡；登入好了接著發"""
        self._open_concert(concert_id)
        self._sign_in.start(lambda: self._go_on(concert_id))

    # --- 關視窗 ---

    def may_close(self) -> bool:
        """視窗現在能不能關；還在發的先留著，在上方問，再按一次關閉就直接關。系統要關機時不擋"""
        if self._desk.run is None or self._is_closing or QGuiApplication.instance().isSavingSession():
            return True
        self._is_closing = True
        self._show_closing()
        return False

    def _show_closing(self):
        """還有幾首沒發完；發完了就收走，選了發完再關的就關"""
        run = self._desk.run
        if run is None:
            waited, self._is_closing, self._is_waiting, self._asked = self._is_waiting, False, False, None
            self._window.set_notice(_CLOSING, None)
            if waited:
                self._window.close()
            return
        now = (phrase("window.leaving.now"), self._window.close)
        words = phrase("distribute.closing.waiting" if self._is_waiting else "distribute.closing", count=len(run.ids) - len(run.done))
        if self._asked is self._is_waiting:
            self._window.retell(_CLOSING, words)  # 只是又發好一首，按鈕留在原地
            return
        self._asked = self._is_waiting
        self._window.set_notice(_CLOSING, Notice(
            words, (now,) if self._is_waiting else ((phrase("distribute.closing.wait"), self._wait), now), urgent=not self._is_waiting,
            dismissed=self._stay, rank=_RANK,
        ))

    def _wait(self):
        """發完再關"""
        self._is_waiting = True
        self._show_closing()

    def _stay(self):
        """按了「先不理」：不關了，下次要關再問一次"""
        self._is_closing = self._is_waiting = False
        self._asked = None
        self._window.set_notice(_CLOSING, None)
