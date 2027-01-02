# -*- coding: utf-8 -*-
"""
復原與重做「沒登入時整理的放進來」的那一步：一件（一首、一場）整件拿回去、整件放回去，不會只有一半

一般的復原是一列一列看的：別台電腦改過的留著，其他的照樣改回去。放進來的那一步這樣做會弄丟東西：留著的那一首算放好了，它的外借、
曲目單那一列與這場人數卻被拿掉，之後沒有人會再補。所以一件裡只要有一列留著（別台改過、發過了），整件都留著、照樣算放好了；重做時有一列
放不回去（併進去的那一首不在了、那一份譜別台換過了），整件都不放、照樣算還沒放。

使用範例：
    step = whole_units(step, state.rows, state.brought, source.unit_of_row, True, lambda each: reverted(each, state.rows).rows)
    step.brought                             # 真的要拿回去的那幾件
"""
from dataclasses import replace
from typing import Callable, Collection, FrozenSet, Mapping, Optional

from core.catalog_conflicts import Place
from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_INSTRUMENTS, SHEET_LOANS,
    SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES, SHEET_SECTIONS,
)
from core.catalog_owners import owners_of, uses_of
from core.catalog_rows import Row, Rows
from core.catalog_steps import RowChange, Step

# 曲目與場次以外的，在 CatalogState.brought 的鍵
THE_REST = "*"
# 沒登入時整理的那一份的一種樂器，在 CatalogState.brought 的鍵：後面接它的編號，值是聲部存成什麼名稱
INSTRUMENT = "instrument:"
# 一首連同它的這幾張；作曲家另外看是不是同一位
WITH_PIECE = (
    SHEET_PIECES, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_DURATIONS, SHEET_LOANS, SHEET_PERFORMANCES,
    SHEET_CONCERT_HEADCOUNTS,
)


def whole_units(
    step: Step, rows: Rows, brought: Mapping[str, str], own: Mapping[Place, str], is_undo: bool, reverted: Callable[[Step], Rows],
) -> Step:
    """放進來的那一步裡，真的要拿回去（放回去）的：只做得了一半的那幾件整件不動

    還有別件留在譜庫裡時，這一步加進樂器對照的也留著：它的聲部還要認得出是哪一種。

    Args:
        step: 要改回去的那一步
        rows: 現在的內容
        brought: 現在的 CatalogState.brought
        own: 沒登入時整理的每一列是哪一件的（Source.unit_of_row）；來源一時讀不到的是空的，照這一步記的看
        is_undo: 復原；重做是 False
        reverted: 把一步改回去之後的內容（core/catalog_undo.py）
    """
    units, held = _Units(step, rows, own), frozenset() if is_undo else _gone(step, rows)
    while True:
        part = _without(step, units, held)
        if is_undo and _stays(brought, part):
            part = replace(part, changes=tuple(each for each in part.changes if each.sheet not in (SHEET_INSTRUMENTS, SHEET_SECTIONS)))
            part = replace(part, brought=tuple(each for each in part.brought if not each[0].startswith(INSTRUMENT)))
        found = reverted(part)
        is_halfway = _remains if is_undo else _is_missing
        new = units.places.intersection(units.of(each) for each in part.changes if is_halfway(each, rows, found))
        if not new:
            return part
        held |= new | (units.used_by(new) if is_undo else frozenset())


def _gone(step: Step, rows: Rows) -> FrozenSet[str]:
    """重做時已經沒有地方放的：併進去的那一首不在了，這一步也不會把它放回來"""
    back = {change.row_id for change in step.changes if change.sheet in (SHEET_PIECES, SHEET_CONCERTS) and change.after is None}
    there = {*rows[SHEET_PIECES], *rows[SHEET_CONCERTS], *back, THE_REST}
    return frozenset(into for unit, into in step.brought if not unit.startswith(INSTRUMENT) and into not in there)


def _stays(brought: Mapping[str, str], step: Step) -> bool:
    """這一步拿回去之後，還有別件放在譜庫裡"""
    taken = {unit for unit, _into in step.brought}
    return any(into and unit not in taken and not unit.startswith(INSTRUMENT) for unit, into in brought.items())


def _without(step: Step, units: "_Units", held: FrozenSet[str]) -> Step:
    """這一步去掉不動的那幾件"""
    return replace(
        step, changes=tuple(each for each in step.changes if units.of(each) not in held),
        brought=tuple(each for each in step.brought if each[1] not in held or each[0].startswith(INSTRUMENT)),
    ) if held else step


def _remains(change: RowChange, rows: Rows, found: Rows) -> bool:
    """放進來的這一列，復原之後還在"""
    return change.before is None and change.row_id in rows[change.sheet] and change.row_id in found[change.sheet]


def _is_missing(change: RowChange, _rows: Rows, found: Rows) -> bool:
    """該放回來的這一列、這一份譜，重做之後還是沒有"""
    row = found[change.sheet].get(change.row_id)
    if change.before is None:
        return False
    return row is None if change.after is None else bool(change.before.get("md5")) and (row or {}).get("md5") != change.before["md5"]


class _Units:
    """放進來的那一步裡，每一處是哪一件的"""

    def __init__(self, step: Step, rows: Rows, own: Mapping[Place, str]):
        """
        Args:
            step: 放進來的那一步
            rows: 現在的內容
            own: 同 whole_units
        """
        self._step, self._rows, self._own, self._into = step, rows, own, dict(step.brought)
        self._whole = {(each.sheet, each.row_id): each.before or each.after for each in step.changes if each.is_whole}
        self.places = frozenset(into for unit, into in step.brought if not unit.startswith(INSTRUMENT))

    def of(self, change: RowChange) -> Optional[str]:
        """放到哪一首、哪一場；其他的是 THE_REST，作曲家是空字串"""
        if change.sheet == SHEET_COMPOSERS:
            return ""
        if change.sheet not in (*WITH_PIECE, SHEET_CONCERTS):
            return THE_REST
        own = self._into.get(self._own.get((change.sheet, change.row_id), ""))
        if own:
            return own
        row = self._row(change.sheet, change.row_id)
        found = self._place(change.sheet, row) if row is not None else ""
        return found if found in self.places or not change.is_whole else THE_REST

    def used_by(self, units: Collection[str]) -> FrozenSet[str]:
        """這幾件用到的：排在哪幾場。留著的那一首，那一場也留著，同一場的別首照樣拿回去"""
        rows = [(each, self._row(each.sheet, each.row_id)) for each in self._step.changes if each.is_whole and self.of(each) in units]
        used = {place for each, row in rows for place in (
            *owners_of(each.sheet, row), *(place for _column, place in uses_of(each.sheet, row)),
        )}
        return self.places.intersection(self.of(each) for each in self._step.changes if (each.sheet, each.row_id) in used)

    def _row(self, sheet: str, row_id: str) -> Optional[Row]:
        """一列：這一步整列放進來的看當時的（之後那一首可能又併進別首），其他的看現在的"""
        return self._whole.get((sheet, row_id)) or self._rows[sheet].get(row_id)

    def _place(self, sheet: str, row: Row) -> Optional[str]:
        """一列在哪一首、哪一場；看不出來時為 None"""
        if sheet in (SHEET_PIECES, SHEET_CONCERTS):
            return row["id"]
        if sheet == SHEET_CONCERT_HEADCOUNTS:
            played = self._row(SHEET_PERFORMANCES, row["performance_id"])
            return self._place(SHEET_PERFORMANCES, played) if played is not None else None
        if sheet == SHEET_PERFORMANCES:
            return row["piece_id"] if row["piece_id"] in self.places else row["concert_id"]
        if row.get("piece_id"):
            return row["piece_id"]
        edition = self._row(SHEET_EDITIONS, row["edition_id"])
        return edition["piece_id"] if edition is not None else None
