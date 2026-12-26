# -*- coding: utf-8 -*-
"""
Google 上的譜庫跟這台電腦的這一份合在一起：兩邊各改了什麼，以上次讀到的比出來（ADR 0009）

三份一格一格比：上次讀到的（base）、這台電腦的（local）、Google 上現在的（remote）。

    - 這台電腦沒改過：照 Google 的，別台新增的進來，別台刪掉的拿掉
    - 只有這台電腦改過：留著，還沒送到 Google 的改動就是它跟 base 的差
    - 兩邊改成不同的：先留這台電腦的，base 那一格不往前，下次照樣比得出來

人數的三欄、登記的檔的三欄各算一格，不會拼成兩邊都沒有的值。列的先後照 Google，這台電腦新增的接在後面。

使用範例：
    both = merged(base, local, remote)
    both.rows     # 這台電腦接下來的內容
    both.base     # 下次比的時候用
"""
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from core.catalog_constants import SHEET_CONCERT_HEADCOUNTS, SHEET_HEADERS, SHEET_PARTS
from core.catalog_state import Rows

_HEADCOUNT = ("headcount_min", "headcount_max", "headcount_open_ended")
# 要一起換的欄；沒列的一欄一格
_TOGETHER: Mapping[str, Sequence[Tuple[str, ...]]] = {
    SHEET_PARTS: (_HEADCOUNT, ("drive_file_id", "file_name", "md5")),
    SHEET_CONCERT_HEADCOUNTS: (_HEADCOUNT,),
}


@dataclass(frozen=True)
class Merged:
    """合好的結果

    Attributes:
        rows: 這台電腦接下來的內容
        base: 下次比的時候，當成上次讀到的
    """
    rows: Rows
    base: Rows


def merged(base: Rows, local: Rows, remote: Rows) -> Merged:
    """把三份合起來；每一份都要有同樣的工作表

    Args:
        base: 上次讀到的 Google 上的內容
        local: 這台電腦現在的內容
        remote: 剛讀到的 Google 上的內容
    """
    rows: Dict[str, Dict[str, Mapping[str, str]]] = {}
    next_base: Dict[str, Dict[str, Mapping[str, str]]] = {}
    for sheet in local:
        rows[sheet], next_base[sheet] = {}, {}
        for row_id in dict.fromkeys((*remote[sheet], *local[sheet])):
            old, mine, theirs = (each[sheet].get(row_id) for each in (base, local, remote))
            kept, seen = _merged_row(_cells(sheet), old, mine, theirs)
            if kept is not None:
                rows[sheet][row_id] = kept
            if seen is not None:
                next_base[sheet][row_id] = seen
    return Merged(rows, next_base)


def without_base(local: Rows, remote: Rows) -> Rows:
    """不知道上次讀到什麼時（紀錄壞了）當成 base 的：兩邊都有的列照 Google 的，只有這台電腦有的當成還沒送出去的"""
    return {
        sheet: {row_id: row for row_id, row in rows.items() if row_id in remote[sheet]} for sheet, rows in local.items()
    }


def _merged_row(
    cells: Sequence[Tuple[str, ...]], old: Optional[Mapping[str, str]], mine: Optional[Mapping[str, str]],
    theirs: Optional[Mapping[str, str]],
) -> Tuple[Optional[Mapping[str, str]], Optional[Mapping[str, str]]]:
    """一列合起來：（這台電腦接下來的，下次的 base）；沒有那一列時為 None

    整列只有一邊有時：另一邊沒動過的跟著增減，動過的留這台電腦的，base 不往前。
    """
    if mine == old or mine == theirs:
        return theirs, theirs
    if theirs is None or mine is None:
        return mine, old
    if old is None:
        # 這台電腦新增、已經送到 Google 的（回應沒收到），那邊或這裡之後又改過：填了的都留著，填得不同的當成兩邊都改了
        old = dict.fromkeys(theirs, "")
    kept, seen = dict(mine), dict(old)
    for keys in cells:
        before, here, there = ([row.get(key, "") for key in keys] for row in (old, mine, theirs))
        if here in (before, there):
            kept.update(zip(keys, there))
            seen.update(zip(keys, there))
    return kept, seen


def _cells(sheet: str) -> List[Tuple[str, ...]]:
    """一張工作表的一列分成哪幾格，每一格是一起換的幾欄"""
    together = _TOGETHER.get(sheet, ())
    joined = {key for keys in together for key in keys}
    return [*together, *((key,) for key in SHEET_HEADERS[sheet] if key not in joined)]
