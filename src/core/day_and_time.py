# -*- coding: utf-8 -*-
"""
日期與時間寫給人看：離現在近的寫今天、昨天，不是今年的連同年；日期一律寫成 2026/6/1

使用範例：
    day_and_time("2026-12-27T14:02:00+08:00", now).text      # 今天 14:02
    written_day("2026-06-01")                                # 2026/6/1
"""
import re
from datetime import datetime, timedelta
from typing import Optional

from core.locale import Phrase, phrase

_DAY = re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})")


def written_day(text: str) -> str:
    """試算表上的一個日期寫給人看；不是年月日的照原樣"""
    found = _DAY.fullmatch(text.strip())
    return "/".join(str(int(part)) for part in found.groups()) if found else text.strip()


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
        return phrase("day.today", time=time)
    if when.date() == (now - timedelta(days=1)).date():
        return phrase("day.yesterday", time=time)
    day = f"{when.month}/{when.day}" if when.year == now.year else written_day(f"{when:%Y-%m-%d}")
    return phrase("day.other", day=day, time=time)
