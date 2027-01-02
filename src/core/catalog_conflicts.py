# -*- coding: utf-8 -*-
"""
兩台電腦（或人在試算表上）改到同一格、要人選的

這台電腦的先留著、不寫到 Google；Google 上的是什麼、什麼時候在哪裡改的一起記著，離線時也說得出來。跟著譜庫的內容一起存
（core/catalog_state.py 的 CatalogState.conflicts），下次合在一起時重新比出來，已經一樣的就不在了。

選好之後怎麼做在 core/catalog_answers.py。選過又復原的（is_asked_again）不是比出來的，由記著的留到下一次選。

使用範例：
    conflict = Conflict(SHEET_PIECES, ("p1",), ("title",), theirs={SHEET_PIECES: {"p1": {...}}})
    conflict.theirs[SHEET_PIECES]["p1"]["changed_by"]
    (SHEET_PIECES, "p1", "title") in undecided([conflict])
"""
from dataclasses import dataclass, field, replace
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from core.catalog_constants import (
    CORE_SHEETS, FILLED_COLUMNS, ITEM_COLUMNS, SHEET_HEADERS, SHEET_INSTRUMENTS, SHEET_PARTS, SHEET_PERFORMANCES,
)
from core.catalog_rows import Row, Rows

# 哪張工作表的哪一列
Place = Tuple[str, str]


@dataclass(frozen=True)
class Conflict:
    """兩邊改成不同的一處

    Attributes:
        sheet: 哪張工作表
        row_ids: 哪一列；順序整份算一格時是那一處的每一列，指揮與獨奏是曲目單那一項的每一列（core/catalog_item_credits.py）
        keys: 哪幾欄；一邊刪了整列、另一邊改過時是空的
        along: 一邊刪掉一整首、一整個版本，另一邊改過或加了裡面的東西時，跟著一起留的其他列；選的時候要一起
        theirs: Google 上的那幾列（連同 changed_at、changed_by）；Google 上已經刪掉的不在裡面，那一項那邊還沒有的樂章也是
        is_wiped: 整張工作表換過、或一次少掉很多列（core/catalog_lost.py）
        is_asked_again: 選過又復原的：Google 上可能已經是這台電腦的，比不出來，留著等人再選
        is_mixed: Google 上那一列還有別的格也變了：什麼時候、在哪裡改的整列只記最後一次，說不準是不是這一格的
    """
    sheet: str
    row_ids: Tuple[str, ...]
    keys: Tuple[str, ...] = ()
    along: Tuple[Place, ...] = ()
    theirs: Rows = field(default_factory=dict, hash=False)
    is_wiped: bool = False
    is_asked_again: bool = False
    is_mixed: bool = False

    @property
    def holds(self) -> bool:
        """選好之前整份都不合併也不送；選過又復原的只是再問一次，不擋"""
        return self.is_wiped and not self.is_asked_again

    @property
    def places(self) -> Tuple[Place, ...]:
        """有關的每一列"""
        return (*((self.sheet, row_id) for row_id in self.row_ids), *self.along)

    @property
    def is_shared(self) -> bool:
        """是曲目單的一項共用一個的那一格：指揮、獨奏"""
        return self.sheet == SHEET_PERFORMANCES and len(self.keys) == 1 and self.keys[0] in ITEM_COLUMNS

    def their_row(self, place: Place) -> Optional[Row]:
        """Google 上的那一列；已經刪掉的為 None"""
        return self.theirs.get(place[0], {}).get(place[1])

    def seen_in(self, remote: Rows) -> "Conflict":
        """同一處，theirs 換成 remote 上的；要選的是幾格、Google 上還沒有那一列時，那幾格是空的"""
        theirs: Dict[str, Dict[str, Row]] = {}
        for sheet, row_id in self.places:
            row = remote[sheet].get(row_id)
            if row is None and self.keys and sheet == SHEET_INSTRUMENTS:
                row = {**dict.fromkeys(SHEET_HEADERS[sheet], ""), "id": row_id}
            if row is not None:
                theirs.setdefault(sheet, {})[row_id] = row
        return replace(self, theirs=theirs)


def sides_of_item(conflict: Conflict, rows: Rows) -> Dict[str, Tuple[str, str]]:
    """曲目單那一項的每一列（is_shared），這台電腦的與 Google 上的各寫什麼；空白、還沒有那一列的跟著那一項別的樂章

    Args:
        conflict: 哪一處
        rows: 這台電腦現在的內容；已經不在的列不算
    """
    (key,), here, there = conflict.keys, rows[conflict.sheet], conflict.theirs.get(conflict.sheet, {})
    left = [row_id for row_id in conflict.row_ids if row_id in here]
    sides = [[side.get(row_id, {}).get(key, "") for row_id in left] for side in (here, there)]
    shared = [next(filter(None, side), "") for side in sides]
    return {row_id: (mine or shared[0], theirs or shared[1]) for row_id, mine, theirs in zip(left, *sides)}


def their_parts(conflicts: Iterable[Conflict]) -> List[Row]:
    """要人選的那幾處裡，Google 上的每一列分譜"""
    return [row for conflict in conflicts for row in conflict.theirs.get(SHEET_PARTS, {}).values()]


def filled_there(conflicts: Iterable[Conflict]) -> Set[str]:
    """譜還在等人選的分譜裡，Google 上有譜的"""
    waiting = {row_id for conflict in conflicts if set(conflict.keys) & {"md5", "drive_file_id"} for row_id in conflict.row_ids}
    return {row["id"] for row in their_parts(conflicts) if row["id"] in waiting and (row["md5"] or row["drive_file_id"])}


def _is_open(conflict: Conflict, rows: Rows) -> bool:
    """這台電腦的跟 Google 上的還是不同；整列的看最上面的那一列，它兩邊已經一樣時沒有什麼可以選，跟著它的重新比一次"""
    if conflict.is_shared:
        return any(mine != theirs for mine, theirs in sides_of_item(conflict, rows).values())
    pairs = [(rows[sheet].get(row_id), conflict.their_row((sheet, row_id))) for sheet, row_id in conflict.places]
    if not conflict.keys:
        return any((mine is None) != (theirs is None) for mine, theirs in (pairs if conflict.is_wiped else pairs[:1]))
    return all(mine is not None for mine, _theirs in pairs) and any(
        theirs is None or mine[key] != theirs[key] for mine, theirs in pairs for key in conflict.keys
    )


def is_same_at(conflict: Conflict, one: Rows, other: Rows) -> bool:
    """有關的那幾格（整列的是整列）在兩份內容裡一樣不一樣"""
    for sheet, row_id in conflict.places:
        first, second = one[sheet].get(row_id), other[sheet].get(row_id)
        if first is None or second is None:
            if first is not second:
                return False
        elif any(first.get(key, "") != second.get(key, "") for key in conflict.keys or typed_keys(sheet)):
            return False
    return True


def typed_keys(sheet: str) -> List[str]:
    """人改得到的欄"""
    return [key for key in SHEET_HEADERS[sheet] if key not in FILLED_COLUMNS[sheet]]


def still_open(conflicts: Iterable[Conflict], rows: Rows, base: Rows) -> Tuple[Conflict, ...]:
    """這台電腦又改了之後，還要人選的

    已經改成跟 Google 上的一樣，或整列刪掉、放回去的不算；改回上次同步時的樣子（復原）的也不算，照 Google 的就好。這兩種都要重新
    比一次。

    Args:
        conflicts: 記著的
        rows: 這台電腦現在的內容
        base: 上次同步時的樣子
    """
    return tuple(
        _without_agreed(conflict, rows) for conflict in conflicts
        if _is_open(conflict, rows) and (conflict.is_wiped or conflict.is_asked_again or not _is_back(conflict, rows, base))
    )


def _is_back(conflict: Conflict, rows: Rows, base: Rows) -> bool:
    """改回上次同步時的樣子了；曲目單的一項看那邊也有寫的那幾個樂章"""
    if conflict.is_shared:
        left = (row_id for row_id in conflict.row_ids if row_id in rows[conflict.sheet] and conflict.their_row((conflict.sheet, row_id)))
        conflict = replace(conflict, row_ids=tuple(left))
    return is_same_at(conflict, rows, base)


def _without_agreed(conflict: Conflict, rows: Rows) -> Conflict:
    """整張換過的好幾列裡，兩邊已經一樣的不必再選：這台電腦後來刪掉了那一首，跟著它的版本才不會一直留在 Google 上。曲目單的一項，
    拿掉了的樂章也不必"""
    if conflict.is_shared:
        left = tuple(row_id for row_id in conflict.row_ids if row_id in rows[conflict.sheet])
        return conflict if left == conflict.row_ids else replace(conflict, row_ids=left)
    if not conflict.is_wiped:
        return conflict
    left = tuple(
        row_id for row_id in conflict.row_ids
        if (row_id in rows[conflict.sheet]) != (conflict.their_row((conflict.sheet, row_id)) is not None)
    )
    return conflict if left == conflict.row_ids else replace(conflict, row_ids=left)


def as_first_seen(found: Iterable[Conflict], known: Iterable[Conflict]) -> Tuple[Conflict, ...]:
    """又比出來同一處、Google 上的值也一樣的，照第一次看到的記：改動時間是整列一個，別處之後改了別的格，不是這一格改的時候

    Args:
        found: 這次比出來的
        known: 記著的
    """
    before = {(conflict.places, conflict.keys): conflict for conflict in known if not conflict.is_wiped}

    def seen(conflict: Conflict) -> Conflict:
        """一處"""
        old = before.get((conflict.places, conflict.keys))
        if old is None or not is_same_at(conflict, *({**_blank(), **each.theirs} for each in (old, conflict))):
            return conflict
        return replace(old, is_asked_again=False)
    return tuple(seen(conflict) for conflict in found)


def _blank() -> Rows:
    """每一張工作表都沒有列"""
    return {sheet: {} for sheet in CORE_SHEETS}


def asked_again(conflicts: Iterable[Conflict], before: Rows, both: Rows, found: Iterable[Conflict]) -> Tuple[Conflict, ...]:
    """選過又復原的裡，跟 Google 上的合好之後還要問的：這次又比出來同一處的、別處又改過的不算

    Args:
        conflicts: 記著的
        before: 合之前這台電腦的
        both: 合好的
        found: 這次比出來的
    """
    asked = undecided(found)
    return tuple(
        conflict for conflict in conflicts if conflict.is_asked_again and _is_open(conflict, both)
        and is_same_at(conflict, before, both) and not asked & undecided([conflict])
    )


def undecided(conflicts: Iterable[Conflict]) -> Set[Tuple[str, str, str]]:
    """要人選的每一格：（工作表，編號，欄）；整列的欄是空字串"""
    return {
        (sheet, row_id, key) for conflict in conflicts for sheet, row_id in conflict.places for key in conflict.keys or ("",)
    }


def undecided_rows(conflicts: Iterable[Conflict], sheet: str, key: str) -> Set[str]:
    """sheet 裡 key 這一欄、或整列要人選的有哪幾列"""
    return {row_id for name, row_id, column in undecided(conflicts) if name == sheet and column in ("", key)}


# --- 存成檔案 ---

_KEYS = ("sheet", "row_ids", "keys", "along", "theirs")
_WIPED, _AGAIN, _MIXED = "wiped", "again", "mixed"


class NewerConflict(Exception):
    """更新版的泠靈記的一處：有這一版不認得的東西"""


def packed_conflict(conflict: Conflict) -> Dict[str, Any]:
    """換成可以存成 JSON 的樣子；空白的欄不寫"""
    theirs = {
        sheet: {row_id: {key: value for key, value in row.items() if value} for row_id, row in rows.items()}
        for sheet, rows in conflict.theirs.items()
    }
    marks = {_WIPED: conflict.is_wiped, _AGAIN: conflict.is_asked_again, _MIXED: conflict.is_mixed}
    packed = dict(zip(_KEYS, (conflict.sheet, conflict.row_ids, conflict.keys, conflict.along, theirs)))
    return {**packed, **{name: True for name, is_set in marks.items() if is_set}}


def unpacked_conflict(data: Any) -> Conflict:
    """packed_conflict 的反方向；沒寫的欄是空白

    Raises:
        NewerConflict: 更新版的泠靈記的
        ValueError: 內容壞了
    """
    if not isinstance(data, dict):
        raise ValueError("unreadable conflict")
    try:
        sheet, row_ids, keys, along, theirs = (data[key] for key in _KEYS)
        strange = {*data} - {*_KEYS, _WIPED, _AGAIN, _MIXED} | {sheet, *theirs} - {*CORE_SHEETS}
        strange |= {*keys} - {*SHEET_HEADERS.get(sheet, ())} | {
            key for name, rows in theirs.items() for row in rows.values() for key in row if key not in SHEET_HEADERS.get(name, ())
        }
        if strange:
            raise NewerConflict(f"unknown: {', '.join(sorted(strange))}")
        rows = {
            name: {row_id: {key: str(row.get(key, "")) for key in SHEET_HEADERS[name]} for row_id, row in found.items()}
            for name, found in theirs.items()
        }
        return Conflict(
            sheet, tuple(row_ids), tuple(keys), tuple((name, row_id) for name, row_id in along), rows,
            bool(data.get(_WIPED)), bool(data.get(_AGAIN)), bool(data.get(_MIXED)),
        )
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"unreadable conflict: {error}") from error
