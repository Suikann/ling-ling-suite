# -*- coding: utf-8 -*-
"""
一邊刪掉一整首、一整個版本，另一邊改過或加了裡面的東西：哪幾列要一起留著

只留改過的那一列不夠：聲部沒有版本就沒有地方放，曲目沒有版本就是空的。所以連同它上面被刪掉的、底下跟著被刪掉的一起算一處，選「留著」
才救得回整首。跟它無關而刪掉的照刪。演出與外借是紀錄，曲目刪掉了照樣在，不算在曲目底下。

使用範例：
    for tree in kept_trees(base, kept=local, deleted=remote, is_changed=…):     # 別處刪了、這台電腦改過的
        tree[0]      # 最上面的那一列，例如 (SHEET_PIECES, "p1")
"""
from typing import Callable, Dict, List, Mapping, Set, Tuple

from core.catalog_conflicts import Place
from core.catalog_constants import (
    SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS,
    SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_rows import Row, Rows

# 底下的列以哪一欄指著上面的哪一列；上面的先列。加一張有上下的工作表要登記
_ABOVE: Mapping[str, Tuple[Tuple[str, str], ...]] = {
    SHEET_EDITIONS: (("piece_id", SHEET_PIECES),),
    SHEET_MOVEMENTS: (("piece_id", SHEET_PIECES),),
    SHEET_PARTS: (("edition_id", SHEET_EDITIONS), ("movement_id", SHEET_MOVEMENTS)),
    SHEET_DURATIONS: (("piece_id", SHEET_PIECES), ("movement_id", SHEET_MOVEMENTS)),
    SHEET_PERFORMANCES: (("concert_id", SHEET_CONCERTS),),
    SHEET_CONCERT_HEADCOUNTS: (("performance_id", SHEET_PERFORMANCES),),
}


def above(sheet: str, row: Row) -> List[Place]:
    """一列在哪幾列底下"""
    return [(parent, row[key]) for key, parent in _ABOVE.get(sheet, ()) if row[key]]


def kept_trees(
    base: Rows, kept: Rows, deleted: Rows, is_changed: Callable[[str, Row, Row], bool],
) -> List[Tuple[Place, ...]]:
    """deleted 那一邊刪掉的列裡，因為 kept 那一邊改過或加了東西而要一起留著的，一處一組；最上面的那一列在前

    kept 那一邊加在它們底下的新列也在裡面：上面的還沒選好，放不進去。

    Args:
        base: 上次同步時的樣子
        kept: 還留著的那一邊
        deleted: 刪掉的那一邊
        is_changed: 一列（工作表、上次的、現在的）人改過沒有
    """
    gone: Dict[Place, Row] = {}
    new: Dict[Place, Row] = {}
    for sheet, rows in kept.items():
        for row_id, row in rows.items():
            if row_id not in deleted[sheet]:
                (gone if row_id in base[sheet] else new)[(sheet, row_id)] = row
    if not gone:
        return []
    found: Set[Place] = set()

    def climb(place: Place) -> None:
        """連同它上面也被刪掉的"""
        if place in gone and place not in found:
            found.add(place)
            for each in above(place[0], gone[place]):
                climb(each)
    for place, row in gone.items():
        if is_changed(place[0], base[place[0]][place[1]], row):
            climb(place)
    for sheet, rows in kept.items():
        for row_id, row in rows.items():
            place, old = (sheet, row_id), base[sheet].get(row_id)
            if place not in gone and (old is None or row != old and is_changed(sheet, old, row)):
                for each in above(sheet, row):
                    climb(each)
    if not found:
        return []
    candidates, size = {**gone, **new}, 0
    while size != len(found):  # 最多三層：曲目、版本、分譜
        size = len(found)
        found |= {place for place, row in candidates.items() if any(each in found for each in above(place[0], row))}

    def top(place: Place) -> Place:
        """這一處最上面的那一列"""
        return next((top(each) for each in above(place[0], candidates[place]) if each in found), place)
    trees: Dict[Place, List[Place]] = {}
    for place in candidates:
        if place in found:
            trees.setdefault(top(place), []).append(place)
    return [(first, *(place for place in places if place != first)) for first, places in trees.items()]
