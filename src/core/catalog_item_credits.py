# -*- coding: utf-8 -*-
"""
曲目單的一項共用一個的指揮與獨奏，兩邊都改了時算一處：問一次，選了哪一邊，每個樂章都照那一邊

同一套連著演的樂章是一項（core/program.py），這兩欄存在它的每一列。一列一列合（core/catalog_merge.py）會把同一件事問好幾次，選得不同時
一項就拆成兩項。所以合好之後，把同一項的併成一個 Conflict，row_ids 是那一項要一起選的每一列：

    - 兩邊都改了的，與只有這台電腦改了、連成這一項的
    - 只有一邊有的樂章：選之前，另一邊看到的那一格是空的，跟著那一項顯示；選了之後，那一邊沒有寫的跟著同一項別的樂章

緊接著的一項原本就是別人指揮的、兩邊都沒有動過時不算，就算哪一邊剛好改成同一位、看起來連成一項。

併好之後兩邊每個樂章都是同一位的（一邊清掉了，又跟著接進來的那一項）沒有什麼可以選，不問（without_alike）。

只有一邊換了指揮（清掉也是），另一邊同時在那一項加了樂章的，沒有改到同一格，不問：加的跟著改過的那一邊（with_newcomers）。

使用範例：
    both = with_newcomers(merged(base, rows, remote), base, rows, remote)
    both = asked_by_item(merged(base, rows, remote), base, rows, remote)
    rows = as_chosen(conflict, use_theirs, rows, base)      # 選好了
"""
from dataclasses import replace
from typing import Collection, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_conflicts import Conflict, sides_of_item
from core.catalog_constants import ITEM_COLUMNS, SHEET_EDITIONS, SHEET_PERFORMANCES, SHEET_PIECES
from core.catalog_merge import Followed, Merged
from core.catalog_models import Edition, Performance, Piece, sort_order_key
from core.catalog_rows import Row, Rows, as_model
from core.concerts import as_played
from core.program import items_of


def asked_by_item(both: Merged, base: Rows, local: Rows, remote: Rows) -> Merged:
    """跟 Google 上的合好之後，同一項的併成一處；別台剛加進這一項的樂章，這兩欄先空著、一起選

    Args:
        both: 合好的
        base: 合的時候，上次同步時的樣子
        local: 合之前這台電腦的
        remote: Google 上的
    """
    rows, seen, conflicts = both.rows, both.base, list(both.conflicts)
    for key, asked in _asked(conflicts).items():
        added = _added_there(key, asked, rows, base, local, remote)
        rows, seen = (
            {**side, SHEET_PERFORMANCES: _with_cells(side[SHEET_PERFORMANCES], key, dict.fromkeys(added, ""))} for side in (rows, seen)
        )
        conflicts += (Conflict(SHEET_PERFORMANCES, (row_id,), (key,)).seen_in(remote) for row_id in added)
    if len(conflicts) != len(both.conflicts):
        both = replace(both, rows=rows, base=seen, conflicts=tuple(conflicts))
    return without_alike(replace(both, conflicts=one_by_item(both.conflicts, both.rows, remote)))


def without_alike(both: Merged) -> Merged:
    """要人選的一項裡，空著的都跟著那一項別的樂章之後，兩邊每個樂章是同一位的不問：沒有什麼可以選。每一列都寫好，不留下空著等人選的

    Args:
        both: 合好的，同一項的已經併成一處
    """
    rows, seen = both.rows, both.base
    alike = [each for each in both.conflicts if _is_asked(each) and all(mine == theirs for mine, theirs in sides_of_item(each, rows).values())]
    for conflict in alike:
        (key,), there = conflict.keys, conflict.theirs.get(SHEET_PERFORMANCES, {})
        seen = {**seen, SHEET_PERFORMANCES: _with_cells(seen[SHEET_PERFORMANCES], key, {row_id: row[key] for row_id, row in there.items()})}
        rows = as_chosen(conflict, False, rows, seen)
    return replace(both, rows=rows, base=seen, conflicts=tuple(each for each in both.conflicts if each not in alike)) if alike else both


def with_newcomers(both: Merged, base: Rows, local: Rows, remote: Rows) -> Merged:
    """一邊換了一項的指揮（獨奏），另一邊同時在那一項加了樂章：加的寫著原本那一位，跟著改過的那一邊

    加的時候就寫別人的、合好之後不在那一項裡的不動。已經寫著改過的那一位的（別台跟著換好了，或看到之後才加的）也列在 followed，
    前後一樣：這台電腦復原換指揮的那一步時才會一起換回去。

    Args:
        both: 合好的
        base: 合的時候，上次同步時的樣子
        local: 合之前這台電腦的
        remote: Google 上的

    Returns:
        加的那幾列跟著換好的，followed 寫出是哪幾列；沒有這種時就是 both
    """
    followed = [
        each for adds, changes in ((local, remote), (remote, local)) for key in ITEM_COLUMNS
        for each in _newcomers(key, both.rows, base, adds, changes)
    ]
    if not followed:
        return both
    here = both.rows[SHEET_PERFORMANCES]
    for each in followed:
        here = _with_cells(here, each.key, {each.row_id: each.after})
    return replace(both, rows={**both.rows, SHEET_PERFORMANCES: here}, followed=(*both.followed, *followed))


def _newcomers(key: str, rows: Rows, base: Rows, adds: Rows, changes: Rows) -> Iterator[Followed]:
    """加的樂章要跟著換的

    Args:
        key: 哪一欄
        rows: 合好的
        base: 上次同步時的樣子
        adds: 加了樂章的那一邊
        changes: 另一邊
    """
    here, known, added_to, changed = (side[SHEET_PERFORMANCES] for side in (rows, base, adds, changes))
    added = {row_id for row_id in added_to.keys() - known.keys() - changed.keys() if row_id in here}
    if not added:
        return
    whole = _items_with(added, {**rows, SHEET_PERFORMANCES: _with_cells(here, key, dict.fromkeys(added, ""))})
    for item in _items_with(added, adds):
        for row_id in added.intersection(item):
            now = next((each for each in whole if row_id in each), ())
            beside = _nearest([each for each in item if each == row_id or each in now and each in known and each in changed], row_id)
            if beside is None or here[beside][key] != changed[beside][key] or here[row_id][key] != added_to[row_id][key]:
                continue
            if here[row_id][key] in (known[beside][key], here[beside][key]):
                yield Followed(row_id, key, beside, here[row_id][key], here[beside][key])


def _nearest(row_ids: Sequence[str], row_id: str) -> Optional[str]:
    """前面最近的一列，前面沒有時是後面的；都沒有時為 None"""
    place = row_ids.index(row_id)
    return next(iter((*reversed(row_ids[:place]), *row_ids[place + 1:])), None)


def one_by_item(conflicts: Sequence[Conflict], rows: Rows, remote: Rows) -> Tuple[Conflict, ...]:
    """要人選的裡，同一項的指揮（獨奏）併成一處；其他的照原樣

    Args:
        conflicts: 比出來的
        rows: 這台電腦現在的內容；同一項照它看
        remote: Google 上的
    """
    joined: Dict[Tuple[str, str], Conflict] = {}  # （欄，哪一列）→ 併成的那一處
    there = remote[SHEET_PERFORMANCES]
    for key, asked in _asked(conflicts).items():
        for item in _items_with(asked, rows):
            held = tuple(
                row_id for row_id in item
                if row_id in asked or row_id not in there or rows[SHEET_PERFORMANCES][row_id][key] != there[row_id][key]
            )
            if len(held) == 1:
                continue
            # 那邊沒有這個樂章、或還沒寫的不記：送出去之前與之後要是同一處
            known = {
                row_id: there[row_id] for row_id in held if row_id in there and (
                    there[row_id][key] or row_id in asked and asked[row_id].their_row((SHEET_PERFORMANCES, row_id)) is not None
                )
            }
            whole = Conflict(
                SHEET_PERFORMANCES, held, (key,), theirs={SHEET_PERFORMANCES: known},
                is_mixed=any(asked[row_id].is_mixed for row_id in held if row_id in asked),
            )
            joined.update({(key, row_id): whole for row_id in held})
    if not joined:
        return tuple(conflicts)
    result: List[Conflict] = []
    for conflict in conflicts:
        places = [joined.get((conflict.keys[0], row_id)) for row_id in conflict.row_ids] if _is_asked(conflict) else [None]
        result += (each for each in (place or conflict for place in places) if each not in result)
    return tuple(result)


def in_one_item(conflicts: Sequence[Conflict], rows: Rows) -> List[Tuple[Tuple[Conflict, ...], Conflict]]:
    """要人選的指揮（獨奏）裡，現在落在同一項的那幾處，與併成的一處：一項拆開時問成兩處，併回去又是一項；選過又復原的也算

    Args:
        conflicts: 記著的
        rows: 這台電腦現在的內容；同一項照它看
    """
    found = []
    for key in ITEM_COLUMNS:
        groups: List[List[Conflict]] = []
        asked = [conflict for conflict in conflicts if conflict.is_shared and conflict.keys == (key,)]
        if len(asked) < 2:
            continue
        items = _items_with({row_id for conflict in asked for row_id in conflict.row_ids}, rows)
        for item in items:
            here = [conflict for conflict in asked if not {*item}.isdisjoint(conflict.row_ids)]
            touched = [group for group in groups if any(conflict in group for conflict in here)]  # 一處可能分在兩項
            groups = [group for group in groups if group not in touched]
            groups.append(list(dict.fromkeys([*(each for group in touched for each in group), *here])))
        places = [row_id for item in items for row_id in item]
        for group in groups:
            row_ids = {row_id for each in group for row_id in each.row_ids}
            theirs = {row_id: row for each in group for row_id, row in each.theirs.get(SHEET_PERFORMANCES, {}).items()}
            in_order = (*filter(row_ids.__contains__, places), *sorted(row_ids.difference(places)))  # 後面的是已經拿掉的
            found += [(tuple(group), replace(
                group[0], row_ids=in_order, theirs={SHEET_PERFORMANCES: theirs},
                is_asked_again=any(each.is_asked_again for each in group), is_mixed=any(each.is_mixed for each in group),
            ))] if len(group) > 1 else []
    return found


def as_chosen(conflict: Conflict, use_theirs: bool, rows: Rows, base: Rows) -> Rows:
    """選好之後這台電腦的內容：那一項的每個樂章都照選的那一邊；問了之後才在這台電腦加進這一項的也是

    Args:
        conflict: 選的那一處
        use_theirs: 改用 Google 上的
        rows: 這台電腦現在的
        base: 上次同步時的樣子
    """
    (key,), here, known = conflict.keys, rows[SHEET_PERFORMANCES], base[SHEET_PERFORMANCES]
    values = {row_id: side[use_theirs] for row_id, side in sides_of_item(conflict, rows).items()}
    if use_theirs:
        shared = next(filter(None, values.values()), "")
        for row_id in (each for item in _items_with(conflict.row_ids, rows) for each in item if each not in values):
            old = known[row_id][key] if row_id in known else ""
            if old != here[row_id][key]:  # 這台電腦改的、還沒送出去的
                values[row_id] = old or shared
    return {**rows, SHEET_PERFORMANCES: _with_cells(here, key, values)}


def items_in(rows: Rows, concert_ids: Collection[str]) -> List[Tuple[str, ...]]:
    """這幾場曲目單的一項一項，各是哪幾列（演出紀錄的編號）"""
    programs: Dict[str, List[Performance]] = {concert_id: [] for concert_id in concert_ids if concert_id}
    for row in rows[SHEET_PERFORMANCES].values():
        if row["concert_id"] in programs:
            programs[row["concert_id"]].append(as_model(row, Performance))
    suites = {each.piece_id for program in programs.values() for each in program if each.movement_id}
    pieces = {piece_id: as_model(rows[SHEET_PIECES][piece_id], Piece) for piece_id in suites if piece_id in rows[SHEET_PIECES]}
    editions = [as_model(row, Edition) for row in rows[SHEET_EDITIONS].values() if row["piece_id"] in suites] if suites else []
    found = []
    for program in programs.values():
        program.sort(key=lambda each: sort_order_key(each.program_order))
        ids = iter([each.id for each in program])
        found += (tuple(next(ids) for _each in item) for item in items_of([as_played(each, pieces, editions) for each in program]))
    return found


def _is_asked(conflict: Conflict) -> bool:
    """比出來兩邊改到同一格的指揮或獨奏；選過又復原的照那時的，不併"""
    return conflict.is_shared and not conflict.is_asked_again


def _asked(conflicts: Sequence[Conflict]) -> Dict[str, Dict[str, Conflict]]:
    """要選的指揮、獨奏：欄 → 哪一列 → 那一處"""
    found: Dict[str, Dict[str, Conflict]] = {}
    for conflict in filter(_is_asked, conflicts):
        found.setdefault(conflict.keys[0], {}).update(dict.fromkeys(conflict.row_ids, conflict))
    return found


def _items_with(asked: Collection[str], rows: Rows) -> List[Tuple[str, ...]]:
    """有這幾列在裡面的每一項"""
    here = rows[SHEET_PERFORMANCES]
    concerts = {here[row_id]["concert_id"] for row_id in asked if row_id in here}
    return [item for item in items_in(rows, concerts) if not {*item}.isdisjoint(asked)]


def _added_there(
    key: str, asked: Mapping[str, Conflict], rows: Rows, base: Rows, local: Rows, remote: Rows,
) -> Set[str]:
    """別台加進要選的那一項的樂章，指揮（獨奏）是跟著那一項寫的：上次還沒有、這台電腦也沒有寫

    Args:
        key: 哪一欄
        asked: 要選的那幾列
        rows: 合好的
        base: 上次同步時的樣子
        local: 合之前這台電腦的
        remote: Google 上的
    """
    here, sides = rows[SHEET_PERFORMANCES], [side[SHEET_PERFORMANCES] for side in (base, local)]
    added = {
        row_id for item in _items_with(asked, remote) for row_id in item
        if row_id not in asked and row_id in here and here[row_id][key] and not any(side.get(row_id, {}).get(key) for side in sides)
    }
    if not added:
        return added
    blank = {**rows, SHEET_PERFORMANCES: _with_cells(here, key, dict.fromkeys(added, ""))}
    return added.intersection(row_id for item in _items_with(asked, blank) for row_id in item)


def _with_cells(rows: Mapping[str, Row], key: str, values: Mapping[str, str]) -> Mapping[str, Row]:
    """這幾列的一欄換成別的；一樣的不換"""
    changed = {row_id: {**rows[row_id], key: value} for row_id, value in values.items() if row_id in rows and rows[row_id][key] != value}
    return {**rows, **changed} if changed else rows
