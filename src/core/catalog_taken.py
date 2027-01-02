# -*- coding: utf-8 -*-
"""
從 Google 收進來的改動：原本是什麼、改成什麼，人看過之前都記著，改得回去

每次跟 Google 上的合好之後，這台電腦上跟原本不同的列（with_taken）併進記著的那一份：同一格改了幾次，留最早的原本與最後的樣子。
在試算表上改的與別台電腦改的分開記，以那一列的 changed_by 分；人沒有改的（Drive 檔的 ID、檔名、資料夾）不算。
記的形狀跟復原的一步一樣（core/catalog_steps.py），改回去也是同一套（core/catalog_undo.py 的 reverted）：之後又改過的不動。

寫成人看得懂的在 core/catalog_elsewhere.py。

使用範例：
    taken = with_taken(state.taken, state.rows, both.rows, base, remote)
    still_there(taken.on_sheet, both.rows).changes      # 還是收進來的那個樣子的
"""
from dataclasses import replace
from typing import Dict, List, NamedTuple, Optional, Sequence

from core.catalog_constants import (
    CHANGED_ON_SHEET, FILLED_COLUMNS, REGISTER, SHEET_CLUB_SETTINGS, SHEET_PARTS, SHEET_PERFORMANCES, STAMPS,
)
from core.catalog_merge import Followed
from core.catalog_rows import Row, Rows
from core.catalog_steps import Area, RowChange, Spot, Step
from core.catalog_undo import joined, step_between

_NOTHING = Step(Spot(Area.ELSEWHERE), ())


class Taken(NamedTuple):
    """收進來的，人還沒看過的

    Attributes:
        on_sheet: 在 Google 試算表上改的
        on_computer: 別台電腦改的；這次打開之後的，關掉就不記了
    """
    on_sheet: Step = _NOTHING
    on_computer: Step = _NOTHING


def with_taken(
    taken: Taken, before: Rows, after: Rows, base: Rows, remote: Rows, followed: Sequence[Followed] = (),
) -> Taken:
    """又收進了一次

    Args:
        taken: 記著的
        before: 合之前這台電腦的
        after: 合好的
        base: 合的時候，上次同步時的樣子
        remote: Google 上的：在哪裡改的看它，這台電腦那一列還有沒送的時，合好的寫的是這台電腦
        followed: 這台電腦加的、跟著換了指揮的樂章（Merged.followed）：算在它跟著的那一列改的地方，改回去時一起
    """
    if before is after:
        return taken
    found = step_between(before, after, Spot(Area.ELSEWHERE))
    typed = [change for change in (_typed(change) for change in found.changes) if change is not None]
    sides: Dict[bool, List[RowChange]] = {True: [], False: []}
    beside = {(SHEET_PERFORMANCES, each.row_id): each.beside for each in followed}
    for change in typed:
        if change.before == change.after:  # 順序有動的那一處，沒有動到的列當時排在哪裡
            for side in sides.values():
                side.append(change)
            continue
        # 社團設定沒有記在哪裡改的：別台改的也算在試算表上改的，整個譜庫的檔名跟著換，要在上方說
        row_id = change.row_id if change.is_whole else beside.get((change.sheet, change.row_id), change.row_id)
        is_on_sheet = change.sheet == SHEET_CLUB_SETTINGS or _is_on_sheet(
            base[change.sheet].get(row_id), remote[change.sheet].get(row_id),
        )
        sides[is_on_sheet].append(change)
    steps = []
    for known, changes in zip(taken, (sides[True], sides[False])):
        step = Step(Spot(Area.ELSEWHERE), tuple(changes))
        steps.append(known if step.is_empty else joined(known, step))
    return Taken(*steps)


def without_seen(taken: Taken, seen: Taken) -> Taken:
    """人看過了 seen 那些之後還沒看過的：看的時候又收進的留著，沒有新的時是空的

    Args:
        taken: 現在記著的
        seen: 人看到的那一刻記著的
    """
    steps = []
    for now, then in zip(taken, seen):
        known = {(change.sheet, change.row_id): change for change in then.changes}
        left = [_besides(change, known.get((change.sheet, change.row_id))) for change in now.changes]
        # 排在旁邊、沒有改到的只是用來說先後：有新的重排過時才要
        has_new = any(change is not None and change.before != change.after for change in left)
        steps.append(replace(now, changes=tuple(change for change in left if change is not None)) if has_new else _NOTHING)
    return Taken(*steps)


def _besides(change: RowChange, known: Optional[RowChange]) -> Optional[RowChange]:
    """一列的改動，去掉人看過的那幾格；都看過了時為 None"""
    if known is None or change.before == change.after:
        return change
    if change.is_whole or known.is_whole:
        return None if change == known else change
    keys = [key for key in change.after if change.after[key] != known.after.get(key)]
    return change._replace(**{
        name: {key: side[key] for key in keys} for name, side in (("before", change.before), ("after", change.after))
    }) if keys else None


def _is_on_sheet(old: Optional[Row], row: Optional[Row]) -> bool:
    """這一列是在試算表上改的；改動時間沒有換的是舊版泠靈改的，或直接在 Drive 上換了檔，寫著的是再上一次在哪裡改的"""
    return row is not None and row.get(STAMPS[1]) == CHANGED_ON_SHEET and (old is None or any(old[key] != row[key] for key in STAMPS))


def _typed(change: RowChange) -> Optional[RowChange]:
    """只留人改的欄；都是泠靈填的時為 None。換了一份譜時登記的三欄一起留，改回去才接得上那個檔"""
    if change.is_whole:
        return change
    filled = set(FILLED_COLUMNS[change.sheet])
    if change.sheet == SHEET_PERFORMANCES:
        filled |= {"performance_date", "venue"}  # 舊版改的，換到那一場了（core/concert_older_dates.py），那一場另外列
    if change.sheet == SHEET_PARTS and "md5" in change.after:
        filled -= set(REGISTER)
    keys = [key for key in change.after if key not in filled]
    if not keys:
        return None
    return change._replace(before={key: change.before[key] for key in keys}, after={key: change.after[key] for key in keys})


def still_there(step: Step, rows: Rows) -> Step:
    """收進來的裡，現在還是那個樣子的：改回去的、之後又改過的不在裡面，復原了又回來

    Args:
        step: 記著的
        rows: 這台電腦現在的內容
    """
    found = []
    for change in step.changes:
        row = rows[change.sheet].get(change.row_id)
        if change.after is None:
            if row is None:
                found.append(change)
        elif row is None:
            continue
        elif change.before is None:
            found.append(change)
        else:
            # 改過、別台刪掉、又放回來的，原本的只記著改過的那幾欄
            keys = [key for key, value in change.after.items() if key in change.before and row.get(key, "") == value]
            if "md5" in change.after and "md5" not in keys:  # 登記的三欄是一格：又換了一份、還沒登記的，檔案那兩欄碰巧一樣
                keys = [key for key in keys if key not in REGISTER]
            if keys:
                found.append(change._replace(
                    before={key: change.before[key] for key in keys}, after={key: change.after[key] for key in keys},
                ))
    return Step(step.spot, tuple(found))
