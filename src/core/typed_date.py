# -*- coding: utf-8 -*-
"""
演出日期欄裡打的字：看懂它是哪一天，打字途中自己補上斜線

比試算表那邊（core/catalog_performances.py 的 parse_performance_date，只認有年的寫法、不猜）多認幾種：中間空一格的、
民國年連著寫的，與沒寫年的。沒寫年的取今天以後最近的那一天（借出的日期是今天以前最近的），欄位接著顯示完整的年月日，看得出取錯；
其他的要打年。

使用範例：
    typed_date("116/7/29", today)     # date(2027, 7, 29)
    typed_date("7/29", today)         # 今天以後最近的 7 月 29 日
    slashed("20270")                  # "2027/0"
"""
import re
import unicodedata
from datetime import date
from typing import List, Optional

from core.catalog_performances import parse_performance_date

_SEPARATORS = r"[\s\-.。．／、/]+"
_NO_YEAR = tuple(re.compile(pattern) for pattern in (r"(\d{1,2})/(\d{1,2})", r"(\d\d)(\d\d)", r"(\d{1,2})月(\d{1,2})日?"))
# 自己補的斜線後面又打了「年」：2027/年
_SLASHED_YEAR = re.compile(r"^(\d{3,4})/年")
_ROC_TOGETHER = re.compile(r"(1\d\d)(\d\d)(\d\d)")
# 2 月 29 日最多要往後（往前）找幾年
_YEARS_AHEAD = 8


def typed_date(text: str, today: date, looks_back: bool = False) -> Optional[date]:
    """人打的日期是哪一天；空白時為 None

    Args:
        text: 打的字
        today: 今天；沒寫年時從這天往後找
        looks_back: 記的是已經過去的（借出的日期）：沒寫年時往前找

    Raises:
        ValueError: 看不懂，或沒有這一天
    """
    words = unicodedata.normalize("NFKC", text).strip()
    if not words:
        return None
    words = _ROC_TOGETHER.sub(r"\1/\2/\3", words) if _ROC_TOGETHER.fullmatch(words) else re.sub(_SEPARATORS, "/", words)
    short = next((match for match in (pattern.fullmatch(words) for pattern in _NO_YEAR) if match), None)
    if short is None:
        return date.fromisoformat(parse_performance_date(words))
    month, day = int(short[1]), int(short[2])
    for step in range(_YEARS_AHEAD + 1):
        year = today.year - step if looks_back else today.year + step
        try:
            found = date(year, month, day)
        except ValueError:
            continue
        if found == today or (found < today) == looks_back:
            return found
    raise ValueError(f"no such day: {text}")


def day_of(stored: str) -> Optional[date]:
    """譜庫裡存著的日期是哪一天；沒有寫，或寫的不是日期（「六月初」）時為 None"""
    try:
        return date.fromisoformat(parse_performance_date(stored) or "-")
    except ValueError:
        return None


def has_passed(day: Optional[date], today: date) -> bool:
    """那一天過了，就是演過；沒有日期、看不懂的不算"""
    return day is not None and day < today


def day_text(stored: str) -> str:
    """譜庫裡存著的日期在畫面上的寫法：2027/07/17；不是日期的照原樣"""
    day = day_of(stored)
    return f"{day:%Y/%m/%d}" if day else stored.strip()


def slashed(typed: str) -> str:
    """打字途中補上斜線：20270729、2027 7 29、1160729、0729 都不必自己打；接著打「年」時收回，有別的字時照原樣"""
    if _SLASHED_YEAR.match(typed):
        return _SLASHED_YEAR.sub(r"\1年", typed)
    words = re.sub(_SEPARATORS, "/", unicodedata.normalize("NFKC", typed)).lstrip("/")
    if re.search(r"[^0-9/]", words):
        return typed
    parts = words.split("/")
    if len(parts) == 2 and len(parts[0]) == 2 and parts[0][0] == "1" and len(parts[1]) > 2:
        parts = ["".join(parts)]  # 前面當成月日的其實是民國年：11/212 是 112/12
    if len(parts) == 1:
        parts = _split_digits(parts[0])
    if len(parts) == 2 and len(parts[0]) > 2:
        month = parts[1]
        if len(month) == 1 and month in "23456789":
            parts[1:] = ["0" + month, ""]  # 不會再接下一位了
        elif len(month) >= 2:
            parts[1:] = [month[:2], month[2:]]
    return "/".join(parts[:3])


def _split_digits(digits: str) -> List[str]:
    """連著打的數字切成年與後面的，或月與日；還看不出來時不切"""
    if len(digits) >= 4 and 1900 <= int(digits[:4]) <= 2199:
        return [digits[:4], digits[4:]]
    if len(digits) == 4 and 1 <= int(digits[:2]) <= 12 and 1 <= int(digits[2:]) <= 31:
        return [digits[:2], digits[2:]]
    if len(digits) > 4 and digits[0] == "1":
        return [digits[:3], digits[3:]]
    return [digits]
