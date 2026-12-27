# -*- coding: utf-8 -*-
"""
譜還在華夏上，不能刪：曲目、版本、樂章、演出與曲目單的一首都要先收回

使用範例：
    raise OnHuaXia(["夏季公演 臺北場"])
"""
from typing import List


class OnHuaXia(Exception):
    """譜還在華夏上，不能刪

    Attributes:
        concerts: 用在哪幾場：演出名稱，沒有名稱的是日期
    """

    def __init__(self, concerts: List[str]):
        """
        Args:
            concerts: 用在哪幾場
        """
        super().__init__(", ".join(concerts))
        self.concerts = concerts
