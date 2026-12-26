# -*- coding: utf-8 -*-
"""
復原與重做：兩份內容差在哪裡（step_between）、兩步併成一步（joined）、把一步改回去（reverted）

改回去是三份的比對，跟收進別台電腦的改動同一套規則（core/catalog_merge.py）：以這一步改完的樣子當上次的，
這一步改之前的當這台電腦的，現在的當別台的。所以之後被別台電腦改過的那一格、重排過的順序不動，別台加的列也留著。

重做跟復原是同一件事：復原時真的改掉了什麼，再比成一步，重做就是把那一步改回去。譜庫自己填的欄（Drive 檔的 ID、檔名）
在那時候也一起記著，重做時譜不必再傳一次。

使用範例：
    step = step_between(before, after, Spot(piece_id="p1"))
    done = reverted(step, after)
    done.rows == before
"""
from dataclasses import replace
from typing import Dict, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_LOANS, SHEET_MOVEMENTS,
    SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES, STAMPS,
)
from core.catalog_merge import merged, ordering
from core.catalog_rows import Row, Rows
from core.catalog_steps import RowChange, Spot, Step

RowKey = Tuple[str, str]  # 工作表，編號

# 每張工作表的一列屬於誰（欄，工作表）：屬於的那一列不在了，它也看不到
_OWNERS: Mapping[str, Tuple[str, str]] = {
    SHEET_EDITIONS: ("piece_id", SHEET_PIECES), SHEET_MOVEMENTS: ("piece_id", SHEET_PIECES),
    SHEET_PARTS: ("edition_id", SHEET_EDITIONS), SHEET_DURATIONS: ("piece_id", SHEET_PIECES),
    SHEET_LOANS: ("edition_id", SHEET_EDITIONS), SHEET_CONCERT_HEADCOUNTS: ("performance_id", SHEET_PERFORMANCES),
}
# 還用到哪一列：用到的那一列不能拿掉
_USES: Mapping[str, Tuple[Tuple[str, str], ...]] = {
    **{sheet: (owner,) for sheet, owner in _OWNERS.items()},
    SHEET_PIECES: (("composer_id", SHEET_COMPOSERS),),
    SHEET_PARTS: (_OWNERS[SHEET_PARTS], ("movement_id", SHEET_MOVEMENTS)),
    SHEET_PERFORMANCES: (("piece_id", SHEET_PIECES), ("concert_id", SHEET_CONCERTS), ("movement_id", SHEET_MOVEMENTS)),
    SHEET_CONCERT_HEADCOUNTS: (_OWNERS[SHEET_CONCERT_HEADCOUNTS], ("part_id", SHEET_PARTS)),
}


class Reverted(NamedTuple):
    """改回去的結果

    Attributes:
        rows: 改回去之後的內容
        skipped: 有幾處之後被別台電腦改過，沒有動
    """
    rows: Rows
    skipped: int


# --- 比出一步 ---

def step_between(before: Rows, after: Rows, spot: Spot) -> Step:
    """before 到 after 改了什麼

    Args:
        before: 改之前的內容
        after: 改之後的內容
        spot: 改在哪裡
    """
    changes: List[RowChange] = []
    for sheet, now in after.items():
        old, found = before[sheet], []
        for row_id in dict.fromkeys((*old, *now)):
            was, row = old.get(row_id), now.get(row_id)
            if row is was or row == was:
                continue
            if was is None or row is None:
                found.append(RowChange(sheet, row_id, was, row, _row_above(row_id, old if row is None else now)))
                continue
            keys = [key for key in row if row[key] != was.get(key, "") and key not in STAMPS]
            if keys:
                found.append(RowChange(sheet, row_id, *({key: side.get(key, "") for key in keys} for side in (was, row))))
        changes += [*found, *_neighbours(sheet, found, old, now)]
    return Step(spot, tuple(changes))


def _row_above(row_id: str, rows: Mapping[str, Row]) -> str:
    """工作表上這一列的上一列；在最前面時為空字串"""
    above = ""
    for each in rows:
        if each == row_id:
            break
        above = each
    return above


def _neighbours(sheet: str, found: Sequence[RowChange], old: Mapping[str, Row], now: Mapping[str, Row]) -> List[RowChange]:
    """動到順序的那幾處，沒有改到的列當時排在哪裡：別台電腦又重排過時，才合得出順序"""
    order = ordering(sheet)
    if order is None:
        return []
    touched = {change.row_id for change in found}
    places = {
        tuple((now.get(change.row_id) or old[change.row_id])[key] for key in order.owner) for change in found
        if change.is_whole or order.key in change.after
    }
    return [
        RowChange(sheet, row_id, {order.key: row[order.key]}, {order.key: row[order.key]}) for row_id, row in now.items()
        if row_id not in touched and tuple(row[key] for key in order.owner) in places
    ] if places else []


def joined(first: Step, second: Step) -> Step:
    """接連的兩步當成一步；改在哪裡照前面那一步"""
    changes = {(change.sheet, change.row_id): change for change in first.changes}
    for change in second.changes:
        key = change.sheet, change.row_id
        early = changes.get(key)
        if early is None:
            changes[key] = change
            continue
        before = None if early.before is None else {**(change.before or {}), **early.before}
        after = None if change.after is None else {**(early.after or {}), **change.after}
        if before is None and after is None:
            del changes[key]
        else:
            changes[key] = RowChange(*key, before, after, early.follows if early.is_whole else change.follows)
    return Step(first.spot, tuple(changes.values()))


def with_merged_composers(steps: Sequence[Step], before: Rows, after: Rows) -> Tuple[Step, ...]:
    """兩台電腦各加的同一位作曲家併成一位之後（core/catalog_merge.py 的 with_shared_composers），記的每一步跟著換成那一位；
    那不是人改的，不換的話復原會以為是別台電腦改過曲目

    Args:
        steps: 記的每一步
        before: 併之前的內容
        after: 併之後的內容
    """
    same = {
        old["composer_id"]: after[SHEET_PIECES][row_id]["composer_id"] for row_id, old in before[SHEET_PIECES].items()
        if after[SHEET_PIECES][row_id]["composer_id"] != old["composer_id"]
    }

    def replaced(side: Optional[Row]) -> Optional[Row]:
        """曲目的一邊換成併好的那一位"""
        return {**side, "composer_id": same[side["composer_id"]]} if side and side.get("composer_id") in same else side
    return tuple(replace(step, changes=tuple(
        change._replace(before=replaced(change.before), after=replaced(change.after)) if change.sheet == SHEET_PIECES else change
        for change in step.changes
    )) for step in steps) if same else tuple(steps)


# --- 改回去 ---

def reverted(step: Step, rows: Rows) -> Reverted:
    """把一步改回去；之後被別台電腦改過的不動

    Args:
        step: 要改回去的一步
        rows: 現在的內容
    """
    skipped: Set[RowKey] = set()
    changes: Dict[str, List[RowChange]] = {}
    for change in step.changes:
        changes.setdefault(change.sheet, []).append(change)
    then, wanted, now = ({sheet: {} for sheet in rows} for _side_of in range(3))  # 這一步改完的、要改回去的、現在的
    for sheet, listed in changes.items():
        skipped |= {(sheet, change.row_id) for change in listed if _is_gone(change, rows[sheet]) and change.before != change.after}
        listed = [change for change in listed if not _is_gone(change, rows[sheet])]
        now[sheet] = {change.row_id: row for change in listed if (row := rows[sheet].get(change.row_id)) is not None}
        now[sheet].update(_newcomers(sheet, listed, rows[sheet]))
        then[sheet] = {change.row_id: _side(change, change.after, rows[sheet]) for change in listed if change.after is not None}
        wanted[sheet] = {change.row_id: _side(change, change.before, rows[sheet]) for change in listed if change.before is not None}
    both = merged(then, wanted, now)
    sides = {sheet: dict(both.rows[sheet]) for sheet in changes}
    for conflict in both.conflicts:
        for sheet, row_id in conflict.places:
            _keep_now(sides[sheet], row_id, now[sheet].get(row_id), conflict.keys)
        skipped.add((conflict.sheet, conflict.row_ids[0]))
    found = {**rows, **{sheet: _placed(listed, rows[sheet], now[sheet], sides[sheet]) for sheet, listed in changes.items()}}
    kept = _still_used(step, rows, found, skipped)
    for sheet in {sheet for sheet, _row_id in kept}:
        found[sheet] = {
            row_id: found[sheet].get(row_id, row) for row_id, row in rows[sheet].items()
            if row_id in found[sheet] or (sheet, row_id) in kept
        }
    for sheet, (column, parent) in _OWNERS.items():
        lost = {
            row_id for row_id, row in found[sheet].items() if row_id not in rows[sheet] and row[column] not in found[parent]
        }
        if lost:
            found[sheet] = {row_id: row for row_id, row in found[sheet].items() if row_id not in lost}
            skipped |= {(sheet, row_id) for row_id in lost}
    return Reverted(found, len(skipped))


def _is_gone(change: RowChange, rows: Mapping[str, Row]) -> bool:
    """這一步改過幾欄的列，現在整列都不在了"""
    return not change.is_whole and change.row_id not in rows


def _side(change: RowChange, cells: Row, rows: Mapping[str, Row]) -> Row:
    """這一列在一步的一邊是什麼樣子：沒有改到的欄照現在的；整列的是當時的整列"""
    return cells if change.is_whole else {**rows[change.row_id], **cells}


def _newcomers(sheet: str, changes: Sequence[RowChange], rows: Mapping[str, Row]) -> Dict[str, Row]:
    """動到順序的那幾處，這一步之後才有的列"""
    order = ordering(sheet)
    if order is None:
        return {}
    known = {change.row_id for change in changes}
    owners = [
        rows.get(change.row_id) or change.before or change.after for change in changes
        if order.key in (change.after or change.before)
    ]
    places = {tuple(row[key] for key in order.owner) for row in owners}
    return {
        row_id: row for row_id, row in rows.items()
        if places and row_id not in known and tuple(row[key] for key in order.owner) in places
    }


def _keep_now(side: Dict[str, Row], row_id: str, row: Optional[Row], keys: Sequence[str]) -> None:
    """別台電腦也改過的留著現在的樣子

    Args:
        side: 合好的一張工作表，改在這裡
        row_id: 哪一列
        row: 現在的這一列；沒有時為 None
        keys: 哪幾欄；整列的是空的
    """
    if row is None:
        side.pop(row_id, None)
    else:
        side[row_id] = {**side[row_id], **{key: row[key] for key in keys}} if keys and row_id in side else row


def _placed(
    changes: Sequence[RowChange], rows: Mapping[str, Row], now: Mapping[str, Row], side: Mapping[str, Row],
) -> Dict[str, Row]:
    """一張工作表換上改回去的列；拿回來的放回原本接著的那一列後面

    Args:
        changes: 這一步在這張工作表改的
        rows: 現在的全部的列
        now: 其中看過的
        side: 看過的改回去之後；沒有的是拿掉了
    """
    result = {row_id: side.get(row_id, row) for row_id, row in rows.items() if row_id not in now or row_id in side}
    back = [change for change in changes if change.row_id in side and change.row_id not in rows]
    if not back:
        return result
    order = list(result)
    for change in back:
        above = order.index(change.follows) if change.follows in result else len(order) if change.follows else -1
        order.insert(above + 1, change.row_id)
        result[change.row_id] = side[change.row_id]
    return {row_id: result[row_id] for row_id in order}


def _still_used(step: Step, rows: Rows, found: Rows, skipped: Set[RowKey]) -> Set[RowKey]:
    """新增的列改回去時不能拿掉的：別台電腦已經用到它，或改過它底下的

    匯入一首之後別台電腦填了它的人數，復原時整首留著，不是只剩那一個聲部，也不留下找不到曲目的列。

    Args:
        step: 改回去的這一步
        rows: 現在的內容
        found: 改回去之後的內容
        skipped: 沒有動的；因為有人在用而留著的加進來
    """
    removed = {
        (change.sheet, change.row_id) for change in step.changes
        if change.before is None and change.row_id in rows[change.sheet] and change.row_id not in found[change.sheet]
    }
    if not removed:
        return set()

    def top(key: RowKey) -> RowKey:
        """這一列屬於這一步新增的哪一列；上面沒有時是它自己"""
        sheet, row_id = key
        column, parent = _OWNERS.get(sheet, ("", ""))
        owner = (parent, rows[sheet][row_id][column]) if parent else key
        return top(owner) if owner != key and owner in removed else key

    def used_by(sheet: str, row: Row) -> Set[RowKey]:
        """這一列用到的、要拿掉的列"""
        return {(parent, row[column]) for column, parent in _USES.get(sheet, ()) if (parent, row[column]) in removed}
    held = {key for sheet in _USES for row in found[sheet].values() for key in used_by(sheet, row)}
    tops = {top(key) for key in held}
    kept = {key for key in removed if top(key) in tops}
    for sheet, row_id in tuple(kept):
        kept |= used_by(sheet, rows[sheet][row_id])
    skipped |= {key for key in tops if key[0] != SHEET_COMPOSERS}
    return kept
