# -*- coding: utf-8 -*-
"""
一個譜庫跟 Google 之間的連線：做不做得了、停下來的原因、隔多久再試、接好的服務；讀目錄、抄譜與送出共用一個

每一件都會碰到的原因（Halt）就全部停下來，不會一份一份各自去試：

    - 連不上 Google：過一會兒再試（RETRY_SECONDS，一直連不上就隔久一點），連上就接著做
    - 達到用量上限：停一輪再接著做，不算出錯
    - 寫不進這台電腦（沒有空間、沒有權限）：跟連不上一樣，過一會兒再試
    - 要重新登入：停到人登入之後，由 start 接著做

每 start 一次是新的一輪，stop 之後哪一輪都不算。背後的事記著自己是哪一輪排的：不是現在這一輪的，還沒開始的不做，做到一半的
做完不算數。換譜庫、重新登入時，舊的那一輪才不會把舊的內容寫下去，也不會拿舊憑證的失敗停住新的。

用它的（抄譜、送出）以 join 加進來。鎖（lock）也共用，幾邊的狀態才是同一刻的；拿著它時不碰 Google、不寫檔，也不呼叫譜庫核心。

使用範例：
    link = GoogleLink(Remote(connect, BackgroundJobs()), changed)
    link.join(mirror)
    link.start()
    link.run(Lane.CATALOG, read)            # read(turn)：這一輪還算數才會呼叫
    with link.service(turn) as service:
        service.download_file(file)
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


class GoogleLink:
    """一條連線；每個方法都可以在任何執行緒呼叫"""

    def __init__(self, remote: Remote, changed: Callable[[], None]):
        """還沒開始

        Args:
            remote: Google 那一邊
            changed: 停下來了，或又接著做了
        """
        self.lock = threading.RLock()
        self._connect, self._jobs, self._log = remote.connect, remote.jobs, remote.log
        self._changed = changed
        self._members: List[Member] = []
        self._turn, self._started = 0, False
        self._halted: Optional[Halt] = None
        self._failures = 0                     # 連續幾次停下來，做成了一件就重新算
        self._idle: List[CatalogService] = []  # 接好、沒有在用的；一個一次只送一個請求
        self._cancel_retry: Action = lambda: None

    def join(self, member: Member) -> None:
        """加進來一起開始、一起停"""
        self._members.append(member)

    # --- 開始與停下 ---

    def start(self) -> None:
        """新的一輪；打開時、重新登入之後、人按了再試一次時呼叫"""
        with self.lock:
            self._cancel_retry()
            self._turn += 1
            self._started, self._halted, self._failures = True, None, 0
            self._idle = []  # 重新登入之後，舊的拿著舊的憑證
            for member in self._members:
                member.begin()
        self.go_on()

    def stop(self) -> None:
        """都停下來：還沒開始的不做，做到一半的做完不算數；要接著做時再呼叫 start"""
        with self.lock:
            self._turn += 1
            self._started = False
            self._idle = []
            self._cancel_retry()

    def is_current(self, turn: int) -> bool:
        """這一輪還算不算數"""
        with self.lock:
            return self._started and turn == self._turn

    @property
    def can_work(self) -> bool:
        """現在做得了：開始了，也沒有停下來"""
        with self.lock:
            return self._started and self._halted is None

    @property
    def halted(self) -> Optional[Halt]:
        """停下來的原因；沒有停時為 None"""
        with self.lock:
            return self._halted

    # --- 做一件事 ---

    def run(self, lane: Lane, action: Callable[[int], None]) -> None:
        """在背景做一件事，以現在是哪一輪呼叫；輪到它時這一輪已經不算數的不做"""
        with self.lock:
            turn = self._turn

        def attempt() -> None:
            """輪到了"""
            if self.is_current(turn):
                action(turn)
        self._jobs.run(lane, attempt)

    @contextmanager
    def service(self, turn: int) -> Iterator[CatalogService]:
        """接好的一個服務，做完放回去給下一件用；出錯的不再用

        Raises:
            CatalogError: 拿不到憑證
        """
        with self.lock:
            service = self._idle.pop() if self._idle and turn == self._turn else None
        if service is None:
            service = self._connect()
        yield service
        with self.lock:
            if turn == self._turn:
                self._idle.append(service)

    def worked(self, turn: int) -> None:
        """做成了一件：下次停下來時從頭算起"""
        with self.lock:
            if turn == self._turn:
                self._failures = 0

    # --- 停下來，過一會兒再試 ---

    def halts(self, turn: int, error: Exception) -> bool:
        """每一件都會碰到的原因就全部停下來，過一會兒再試

        Returns:
            是不是這種原因；不是的由呼叫端自己處理
        """
        reason = Halt.FULL if isinstance(error, OSError) else _HALTING.get(as_catalog_error(error).kind)
        if reason is None:
            return False
        with self.lock:
            # 同時做的幾件一起失敗時只算一次，再試的時間才不會一次就排到最久
            if self.is_current(turn) and self._halted is None:
                self._halted = reason
                if reason is not Halt.SIGN_IN:
                    self.retry_later(turn)
        return True

    def retry_later(self, turn: int) -> None:
        """過一會兒再試；已經排了的換成新的"""
        with self.lock:
            if not self.is_current(turn):
                return
            self._cancel_retry()
            seconds = RETRY_SECONDS[min(self._failures, len(RETRY_SECONDS) - 1)]
            self._cancel_retry = self._jobs.later(seconds, lambda: self._try_again(turn))
            self._failures += 1

    def note(self, turn: int, error: Exception, action: Phrase, place: Optional[ScorePlace] = None) -> None:
        """沒做成的寫進紀錄檔；一直停在同一個原因時只寫第一次，已經不算數的那一輪不寫

        Args:
            turn: 哪一輪
            error: 原因
            action: 在做什麼
            place: 哪一份譜；不是抄譜時為 None
        """
        failure = as_catalog_error(error)
        with self.lock:
            again = self._failures and (isinstance(error, OSError) or failure.kind in _HALTING)
            if self._log is None or again or not self.is_current(turn):
                return
        self._log.record(CatalogFailure.from_error(
            failure, action.text, place.voice if place else "", place.title if place else "",
        ).log_entry())

    def _try_again(self, turn: int) -> None:
        """時間到了：停下來的接著做"""
        with self.lock:
            if not self.is_current(turn):
                return
            self._halted = None
            for member in self._members:
                member.resume()
        self.go_on()

    def go_on(self) -> None:
        """每一邊看有沒有要做的；一邊做完了、另一邊等的是它時也呼叫"""
        for member in self._members:
            member.go_on()
        self._changed()
