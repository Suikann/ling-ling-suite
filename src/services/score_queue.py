# -*- coding: utf-8 -*-
"""
一份一份做的背景工作：抄譜（services/catalog_mirror.py）、傳譜（services/catalog_uploads.py）與 Drive 的垃圾桶
（services/catalog_trash.py）共用

有哪些要做、怎麼做由各自給；這裡管同時做幾份、哪幾份正在做、沒做成的怎麼辦：

    - 每一件都會碰到的原因（連不上、寫不進這台電腦等）由 services/google_link.py 全部停下來
    - 再試可能就好的（Google 沒有照平常回應等）排到最後再試，一共 ATTEMPTS 次
    - 試夠了，或再試也沒有用的列在 failed，其他的不受影響；下一輪（start）從頭再試

鎖用連線的（GoogleLink.lock）。

使用範例：
    queue = ScoreQueue(link, phrase("catalog.action.upload"), WHY, waiting, upload, changed)
    queue.go_on()                      # 還有要做的就排進背景工作
    raise Refused(Why.BROKEN)          # upload(turn, score) 裡：這一份做不成
"""
from typing import Callable, Dict, Generic, Hashable, List, Mapping, Optional, Protocol, Sequence, TypeVar

from core.catalog_errors import CatalogErrorKind, as_catalog_error
from core.catalog_scores import ScorePlace
from core.catalog_status import Why
from core.locale import Phrase
from services.google_link import ATTEMPTS, GoogleLink, Turn
from services.jobs import Lane

# 再試可能就好的
_PASSING = frozenset({Why.NO_ANSWER, Why.DAMAGED, Why.NO_FOLDER})


class Score(Protocol):
    """要做的一份"""

    @property
    def key(self) -> Hashable:
        """哪一份的哪個內容：換了內容就是另一份"""

    @property
    def place(self) -> ScorePlace:
        """在譜庫的哪裡"""


S = TypeVar("S", bound=Score)


class Refused(Exception):
    """這一份做不成的原因，不是 Google 說的"""

    def __init__(self, why: Why):
        """
        Args:
            why: 原因
        """
        super().__init__(why.value)
        self.why = why


class ScoreQueue(Generic[S]):
    """一種一份一份做的事；每個方法都可以在任何執行緒呼叫"""

    def __init__(
        self, link: GoogleLink, action: Phrase, whys: Mapping[CatalogErrorKind, Why], waiting: Callable[[], Sequence[S]],
        do: Callable[[Turn, S], None], changed: Callable[[], None],
    ):
        """
        Args:
            link: 跟 Google 之間的連線
            action: 在做什麼，寫進紀錄檔
            whys: Google 說的原因 → 這一份為什麼沒做成；不在裡面的是沒有照平常回應
            waiting: 現在做得了的每一份，依先後，不必管哪幾份正在做、做不成了；拿著 lock 時呼叫
            do: 做一份；做不成時丟出 Refused 或 CatalogError、OSError
            changed: 做完了一份，不管成不成
        """
        self._link, self._lock, self._action, self._whys = link, link.lock, action, whys
        self._waiting, self._do, self._changed = waiting, do, changed
        self.failed: Dict[Hashable, Why] = {}  # 做不成的，與為什麼
        self._attempts: Dict[Hashable, int] = {}
        self._running: Dict[Hashable, S] = {}  # 這一輪正在做的
        self._workers = 0                      # 這一輪排了幾份

    @property
    def running(self) -> List[S]:
        """正在做的"""
        with self._lock:
            return list(self._running.values())

    def begin(self) -> None:
        """新的一輪：做不成的再試；拿著 lock 時呼叫"""
        self.failed.clear()
        self._attempts.clear()
        self._running, self._workers = {}, 0  # 上一輪還在做的，做完改的是它自己的那一份

    def left(self, scores: Sequence[S]) -> List[S]:
        """scores 裡沒有在做、也不是做不成的"""
        with self._lock:
            return [each for each in scores if each.key not in self.failed and each.key not in self._running]

    def go_on(self) -> None:
        """還有要做的就排進背景工作，同時做的不超過這一條的寬度"""
        with self._lock:
            more = max(min(Lane.SCORES.width - self._workers, len(self.left(self._waiting()))), 0)
            self._workers += more
            for _worker in range(more):
                self._link.run(Lane.SCORES, self._do_next)

    def give_up(self, turn: Turn, key: Hashable, why: Why) -> None:
        """這一份沒做成：再試可能就好的排到最後，試夠了或再試也沒用的列出來"""
        with self._lock:
            if not turn.is_current:
                return
            self._attempts[key] = self._attempts.get(key, 0) + 1
            if why not in _PASSING or self._attempts[key] >= ATTEMPTS:
                self.failed[key] = why

    def note(self, turn: Turn, error: Exception, scores: Sequence[S]) -> None:
        """這幾份因為 error 沒做成：寫進紀錄檔，不是全部都要停下來的原因就各記一次"""
        turn.note(error, self._action, scores[0].place if scores else None)
        if not turn.halts(error):
            for each in scores:
                self.give_up(turn, each.key, self._whys.get(as_catalog_error(error).kind, Why.NO_ANSWER))

    def _next(self) -> Optional[S]:
        """接下來做哪一份：試過沒成的排在最後；沒有了時為 None"""
        return min(self.left(self._waiting()), key=lambda each: self._attempts.get(each.key, 0), default=None)

    def _do_next(self, turn: Turn) -> None:
        """做一份，做完再排下一份"""
        with self._lock:
            if not turn.is_current:
                return  # 等鎖的時候重新開始了：新的一輪另外算排了幾份
            score, running = self._next(), self._running
            if score is None:
                self._workers -= 1
                return
            running[score.key] = score
        try:
            self._do(turn, score)
        except Refused as error:
            self.give_up(turn, score.key, error.why)
        except Exception as error:
            self.note(turn, error, [score])
        with self._lock:
            running.pop(score.key, None)
            if turn.is_current:
                self._workers -= 1
        self.go_on()
        self._changed()
