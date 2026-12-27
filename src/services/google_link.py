# -*- coding: utf-8 -*-
"""
一個譜庫跟 Google 之間的連線：做不做得了、停下來的原因、隔多久再試、接好的服務；讀目錄、抄譜與送出共用一個

每一件都會碰到的原因（Halt）就全部停下來，不會一份一份各自去試：

    - 連不上 Google：過一會兒再試（RETRY_SECONDS，一直連不上就隔久一點），連上就接著做
    - 達到用量上限：停一輪再接著做，不算出錯
    - 寫不進這台電腦（沒有空間、沒有權限）：跟連不上一樣，過一會兒再試
    - 要重新登入：停到人登入之後，由 start 接著做

每 start 一次是新的一輪（Turn），stop 之後哪一輪都不算。背後的事拿著自己是哪一輪排的：不是現在這一輪的，還沒開始的不做，做到
一半的做完不算數。換譜庫、重新登入時，舊的那一輪才不會把舊的內容寫下去，也不會拿舊憑證的失敗停住新的。

is_read 是譜庫目錄這一輪讀到了沒有，由讀的那一邊寫；要送的都等它：讀過才知道有什麼要送、哪幾份已經傳了。

用它的（抄譜、送出）以 join 加進來。鎖（lock）也共用，幾邊的狀態才是同一刻的；拿著它時不碰 Google、不寫檔，也不呼叫譜庫核心。

使用範例：
    link = GoogleLink(Remote(connect, BackgroundJobs()), changed)
    link.join(mirror)
    link.start()
    link.run(Lane.CATALOG, read)            # read(turn)：這一輪還算數才會呼叫
    with turn.service() as service:
        service.download_file(file)
    turn.worked()
"""
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Iterator, List, Optional, Protocol

from core.catalog_errors import CatalogErrorKind, CatalogFailure, as_catalog_error
from core.catalog_scores import ScorePlace
from core.locale import Phrase
from services.activity_log import ActivityLog
from services.catalog_service import CatalogService
from services.jobs import Action, Jobs, Lane

# 停下來之後，第一次、第二次與之後每一次過幾秒再試
RETRY_SECONDS = (3, 10, 30)
# 不是全部都要停下來的原因（Google 沒有照平常回應等），一件一共試幾次
ATTEMPTS = 3


class Halt(Enum):
    """全部停下來的原因"""
    OFFLINE = "offline"  # 連不上 Google
    SIGN_IN = "sign_in"  # 要重新登入
    BUSY = "busy"        # 達到用量上限
    FULL = "full"        # 寫不進這台電腦


_HALTING = {
    CatalogErrorKind.OFFLINE: Halt.OFFLINE, CatalogErrorKind.SIGN_IN: Halt.SIGN_IN, CatalogErrorKind.RATE_LIMITED: Halt.BUSY,
}


@dataclass(frozen=True)
class Remote:
    """Google 那一邊

    Attributes:
        connect: 接上這個譜庫，拿不到憑證時丟出 CatalogError；在背景執行緒呼叫，可能同時接好幾個
        jobs: 時鐘與背景工作
        log: 沒做成的寫進紀錄檔；沒有給時不寫
        spreadsheet_id: 譜庫目錄在 Drive 上的 ID，看別處有沒有改時用；沒有給時當成每次都改過
    """
    connect: Callable[[], CatalogService]
    jobs: Jobs
    log: Optional[ActivityLog] = None
    spreadsheet_id: str = ""


class Member(Protocol):
    """用這條連線做事的；三個都很快做完"""

    def begin(self) -> None:
        """新的一輪：從頭看有什麼要做。拿著 lock 時呼叫"""

    def resume(self) -> None:
        """停下來的可以再試了。拿著 lock 時呼叫"""

    def go_on(self) -> None:
        """有要做、做得了的就排進背景工作"""


class Turn:
    """一次 start 到下一次 start 或 stop 之間；背後的每一件事拿著自己的那一輪，不算數了就什麼都不改

    Attributes:
        halted: 停下來的原因；沒有停時為 None
        is_read: 譜庫目錄這一輪讀到了；讀的那一邊拿著 lock 時寫
        is_reconnected: 剛可以再試的這一次，是因為連不上才停下來的
    """

    def __init__(self, remote: Remote, lock: threading.RLock, resume: Callable[[], None], go_on: Callable[[], None]):
        """
        Args:
            remote: Google 那一邊
            lock: 連線的鎖
            resume: 停下來的可以再試了；拿著 lock 時呼叫
            go_on: 接著做
        """
        self._remote, self._lock, self._resume, self._go_on = remote, lock, resume, go_on
        self._is_over = False
        self.halted: Optional[Halt] = None
        self.is_read = self.is_reconnected = False
        self._failures = 0                     # 連續幾次停下來，做成了一件就重新算
        self._idle: List[CatalogService] = []  # 接好、沒有在用的；一個一次只送一個請求。重新登入就換一輪，不會拿到舊的憑證
        self._cancel_retry: Action = lambda: None

    @property
    def is_current(self) -> bool:
        """還算不算數"""
        with self._lock:
            return not self._is_over

    def end(self) -> None:
        """這一輪不算了：還沒開始的不做，做到一半的做完不算數"""
        with self._lock:
            self._is_over = True
            self._idle = []
            self._cancel_retry()

    # --- 做一件事 ---

    @contextmanager
    def service(self) -> Iterator[CatalogService]:
        """接好的一個服務，做完放回去給下一件用；出錯的不再用

        Raises:
            CatalogError: 拿不到憑證
        """
        with self._lock:
            service = self._idle.pop() if self._idle else None
        if service is None:
            service = self._remote.connect()
        yield service
        with self._lock:
            if self.is_current:
                self._idle.append(service)

    def worked(self) -> None:
        """做成了一件：下次停下來時從頭算起"""
        with self._lock:
            self._failures = 0

    def note(self, error: Exception, action: Phrase, place: Optional[ScorePlace] = None) -> None:
        """沒做成的寫進紀錄檔；一直停在同一個原因時只寫第一次，已經不算數的那一輪不寫

        Args:
            error: 原因
            action: 在做什麼
            place: 哪一份譜；不是一份譜的事時為 None
        """
        failure, log = as_catalog_error(error), self._remote.log
        with self._lock:
            again = self._failures and (isinstance(error, OSError) or failure.kind in _HALTING)
            if log is None or again or not self.is_current:
                return
        log.record(CatalogFailure.from_error(
            failure, action.text, place.voice if place else "", place.title if place else "",
        ).log_entry())

    # --- 停下來，過一會兒再試 ---

    def halts(self, error: Exception) -> bool:
        """每一件都會碰到的原因就全部停下來，過一會兒再試

        Returns:
            是不是這種原因；不是的由呼叫端自己處理
        """
        reason = Halt.FULL if isinstance(error, OSError) else _HALTING.get(as_catalog_error(error).kind)
        if reason is None:
            return False
        with self._lock:
            # 同時做的幾件一起失敗時只算一次，再試的時間才不會一次就排到最久
            if self.is_current and self.halted is None:
                self.halted = reason
                if reason is not Halt.SIGN_IN:
                    self.retry_later()
        return True

    def retry_later(self) -> None:
        """過一會兒再試；已經排了的換成新的"""
        with self._lock:
            if not self.is_current:
                return
            self._cancel_retry()
            seconds = RETRY_SECONDS[min(self._failures, len(RETRY_SECONDS) - 1)]
            self._cancel_retry = self._remote.jobs.later(seconds, self._try_again)
            self._failures += 1

    def _try_again(self) -> None:
        """時間到了：停下來的接著做"""
        with self._lock:
            if not self.is_current:
                return
            self.is_reconnected = self.halted is Halt.OFFLINE
            self.halted = None
            self._resume()
        self._go_on()


class GoogleLink:
    """一條連線；每個方法都可以在任何執行緒呼叫"""

    def __init__(self, remote: Remote, changed: Callable[[], None]):
        """還沒開始

        Args:
            remote: Google 那一邊
            changed: 停下來了，或又接著做了
        """
        self.lock = threading.RLock()
        self._remote, self._changed = remote, changed
        self._members: List[Member] = []
        self._turn = Turn(remote, self.lock, self._resume, self.go_on)
        self._turn.end()

    def join(self, member: Member) -> None:
        """加進來一起開始、一起停"""
        self._members.append(member)

    # --- 開始與停下 ---

    def start(self) -> None:
        """新的一輪；打開時、重新登入之後、人按了再試一次時呼叫"""
        with self.lock:
            self._turn.end()
            self._turn = Turn(self._remote, self.lock, self._resume, self.go_on)
            for member in self._members:
                member.begin()
        self.go_on()

    def stop(self) -> None:
        """都停下來：還沒開始的不做，做到一半的做完不算數；要接著做時再呼叫 start"""
        with self.lock:
            self._turn.end()

    @property
    def turn(self) -> Turn:
        """現在這一輪；停下來之後是最後那一輪，已經不算數"""
        with self.lock:
            return self._turn

    @property
    def can_work(self) -> bool:
        """現在做得了：開始了，也沒有停下來"""
        with self.lock:
            return self._turn.is_current and self._turn.halted is None

    @property
    def can_send(self) -> bool:
        """現在送得了：做得了，譜庫目錄這一輪也讀到了"""
        with self.lock:
            return self.can_work and self._turn.is_read

    # --- 做一件事 ---

    def run(self, lane: Lane, action: Callable[[Turn], None]) -> None:
        """在背景做一件事，以現在這一輪呼叫；輪到它時這一輪已經不算數的不做"""
        turn = self.turn

        def attempt() -> None:
            """輪到了"""
            if turn.is_current:
                action(turn)
        self._remote.jobs.run(lane, attempt)

    def go_on(self) -> None:
        """每一邊看有沒有要做的；一邊做完了、另一邊等的是它時也呼叫"""
        for member in self._members:
            member.go_on()
        self._changed()

    def _resume(self) -> None:
        """停下來的可以再試了；拿著 lock 時呼叫"""
        for member in self._members:
            member.resume()
