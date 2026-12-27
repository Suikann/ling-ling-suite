# -*- coding: utf-8 -*-
"""
Google 上的工作表整張換過、或一次少掉很多列：不像是人一列一列刪的，整份先不合併，改成問人

有人刪掉整張程式用的工作表之後，舊版泠靈打開時會補一張空白的，新的泠靈照常合併就會把這台電腦的也清空。符合任一條就問：

    - 工作表的 ID 跟上次不同（刪掉重建的），而且上次有的列少了
    - 一次少掉 MANY 列以上，而且超過三分之一；上層的曲目或版本也一起不見的不算，那是刪了整首

讀進整份與送出之前都經 core/catalog_reconcile.py 的 reconciled，由它呼叫。選「照 Google 的」是這台電腦的也拿掉，
「放回去」是再送一次（core/catalog_answers.py）。

使用範例：
    lost = wiped_sheets(base, local, remote, state.tabs, batch.sheet_ids)
    [(each.sheet, len(each.row_ids)) for each in lost]
"""
from typing import Mapping, Sequence, Tuple

from core.catalog_conflicts import Conflict
from core.catalog_owners import owners_of
from core.catalog_rows import Rows

# 一次少掉幾列以上算很多
MANY = 20


def wiped_sheets(
    base: Rows, local: Rows, remote: Rows, tabs_before: Mapping[str, str], tabs_now: Mapping[str, str],
) -> Tuple[Conflict, ...]:
    """不像是人一列一列刪的每一張工作表；都正常時是空的

    Args:
        base: 上次同步時的樣子，這台電腦送出去刪掉的已經不在裡面
        local: 這台電腦的；兩邊都刪掉了的不算少
        remote: Google 上現在的
        tabs_before: 上次每張工作表的 ID；不知道的不在裡面
        tabs_now: 現在的
    """
    found = []
    for sheet, rows in base.items():
        missing = [row_id for row_id in rows if row_id not in remote[sheet] and row_id in local[sheet]]
        if not missing:
            continue
        before, now = tabs_before.get(sheet, ""), tabs_now.get(sheet, "")
        is_remade = bool(before and now) and before != now
        alone = sum(all(owner in remote[name] for name, owner in owners_of(sheet, rows[row_id])) for row_id in missing)
        if is_remade or alone >= MANY and alone * 3 > len(rows):
            found.append(Conflict(sheet, tuple(missing), is_wiped=True))
    return tuple(found)


def with_put_back(
    base: Rows, local: Rows, remote: Rows, tabs_before: Mapping[str, str], tabs_now: Mapping[str, str], conflicts: Sequence[Conflict],
) -> Rows:
    """工作表刪掉之後，別台電腦先放回去了的那幾列：放回去的是那一台的，不一定看過這台電腦已經送出去的

    跟上次看到的不同時分不出哪一邊比較新（改動時間是整列一個），當成不知道上次的樣子：只有一邊填了的留著，填得不同的由人選。

    Args:
        base: 上次同步時的樣子
        local: 這台電腦的
        remote: Google 上現在的
        tabs_before: 上次每張工作表的 ID
        tabs_now: 現在的
        conflicts: 記著要人選的；整張換過、這台電腦還沒選，別台就放回去了的

    Returns:
        接下來比對用的 base
    """
    waiting = {(conflict.sheet, row_id) for conflict in conflicts if conflict.is_wiped for row_id in conflict.row_ids}
    result = dict(base)
    for sheet, rows in base.items():
        is_remade = bool(tabs_before.get(sheet) and tabs_now.get(sheet)) and tabs_before[sheet] != tabs_now[sheet]
        unsure = {
            row_id for row_id, row in rows.items() if (is_remade or (sheet, row_id) in waiting) and row_id in local[sheet]
            and remote[sheet].get(row_id, row) != row
        }
        if unsure:
            result[sheet] = {row_id: row for row_id, row in rows.items() if row_id not in unsure}
    return result
