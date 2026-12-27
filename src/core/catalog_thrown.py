# -*- coding: utf-8 -*-
"""
換掉與刪掉的一件（core/catalog_state.py 的 thrown）：什麼時候、是哪一列、那一次改了什麼，與存成什麼樣子

怎麼記下、列出來與拿回來在 core/catalog_take_back.py。

使用範例：
    thrown = Thrown("9f2c", "2026-12-27T01:56:00+08:00", SHEET_PARTS, "t3", step)
    unpacked_thrown(packed_thrown(thrown)) == thrown
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Sequence, Tuple

from core.catalog_conflicts import Place
from core.catalog_rows import Row
from core.catalog_steps import RowChange, Step, packed_step, unpacked_step

# 留幾天，跟 Google 雲端硬碟的垃圾桶與舊版本一樣
KEPT_DAYS = 30
_KEYS = ("mark", "at", "sheet", "row_id", "step")


@dataclass(frozen=True)
class Thrown:
    """換掉或刪掉的一件

    Attributes:
        mark: 認它用的編號
        at: 什麼時候不見的（ISO 8601，帶時區）
        sheet: 刪掉的是哪張工作表的；換掉、刪掉一份譜的是分譜工作表
        row_id: 刪掉的那一列；換掉、刪掉一份譜的是那個聲部，那一列還在
        step: 那一次改了什麼
    """
    mark: str
    at: str
    sheet: str
    row_id: str
    step: Step

    @property
    def place(self) -> Place:
        """是哪一列"""
        return self.sheet, self.row_id

    @property
    def change(self) -> RowChange:
        """那一列改了什麼"""
        return next(each for each in self.step.changes if (each.sheet, each.row_id) == self.place)

    @property
    def score(self) -> Optional[Row]:
        """換掉、刪掉的那份譜登記的三欄；刪掉的是整列時為 None"""
        return None if self.change.after is None else self.change.before

    @property
    def date(self) -> datetime:
        """什麼時候不見的"""
        return datetime.fromisoformat(self.at)


def without_expired(thrown: Sequence[Thrown], now: datetime) -> Tuple[Thrown, ...]:
    """拿掉滿 30 天的"""
    return tuple(each for each in thrown if now - each.date < timedelta(days=KEPT_DAYS))


def packed_thrown(thrown: Thrown) -> Dict[str, Any]:
    """換成可以存成 JSON 的樣子"""
    return dict(zip(_KEYS, (thrown.mark, thrown.at, thrown.sheet, thrown.row_id, packed_step(thrown.step))))


def unpacked_thrown(data: Any) -> Thrown:
    """packed_thrown 的反方向

    Raises:
        NewerStep: 更新版的泠靈記的
        ValueError: 內容壞了
    """
    try:
        mark, at, sheet, row_id, step = (data[key] for key in _KEYS)
        found = Thrown(mark, at, sheet, row_id, unpacked_step(step))
        if not all(isinstance(text, str) for text in (mark, at, sheet, row_id)) or found.date.tzinfo is None:
            raise ValueError("unreadable thrown")
        next(each for each in found.step.changes if (each.sheet, each.row_id) == found.place)
        return found
    except (KeyError, TypeError, StopIteration) as error:
        raise ValueError(f"unreadable thrown: {error}") from error
