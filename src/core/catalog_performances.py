# -*- coding: utf-8 -*-
"""
演出紀錄的日期與狀態：人打的寫法讀成譜庫存的那一種

日期存成「年-月-日」（2026-12-11），「上次演出」比先後時才準。讀得懂的寫法年一定在最前面：2026/12/11、2026.12.11、
2026年12月11日、20261211，與民國年（115/12/11、民國115年12月11日）。沒有年、年不在最前面（12/11/2026 分不出月與日）、
年只有兩碼（26/12/11 不知道是西元還是民國）與不存在的日期都看不懂，不猜。狀態存 PerformanceStatus 的值，
中文與英文的寫法都認得。

使用範例：
    from core.catalog_performances import parse_performance_date, parse_performance_status
    parse_performance_date("2026/12/11")     # "2026-12-11"
    stored_performance_date("六月初")         # "六月初"：譜庫視窗填的，看不懂時照原樣存
    parse_performance_status("已演出")        # "performed"
"""
import re
import unicodedata
from dataclasses import replace
from datetime import date
from typing import Iterable, List

from core.catalog_constants import PERFORMANCE_STATUS_LABELS, PerformanceStatus
from core.catalog_display import text_key
from core.catalog_models import Concert, Performance

# 民國元年的前一年
_ROC_ERA = 1911
_WRITTEN_DATES = tuple(re.compile(pattern) for pattern in (
    r"(?P<year>(?:19|20)\d\d)(?P<month>\d\d)(?P<day>\d\d)",
    r"(?P<year>(?:19|20)\d\d)\s*(?P<mark>[-/.])\s*(?P<month>\d{1,2})\s*(?P=mark)\s*(?P<day>\d{1,2})",
    r"(?P<year>(?:19|20)\d\d)\s*年\s*(?P<month>\d{1,2})\s*月\s*(?P<day>\d{1,2})\s*日",
    r"(?:民國)?\s*(?P<roc>1\d\d)\s*(?P<mark>[-/.])\s*(?P<month>\d{1,2})\s*(?P=mark)\s*(?P<day>\d{1,2})",
    r"(?:民國)?\s*(?P<roc>1\d\d)\s*年\s*(?P<month>\d{1,2})\s*月\s*(?P<day>\d{1,2})\s*日",
    r"民國\s*(?P<roc>\d{1,2})\s*年\s*(?P<month>\d{1,2})\s*月\s*(?P<day>\d{1,2})\s*日",
))

# 狀態的名稱之外也認得的寫法
_OTHER_STATUS_NAMES = {
    "規劃中": PerformanceStatus.PLANNED, "排練": PerformanceStatus.REHEARSING, "取消": PerformanceStatus.CANCELLED,
    "canceled": PerformanceStatus.CANCELLED,
}
_STATUS_NAMES = {
    **{text_key(name): status for status, names in PERFORMANCE_STATUS_LABELS.items() for name in (*names, status.value)},
    **_OTHER_STATUS_NAMES,
}


def dated(performances: Iterable[Performance], concerts: Iterable[Concert]) -> List[Performance]:
    """演出紀錄，日期與場地換成場次的；還沒有場次的照它自己的"""
    known = {concert.id: concert for concert in concerts}
    return [
        replace(each, performance_date=known[each.concert_id].date, venue=known[each.concert_id].venue)
        if each.concert_id in known else each
        for each in performances
    ]


def parse_performance_date(text: str) -> str:
    """把人打的日期讀成「年-月-日」；空白是沒填

    Raises:
        ValueError: 看不懂，或沒有這一天
    """
    # 全形的數字與標點當成半形
    written = unicodedata.normalize("NFKC", text).strip()
    if not written:
        return ""
    found = next((match for match in (pattern.fullmatch(written) for pattern in _WRITTEN_DATES) if match), None)
    if found is None:
        raise ValueError(f"not a date: {text}")
    parts = found.groupdict()
    year = int(parts["year"]) if parts.get("year") else int(parts["roc"]) + _ROC_ERA
    return date(year, int(parts["month"]), int(parts["day"])).isoformat()


def stored_performance_date(text: str) -> str:
    """譜庫視窗填的日期存成什麼：讀得懂的存成「年-月-日」，看不懂的照原樣（那裡不擋）"""
    try:
        return parse_performance_date(text)
    except ValueError:
        return text.strip()


def parse_performance_status(text: str) -> str:
    """把人打的狀態讀成 PerformanceStatus 的值；沒填是已規劃

    Raises:
        ValueError: 不是認得的狀態
    """
    if not text.strip():
        return PerformanceStatus.PLANNED.value
    status = _STATUS_NAMES.get(text_key(text))
    if status is None:
        raise ValueError(f"not a performance status: {text}")
    return status.value
