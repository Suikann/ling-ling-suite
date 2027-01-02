# -*- coding: utf-8 -*-
"""
沒登入時整理的併進接上的譜庫，跟人說到哪裡了：正在放、放進來多少、拿回去過要不要再放、沒放成的原因

不必問的由譜庫核心自己放（services/catalog_arrivals.py），這裡只說與按了再放。同名要問的在 ui/app/twin_desk.py。
"""
from typing import Any, Callable, Dict, List, Optional, Tuple, TYPE_CHECKING
from PySide6.QtCore import QObject, QTimer
from core.disk_words import why_not_stored
from core.locale import Phrase, phrase
from services.catalog_arrivals import Arrivals, Counted
from services.catalog_core import CatalogCore
from services.catalogs import Catalogs
from services.watch import Watch
from ui.app.messages import Notice
from ui.app.parts import Words

if TYPE_CHECKING:
    from ui.app.window import AppWindow

# 上方提示的鍵：正在放、還沒放的、沒放成的原因、讀不出來
_MOVING, _WAITING, _FAILED, _SOURCE = "arrivals.moving", "arrivals.waiting", "arrivals.failed", "arrivals.source"
# 放多久（毫秒）還沒好才說
_SLOW = 500


def arrival_words(key: str, count: Counted) -> Phrase:
    """幾首、幾場怎麼樣了；其他的只有它時才說，不然跟著曲目與演出

    Args:
        key: 只有曲目時的字串鍵；只有演出、兩種都有、只有其他的是它加上 .concerts、.both、.others
        count: 幾首、幾場
    """
    kind = ".others"
    if count.pieces or count.concerts:
        kind = "" if not count.concerts else ".both" if count.pieces else ".concerts"
    return phrase(f"{key}{kind}", pieces=count.pieces, concerts=count.concerts)


def failure_words(now: Arrivals) -> List[Words]:
    """沒放成的原因，一件一句；寫不進這台電腦的先說"""
    found: List[Words] = [phrase("arrivals.failed", error=why_not_stored(now.error))] if now.error is not None else []
    if len(now.unreadable) == 1:
        found.append(phrase("arrivals.unreadable", title=now.unreadable[0]))
    elif now.unreadable:
        found.append(phrase("arrivals.unreadable.several", count=len(now.unreadable)))
    return found


def kept_words(catalogs: Catalogs) -> Optional[Tuple[Phrase, Phrase]]:
    """沒登入時整理的放在別的譜庫了，或看不出放過沒有：（怎麼說，要放進這裡的按鈕叫什麼）；沒有這回事時為 None"""
    if catalogs.is_unsure:
        return phrase("arrivals.unsure"), phrase("arrivals.here")
    name = catalogs.kept_in
    if name is None:
        return None
    return phrase("arrivals.kept", name=name) if name else phrase("arrivals.kept.unnamed"), phrase("arrivals.here_too")


class ArrivalDesk(QObject):
    """沒登入時整理的那一份"""

    def __init__(self, core: CatalogCore, window: "AppWindow", source_path: str, work: Callable[[Callable[[Watch], Any]], bool]):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；提示經它的 set_notice
            source_path: 那一份讀不出來時，檔案在哪裡；沒事時為空字串
            work: 在背景放，說得出第幾份；正在做別的時回傳 False
        """
        super().__init__(window)
        self._core, self._window, self._work = core, window, work
        self._told: Dict[str, Optional[Words]] = {}  # 上方各寫著什麼，連同按過「先不理」的
        self._is_moving = False
        self._slow = QTimer(self, singleShot=True, interval=_SLOW)
        self._slow.timeout.connect(self._tell_moving)
        if source_path:
            window.set_notice(_SOURCE, Notice(phrase("arrivals.source", path=source_path), urgent=True))

    def tell(self):
        """照現在的說；說的還是同樣的時不動它，人先不理的不再提"""
        now = self._core.arrivals
        if now.progress is None:
            self._slow.stop()
            if self._is_moving:
                self._is_moving = False
                self._window.set_notice(_MOVING, None)
        elif self._is_moving:
            self._window.retell(_MOVING, self._progress_words())
        elif not self._slow.isActive():
            self._slow.start()
        waiting, reasons = now.waiting, failure_words(now)
        self._put(_WAITING, arrival_words("arrivals.waiting", waiting) if any(waiting) else None, "arrivals.bring")
        self._put(_FAILED, reasons[0] if reasons else None, "status.retry", urgent=True)

    def words_of_arrived(self) -> Optional[Tuple[Words, bool]]:
        """剛自己放進來了多少，要在下方說的，與能不能從那句話復原；沒有時為 None。拿過就不再給"""
        arrived = self._core.take_arrived()
        return (arrival_words("arrivals.placed", arrived.count), arrived.is_last) if arrived else None

    def stop(self):
        """換成別的譜庫了：提示都收走"""
        self._slow.stop()
        for key in (_MOVING, _WAITING, _FAILED, _SOURCE):
            self._window.set_notice(key, None)

    def _put(self, key: str, words: Optional[Words], action: str, urgent: bool = False):
        """上方放一條，附一顆再放一次的按鈕；沒有要說的時收走。本來就有的只換字：按著的按鈕留著，按過「先不理」的不再跳出來"""
        before, self._told[key] = self._told.get(key), words
        if words is None and before is not None:
            self._window.set_notice(key, None)
        elif words is not None and before is None:
            self._window.set_notice(key, Notice(words, ((phrase(action), self.bring),), urgent=urgent))
        elif words != before:
            self._window.retell(key, words)

    def bring(self):
        """按了「放進來」或「再試一次」"""
        if not self._work(self._core.bring_waiting):
            self._window.say(phrase("twin.busy"))

    def _progress_words(self) -> Phrase:
        """正在放第幾份"""
        progress = self._core.arrivals.progress
        return phrase("arrivals.progress", done=progress.done, total=progress.total)

    def _tell_moving(self):
        """放了一會兒還沒好：在上方說"""
        if self._core.arrivals.progress is not None:
            self._is_moving = True
            self._window.set_notice(_MOVING, Notice(self._progress_words()))
