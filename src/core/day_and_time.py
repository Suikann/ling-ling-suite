# -*- coding: utf-8 -*-
"""
什麼時候：離現在近的寫今天、昨天，不是今年的連同年

使用範例：
    day_and_time("2026-12-27T14:02:00+08:00", now).text      # 今天 14:02
"""
from datetime import datetime, timedelta
from typing import Optional

from core.locale import Phrase, phrase


def day_and_time(at: str, now: datetime) -> Optional[Phrase]:
    """一個時間寫給人看，照 now 的時區；看不懂的為 None

    Args:
        at: ISO 8601，帶時區
        now: 現在，帶時區
    """
    try:
        when = datetime.fromisoformat(at).astimezone(now.tzinfo)
    except ValueError:
        return None
    time = f"{when:%H:%M}"
    if when.date() == now.date():
        return phrase("elsewhere.when.today", time=time)
    if when.date() == (now - timedelta(days=1)).date():
        return phrase("elsewhere.when.yesterday", time=time)
    day = f"{when.month}/{when.day}" if when.year == now.year else f"{when.year}/{when.month}/{when.day}"
    return phrase("elsewhere.when.day", day=day, time=time)
