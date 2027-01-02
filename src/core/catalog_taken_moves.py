# -*- coding: utf-8 -*-
"""
收進來的改動裡，譜從一列換到另一列的：一次移動是人做的一件事，列成一項（core/catalog_taken_items.py），改回去也整件一起

移到別首的，從同一處到同一處的算一次；給缺譜的聲部、兩個聲部對調的，一對算一次。那一列別的改動（人數、名稱）照樣自己一項；連同刪掉、
新增的那一首或那個聲部也是自己一項，但跟移動帶著一樣的改動（with_whole_moves）：只改回其中一項的話，譜會兩邊都有，或哪裡都沒有。

使用範例：
    rest, moves = moves_apart(changes, shifted_scores(changes), words)
    for move in moves:
        move.source, move.target, move.part_ids, move.changes
"""
from typing import Collection, Dict, List, NamedTuple, Sequence, Set, Tuple

from core.catalog_conflicts import Place
from core.catalog_constants import REGISTER, SHEET_PARTS
from core.catalog_models import is_true
from core.catalog_owners import owners_of
from core.catalog_steps import RowChange
from core.catalog_words import CatalogWords
from core.score_rows import ShiftedScore

# 樂器表的一處：（版本，樂章）
_Sheet = Tuple[str, str]


class TakenMove(NamedTuple):
    """一次移動

    Attributes:
        source: 從哪一處；同一處裡換的跟 target 一樣
        target: 到哪一處
        part_ids: 原本在哪幾列（分譜的編號）
        taker: 同一處裡給了哪一列；兩列對調、移到別處的是空字串
        changes: 兩邊每一列譜的改動；新增、刪掉的是整列
    """
    source: _Sheet
    target: _Sheet
    part_ids: Tuple[str, ...]
    taker: str
    changes: Tuple[RowChange, ...]


def moves_apart(
    changes: Sequence[RowChange], shifted: Sequence[ShiftedScore], words: CatalogWords,
) -> Tuple[List[RowChange], List[TakenMove]]:
    """把移動的從改動裡分出來

    Args:
        changes: 收進來、還是那個樣子的
        shifted: 其中換了一列的譜
        words: 查得到每一列，連同刪掉的

    Returns:
        （其他的改動，每一次移動）；整列刪掉的、跟著整首或整個版本新增的兩邊都有
    """
    if not shifted:
        return list(changes), []
    of_score: Dict[str, RowChange] = {}
    rest: List[RowChange] = []
    involved = {part_id for each in shifted for part_id in (each.source, each.target)}
    whole = {(change.sheet, change.row_id) for change in changes if change.is_whole}
    for change in changes:
        if change.sheet != SHEET_PARTS or change.row_id not in involved:
            rest.append(change)
        elif change.is_whole:
            of_score[change.row_id] = change
            row = change.after or change.before
            is_moved_itself = change.before is None or is_true(row["is_combined"])  # 多的那個聲部、合併譜那一列就是移動的一部分
            if not is_moved_itself or any(owner in whole for owner in owners_of(SHEET_PARTS, row)):
                rest.append(change)
        else:
            of_score[change.row_id] = _cells(change, set(change.after) & set(REGISTER))
            left = _cells(change, set(change.after) - set(REGISTER))
            rest += [left] if left.after else []

    def sheet_of(part_id: str) -> _Sheet:
        """一列在哪一處"""
        row = words.row(SHEET_PARTS, part_id)
        return row.get("edition_id", ""), row.get("movement_id", "")
    found: Dict[Tuple[_Sheet, _Sheet, Collection[str]], List[ShiftedScore]] = {}
    for each in shifted:
        source, target = sheet_of(each.source), sheet_of(each.target)
        found.setdefault((source, target, frozenset((each.source, each.target)) if source == target else ()), []).append(each)
    moves = []
    for (source, target, _pair), listed in found.items():
        part_ids = tuple(each.source for each in listed)
        rows = dict.fromkeys((*part_ids, *(each.target for each in listed)))
        taker = listed[0].target if source == target and len(listed) == 1 else ""
        moves.append(TakenMove(source, target, part_ids, taker, tuple(of_score[part_id] for part_id in rows)))
    return rest, moves


def _cells(change: RowChange, keys: Collection[str]) -> RowChange:
    """一列只留這幾欄"""
    return change._replace(**{
        name: {key: value for key, value in side.items() if key in keys}
        for name, side in (("before", change.before), ("after", change.after))
    })


def with_whole_moves(listed: Sequence[Sequence[RowChange]], moves: Sequence[TakenMove]) -> List[Tuple[RowChange, ...]]:
    """每一項帶著的改動；動到同一份譜的幾項都帶著全部，改回哪一項都整件一起

    Args:
        listed: 每一項自己的改動
        moves: 每一次移動；它們自己那一項也在 listed 裡
    """
    involved = {change.row_id for move in moves for change in move.changes}
    touched = [
        {change.row_id for change in changes if change.sheet == SHEET_PARTS and change.row_id in involved and _is_of_score(change)}
        for changes in listed
    ]
    groups: List[Set[int]] = []
    for number, rows in enumerate(touched):
        same = [group for group in groups if any(touched[each] & rows for each in group)]
        groups = [*(group for group in groups if group not in same), {number}.union(*same)]
    found = [tuple(changes) for changes in listed]
    for group in groups:
        for number in group if len(group) > 1 else ():
            together: Dict[Place, RowChange] = {}
            for change in (*listed[number], *(change for each in sorted(group) for change in listed[each])):
                together.setdefault((change.sheet, change.row_id), change)
            found[number] = tuple(together.values())
    return found


def _is_of_score(change: RowChange) -> bool:
    """改的是譜，不只是那一列的別的欄"""
    return change.is_whole or any(key in change.after for key in REGISTER)
