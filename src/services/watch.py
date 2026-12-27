# -*- coding: utf-8 -*-
"""
會久一點的事一邊做一邊說做到第幾份，也看人要不要停

使用範例：
    task = BackgroundTask(lambda should_cancel, report: core.read_batches(paths, Watch(should_cancel, report)))
    watch.tell(3, 40)          # 做到第三份，共四十份；人說要停時丟出 Stopped
"""
from dataclasses import dataclass
from typing import Any, Callable


class Stopped(Exception):
    """人說要停；做到一半的收拾好了，跟沒做過一樣"""


@dataclass(frozen=True)
class Progress:
    """做到第幾份、共幾份；還不知道有幾份時都是 0。is_unpacking 是還在解開壓縮檔，數的是那一份裡面的"""
    done: int
    total: int
    is_unpacking: bool = False


class Watch:
    """看著一件會久一點的事"""

    def __init__(self, should_stop: Callable[[], bool] = lambda: False, report: Callable[[Progress], Any] = lambda _progress: None):
        """
        Args:
            should_stop: 人要不要停；在做事的執行緒呼叫
            report: 說做到哪裡；在做事的執行緒呼叫
        """
        self._should_stop, self._report = should_stop, report

    def tell(self, done: int = 0, total: int = 0, is_unpacking: bool = False) -> None:
        """說做到哪裡（Progress）；一份一份之間呼叫

        Raises:
            Stopped: 人說要停
        """
        if self._should_stop():
            raise Stopped
        self._report(Progress(done, total, is_unpacking))
