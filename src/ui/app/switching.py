# -*- coding: utf-8 -*-
"""
換譜庫之前：剛拿回去的先從原本的譜庫拿掉，才打開另一個

沒登入時整理的放進了選錯的譜庫，按了「復原」馬上換一個：刪除還沒送到 Google 就走的話，兩個譜庫各有一份。所以先等試算表的列、Drive 上的
譜與空的資料夾都拿掉，在上方說還剩幾份；人不等的可以現在就打開，按「先不理」是不換了。斷線、登入過期時等不到，照樣打開，說出原本那個還留著
幾份、哪幾首：下次連上、打開它才會拿掉。

等好了人卻正在匯入、切譜、匯出或發譜時，做完自己換過去；有別的事擋著的（打的字存不下來、借給誰沒有記成），原因由那裡說，這一條留著，好了再按。
"""
from typing import Callable, Optional, Sequence, Tuple
from PySide6.QtCore import QTimer
from core.catalog_models import FoundCatalog
from core.locale import Phrase, phrase
from services.catalog_core import Emptying
from services.catalogs import Catalogs
from ui.app.messages import Notice
from ui.app.parts import Words

# 上方提示的鍵：正在等，與打開之後原本那個還留著的
_WAITING, _LEFT = "switching.waiting", "switching.left"
# 人手上的事做完了沒有，多久看一次（毫秒）
_AGAIN = 300
# 還留著的寫出幾首，再多的只寫有幾首
_LISTED = 5


class Switching:
    """換到另一個譜庫"""

    def __init__(
        self, catalogs: Catalogs, set_notice: Callable[[str, Optional[Notice]], None], retell: Callable[[str, Words], None],
        is_free: Callable[[], bool], go: Callable[[FoundCatalog, bool], bool],
    ):
        """
        Args:
            catalogs: 這台電腦上的譜庫
            set_notice: 主視窗的 set_notice
            retell: 主視窗的 retell
            is_free: 手上沒有要先做完才能換的事
            go: 換過去：（選了哪一個，是不是剛開的），那裡換之前呼叫 leave；沒換成時說出為什麼，回傳 False
        """
        self._catalogs, self._set_notice, self._retell = catalogs, set_notice, retell
        self._is_free, self._go = is_free, go
        self._wanted: Optional[Tuple[FoundCatalog, bool]] = None  # 等著要換的
        self._is_going = False   # 正在換，不再等
        self._is_hurried = False  # 人按了「現在就打開」
        self._is_held = False    # 有別的事擋著，等人再按
        self._again = QTimer(singleShot=True, interval=_AGAIN)
        self._again.timeout.connect(self.refresh)

    def waits(self, found: FoundCatalog, is_new: bool) -> bool:
        """人選了一個：剛拿回去的還沒從原本的譜庫拿掉、放著就會送完時，等一下再換；不必等時回傳 False"""
        core = self._catalogs.core
        if self._is_going or not core.is_taking_back or not (now := core.emptying).is_going:
            return False
        self.stop()
        self._wanted = found, is_new
        self._set_notice(_WAITING, Notice(self._words(now), ((phrase("switching.now"), self._hurry),), dismissed=self.stop))
        core.send_now()
        return True

    def refresh(self):
        """狀態變了：還剩幾份跟著改，拿完了、等不到了就換過去；人手上的事還沒做完時等它做完"""
        if self._wanted is None or self._is_held:
            return
        now = self._catalogs.core.emptying
        if now.is_going and not self._is_hurried:
            self._retell(_WAITING, self._words(now))
        elif self._is_free():
            self._open()
        else:
            self._retell(_WAITING, phrase("switching.after", name=self._wanted[0].name))
            self._again.start()

    def _words(self, now: Emptying) -> Phrase:
        """等著的時候寫什麼"""
        key = "switching.busy" if now.is_busy and now.files else "switching.waiting.files" if now.files else "switching.waiting"
        return phrase(key, name=self._wanted[0].name, files=now.files)

    def leave(self) -> Callable[[], None]:
        """要換了；回傳換好之後呼叫的：說出原本那個還留著幾份、哪幾首"""
        core = self._catalogs.core
        files = core.emptying.files if core.is_taking_back else 0
        words = _left_words(core.name, files, core.still_on_google)
        self.stop()

        def tell():
            """換好了；上一次換的那句話收走"""
            self._set_notice(_LEFT, None)
            if words is not None:
                self._set_notice(_LEFT, Notice(words))
        return tell

    def stop(self):
        """不等了：換過去了、關視窗了，或按了「先不理」不換了"""
        self._again.stop()
        self._wanted, self._is_hurried, self._is_held = None, False, False
        self._set_notice(_WAITING, None)

    def _hurry(self):
        """按了「現在就打開」；手上的事還沒做完時由主視窗說，做完自己換"""
        self._is_hurried = True
        self._open()

    def _open(self):
        """換過去；沒換成的留著這一條"""
        wanted, is_free, self._is_going = self._wanted, self._is_free(), True
        try:
            is_open = self._go(*wanted)
        finally:
            self._is_going = False
        if not is_open:
            self._is_held = is_free
            if is_free:
                self._retell(_WAITING, phrase("switching.held", name=wanted[0].name))
            else:
                self.refresh()


def _left_words(name: str, files: int, titles: Sequence[str]) -> Optional[Phrase]:
    """原本的譜庫還留著什麼；沒有時為 None。曲名排在最後：視窗窄時先截掉的是它

    Args:
        name: 那個譜庫叫什麼
        files: Drive 上還有幾份譜
        titles: 試算表上還有哪幾首
    """
    listed = tuple(phrase("switching.title", title=title) for title in titles[:_LISTED])
    names = phrase("switching.titles.more", titles=listed, count=len(titles)) if len(titles) > _LISTED else listed
    key = "switching.left" if files and titles else "switching.left.files" if files else "switching.left.titles"
    return phrase(key, name=name or phrase("google.unnamed"), files=files, titles=names) if files or titles else None
