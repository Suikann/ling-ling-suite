# -*- coding: utf-8 -*-
"""
替身的時鐘與背景工作：全部在呼叫的那個執行緒依序做，時間由測試往前撥

使用範例：
    jobs = ManualJobs()
    core = CatalogCore(folder, files, LOCALE_ZH_TW, Remote(connect, jobs))
    core.start()
    jobs.step()          # 只做下一件
    jobs.finish()        # 排著的都做完；還沒到時間的不算
    jobs.advance(60)     # 過 60 秒，到時間的依先後做完
"""
import os
import sys
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Callable, Deque, List, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from services.jobs import Lane

# 一次做這麼多件還沒做完，就是一直在排新的
_ENDLESS = 10000


class ManualJobs:
    """實作 services/jobs.py 的 Jobs"""

    def __init__(self, start: datetime = datetime(2026, 12, 11, 19, 30, tzinfo=timezone(timedelta(hours=8)))):
        """
        Args:
            start: 一開始是什麼時候
        """
        self._now = start
        self._queued: Deque[Tuple[Lane, Callable[[], None]]] = deque()
        self._waiting: List[Tuple[datetime, Callable[[], None]]] = []
        self.closed = False

    def now(self) -> datetime:
        """現在"""
        return self._now

    def later(self, seconds: float, action: Callable[[], None]) -> Callable[[], None]:
        """記下來，advance 到那個時候才做"""
        entry = (self._now + timedelta(seconds=seconds), action)
        self._waiting.append(entry)

        def cancel() -> None:
            """不做了"""
            if entry in self._waiting:
                self._waiting.remove(entry)
        return cancel

    def run(self, lane: Lane, action: Callable[[], None]) -> None:
        """排到最後面；關掉之後不收"""
        if not self.closed:
            self._queued.append((lane, action))

    def sleep(self, seconds: float) -> None:
        """不真的等，只把時間往前撥"""
        self._now += timedelta(seconds=seconds)

    def close(self, _timeout: float = 0) -> bool:
        """不再做；排著的都丟掉"""
        self.closed = True
        self._queued.clear()
        self._waiting.clear()
        return True

    @property
    def busy(self) -> bool:
        """還有排著、現在就能做的"""
        return bool(self._queued)

    @property
    def queued(self) -> int:
        """排著幾件現在就能做的"""
        return len(self._queued)

    def step(self) -> Lane:
        """做下一件，回傳是哪一條的"""
        lane, action = self._queued.popleft()
        action()
        return lane

    def step_newest(self) -> Lane:
        """先做最後排進來的那一件：別台電腦的背景工作插在這一台做到一半的時候"""
        lane, action = self._queued.pop()
        action()
        return lane

    def one_more(self) -> bool:
        """只做一件：排著的下一件；沒有時是下一個到時間的，時間跟著往前。都沒有了時回傳 False"""
        if self._queued:
            self.step()
            return True
        due = min(self._waiting, key=lambda entry: entry[0], default=None)
        if due is None:
            return False
        self._waiting.remove(due)
        self._now = max(self._now, due[0])
        due[1]()
        return True

    def finish(self) -> None:
        """排著的都做完，連同做的時候又排進來的"""
        for _number in range(_ENDLESS):
            if not self._queued:
                return
            self.step()
        raise AssertionError("背景工作一直做不完")

    def advance(self, seconds: float) -> None:
        """過 seconds 秒：到時間的依先後做，每做一件就把它排的背景工作也做完"""
        end = self._now + timedelta(seconds=seconds)
        self.finish()
        while True:
            due = min((entry for entry in self._waiting if entry[0] <= end), key=lambda entry: entry[0], default=None)
            if due is None:
                break
            self._waiting.remove(due)
            self._now = max(self._now, due[0])
            due[1]()
            self.finish()
        self._now = max(self._now, end)
