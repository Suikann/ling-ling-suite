# -*- coding: utf-8 -*-
"""
拿回來時沒有放回去的那幾列：主人那時不在，等它回來再放

一個版本與一個樂章都刪掉時，兩者交會的那幾份只記在先刪的那一件裡。先拿回來的那一件放不回它們（少了一個主人），那一件本身卻已經
在譜庫裡、不再列出來。兩台各刪一個、各自復原也是。所以列出來與拿回來都照 reachable 的，不直接照記著的：

- 主人還沒回來的，跟著刪掉主人的那一件：拿回那一件時一起回來
- 主人都回來了的，自己成為一件

樂章改回了整首的（樂章那一列不在了，卻不是刪掉的，不會回來），之前從它刪掉的聲部算整首的，拿回來放在整首。

一列被刪過幾次時，照最後刪掉它的那一件。這裡只換成另一種看法，記著的不改；同一件又刪一次、舊的那一筆要拿掉時，由
core/catalog_take_back.py 的 with_new 把沒放回去的接到新的那一筆（left_out_of）。

使用範例：
    for each in reachable(state.thrown, state.rows):
        each.mark, each.step
"""
from dataclasses import dataclass, replace
from typing import Dict, List, Sequence, Set, Tuple

from core.catalog_conflicts import Place
from core.catalog_constants import SHEET_CONCERTS, SHEET_EDITIONS, SHEET_LOANS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_owners import owners_of
from core.catalog_rows import Rows
from core.catalog_steps import RowChange
from core.catalog_thrown import Thrown

# 刪掉了會列出來的
THINGS = (SHEET_PIECES, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_CONCERTS, SHEET_LOANS)


@dataclass
class _Unit:
    """現在拿得回來的一件：thrown，與它放得回去的每一列"""
    thrown: Thrown
    places: Set[Place]


def reachable(thrown: Sequence[Thrown], rows: Rows) -> Tuple[Thrown, ...]:
    """記著的每一件照現在的樣子：連同等著它的那幾列；主人都回來了的那幾列各成為新的一件，接在後面

    Args:
        thrown: 記著的，後記的在後
        rows: 現在的內容
    """
    thrown = _in_the_whole(thrown, rows)
    last = _last_removed(thrown, rows)
    units: Dict[int, _Unit] = {}
    waiting: List[Tuple[Place, Dict[Place, RowChange]]] = []
    for number, each in enumerate(thrown):
        if each.score is None and not _is_there(each.place, rows):
            units[number] = _Unit(each, {place for place, (found, _change) in last.items() if found == number})
    alone: List[_Unit] = []
    for number, each in enumerate(thrown):
        if number in units or each.score is not None:
            continue
        left = {place: change for place, (found, change) in last.items() if found == number}
        for top, group in _groups(left):
            if all(_is_there(owner, rows) for owner in owners_of(top[0], group[top].before)):
                step = replace(each.step, changes=tuple(group.values()))
                alone.append(_Unit(Thrown(f"{each.mark}/{top[1]}", each.at, *top, step), set(group)))
            else:
                waiting.append((top, group))
    everything = [*units.values(), *alone]
    is_moving = True
    while waiting and is_moving:  # 接上去的一組，可能又是另一組的主人
        is_moving = False
        for top, group in tuple(waiting):
            missing = {owner for owner in owners_of(top[0], group[top].before) if not _is_there(owner, rows)}
            home = next((unit for unit in everything if missing <= unit.places), None)
            if home is not None:
                home.thrown = replace(home.thrown, step=replace(
                    home.thrown.step, changes=(*home.thrown.step.changes, *group.values()),
                ))
                home.places |= set(group)
                waiting.remove((top, group))
                is_moving = True
    return (*(units[number].thrown if number in units else each for number, each in enumerate(thrown)), *(unit.thrown for unit in alone))


def _in_the_whole(thrown: Sequence[Thrown], rows: Rows) -> Sequence[Thrown]:
    """樂章不在了、也不是記著的哪一件刪掉的，從它刪掉的聲部當成整首的；沒有這種時就是 thrown"""
    last = _last_removed(thrown, rows)
    gone = {
        movement_id for (sheet, _row_id), (_number, change) in last.items()
        if sheet == SHEET_PARTS and (movement_id := change.before["movement_id"])
        and not _is_there((SHEET_MOVEMENTS, movement_id), rows) and (SHEET_MOVEMENTS, movement_id) not in last
    }

    def whole(change: RowChange) -> RowChange:
        """一列"""
        if change.sheet != SHEET_PARTS or not change.before or change.before.get("movement_id") not in gone:
            return change
        return change._replace(before={**change.before, "movement_id": ""})
    return [
        replace(each, step=replace(each.step, changes=tuple(map(whole, each.step.changes)))) if each.score is None else each
        for each in thrown
    ] if gone else thrown


def left_out_of(old: Thrown, thrown: Sequence[Thrown], rows: Rows) -> Tuple[RowChange, ...]:
    """old 那一件裡還沒放回去、之後也沒有另外刪過的；thrown 是記著的全部，old 在裡面"""
    number = next(number for number, each in enumerate(thrown) if each is old)
    return tuple(change for found, change in _last_removed(thrown, rows).values() if found == number)


def _last_removed(thrown: Sequence[Thrown], rows: Rows) -> Dict[Place, Tuple[int, RowChange]]:
    """刪掉過、現在還不在的每一列 → 最後是第幾件刪的，與那一列"""
    found: Dict[Place, Tuple[int, RowChange]] = {}
    for number, each in enumerate(thrown):
        for change in each.step.changes if each.score is None else ():
            place = change.sheet, change.row_id
            if change.before is not None and change.after is None and not _is_there(place, rows):
                found[place] = number, change
    return found


def _groups(left: Dict[Place, RowChange]) -> List[Tuple[Place, Dict[Place, RowChange]]]:
    """分成幾組：每一組最上面的那一列，與屬於它的；最上面的不會列出來的（時長）不算，那可能是人自己清掉的"""
    def top(place: Place) -> Place:
        """跟著哪一列"""
        owner = next((owner for owner in owners_of(place[0], left[place].before) if owner in left), None)
        return top(owner) if owner is not None else place
    found: Dict[Place, Dict[Place, RowChange]] = {}
    for place, change in left.items():
        found.setdefault(top(place), {})[place] = change
    return [(place, group) for place, group in found.items() if place[0] in THINGS]


def _is_there(place: Place, rows: Rows) -> bool:
    """這一列現在在"""
    return place[1] in rows[place[0]]
