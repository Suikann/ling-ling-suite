# -*- coding: utf-8 -*-
"""
已經收進來的，照人想的一件事列一項（TakenItem）

記著的（core/catalog_taken.py）是一列一列、一欄一欄；這裡寫成人想的：加一首、刪一首、同一處加了幾個聲部、重排一次各是一項，不是一列一項。
同一種改動有 FOLD 項以上時併成一項，拆開來的在 parts。每一項帶著改到的列（changes），改回去時用。

使用範例：
    for item in taken_items(state.taken.on_sheet, state.rows):
        item.title, item.what, item.before, item.after      # 望春風　難度　空白 → 中等
"""
import hashlib
from dataclasses import dataclass
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from core.catalog_conflicts import Place
from core.catalog_constants import (
    REGISTER, SHEET_COMPOSERS, SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS,
    SHEET_PERFORMANCES, SHEET_PIECES, SHEET_SECTIONS,
)
from core.catalog_merge import cell_of, ordering
from core.catalog_models import sort_order_key
from core.catalog_rows import Row, Rows
from core.catalog_steps import RowChange, Step
from core.catalog_taken import still_there
from core.catalog_words import BLANK, UNITS, CatalogWords, Words, field_words, is_known_field, names_listed, of
from core.locale import Phrase, phrase

# 同一種改動有這麼多項就併成一項
FOLD = 5
# 一列就是一個值的工作表：值在哪一欄
_SOLE_VALUES = {
    SHEET_DURATIONS: ("seconds",), SHEET_SECTIONS: ("section",),
    SHEET_CONCERT_HEADCOUNTS: cell_of(SHEET_CONCERT_HEADCOUNTS, "headcount_min"),
}


@dataclass(frozen=True)
class TakenItem:
    """已經收進來的一項

    Attributes:
        key: 認得出是同一項
        piece_id: 哪一首；不屬於哪一首的、好幾首的是空字串
        title: 曲名，或幾首
        what: 改了什麼
        before: 原本是什麼；整列新增、刪掉的為 None
        after: 改成什麼；同上，併成一項而每一個都不同時也是 None
        changes: 改到的列，改回去時用
        parts: 併成一項的，拆開來的每一項
    """
    key: str
    piece_id: str
    title: Words
    what: Words
    before: Optional[Words] = None
    after: Optional[Words] = None
    changes: Tuple[RowChange, ...] = ()
    parts: Tuple["TakenItem", ...] = ()


def item_key(*parts: object) -> str:
    """認得出是同一處的短字串"""
    return hashlib.md5(repr(parts).encode("utf-8")).hexdigest()


class _Entry(NamedTuple):
    """還沒併起來的一項，與它算哪一種"""
    item: TakenItem
    kind: Tuple[str, ...]


def taken_items(step: Step, rows: Rows) -> Tuple[TakenItem, ...]:
    """收進來的，照人想的一件事一項；改回去的、之後又改過的不列

    Args:
        step: 記著的（core/catalog_taken.py）
        rows: 這台電腦現在的內容
    """
    changes = [change for change in still_there(step, rows).changes]
    if not changes:
        return ()
    words = CatalogWords(rows, ((change.sheet, change.row_id, change.before) for change in changes if change.after is None))
    entries: List[_Entry] = []
    for piece_id, listed in _by_piece(changes, words).items():
        entries += _of_piece(piece_id, listed, words)
    return _folded(entries)


def _by_piece(changes: Sequence[RowChange], words: CatalogWords) -> Dict[str, List[RowChange]]:
    """每一首的改動；新增的作曲家算在用他的那一首，不屬於哪一首的在空字串"""
    found: Dict[str, List[RowChange]] = {}
    used_by = {
        words.row(SHEET_PIECES, change.row_id).get("composer_id", ""): change.row_id for change in changes
        if change.sheet == SHEET_PIECES and (change.before is None or "composer_id" in (change.after or {}))
    }
    for change in changes:
        row = words.row(change.sheet, change.row_id)
        is_new_composer = change.sheet == SHEET_COMPOSERS and change.before is None
        piece_id = used_by.get(change.row_id, "") if is_new_composer else words.piece_of(change.sheet, row)
        found.setdefault(piece_id, []).append(change)
    return found


def _of_piece(piece_id: str, changes: Sequence[RowChange], words: CatalogWords) -> List[_Entry]:
    """一首的改動：整首新增、刪掉是一項；其他一格一項，同一處新增、刪掉的聲部各一項，順序一處一項"""
    whole = next((change for change in changes if change.sheet == SHEET_PIECES and change.is_whole), None)
    title = words.title(piece_id) if piece_id else ""
    if whole is not None:
        kind = "elsewhere.piece_added" if whole.before is None else "elsewhere.piece_deleted"
        return [_Entry(TakenItem(item_key(kind, piece_id), piece_id, title, phrase(kind), changes=tuple(changes)), (kind,))]
    entries: List[_Entry] = []
    groups: Dict[Tuple[str, str, str], List[RowChange]] = {}
    covered = _covered(changes, words)
    for change in changes:
        row = words.row(change.sheet, change.row_id)
        if (change.sheet, change.row_id) in covered:
            groups.setdefault(covered[(change.sheet, change.row_id)], []).append(change)
        elif change.is_whole and change.sheet in _SOLE_VALUES:
            entries.append(_sole_value(piece_id, change, row, words))
        elif change.is_whole:
            place = str(words.place(row)) if change.sheet == SHEET_PARTS else change.row_id
            groups.setdefault((change.sheet, place, "added" if change.before is None else "deleted"), []).append(change)
        else:
            entries += _cells(piece_id, change, row, words)
    entries += [_grouped(piece_id, group, listed, words) for group, listed in groups.items()]
    return entries + _orders(piece_id, changes, words, bool(groups))


def _sole_value(piece_id: str, change: RowChange, row: Row, words: CatalogWords) -> _Entry:
    """一列就是一個值的工作表，加一列、刪一列寫成那一格原本是空白、改成空白"""
    keys = _SOLE_VALUES[change.sheet]
    before, after = (words.value(change.sheet, side, keys) if side else BLANK for side in (change.before, change.after))
    what = of(words.which(change.sheet, row), field_words(change.sheet, keys[0]))
    return _Entry(TakenItem(
        item_key(change.sheet, change.row_id, keys), piece_id, words.title_of(change.sheet, row), what, before, after, (change,),
    ), (change.sheet, keys[0]))


def _covered(changes: Sequence[RowChange], words: CatalogWords) -> Dict[Place, Tuple[str, str, str]]:
    """整個新增、刪掉的版本、樂章與演出底下的列，跟它算同一項"""
    tops = {
        change.row_id: (change.sheet, change.row_id, "added" if change.before is None else "deleted") for change in changes
        if change.is_whole and change.sheet in (SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PERFORMANCES, SHEET_CONCERTS)
    }
    found = {}
    for change in changes:
        row = words.row(change.sheet, change.row_id)
        top = next((tops[row[key]] for key in ("edition_id", "movement_id", "performance_id", "concert_id") if row.get(key) in tops), None)
        if top is not None and change.is_whole and change.row_id not in tops:
            found[(change.sheet, change.row_id)] = top
    return found


def _grouped(piece_id: str, group: Tuple[str, str, str], changes: Sequence[RowChange], words: CatalogWords) -> _Entry:
    """同一處新增、刪掉的幾列：「新增了聲部 梆笛、曲笛」"""
    sheet, place, how = group
    listed = [words.row(change.sheet, change.row_id) for change in changes if change.sheet == sheet]
    names = [words.short_name(sheet, row) if sheet == SHEET_PARTS else words.name(sheet, row) for row in listed]
    unit = UNITS.get(sheet, "rows")
    named = names_listed([name for name in names if name])
    what = phrase(f"elsewhere.{how}.{unit}", names=named) if named else phrase(f"elsewhere.{how}.{unit}.unnamed")
    if sheet == SHEET_PARTS and place:
        what = phrase("elsewhere.beside", first=place, second=what)
    title = words.title(piece_id) if piece_id else phrase("elsewhere.no_piece")
    return _Entry(TakenItem(item_key(group, piece_id), piece_id, title, what, changes=tuple(changes)), (how, sheet))


def _cells(piece_id: str, change: RowChange, row: Row, words: CatalogWords) -> List[_Entry]:
    """一列改了的每一格；順序另外整份看"""
    order = ordering(change.sheet)
    entries, known, unknown = [], set(), []
    for key in change.after:
        if key in known or change.before[key] == change.after[key] or order is not None and key == order.key:
            continue
        keys = cell_of(change.sheet, key)
        known.update(keys)
        part = _only(change, keys)
        if not is_known_field(change.sheet, key):
            unknown.append(key)
            continue
        before, after = (words.value(change.sheet, {**row, **side}, keys) for side in (part.before, part.after))
        if keys == REGISTER and before == after:
            before, after = None, None
        if before is None:
            what = phrase("elsewhere.score_replaced", voice=words.which(change.sheet, row))
        else:
            what = of(words.which(change.sheet, row), field_words(change.sheet, key))
        entries.append(_Entry(TakenItem(
            item_key(change.sheet, change.row_id, keys), piece_id, words.title_of(change.sheet, row), what, before, after, (part,),
        ), (change.sheet, key)))
    if unknown:  # 演出在平台上的編號這種，人看不懂、也不是人打的
        entries.append(_Entry(TakenItem(
            item_key(change.sheet, change.row_id, "other"), piece_id, words.title_of(change.sheet, row),
            of(words.which(change.sheet, row), phrase("elsewhere.field.other")), changes=(_only(change, unknown),),
        ), (change.sheet, "other")))
    return entries


def _only(change: RowChange, keys: Sequence[str]) -> RowChange:
    """只留這幾欄"""
    return change._replace(**{
        name: {key: side[key] for key in keys if key in side} for name, side in (("before", change.before), ("after", change.after))
    })


def _orders(piece_id: str, changes: Sequence[RowChange], words: CatalogWords, has_new: bool) -> List[_Entry]:
    """重排過的每一處一項：原本的先後與現在的；只是因為加了、拿掉列而重新編號的不算"""
    places: Dict[Tuple[str, ...], List[RowChange]] = {}
    for change in changes:
        order = ordering(change.sheet)
        if order is None or change.is_whole or order.key not in change.after:
            continue
        row = words.row(change.sheet, change.row_id)
        places.setdefault((change.sheet, *(row.get(key, "") for key in order.owner)), []).append(change)
    entries = []
    for (sheet, *owner), listed in places.items():
        key = ordering(sheet).key
        before, after = (
            [change.row_id for change in sorted(listed, key=lambda change: sort_order_key(getattr(change, side)[key]))]
            for side in ("before", "after")
        )
        if before == after:
            continue
        first = words.row(sheet, listed[0].row_id)
        names = [names_listed([words.short_name(sheet, words.row(sheet, row_id)) for row_id in side], limit=0) for side in (before, after)]
        what = of(words.place(first) if sheet == SHEET_PARTS else "", field_words(sheet, key))
        title = words.title(piece_id) if piece_id else words.title_of(sheet, first)
        entries.append(_Entry(TakenItem(
            item_key(sheet, owner, "order"), piece_id, title, what, *names, tuple(_only(change, (key,)) for change in listed),
        ), (sheet, "order")))
    return entries


def _folded(entries: Sequence[_Entry]) -> Tuple[TakenItem, ...]:
    """同一種有 FOLD 項以上的併成一項：先看同一首裡的（例如每個聲部的人數），再看好幾首的"""
    in_piece: Dict[Tuple[str, ...], List[_Entry]] = {}
    for entry in entries:
        in_piece.setdefault((entry.item.piece_id, *entry.kind), []).append(entry)
    found: List[_Entry] = []
    for listed in in_piece.values():
        found += [_Entry(_fold([entry.item for entry in listed], listed[0].item.title, "elsewhere.places"), listed[0].kind)] if (
            len(listed) >= FOLD and listed[0].item.piece_id
        ) else listed
    kinds: Dict[Tuple[str, ...], List[_Entry]] = {}
    for entry in found:
        kinds.setdefault(entry.kind if not entry.item.parts else (*entry.kind, entry.item.piece_id), []).append(entry)
    result: List[TakenItem] = []
    for listed in kinds.values():
        items = [entry.item for entry in listed]
        result += [_fold(items, phrase("elsewhere.pieces", count=len(items)), "")] if len(items) >= FOLD else items
    return tuple(result)


def _fold(items: Sequence[TakenItem], title: Words, places: str) -> TakenItem:
    """幾項併成一項：都改成同一個的寫出來，不同的只寫是哪一格"""
    first = items[0]
    fields = {item.what for item in items}
    ends = {item.after for item in items}
    starts = {item.before for item in items}
    field_of = first.what.values[-1][1] if isinstance(first.what, Phrase) and first.what.key == "elsewhere.of" else None
    what = first.what if len(fields) == 1 else field_of or phrase("elsewhere.several")
    if places:
        what = phrase(places, count=len(items), field=what)
    same = len(ends) == 1 and first.after is not None
    before = first.before if same and len(starts) == 1 else phrase("elsewhere.various") if same else None
    return TakenItem(
        item_key("folded", [item.key for item in items]), first.piece_id if places else "", title, what, before, first.after if same else None,
        tuple(change for item in items for change in item.changes), tuple(items),
    )
