# -*- coding: utf-8 -*-
"""
時鐘與背景工作：現在幾點、過一會兒做、在背景做

譜庫核心要計時、要在背景碰 Google 時都經 Jobs，不自己問時間、開執行緒或睡：測試換成 tests/manual_jobs.py 的 ManualJobs，
在同一個執行緒依序做，時間由測試往前撥。

在背景做的分成幾條（Lane），同一條依先後、一次做它的份數，不同條互不等待。later 只負責時間到了叫一聲，叫的事要很快做完，
久的再交給 run。

使用範例：
    jobs = BackgroundJobs()
    jobs.run(Lane.CATALOG, read_catalog)
    cancel = jobs.later(3, lambda: jobs.run(Lane.CATALOG, send))
    jobs.close(CLOSE_WAIT_SECONDS)
"""
import heapq
import itertools
import queue
import threading
import time
import traceback
from datetime import datetime
from enum import Enum
from typing import Callable, Dict, List, Protocol, Tuple

Action = Callable[[], None]


class Lane(Enum):
    """背景工作的一條；值是一次做幾份"""
    CATALOG = (1, "catalog")  # 試算表：讀寫要照先後
    SCORES = (3, "scores")    # 譜檔：每份各自獨立
    PUBLISH = (1, "publish")  # 華夏：一首發完才發下一首

    @property
    def width(self) -> int:
        """一次做幾份"""
        return self.value[0]


class Jobs(Protocol):
    """時鐘與背景工作"""

    def now(self) -> datetime:
        """現在，帶時區"""

    def later(self, seconds: float, action: Action) -> Action:
        """過 seconds 秒做一件很快做完的事

        Returns:
            不做了時呼叫的函式；已經做了或再呼叫一次都沒關係
        """

    def run(self, lane: Lane, action: Action) -> None:
        """在背景做一件事，排在同一條前面的之後；失敗要自己處理"""

    def sleep(self, seconds: float) -> None:
        """在背景工作裡等一下；關掉時馬上回來"""


class BackgroundJobs:
    """真的時鐘與執行緒；執行緒第一次用到時才開，都不擋程式結束"""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        """還沒有開始做任何事

        Args:
            clock: later 照它算時間到了沒有，秒；測試換成自己撥的
        """
        self._seconds = clock
        self._closed = threading.Event()
        self._queues: Dict[Lane, "queue.SimpleQueue[Action]"] = {lane: queue.SimpleQueue() for lane in Lane}
        self._threads: Dict[Lane, List[threading.Thread]] = {lane: [] for lane in Lane}
        self._starting = threading.Lock()
        # 還沒到時間的：（什麼時候，先後，做什麼）
        self._waiting: List[Tuple[float, int, Action]] = []
        self._order = itertools.count()
        self._clock = threading.Condition()
        self._timer: List[threading.Thread] = []

    def now(self) -> datetime:
        """現在，帶時區"""
        return datetime.now().astimezone()

    def later(self, seconds: float, action: Action) -> Action:
        """過 seconds 秒在計時的執行緒做；關掉之後不再做"""
        entry = (self._seconds() + seconds, next(self._order), action)
        with self._clock:
            if not self._timer and not self._closed.is_set():
                self._timer.append(self._thread(self._keep_time))
            heapq.heappush(self._waiting, entry)
            self._clock.notify()

        def cancel() -> None:
            """不做了"""
            with self._clock:
                if entry in self._waiting:
                    self._waiting.remove(entry)
                    heapq.heapify(self._waiting)
        return cancel

    def run(self, lane: Lane, action: Action) -> None:
        """交給那一條的執行緒；關掉之後不收"""
        with self._starting:
            if self._closed.is_set():
                return
            if len(self._threads[lane]) < lane.width:
                self._threads[lane].append(self._thread(lambda: self._work(lane)))
        self._queues[lane].put(action)

    def sleep(self, seconds: float) -> None:
        """等一下；關掉時馬上回來"""
        self._closed.wait(seconds)

    def close(self, timeout: float) -> bool:
        """不再做新的事，等正在做的那幾件做完

        Args:
            timeout: 全部加起來最多等幾秒；等不到就放著，不擋程式結束

        Returns:
            是不是都停下來了
        """
        deadline = time.monotonic() + timeout
        with self._starting:
            self._closed.set()
        with self._clock:
            self._clock.notify()
        threads = [*self._timer, *(thread for threads in self._threads.values() for thread in threads)]
        for lane, workers in self._threads.items():
            for _worker in workers:
                self._queues[lane].put(lambda: None)  # 叫醒閒著的，讓它看到已經關了
        for thread in threads:
            thread.join(max(deadline - time.monotonic(), 0))
        return not any(thread.is_alive() for thread in threads)

    @staticmethod
    def _thread(target: Action) -> threading.Thread:
        """開一條執行緒"""
        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        return thread

    def _work(self, lane: Lane) -> None:
        """一條執行緒：排在前面的先做，做到關掉為止"""
        while True:
            action = self._queues[lane].get()
            if self._closed.is_set():
                return
            _attempt(action)

    def _keep_time(self) -> None:
        """計時的執行緒：時間到了就做"""
        while True:
            with self._clock:
                while not self._closed.is_set() and not (self._waiting and self._waiting[0][0] <= self._seconds()):
                    self._clock.wait(max(self._waiting[0][0] - self._seconds(), 0) if self._waiting else None)
                if self._closed.is_set():
                    return
                action = heapq.heappop(self._waiting)[2]
            _attempt(action)


def _attempt(action: Action) -> None:
    """做一件事；程式的錯寫到標準錯誤，這條執行緒接著做下一件"""
    try:
        action()
    except Exception:
        traceback.print_exc()
