# -*- coding: utf-8 -*-
"""
換譜庫之前：剛拿回去的先從原本的譜庫拿掉，才打開另一個

沒登入時整理的放進了選錯的譜庫，按了「復原」馬上換一個：刪除還沒送到 Google 就走的話，兩個譜庫各有一份。所以先等它送完，在上方說；人不
等的可以現在就打開，按「先不理」是不換了。斷線、登入過期時等不到，照樣打開，說出原本那個還留著哪幾首：下次連上、打開它才會拿掉。
"""
from typing import Callable, Optional, Sequence, Tuple
from core.catalog_models import FoundCatalog
from core.locale import Phrase, phrase
from services.catalogs import Catalogs
from ui.app.messages import Notice

# 上方提示的鍵：正在等，與打開之後原本那個還留著的
_WAITING, _LEFT = "switching.waiting", "switching.left"
# 還留著的寫出幾首，再多的只寫有幾首
_LISTED = 5


class Switching:
    """換到另一個譜庫"""

    def __init__(
        self, catalogs: Catalogs, set_notice: Callable[[str, Optional[Notice]], None], go: Callable[[FoundCatalog, bool], None],
    ):
        """
        Args:
            catalogs: 這台電腦上的譜庫
            set_notice: 主視窗的 set_notice
            go: 換過去：（選了哪一個，是不是剛開的），那裡換之前呼叫 leave
        """
        self._catalogs, self._set_notice, self._go = catalogs, set_notice, go
        self._wanted: Optional[Tuple[FoundCatalog, bool]] = None  # 等著要換的
        self._is_going = False                                    # 正在換，不再等

    def waits(self, found: FoundCatalog, is_new: bool) -> bool:
        """人選了一個：剛拿回去的還沒從原本的譜庫拿掉、放著就會送完時，等一下再換；不必等時回傳 False"""
        core = self._catalogs.core
        if self._is_going or not core.still_on_google or not self._catalogs.status.will_send:
            return False
        self._wanted = found, is_new
        self._set_notice(_WAITING, Notice(
            phrase("switching.waiting", name=found.name), ((phrase("switching.now"), self._open),), dismissed=self._give_up,
        ))
        core.send_now()
        return True

    def refresh(self):
        """狀態變了：拿掉了、等不到了就換過去"""
        if self._wanted is not None and not self._catalogs.status.will_send:
            self._open()

    def leave(self) -> Callable[[], None]:
        """要換了；回傳換好之後呼叫的：說出原本那個還留著哪幾首"""
        left, name = self._catalogs.core.still_on_google, self._catalogs.core.name
        self._give_up()

        def tell():
            """換好了；上一次換的那句話收走"""
            self._set_notice(_LEFT, None)
            if left:
                self._set_notice(_LEFT, Notice(_left_words(name, left)))
        return tell

    def _open(self):
        """換過去"""
        wanted, self._is_going = self._wanted, True
        self._give_up()
        try:
            self._go(*wanted)
        finally:
            self._is_going = False

    def _give_up(self):
        """不等了：按了「先不理」是不換了"""
        self._wanted = None
        self._set_notice(_WAITING, None)


def _left_words(name: str, titles: Sequence[str]) -> Phrase:
    """原本的譜庫還留著哪幾首"""
    listed = tuple(phrase("switching.title", title=title) for title in titles[:_LISTED])
    values = {"name": name or phrase("google.unnamed"), "titles": listed}
    return phrase("switching.left", **values) if len(titles) <= _LISTED else phrase("switching.left.more", **values, count=len(titles))
