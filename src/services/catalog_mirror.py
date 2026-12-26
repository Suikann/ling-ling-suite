# -*- coding: utf-8 -*-
"""
把 Google 上的譜庫抄到這台電腦：先讀譜庫目錄，再把譜一份一份抄下來（ADR 0009）

目錄讀一次就全部拿到，交給譜庫核心合進這台電腦的內容；讀的時候也看得出登不登入著，所以讀完才開始抄，不會好幾份一起
跳出要登入。譜在背後抄，一次幾份，點到的那首排在最前面。每一份以內容的 MD5
放好，核對過才算數：中途斷線、關掉或當掉，已經抄好的不重抄，剩下的下次接著抄。

    - 連不上 Google：全部停下來，過一會兒再試（RETRY_SECONDS，一直連不上就隔久一點），連上就接著做
    - 要重新登入：全部停下來，登入之後由 start 接著做
    - 達到用量上限：停一輪再接著做，不算出錯
    - 一份抄不下來：先抄別的，Google 沒有照平常回應的再試幾次，還是不行就列出來，其他的不受影響

只有 services/catalog_core.py 使用。

使用範例：
    mirror = CatalogMirror(store, Remote(connect, BackgroundJobs()), take, replaced, changed)
    mirror.want(scores)
    mirror.start()
    mirror.fetch_first(piece_id)
"""
import hashlib
import threading
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Set

from core.catalog_errors import CatalogErrorKind, CatalogFailure, as_catalog_error
from core.catalog_models import DriveFile, WholeCatalog
from core.catalog_scores import ScorePlace, WantedScore
from core.catalog_status import CatalogStatus, LackingScore, StatusKind, Why
from core.locale import Phrase, phrase
from services.activity_log import ActivityLog
from services.catalog_service import CatalogService
from services.jobs import Action, Jobs, Lane
from services.local_catalog import LocalCatalog

# 連不上或 Google 沒有照平常回應時，第一次、第二次與之後每一次過幾秒再試
RETRY_SECONDS = (3, 10, 30)
# 一份譜 Google 沒有照平常回應、或抄下來不一樣時，與打開時的整理沒做完時，一共試幾次
_ATTEMPTS = 3
# 停下來的原因：連不上、要重新登入、達到用量上限
_HALTING = (CatalogErrorKind.OFFLINE, CatalogErrorKind.SIGN_IN, CatalogErrorKind.RATE_LIMITED)
_WHY = {
    CatalogErrorKind.NOT_FOUND: Why.GONE, CatalogErrorKind.NO_PERMISSION: Why.NO_PERMISSION, CatalogErrorKind.NEWER: Why.NEWER,
}


@dataclass(frozen=True)
class Remote:
    """Google 那一邊

    Attributes:
        connect: 接上這個譜庫，拿不到憑證時丟出 CatalogError；在背景執行緒呼叫，可能同時接好幾個
        jobs: 時鐘與背景工作
        log: 沒做成的寫進紀錄檔；沒有給時不寫
    """
    connect: Callable[[], CatalogService]
    jobs: Jobs
    log: Optional[ActivityLog] = None


class CatalogMirror:
    """一個譜庫的抄寫；每個方法都可以在任何執行緒呼叫"""

    def __init__(
        self, store: LocalCatalog, remote: Remote, take: Callable[[WholeCatalog], None], replaced: Callable[[str, str], None],
        changed: Callable[[], None],
    ):
        """
        Args:
            store: 這個譜庫在這台電腦上的資料夾
            remote: Google 那一邊
            take: 讀到譜庫目錄時以全部的內容呼叫；寫不進這台電腦時丟出 OSError
            replaced: Drive 上的檔讀目錄之後又換了內容時，以（檔的 ID，新的 MD5）呼叫
            changed: 狀態變了
        """
        self._store, self._connect, self._jobs, self._log = store, remote.connect, remote.jobs, remote.log
        self._take, self._replaced, self._changed = take, replaced, changed
        self._lock = threading.RLock()
        self._here = store.stored_scores()
        self._wanted: Dict[str, WantedScore] = {}  # 內容 → 哪一份，照要抄的先後
        self._unknown: List[ScorePlace] = []       # 登記了、Drive 上卻找不到的
        self._failed: Dict[str, Why] = {}
        self._attempts: Dict[str, int] = {}
        self._running: Set[str] = set()
        self._workers = 0
        self._idle: List[CatalogService] = []      # 接好、沒有在用的；一個一次只送一個請求
        self._first = ""
        self._to_read = self._is_reading = self._started = False
        self._untidied = 0                         # 連續幾次讀到了、打開時的整理卻沒做完
        self._read_again = False
        self._failures = 0                         # 連續幾次停下來，做成了一件就重新算
        self._halted: Optional[CatalogErrorKind] = None
        self._unread: Optional[Why] = None
        self._cancel_retry: Action = lambda: None

    # --- 現在怎麼樣 ---

    @property
    def status(self) -> CatalogStatus:
        """讀到哪裡、還有幾份、哪幾份抄不下來"""
        with self._lock:
            missing = [md5 for md5 in self._wanted if md5 not in self._here]
            remaining = sum(md5 not in self._failed for md5 in missing)
            lacking = (
                *(LackingScore(place, Why.GONE) for place in self._unknown),
                *(LackingScore(self._wanted[md5].place, self._failed[md5]) for md5 in missing if md5 in self._failed),
            )
            if self._halted is CatalogErrorKind.SIGN_IN:
                kind = StatusKind.EXPIRED
            elif self._halted is CatalogErrorKind.OFFLINE:
                kind = StatusKind.OFFLINE
            elif self._to_read:
                kind = StatusKind.READING
            elif remaining:
                kind = StatusKind.DOWNLOADING
            elif self._unread is not None:
                kind = StatusKind.UNREADABLE
            else:
                kind = StatusKind.INCOMPLETE if lacking else StatusKind.COMPLETE
            return CatalogStatus(kind, remaining, lacking, self._unread)

    # --- 開始與停下 ---

    def start(self) -> None:
        """讀譜庫目錄，並把還沒有的譜抄下來；打開時、重新登入之後、人按了再試一次時呼叫"""
        with self._lock:
            self._cancel_retry()
            self._halted, self._idle = None, []  # 重新登入之後，舊的拿著舊的憑證
            self._failed.clear()
            self._attempts.clear()
            self._started = self._to_read = True
            self._failures = self._untidied = 0
        self._go_on()
        self._changed()

    def stop(self) -> None:
        """不再做新的，正在抄的那幾份抄完就停；要接著做時再呼叫 start"""
        with self._lock:
            self._started = False
            self._cancel_retry()

    def want(self, scores: Sequence[WantedScore]) -> None:
        """換成這台電腦該有的全部的譜，依要抄的先後；內容改了就呼叫。同一份內容只抄一次"""
        with self._lock:
            self._wanted = {}
            for score in scores:
                if score.md5:
                    self._wanted.setdefault(score.md5, score)
            # 在這台電腦上匯入過同樣內容的，不必再抄
            self._here.update(md5 for md5 in self._wanted if md5 not in self._here and self._store.score_path(md5))
            self._unknown = [score.place for score in scores if not score.md5]
        self._go_on()

    def fetch_first(self, piece_id: str) -> None:
        """這一首的先抄"""
        with self._lock:
            self._first = piece_id

    # --- 讀譜庫目錄 ---

    def _read(self) -> None:
        """讀一次；讀不到時照原因停下來或過一會兒再讀"""
        try:
            whole = self._connect().read_whole()
            self._take(whole)
            self._settle(None, whole.tidied)
        except Exception as error:
            self._note(error, phrase("catalog.action.read"))
            self._halt_or(error, self._settle)
        finally:
            with self._lock:
                self._is_reading = False
        self._go_on()
        self._changed()

    def _settle(self, unread: Optional[Why], tidied: bool = True) -> None:
        """這次讀完了：讀到了（None），或讀不到的原因；讀到了、整理卻沒做完的，過一會兒再讀幾次"""
        with self._lock:
            self._to_read, self._unread = False, unread
            self._untidied = 0 if tidied else self._untidied + 1
            self._read_again = unread is Why.NO_ANSWER or 0 < self._untidied < _ATTEMPTS
            if unread is None:
                self._failures = 0
            again = self._read_again
        if again:
            self._retry_later()

    # --- 抄譜 ---

    def _go_on(self) -> None:
        """還有沒做的而且做得了，就排進背景工作：先讀目錄，讀完了譜一次幾份"""
        with self._lock:
            read = self._may_work() and self._to_read and not self._is_reading
            self._is_reading = self._is_reading or read
            waiting = sum(self._is_waiting(md5) for md5 in self._wanted) if self._may_fetch() else 0
            more = max(min(Lane.SCORES.width - self._workers, waiting), 0)
            self._workers += more
        if read:
            self._jobs.run(Lane.CATALOG, self._read)
        for _worker in range(more):
            self._jobs.run(Lane.SCORES, self._fetch_next)

    def _may_work(self) -> bool:
        """現在抄得了"""
        return self._started and self._halted is None

    def _may_fetch(self) -> bool:
        """現在抄得了譜：目錄這次讀過了，不管讀到沒有"""
        return self._may_work() and not self._to_read

    def _is_waiting(self, md5: str) -> bool:
        """這一份還沒有、沒有在抄，也不是抄不下來的"""
        return md5 not in self._here and md5 not in self._running and md5 not in self._failed

    def _next(self) -> Optional[WantedScore]:
        """接下來抄哪一份：點到的那首的先；試過沒成的排在最後。沒有了或抄不了時為 None"""
        if not self._may_fetch():
            return None
        waiting = [score for md5, score in self._wanted.items() if self._is_waiting(md5)]
        return min(
            waiting, key=lambda score: (self._attempts.get(score.md5, 0), score.place.piece_id != self._first), default=None,
        )

    def _fetch_next(self) -> None:
        """抄一份，抄完再排下一份"""
        with self._lock:
            score = self._next()
            if score is None:
                self._workers -= 1
                return
            self._running.add(score.md5)
        try:
            self._fetch(score)
        except Exception as error:
            self._note(error, phrase("catalog.action.fetch_score"), score)
            self._halt_or(error, lambda why: self._give_up(score, why))
        finally:
            with self._lock:
                self._running.discard(score.md5)
                self._workers -= 1
        self._go_on()
        self._changed()

    def _fetch(self, score: WantedScore) -> None:
        """抄一份：抄下來、核對、放好。跟讀目錄時不一樣的，看 Drive 上是不是已經換了內容"""
        idle = self._idle  # 抄到一半重新登入的，不把舊的放回新的裡
        service = idle.pop() if idle else self._connect()
        content = service.download_file(DriveFile(score.file_id, ""))
        md5 = hashlib.md5(content).hexdigest()
        now = service.drive_file(score.file_id) if md5 != score.md5 else None
        idle.append(service)
        if md5 != score.md5 and (now is None or now.md5 != md5):
            self._give_up(score, Why.DAMAGED)
            return
        self._store.put(md5, content)
        with self._lock:
            self._here.add(md5)
            self._failures = 0
        if md5 != score.md5:
            self._replaced(score.file_id, md5)

    def _give_up(self, score: WantedScore, why: Why) -> None:
        """這一份沒抄成：還能再試的排到最後，試夠了或再試也沒用的列出來"""
        with self._lock:
            self._attempts[score.md5] = self._attempts.get(score.md5, 0) + 1
            if why not in (Why.NO_ANSWER, Why.DAMAGED) or self._attempts[score.md5] >= _ATTEMPTS:
                self._failed[score.md5] = why

    # --- 停下來，過一會兒再試 ---

    def _halt_or(self, error: Exception, otherwise: Callable[[Why], None]) -> None:
        """每一件都會碰到的原因（連不上、要登入、達到上限）就全部停下來；其他的照原因交給 otherwise，OSError 是寫不進這台電腦"""
        if isinstance(error, OSError):
            otherwise(Why.NOT_STORED)
            return
        kind = as_catalog_error(error).kind
        if kind not in _HALTING:
            otherwise(_WHY.get(kind, Why.NO_ANSWER))
            return
        with self._lock:
            self._halted = kind
        if kind is not CatalogErrorKind.SIGN_IN:
            self._retry_later()

    def _note(self, error: Exception, action: Phrase, score: Optional[WantedScore] = None) -> None:
        """沒做成的寫進紀錄檔；一直連不上時只寫第一次"""
        failure = as_catalog_error(error)
        if self._log is None or failure.kind in _HALTING and self._failures:
            return
        place = score.place if score else None
        self._log.record(CatalogFailure.from_error(
            failure, action.text, place.voice if place else "", place.title if place else "",
        ).log_entry())

    def _retry_later(self) -> None:
        """過一會兒再試；已經排了的換成新的"""
        with self._lock:
            self._cancel_retry()
            if not self._started:
                return
            self._cancel_retry = self._jobs.later(RETRY_SECONDS[min(self._failures, len(RETRY_SECONDS) - 1)], self._try_again)
            self._failures += 1

    def _try_again(self) -> None:
        """接著做：目錄沒讀到的再讀，譜接著抄"""
        with self._lock:
            self._halted = None
            self._to_read = self._to_read or self._read_again
        self._go_on()
        self._changed()
