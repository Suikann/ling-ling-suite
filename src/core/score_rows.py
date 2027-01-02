# -*- coding: utf-8 -*-
"""
分譜的一列放著哪一份譜：認出是哪一份（content_of）、拿掉（without_scores）、哪幾份從一列換到了另一列（shifted_scores），兩邊合起來時
一份都不會不見（with_scores_of_both）

移到別首、把譜給缺譜的聲部、兩個聲部對調，記下來都是兩列各改一次。改回去時要當成一件事：只改回其中一列的話，那一份會兩邊都有，或
哪裡都沒有（core/catalog_undo.py 的 reverted）。「別處改的」也因此列成一項（core/catalog_taken_items.py）。

使用範例：
    for shifted in shifted_scores(step.changes):
        shifted.source, shifted.target          # "t1"、"t9"：分譜的編號
"""
from typing import Collection, Dict, Iterable, List, NamedTuple, Optional

from core.catalog_constants import REGISTER, SHEET_PARTS
from core.catalog_models import is_true
from core.catalog_owners import owners_of
from core.catalog_rows import Row, Rows
from core.catalog_steps import RowChange, Step


class ShiftedScore(NamedTuple):
    """換了一列的一份譜

    Attributes:
        source: 原本在哪一列（分譜的編號）
        target: 換到哪一列
        content: 是哪一份（content_of）
    """
    source: str
    target: str
    content: str


def content_of(part: Optional[Row]) -> str:
    """分譜的一列放著哪一份：內容（MD5）；舊的泠靈沒有寫的，以登記的檔認。沒有這一列、沒有譜時是空字串"""
    return part.get("md5", "") or part.get("drive_file_id", "") if part is not None else ""


def without_scores(rows: Rows, part_ids: Collection[str]) -> Rows:
    """這幾列的譜沒有了：聲部留著，變成缺譜；還沒切的合併譜只有一份譜，整列拿掉"""
    if not part_ids:
        return rows
    blank, parts = dict.fromkeys(REGISTER, ""), {}
    for part_id, part in rows[SHEET_PARTS].items():
        if part_id not in part_ids:
            parts[part_id] = part
        elif not is_true(part["is_combined"]):
            parts[part_id] = {**part, **blank}
    return {**rows, SHEET_PARTS: parts}


def with_scores_of_both(rows: Rows, mine: Rows, theirs: Rows, asked: Iterable[Row] = (), steps: Iterable[Step] = ()) -> Rows:
    """兩邊各自都還有的一份譜，合起來卻哪裡都沒有時，放回它在的那一列

    別台把它移到另一列，內容先到了 Drive、試算表還沒寫；這台看到那一列換了一份就換掉、改回去，接著才知道原本那一列已經空了。兩邊都沒有
    要它不見。

    Args:
        rows: 合好的
        mine: 這台電腦的
        theirs: Google 上的
        asked: 還要人選的那幾列，Google 上的：裡面的還沒有不見
        steps: 這台記著的每一步：在裡面換過列的，那一列跟著復原拿掉了也放回來；人自己刪掉的列不放
    """
    here, there, now = ({content_of(part) for part in side[SHEET_PARTS].values()} for side in (mine, theirs, rows))
    lost = (here & there) - now - {"", *map(content_of, asked)}
    moved = {each.content for step in steps for each in shifted_scores(step.changes)} if lost else ()
    back: Dict[str, Row] = {}
    for part_id, part in (*mine[SHEET_PARTS].items(), *theirs[SHEET_PARTS].items()) if lost else ():
        content, left = content_of(part), rows[SHEET_PARTS].get(part_id)
        if content not in lost:
            continue
        has_place = left is None and content in moved and all(owner in rows[sheet] for sheet, owner in owners_of(SHEET_PARTS, part))
        if has_place or left is not None and not content_of(left):
            back[part_id] = part if left is None else {**left, **{key: part[key] for key in REGISTER}}
            lost.discard(content)
    return {**rows, SHEET_PARTS: {**rows[SHEET_PARTS], **back}} if back else rows


def shifted_scores(changes: Iterable[RowChange]) -> List[ShiftedScore]:
    """改動裡換了一列的每一份譜；內容一樣的有好幾份時依先後一份對一份

    Args:
        changes: 改了什麼；沒有動到譜的那幾列不看
    """
    left: Dict[str, List[str]] = {}   # 內容 → 哪幾列原本是它，現在不是
    came: Dict[str, List[str]] = {}   # 內容 → 哪幾列現在是它，原本不是
    for change in changes:
        if change.sheet != SHEET_PARTS:
            continue
        before, after = content_of(change.before), content_of(change.after)
        if before == after:
            continue
        if before:
            left.setdefault(before, []).append(change.row_id)
        if after:
            came.setdefault(after, []).append(change.row_id)
    return [
        ShiftedScore(source, target, content) for content, sources in left.items() for source, target in zip(sources, came.get(content, ()))
    ]
