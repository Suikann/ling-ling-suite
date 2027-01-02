# -*- coding: utf-8 -*-
"""
已經收進來的，照人想的一件事列一項（TakenItem）

記著的（core/catalog_taken.py）是一列一列、一欄一欄；這裡寫成人想的：加一首、刪一首、同一處加了幾個聲部、重排一次、曲目單的一項換了指揮、
把幾份譜移到別首（core/catalog_taken_moves.py）各是一項，不是一列一項。
同一種改動有 FOLD 項以上時併成一項，拆開來的在 parts；拆開來看著的一組，少到不必併了也照樣是一項（kept_together）。每一項帶著改到的列
（changes），改回去時用。

使用範例：
    for item in taken_items(state.taken.on_sheet, state.rows, state.locale):
        item.title, item.what, item.before, item.after      # 望春風　難度　空白 → 中等
"""
import hashlib
from dataclasses import dataclass, replace
from typing import Collection, Dict, List, NamedTuple, Optional, Sequence, Tuple

from core.catalog_conflicts import Place
from core.catalog_constants import (
    CLUB_SETTING_KEY, CLUB_SETTING_VALUE, ITEM_COLUMNS, REGISTER, SHEET_CLUB_SETTINGS, SHEET_COMPOSERS, SHEET_CONCERT_HEADCOUNTS,
    SHEET_CONCERTS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_INSTRUMENTS,
    SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES, SHEET_SECTIONS,
)
from core.catalog_item_credits import items_in
from core.catalog_merge import cell_of, ordering
from core.catalog_models import sort_order_key
from core.catalog_rows import Row, Rows
from core.catalog_steps import RowChange, Step
from core.catalog_taken import still_there
from core.catalog_undo import added_cells
from core.catalog_taken_moves import TakenMove, moves_apart, with_whole_moves
from core.catalog_words import (
    BLANK, UNITS, CatalogWords, Words, field_words, is_known_field, is_name, names_listed, of, orders_apart,
)
from core.locale import Phrase, phrase
from core.score_rows import shifted_scores

# 同一種改動有這麼多項就併成一項
FOLD = 5
# 一列就是一個值的工作表：值在哪一欄
_SOLE_VALUES = {
    SHEET_DURATIONS: ("seconds",), SHEET_SECTIONS: ("section",),
    SHEET_CONCERT_HEADCOUNTS: cell_of(SHEET_CONCERT_HEADCOUNTS, "headcount_min"), SHEET_CLUB_SETTINGS: (CLUB_SETTING_VALUE,),
}
# 曲目單的先後記在演出紀錄的這一欄
_ORDER = "program_order"
# 不屬於哪一首、底下也沒有東西的工作表
_LOOSE = (SHEET_COMPOSERS, SHEET_INSTRUMENTS)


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
        back: 改回去之後在下方說的
        kind: 哪一種改動，同一種的併得起來
    """
    key: str
    piece_id: str
    title: Words
    what: Words
    before: Optional[Words] = None
    after: Optional[Words] = None
    changes: Tuple[RowChange, ...] = ()
    parts: Tuple["TakenItem", ...] = ()
    back: Phrase = phrase("elsewhere.done.put_back")
    kind: Tuple[str, ...] = ()


def item_key(*parts: object) -> str:
    """認得出是同一處的短字串"""
    return hashlib.md5(repr(parts).encode("utf-8")).hexdigest()


class _Entry(NamedTuple):
    """還沒併起來的一項，與它算哪一種"""
    item: TakenItem
    kind: Tuple[str, ...]


def taken_items(step: Step, rows: Rows, locale: str) -> Tuple[TakenItem, ...]:
    """收進來的，照人想的一件事一項；改回去的、之後又改過的不列

    Args:
        step: 記著的（core/catalog_taken.py）
        rows: 這台電腦現在的內容
        locale: 譜庫目錄的欄位語言
    """
    changes = [change for change in still_there(step, rows).changes]
    if not changes:
        return ()
    words = CatalogWords(rows, locale, ((change.sheet, change.row_id, change.before) for change in changes if change.after is None))
    entries: List[_Entry] = []
    rest, moves = moves_apart(changes, shifted_scores(changes), words)
    for piece_id, listed in _by_piece(rest, words).items():
        entries += _of_piece(piece_id, listed, words)
    entries = _one_by_item(entries, rows) + [_moved(move, words) for move in moves]
    if moves:
        whole = with_whole_moves([entry.item.changes for entry in entries], moves)
        entries = [entry._replace(item=replace(entry.item, changes=each)) for entry, each in zip(entries, whole)]
    return _folded(entries)


def _moved(move: TakenMove, words: CatalogWords) -> _Entry:
    """一次移動：「譜移到「將進酒」：梆笛、琵琶」「二胡I的譜給了二胡II」"""
    here, there = (dict(zip(("edition_id", "movement_id"), each)) for each in (move.source, move.target))
    title, voices = words.title_of(SHEET_PARTS, here), [words.voice(words.row(SHEET_PARTS, part_id)) for part_id in move.part_ids]
    if move.source != move.target:
        target, place = words.title_of(SHEET_PARTS, there), words.place(there)
        what = phrase(
            "elsewhere.scores_moved", title=phrase("elsewhere.beside", first=target, second=place) if place else target,
            names=names_listed(voices, more="elsewhere.scores_more"),
        )
    elif move.taker:
        what = phrase("elsewhere.score_given", voice=voices[0], taker=words.voice(words.row(SHEET_PARTS, move.taker)))
    else:
        what = phrase("elsewhere.scores_swapped", names=names_listed(voices))
    if place := words.place(here):
        what = phrase("elsewhere.beside", first=place, second=what)
    key = item_key("moved", move.source, move.target, *(() if move.source != move.target else sorted(move.part_ids)))
    back = phrase("elsewhere.said.back.moved" if move.source != move.target else "elsewhere.said.back.swapped", title=title)
    # 每一次移去的地方不同，再多也不併成一項：併了就看不出去了哪裡
    return _Entry(TakenItem(key, words.piece_of(SHEET_PARTS, here), title, what, changes=move.changes, back=back), ("moved", key))


def _by_piece(changes: Sequence[RowChange], words: CatalogWords) -> Dict[str, List[RowChange]]:
    """每一首的改動；新增的作曲家算在用他的那一首，不屬於哪一首的在空字串：整場新增、刪掉的演出連同它的曲目單，曲目單的先後也是"""
    found: Dict[str, List[RowChange]] = {}
    concerts = {change.row_id for change in changes if change.sheet == SHEET_CONCERTS and change.is_whole}
    used_by = {
        words.row(SHEET_PIECES, change.row_id).get("composer_id", ""): change.row_id for change in changes
        if change.sheet == SHEET_PIECES and (change.before is None or "composer_id" in (change.after or {}))
    }
    for change in changes:
        row = words.row(change.sheet, change.row_id)
        is_new_composer = change.sheet == SHEET_COMPOSERS and change.before is None
        piece_id = used_by.get(change.row_id, "") if is_new_composer else words.piece_of(change.sheet, row)
        if change.is_whole and words.concert_of(change.sheet, row) in concerts:
            piece_id = ""
        elif change.sheet == SHEET_PERFORMANCES and not change.is_whole and _ORDER in change.after:
            found.setdefault("", []).append(_only(change, (_ORDER,)))
            change = _only(change, [key for key in change.after if key != _ORDER])
            if not change.after:
                continue
        found.setdefault(piece_id, []).append(change)
    return found


def _of_piece(piece_id: str, changes: Sequence[RowChange], words: CatalogWords) -> List[_Entry]:
    """一首的改動：整首新增、刪掉是一項；其他一格一項，同一處新增、刪掉的聲部各一項，順序一處一項"""
    whole = next((change for change in changes if change.sheet == SHEET_PIECES and change.is_whole), None)
    title = words.title(piece_id) if piece_id else ""
    if whole is not None:
        kind = "piece_added" if whole.before is None else "piece_deleted"
        return [_Entry(TakenItem(
            item_key(kind, piece_id), piece_id, title, phrase(f"elsewhere.{kind}"), changes=tuple(changes),
            back=phrase(f"elsewhere.said.back.{kind}", title=title),
        ), (kind,))]
    entries: List[_Entry] = []
    groups: Dict[Tuple[str, str, str], List[RowChange]] = {}
    covered = _covered(changes, words)
    for change in changes:
        if change.sheet == SHEET_INSTRUMENTS and change.before is None:
            change = added_cells(change) if added_cells(change).after else change
        row = words.row(change.sheet, change.row_id)
        if (change.sheet, change.row_id) in covered:
            groups.setdefault(covered[(change.sheet, change.row_id)], []).append(change)
        elif change.is_whole and change.sheet in _SOLE_VALUES:
            entries.append(_sole_value(piece_id, change, row, words))
        elif change.is_whole:
            # 不屬於哪一首的樂器與作曲家併成一項；其他的底下還有東西，各自一項
            place = str(words.place(row)) if change.sheet == SHEET_PARTS else "" if change.sheet in _LOOSE else change.row_id
            groups.setdefault((change.sheet, place, "added" if change.before is None else "deleted"), []).append(change)
        else:
            entries += _cells(piece_id, change, row, words)
    entries += [_grouped(piece_id, group, listed, words) for group, listed in groups.items()]
    return entries + _orders(piece_id, changes, words, bool(groups))


def _sole_value(piece_id: str, change: RowChange, row: Row, words: CatalogWords) -> _Entry:
    """一列就是一個值的工作表，加一列、刪一列寫成那一格原本是空白、改成空白"""
    keys = _SOLE_VALUES[change.sheet]
    # 社團設定沒有寫是照預設的，不是空白
    none = {CLUB_SETTING_KEY: change.row_id, CLUB_SETTING_VALUE: ""} if change.sheet == SHEET_CLUB_SETTINGS else None
    before, after = (
        words.value(change.sheet, side or none, keys) if side or none else BLANK for side in (change.before, change.after)
    )
    title, what = words.title_of(change.sheet, row), words.cell_name(change.sheet, row, keys[0])
    return _Entry(TakenItem(
        item_key(change.sheet, change.row_id, keys), piece_id, title, what, before, after, (change,), back=_cell_back(title, what),
    ), (change.sheet, keys[0], *_cleared(after)))


def _cleared(after: Words) -> Tuple[str, ...]:
    """變成空白的自己算一種，併起來時不跟改成別的混在一起"""
    return ("blank",) if after == BLANK else ()


def _cell_back(title: Words, what: Words) -> Phrase:
    """一格改回去之後說的：「「四季」的難度改回去了」「「望春風」梆笛的人數改回去了」"""
    return phrase("elsewhere.said.back.owned" if _is_owned(what) else "elsewhere.said.back.cell", title=title, what=what)


def _is_owned(what: Words) -> bool:
    """「梆笛的人數」這種寫出是誰的"""
    return isinstance(what, Phrase) and what.key == "elsewhere.of"


def _covered(changes: Sequence[RowChange], words: CatalogWords) -> Dict[Place, Tuple[str, str, str]]:
    """整個新增、刪掉的版本、樂章與演出底下的列，跟它算同一項"""
    tops = {
        change.row_id: (change.sheet, change.row_id, "added" if change.before is None else "deleted") for change in changes
        if change.is_whole and change.sheet in (SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PERFORMANCES, SHEET_CONCERTS)
    }
    found = {}
    for change in changes:
        row = words.row(change.sheet, change.row_id)
        concert = words.concert_of(change.sheet, row)
        if change.is_whole and change.sheet != SHEET_CONCERTS and concert in tops:
            found[(change.sheet, change.row_id)] = tops[concert]
            continue
        top = next((tops[row[key]] for key in ("edition_id", "movement_id", "performance_id") if row.get(key) in tops), None)
        if top is not None and change.is_whole and change.row_id not in tops:
            found[(change.sheet, change.row_id)] = top
    return found


def _grouped(piece_id: str, group: Tuple[str, str, str], changes: Sequence[RowChange], words: CatalogWords) -> _Entry:
    """同一處新增、刪掉的幾列：「新增了聲部 梆笛、曲笛」"""
    sheet, place, how = group
    listed = [words.row(change.sheet, change.row_id) for change in changes if change.sheet == sheet]
    unit = UNITS.get(sheet, "rows")
    names = [name for name in (words.named(sheet, row) for row in listed) if name]
    named = names_listed(names, count=len(listed))
    what = phrase(f"elsewhere.{how}.{unit}", names=named) if named else phrase(f"elsewhere.{how}.{unit}.unnamed")
    if sheet == SHEET_PARTS and place:
        what = phrase("elsewhere.beside", first=place, second=what)
    title = words.title(piece_id) if piece_id else phrase("elsewhere.no_piece")
    back = phrase("elsewhere.said.back.added" if how == "added" else "elsewhere.said.back.deleted", title=title)
    return _Entry(TakenItem(item_key(group, piece_id), piece_id, title, what, changes=tuple(changes), back=back), (how, sheet))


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
        title, what = words.title_of(change.sheet, row), words.cell_name(change.sheet, row, key)
        back = _cell_back(title, what)
        if before is None:
            what = phrase("elsewhere.score_replaced", voice=words.which(change.sheet, row))
        elif is_name(change.sheet, key):
            back = phrase("elsewhere.said.back.name", title=title, name=before)
        entries.append(_Entry(TakenItem(
            item_key(change.sheet, change.row_id, keys), piece_id, title, what, before, after, (part,), back=back,
        ), (change.sheet, key, *_cleared(after))))
    if unknown:  # 演出在平台上的編號這種，人看不懂、也不是人打的
        title, what = words.title_of(change.sheet, row), of(words.which(change.sheet, row), phrase("elsewhere.field.other"))
        entries.append(_Entry(TakenItem(
            item_key(change.sheet, change.row_id, "other"), piece_id, title, what, changes=(_only(change, unknown),),
            back=_cell_back(title, what),
        ), (change.sheet, "other")))
    return entries


def _one_by_item(entries: Sequence[_Entry], rows: Rows) -> List[_Entry]:
    """曲目單的一項改成同一位指揮（獨奏）的，每個樂章併成一項，寫在第一個樂章那裡：人只改了一次，改回去也是一次

    Args:
        entries: 每一項
        rows: 這台電腦現在的內容；哪幾列是一項照它看
    """
    here = rows[SHEET_PERFORMANCES]
    asked = [entry.item.changes[0].row_id for entry in entries if entry.kind[0] == SHEET_PERFORMANCES and entry.kind[1] in ITEM_COLUMNS]
    items = {row_id: item for item in items_in(rows, {here[row_id]["concert_id"] for row_id in asked}) for row_id in item} if asked else {}
    result: List[_Entry] = []
    first: Dict[Tuple[object, ...], int] = {}
    for entry in entries:
        item = entry.item
        whole = items.get(item.changes[0].row_id) if entry.kind[0] == SHEET_PERFORMANCES and entry.kind[1] in ITEM_COLUMNS else None
        place = first.setdefault((whole, entry.kind, item.after), len(result)) if whole else len(result)
        if place == len(result):
            result.append(entry)
            continue
        known = result[place].item
        before = known.before if known.before == item.before else phrase("elsewhere.various")
        result[place] = entry._replace(item=replace(known, before=before, changes=(*known.changes, *item.changes)))
    return result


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
        names = orders_apart(*(
            [(row_id, words.short_name(sheet, words.row(sheet, row_id))) for row_id in side] for side in (before, after)
        ))
        what = of(words.place(first) if sheet == SHEET_PARTS else "", field_words(sheet, key))
        title = words.title(piece_id) if piece_id else words.name(sheet, first) or words.title_of(sheet, first)
        entries.append(_Entry(TakenItem(
            item_key(sheet, owner, "order"), piece_id, title, what, *names, tuple(_only(change, (key,)) for change in listed),
            back=_cell_back(title, what),
        ), (sheet, "order")))
    return entries


def _folded(entries: Sequence[_Entry]) -> Tuple[TakenItem, ...]:
    """同一種有 FOLD 項以上的併成一項：先看同一首裡的（例如每個聲部的人數），再看好幾首的"""
    in_piece: Dict[Tuple[str, ...], List[_Entry]] = {}
    for entry in (each._replace(item=replace(each.item, kind=each.kind)) for each in entries):
        in_piece.setdefault((entry.item.piece_id, *entry.kind), []).append(entry)
    found: List[_Entry] = []
    for listed in in_piece.values():
        is_folded = len(listed) >= FOLD and listed[0].item.piece_id
        found += [_Entry(_fold([entry.item for entry in listed], listed[0].kind, in_piece=True), listed[0].kind)] if is_folded else listed
    kinds: Dict[Tuple[str, ...], List[_Entry]] = {}
    for entry in found:
        kinds.setdefault(entry.kind if not entry.item.parts else (*entry.kind, entry.item.piece_id), []).append(entry)
    result: List[TakenItem] = []
    for listed in kinds.values():
        items = [entry.item for entry in listed]
        result += [_fold(items, listed[0].kind, in_piece=False)] if len(items) >= FOLD else items
    return tuple(result)


def kept_together(items: Sequence[TakenItem], keys: Collection[str]) -> Tuple[TakenItem, ...]:
    """拆開來看著的一組，改回去幾項之後少到不滿 FOLD 項，照樣是同一項：人一項一項改回去時，剩下的不換樣子，寫的幾項跟著少

    Args:
        items: 收進來的每一項（taken_items）
        keys: 拆開來看著的是哪幾項（TakenItem.key）
    """
    result: List[TakenItem] = []
    groups: Dict[str, List[TakenItem]] = {}
    for item in items:
        key = next((each for each in (_folded_key(item.kind, item.piece_id), _folded_key(item.kind)) if each in keys), "")
        if item.parts or not key:
            result.append(item)
            continue
        if key not in groups:
            result.append(item)  # 先占住位置，下面換成整組
        groups.setdefault(key, []).append(item)
    whole = {
        listed[0].key: _fold(listed, listed[0].kind, in_piece=key == _folded_key(listed[0].kind, listed[0].piece_id))
        for key, listed in groups.items()
    }
    return tuple(whole.get(item.key, item) for item in result)


def _folded_key(kind: Tuple[str, ...], piece_id: str = "") -> str:
    """併成一項的鍵：同一種的少一項、多一項之後還是同一個，拆開來看的才不會收起來；同一首裡的才寫是哪一首"""
    return item_key("folded", piece_id, kind)


def _fold(items: Sequence[TakenItem], kind: Tuple[str, ...], in_piece: bool) -> TakenItem:
    """幾項併成一項：寫出前幾個是哪裡；都改成同一個的寫出來，不同的只寫是哪一格

    Args:
        items: 每一項
        kind: 哪一種
        in_piece: 同一首裡的幾處；不是的話是好幾首的同一格
    """
    first, fields, count = items[0], {item.what for item in items}, len(items)
    owners, field = _apart(items)
    if in_piece:
        some = phrase("elsewhere.some_places", count=count)
        title, what = first.title, of(names_listed(owners, more="elsewhere.places") if owners else some, field)
        back = _cell_back(title, of(some, field))
    else:
        title = names_listed(list(dict.fromkeys(item.title for item in items)), more="elsewhere.names_first")
        what, back = _many(kind, first.what if len(fields) == 1 else field, count)
    is_same = len({item.after for item in items}) == 1 and first.after is not None
    before = None
    if is_same:
        before = first.before if len({item.before for item in items}) == 1 else phrase("elsewhere.various")
    piece_id = first.piece_id if in_piece else ""
    return TakenItem(
        _folded_key(kind, piece_id), piece_id, title, what, before, first.after if is_same else None,
        tuple(change for item in items for change in item.changes), tuple(items), back, kind,
    )


def _many(kind: Tuple[str, ...], field: Words, count: int) -> Tuple[Phrase, Phrase]:
    """好幾首的同一種併成一項時，寫改了什麼與改回去之後說什麼

    Args:
        kind: 哪一種
        field: 都是哪一欄
        count: 幾首
    """
    how = kind[0]
    if how in ("piece_added", "piece_deleted"):
        what = phrase(f"elsewhere.{how}.many", count=count)
    elif how in ("added", "deleted"):
        what = phrase("elsewhere.pieces_did", count=count, what=phrase(f"elsewhere.{how}.{UNITS.get(kind[1], 'rows')}.unnamed"))
    elif how == SHEET_INSTRUMENTS:
        how, what = "instruments", of(phrase("elsewhere.some_instruments", count=count), field)
    else:
        how, what = "cell", of(phrase("elsewhere.some_pieces", count=count), field)
    return what, phrase(f"elsewhere.said.back.many.{how}", count=count, what=field)


def _apart(items: Sequence[TakenItem]) -> Tuple[List[Words], Words]:
    """幾項各是誰的、都是哪一欄：「梆笛的人數」「曲笛的人數」是梆笛、曲笛，與人數；分不出來的是空的與「好幾格」"""
    if len({item.what for item in items}) == 1 and not _is_owned(items[0].what):
        return [], items[0].what
    if not all(_is_owned(item.what) for item in items):
        return [], phrase("elsewhere.several")
    owners, fields = zip(*((dict(item.what.values)["owner"], dict(item.what.values)["field"]) for item in items))
    return (list(owners), fields[0]) if len(set(fields)) == 1 else ([], phrase("elsewhere.several"))
