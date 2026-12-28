# -*- coding: utf-8 -*-
"""
要讀譜的內容時，一份一份交出它在這台電腦的哪裡；還沒抄下來的向 Google 要（CatalogCore.supplied）

匯出、發譜這種只讀譜庫、要好幾份譜的都經它。要的是人看到的那個內容（MD5），不是那個聲部現在的譜：要到一半背後換了、刪了，交出來的
還是原本那一份。已經在這台電腦上的先交，其他的跟抄譜排在同一條（Lane.SCORES），要到一份交一份，也就留在這台電腦上。哪一份要不到不擋
其他的；連不上、要重新登入時，還沒要到的都一起說，不一份一份各自去試。

在背景執行緒用：等的時候每隔一下看人要不要停。人看到的是還沒存的旋轉時，先呼叫 core.rotating.save() 再讀檢視。

使用範例：
    for score, path in core.supplied([OldScore(md5, file_id)], should_stop):
        upload(path) if isinstance(path, str) else tell(path.why)
"""
import queue
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Tuple, Union

from core.catalog_take_back import OldScore
from core.locale import phrase
from services.catalog_trash import fetched_content
from services.google_link import GoogleLink, Halt, Turn
from services.jobs import Lane
from services.local_catalog import LocalCatalog
from services.watch import Stopped

# 等 Google 的時候，隔幾秒看一次人要不要停、連線還在不在
_POLL_SECONDS = 0.05


class NoScore(Enum):
    """一份譜為什麼拿不到"""
    OFFLINE = "offline"        # 連不上 Google
    SIGN_IN = "sign_in"        # 沒登入，或登入過期了
    NOWHERE = "nowhere"        # 這台電腦與 Google 上都沒有：別台還沒傳上來，或已經清掉
    NO_ANSWER = "no_answer"    # Google 沒有照平常回應
    NOT_STORED = "not_stored"  # 要到了，寫不進這台電腦


@dataclass(frozen=True)
class Lacking:
    """拿不到的一份

    Attributes:
        why: 原因
        error: 寫不進這台電腦時的錯誤；抄別份時就知道寫不進去的，與其他原因為 None
    """
    why: NoScore
    error: Optional[OSError] = None


# 一份譜在這台電腦的哪裡，或為什麼拿不到
Supply = Union[str, Lacking]


class ScoreSupply:
    """一個譜庫的譜檔，不在這台電腦上的向 Google 要"""

    def __init__(self, store: LocalCatalog, link: Callable[[], Optional[GoogleLink]]):
        """
        Args:
            store: 這個譜庫在這台電腦上的資料夾
            link: 跟 Google 之間的連線；只在這台電腦的譜庫沒有，是 None
        """
        self._store, self._link = store, link

    def each(self, scores: Sequence[OldScore], should_stop: Callable[[], bool]) -> Iterator[Tuple[OldScore, Supply]]:
        """一份一份交出來，在這台電腦上的先；同一份列兩次的只交一次

        Args:
            scores: 要哪幾份內容
            should_stop: 人要不要停

        Raises:
            Stopped: 人說要停
        """
        waiting: List[OldScore] = []
        for score in dict.fromkeys(scores):
            _check(should_stop)
            path = self._store.score_path(score.md5)
            if path:
                yield score, path
            else:
                waiting.append(score)
        arrived: "queue.SimpleQueue[Tuple[OldScore, Optional[Supply]]]" = queue.SimpleQueue()
        asked: Dict[OldScore, Turn] = {}  # 在哪一輪排了；重新開始之後，之前排的不會做
        while waiting:
            _check(should_stop)
            link = self._link()
            why = _why_not(link)
            if why is not None:
                yield from ((score, self._store.score_path(score.md5) or Lacking(why)) for score in waiting)
                return
            turn = link.turn
            for score in waiting if link.can_work else ():
                if asked.get(score) is not turn:
                    asked[score] = turn
                    link.run(Lane.SCORES, lambda turn, score=score: self._ask(turn, score, arrived.put, should_stop))
            try:
                score, supply = arrived.get(timeout=_POLL_SECONDS)
            except queue.Empty:
                continue
            if supply is None:
                asked.pop(score, None)
            elif score in waiting:
                waiting.remove(score)
                yield score, supply

    def _ask(
        self, turn: Turn, score: OldScore, arrive: Callable[[Tuple[OldScore, Optional[Supply]]], None], should_stop: Callable[[], bool],
    ) -> None:
        """在背景要一份；排隊的時候抄下來了的不再要，人已經停下來的不做。全部都會碰到的（連不上、達到用量上限）交 None：由等的那一邊看是
        一起說，還是等一下再要"""
        if should_stop():
            return
        path = self._store.score_path(score.md5)
        if path:
            arrive((score, path))
            return
        try:
            with turn.service() as service:
                content = fetched_content(service, score.file_id, score.md5)
        except Exception as error:
            turn.note(error, phrase("catalog.action.fetch_score"))
            arrive((score, None if turn.halts(error) else Lacking(NoScore.NO_ANSWER)))
            return
        turn.worked()
        if content is None:
            arrive((score, Lacking(NoScore.NOWHERE)))
            return
        try:
            self._store.put(score.md5, content)
        except OSError as error:  # 是這台電腦的事，連線照常
            arrive((score, Lacking(NoScore.NOT_STORED, error)))
            return
        arrive((score, self._store.score_path(score.md5)))


def _why_not(link: Optional[GoogleLink]) -> Optional[NoScore]:
    """現在向 Google 要不到的原因；要得到，或等一下就好的（達到用量上限）時為 None"""
    if link is None:
        return NoScore.NOWHERE
    turn = link.turn
    if not turn.is_current or turn.halted is Halt.SIGN_IN:
        return NoScore.SIGN_IN
    return {Halt.OFFLINE: NoScore.OFFLINE, Halt.FULL: NoScore.NOT_STORED}.get(turn.halted)


def _check(should_stop: Callable[[], bool]) -> None:
    """人說要停就停

    Raises:
        Stopped: 人說要停
    """
    if should_stop():
        raise Stopped
