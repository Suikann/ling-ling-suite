# -*- coding: utf-8 -*-
"""
要人選的一處選好了：這台電腦的內容與上次同步時的樣子各換成什麼

兩邊改到同一格的（core/catalog_conflicts.py）選之前哪一邊都沒有寫掉另一邊。選好之後：

    - 留著這台電腦的：上次同步時的樣子換成 Google 上的，兩份的差就是要送出去的
    - 改用 Google 上的：這台電腦的也換成 Google 上的，連同它們屬於的、這台電腦後來刪掉的

樂章留不留連同兩邊都還在的分譜一起問時，選的只是它在哪個樂章；它別的格照平常合，不整列換成一邊的。
曲目單的一項共用一個的指揮與獨奏，每個樂章都照選的那一邊（core/catalog_item_credits.py）。

選過又復原的（is_asked_again），上次同步時的樣子已經是對的，不必再換。

使用範例：
    chosen = answered(conflict, use_theirs=True, rows=state.rows, base=base)
    chosen.rows, chosen.base
"""
from dataclasses import replace
from typing import Collection, Dict, NamedTuple, Sequence, Set, Tuple

from core.catalog_conflicts import Conflict, Place, is_same_at
from core.catalog_constants import SHEET_CONCERTS, SHEET_PERFORMANCES
from core.catalog_item_credits import as_chosen, in_one_item
from core.catalog_merge import merged, ordering
from core.catalog_owners import OWNED_SHEETS, owner_columns, owners_of
from core.catalog_rows import Row, Rows
from core.catalog_steps import Answer
from core.catalog_trees import homes_of
from core.on_huaxia import OnHuaXia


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
    gone = {place for place in conflict.places if conflict.their_row(place) is None}
    shared = _shared(conflict, rows, gone if use_theirs else set())
    new_base = base if conflict.is_asked_again else _with_theirs(conflict, base, shared)
    if conflict.is_shared:
        return Chosen(as_chosen(conflict, use_theirs, rows, base), new_base)
    if not use_theirs:
        return Chosen(rows, new_base)
    order = ordering(conflict.sheet)
    if order is not None and conflict.keys == (order.key,):
        return Chosen(_in_their_order(conflict, order.key, rows), new_base)
    new_rows = _with_theirs(conflict, rows, shared)
    if conflict.keys:
        return Chosen(new_rows, new_base)
    if gone:
        new_rows = _without_orphans(new_rows, gone)
    return Chosen(_with_owners(new_rows, base, [place for place in conflict.places if place not in gone], gone), new_base)


def rejoined(conflicts: Sequence[Conflict], rows: Rows, base: Rows) -> Tuple[Tuple[Conflict, ...], Rows]:
    """曲目單拆開的一項又併回去了：分開問的那幾處併成一處，選的時候才不會漏掉哪一處，復原也是一次

    有一處是選過又復原的，併成的就是選過又復原的：Google 上的可能已經是這台電腦的，之後比不出來。還沒選過的那幾處因此當成看過 Google
    的了，不然下次會又比出來，跟它重複。

    Args:
        conflicts: 記著的
        rows: 這台電腦現在的內容
        base: 上次同步時的樣子

    Returns:
        要人選的與 base；沒有這種時照原樣
    """
    for group, whole in in_one_item(conflicts, rows):
        for each in group:
            if whole.is_asked_again and not each.is_asked_again:
                base = _with_theirs(each, base, set())
        conflicts = tuple(whole if each == group[0] else each for each in conflicts if each == group[0] or each not in group)
    return tuple(conflicts), base


def check_can_recall(conflict: Conflict, rows: Rows, chosen: Rows) -> None:
    """選了會拿掉一首譜還在華夏上的，不能選：那一列不見就收不回來，跟在曲目單上刪一樣要先收回

    Args:
        conflict: 哪一處
        rows: 選之前的內容
        chosen: 選了之後的

    Raises:
        OnHuaXia: 有
    """
    there = conflict.theirs.get(SHEET_PERFORMANCES, {})
    out = [
        row for row_id, row in (*rows[SHEET_PERFORMANCES].items(), *there.items())
        if row_id not in chosen[SHEET_PERFORMANCES] and row.get("huaxia_piece_id", "").strip()
    ]
    if out:
        concerts = {**conflict.theirs.get(SHEET_CONCERTS, {}), **rows[SHEET_CONCERTS]}
        names = (concerts.get(row["concert_id"], {}) for row in out)
        raise OnHuaXia(list(dict.fromkeys(each.get("name", "").strip() or each.get("date", "").strip() for each in names)), is_program=True)


def _shared(conflict: Conflict, rows: Rows, gone: Set[Place]) -> Set[Place]:
    """一起問的整列裡，兩邊都還在、選了之後也還在的；跟著 gone 拿掉的不算"""
    if conflict.keys:
        return set()
    theirs = {(sheet, row_id): conflict.their_row((sheet, row_id)) for sheet, row_id in conflict.places if row_id in rows[sheet]}
    return {place for place, row in theirs.items() if row is not None and gone.isdisjoint(owners_of(place[0], row))}


def _with_theirs(conflict: Conflict, rows: Rows, shared: Set[Place]) -> Rows:
    """有關的那幾格（整列的是整列）換成 Google 上的

    Args:
        conflict: 哪一處
        rows: 要換的那一份
        shared: 整列的裡面兩邊都還在的：只換屬於誰，其他的格不動；rows 裡沒有它時其他的格是空白的，當成不知道
    """
    result: Dict[str, Dict[str, Row]] = {}
    for sheet, row_id in conflict.places:
        found, theirs = result.setdefault(sheet, dict(rows[sheet])), conflict.their_row((sheet, row_id))
        if theirs is None:
            if not conflict.is_shared:  # 那一項裡，那邊還沒有的樂章
                found.pop(row_id, None)
        elif (sheet, row_id) in shared:
            unknown = {**dict.fromkeys(theirs, ""), "id": row_id}
            found[row_id] = {**found.get(row_id, unknown), **{key: theirs[key] for key in owner_columns(sheet)}}
        elif conflict.keys and row_id in found:
            found[row_id] = {**found[row_id], **{key: theirs[key] for key in conflict.keys}}
        elif not conflict.keys:
            found[row_id] = theirs
    return {**rows, **result}


def _with_owners(rows: Rows, base: Rows, places: Sequence[Place], gone: Collection[Place]) -> Rows:
    """放回來的列，它屬於的那一列在這之後被這台電腦刪掉了，也一起放回來：留著版本，裡面的聲部還在原本的樂章裡；留著曲目單的一首，
    那一場也要在

    Args:
        rows: 放回來之後的內容
        base: 上次同步時的樣子；刪掉的那一列從這裡拿
        places: 放回來的列；哪裡都沒有地方放了的（homes_of），連同屬於它的拿掉，不留下看不到的。樂章哪裡都沒有了的分譜照樣在，算整首的
        gone: 選了要拿掉的，不放回來
    """
    result, waiting, lost = dict(rows), list(places), set()
    while waiting:
        sheet, row_id = waiting.pop()
        row = result[sheet].get(row_id)  # 選了拿掉它屬於的那一列的，也一起拿掉了
        if row is None:
            continue
        missing = [owner for owner in owners_of(sheet, row) if owner[1] not in result[owner[0]]]
        back = [owner for owner in missing if owner not in gone and owner[1] in base[owner[0]]]
        if any(owner not in back for owner in missing if owner in homes_of(sheet, row)):
            result[sheet] = {each: found for each, found in result[sheet].items() if each != row_id}
            lost.add((sheet, row_id))
            continue
        for name, owner_id in back:
            result[name] = {**result[name], owner_id: base[name][owner_id]}
        waiting += back
    return _without_orphans(result, lost) if lost else result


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
    """重做：又選好了。曲目單的一項，跟別的一處併成一處的（rejoined），只有選好的那幾個樂章不必再選"""
    places = {(each.conflict.places, each.conflict.keys) for each in answers}
    chosen = {(each.conflict.keys, row_id) for each in answers if each.conflict.is_shared for row_id in each.conflict.row_ids}
    left = []
    for conflict in conflicts:
        if conflict.is_shared:
            conflict = replace(conflict, row_ids=tuple(row_id for row_id in conflict.row_ids if (conflict.keys, row_id) not in chosen))
            left += [conflict] if conflict.row_ids else []
        elif (conflict.places, conflict.keys) not in places:
            left.append(conflict)
    return tuple(left)
