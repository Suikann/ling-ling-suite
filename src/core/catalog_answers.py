# -*- coding: utf-8 -*-
"""
要人選的一處選好了：這台電腦的內容與上次同步時的樣子各換成什麼

兩邊改到同一格的（core/catalog_conflicts.py）選之前哪一邊都沒有寫掉另一邊。選好之後：

    - 留著這台電腦的：上次同步時的樣子換成 Google 上的，兩份的差就是要送出去的
    - 改用 Google 上的：這台電腦的也換成 Google 上的

選過又復原的（is_asked_again），上次同步時的樣子已經是對的，不必再換。

使用範例：
    chosen = answered(conflict, use_theirs=True, rows=state.rows, base=base)
    chosen.rows, chosen.base
"""
from dataclasses import replace
from typing import Dict, NamedTuple, Sequence, Set, Tuple

from core.catalog_conflicts import Conflict, Place, is_same_at
from core.catalog_merge import merged, ordering
from core.catalog_owners import OWNED_SHEETS, owners_of
from core.catalog_rows import Row, Rows
from core.catalog_steps import Answer


class Chosen(NamedTuple):
    """選好之後"""
    rows: Rows
    base: Rows


def answered(conflict: Conflict, use_theirs: bool, rows: Rows, base: Rows) -> Chosen:
    """照人選的換

    Args:
        conflict: 哪一處
        use_theirs: 改用 Google 上的；False 是留著這台電腦的
        rows: 這台電腦現在的內容
        base: 上次同步時的樣子
    """
    new_base = base if conflict.is_asked_again else _with_theirs(conflict, base)
    if not use_theirs:
        return Chosen(rows, new_base)
    order = ordering(conflict.sheet)
    if order is not None and conflict.keys == (order.key,):
        return Chosen(_in_their_order(conflict, order.key, rows), new_base)
    new_rows = _with_theirs(conflict, rows)
    if conflict.keys:
        return Chosen(new_rows, new_base)
    gone = {place for place in conflict.places if conflict.their_row(place) is None}
    # Google 上的那一列屬於的，兩邊都已經沒有了（版本整張不見、選了照 Google 的）：拿回來也看不到，不拿
    gone |= {
        owner for sheet, row_id in conflict.places if (row := conflict.their_row((sheet, row_id))) is not None
        for owner in owners_of(sheet, row) if owner[1] not in new_rows[owner[0]]
    }
    return Chosen(_without_orphans(new_rows, gone) if gone else new_rows, new_base)


def _with_theirs(conflict: Conflict, rows: Rows) -> Rows:
    """有關的那幾格（整列的是整列）換成 Google 上的"""
    result: Dict[str, Dict[str, Row]] = {}
    for sheet, row_id in conflict.places:
        found, theirs = result.setdefault(sheet, dict(rows[sheet])), conflict.their_row((sheet, row_id))
        if theirs is None:
            found.pop(row_id, None)
        elif conflict.keys and row_id in found:
            found[row_id] = {**found[row_id], **{key: theirs[key] for key in conflict.keys}}
        elif not conflict.keys:
            found[row_id] = theirs
    return {**rows, **result}


def _in_their_order(conflict: Conflict, key: str, rows: Rows) -> Rows:
    """排成 Google 上的順序；Google 上還沒有的列留在原本的前一列後面"""
    sheet, owner = conflict.sheet, ordering(conflict.sheet).owner
    here = rows[sheet]
    known = [row_id for row_id in conflict.row_ids if row_id in here and conflict.their_row((sheet, row_id)) is not None]
    if not known:
        return rows
    place = tuple(here[known[0]][column] for column in owner)
    mine = {row_id: row for row_id, row in here.items() if tuple(row[column] for column in owner) == place}
    before = {row_id: mine[row_id] for row_id in known}
    theirs = {row_id: {**mine[row_id], key: conflict.their_row((sheet, row_id))[key]} for row_id in known}
    blank = {name: {} for name in rows}
    both = merged({**blank, sheet: before}, {**blank, sheet: mine}, {**blank, sheet: theirs})
    merged_order = {row_id: {**row, key: both.rows[sheet][row_id][key]} for row_id, row in mine.items()}
    return {**rows, sheet: {row_id: merged_order.get(row_id, row) for row_id, row in here.items()}}


def _without_orphans(rows: Rows, gone: Set[Place]) -> Rows:
    """屬於剛拿掉的那幾列的也拿掉，不留下看不到的"""
    result = dict(rows)
    for sheet in OWNED_SHEETS:  # 上層的在前
        lost = [row_id for row_id, row in result[sheet].items() if any(owner in gone for owner in owners_of(sheet, row))]
        if lost:
            gone = gone | {(sheet, row_id) for row_id in lost}
            result[sheet] = {row_id: row for row_id, row in result[sheet].items() if row_id not in lost}
    return result


# --- 復原與重做 ---

def again_open(answers: Sequence[Answer], rows: Rows) -> Tuple[Answer, ...]:
    """復原之後要再問一次的：這台電腦的是選之前的樣子。選好之後別處又改過的不問，那一處已經不是同一回事

    Args:
        answers: 那一步選好的
        rows: 復原之後的內容
    """
    return tuple(each for each in answers if is_same_at(each.conflict, {**_blank(rows), **each.mine.theirs}, rows))


def _blank(rows: Rows) -> Rows:
    """每一張工作表都沒有列"""
    return {sheet: {} for sheet in rows}


def with_reopened(conflicts: Sequence[Conflict], answers: Sequence[Answer]) -> Tuple[Conflict, ...]:
    """再問一次：Google 上可能已經是這台電腦的，之後比不出來，記著是選過的"""
    return (*conflicts, *(replace(each.conflict, is_asked_again=True) for each in answers))


def without_answered(conflicts: Sequence[Conflict], answers: Sequence[Answer]) -> Tuple[Conflict, ...]:
    """重做：又選好了"""
    places = {(each.conflict.places, each.conflict.keys) for each in answers}
    return tuple(conflict for conflict in conflicts if (conflict.places, conflict.keys) not in places)
