# -*- coding: utf-8 -*-
"""
別處改的：要人選的、看不懂沒收進來的、已經收進來的，寫成「別處改的」那一頁要的樣子

Elsewhere 是某一刻的全部，由譜庫核心交出來（CatalogCore.elsewhere）。資料來自三個地方：

    - 兩邊改到同一格的，與整張工作表換過的：CatalogState.conflicts，跟內容一起存
    - 給人看的頁上判斷不了的、看不懂的：最近一次讀或送時收進的結果（FromPages），不存；字還在頁上，下次讀又會列出來
    - 已經收進來的：CatalogState.taken，收進來之後又改過的格子不列

已經收進來的照人想的一件事列一項（TakenItem）：加一首、刪一首、同一處加了幾個聲部各是一項，不是一列一項；同一種改動有 FOLD 項以上時
併成一項，拆開來的在 parts。

使用範例：
    elsewhere = found(state, FromPages(), device="9f2c61d0")
    [(each.title, each.what, [side.value for side in each.options]) for each in elsewhere.to_choose]
    elsewhere.is_new        # 要不要在上方提示
"""
import hashlib
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Mapping, NamedTuple, Optional, Sequence, Tuple, Union

from core.catalog_conflicts import Conflict, Place, typed_keys
from core.catalog_constants import (
    CHANGED_ON_SHEET, NUMBERED_SHEETS, REGISTER, SHEET_COMPOSERS, SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_DURATIONS,
    SHEET_EDITIONS, SHEET_LOANS, SHEET_MOVEMENTS, SHEET_OVERVIEW, SHEET_PARTS, SHEET_PARTS_PAGE, SHEET_PERFORMANCES,
    SHEET_PERFORMANCES_PAGE, SHEET_PIECES, SHEET_SECTIONS, STAMPS,
)
from core.catalog_decisions import (
    ChoiceField, Decision, PageSpot, Picked, Removed, Retyped, UndecidedChange, UndecidedKind,
)
from core.catalog_merge import cell_of, ordering
from core.catalog_models import sort_order_key
from core.catalog_rows import Row, Rows
from core.catalog_state import CatalogState
from core.catalog_steps import RowChange, Step
from core.catalog_take_in_report import DiscardedCell, TakeInReport, UnreadCell
from core.catalog_taken import still_there
from core.catalog_words import BLANK, CatalogWords, Words, field_words, is_known_field
from core.locale import Phrase, phrase

# 同一種改動有這麼多項就併成一項
FOLD = 5
# 一列就是一個值的工作表：值在哪一欄
_SOLE_VALUES = {
    SHEET_DURATIONS: ("seconds",), SHEET_SECTIONS: ("section",),
    SHEET_CONCERT_HEADCOUNTS: cell_of(SHEET_CONCERT_HEADCOUNTS, "headcount_min"),
}
# 一次列出幾個名稱，再多的寫「等 N 個」
_NAMED = 3


# --- 給人看的頁上的 ---


@dataclass(frozen=True)
class FromPages:
    """最近一次從給人看的頁收進時，沒有收的

    Attributes:
        undecided: 判斷不了、等人選的
        unread: 看不懂的
        discarded: 打在已經不在的那一筆上、沒有地方收的；頁上也沒有了，留到人看過
        waiting: 人選好、重打了的，還沒送到 Google
    """
    undecided: Tuple[UndecidedChange, ...] = ()
    unread: Tuple[UnreadCell, ...] = ()
    discarded: Tuple[DiscardedCell, ...] = ()
    waiting: Tuple[Decision, ...] = ()

    def after(self, report: TakeInReport, done: Sequence[Decision] = ()) -> "FromPages":
        """又讀或送了一次

        Args:
            report: 這次收進的結果
            done: 這次一起送去的
        """
        return FromPages(
            report.undecided, report.unread, (*self.discarded, *report.discarded),
            tuple(each for each in self.waiting if each not in done),
        )

    def is_waiting(self, each: Union[UndecidedChange, UnreadCell]) -> bool:
        """人已經選好、重打過，等著送的"""
        if isinstance(each, UndecidedChange):
            return any(isinstance(one, Picked) and one.change.situation == each.situation for one in self.waiting)
        return any(isinstance(one, Retyped) and one.spot.cell == each.spot.cell and one.typed == each.typed for one in self.waiting)


# --- 列出來的樣子 ---


@dataclass(frozen=True)
class Option:
    """要選的一邊

    Attributes:
        button: 按鈕上的字
        who: 哪一台、或在試算表上；不是比哪一台的為 None
        at: 什麼時候改的（帶時區的 ISO 8601）；不知道的是空字串
        value: 它是什麼，或選了會怎樣
        notes: 選了會連帶做的事
        fields: 選了要填的
        told: 選好之後在下方說的；馬上做得好、復原得回來的才有
    """
    button: Phrase
    who: Optional[Phrase] = None
    at: str = ""
    value: Words = ""
    notes: Tuple[Phrase, ...] = ()
    fields: Tuple[ChoiceField, ...] = ()
    told: Optional[Phrase] = None


@dataclass(frozen=True)
class ToChoose:
    """要人選的一處

    Attributes:
        key: 認得出是同一處
        piece_id: 哪一首；不屬於哪一首的是空字串
        title: 曲名
        what: 哪一格、怎麼了
        options: 有哪些可以選；第一個是現在用的
        source: 從哪裡來的，選的時候原樣交回去
        is_between: 兩邊改得不一樣的；其他是在試算表上少了一列這一種
        why: 為什麼要選；看得出來的為 None
    """
    key: str
    piece_id: str
    title: Words
    what: Words
    options: Tuple[Option, ...]
    source: Union[Conflict, UndecidedChange]
    is_between: bool = True
    why: Optional[Phrase] = None


@dataclass(frozen=True)
class Unread:
    """看不懂、沒有收進來的一格

    Attributes:
        key: 認得出是同一處
        piece_id: 哪一首；人新增、還沒收的列是空字串
        title: 曲名
        what: 哪一格
        typed: 打了什麼
        kept: 譜庫現在的；空白的是空字串
        hint: 該怎麼寫；沒有的是空字串
        source: 從哪裡來的；已經沒有地方改的為 None
    """
    key: str
    piece_id: str
    title: Words
    what: Words
    typed: str
    kept: str
    hint: str
    source: Optional[UnreadCell]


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


@dataclass(frozen=True)
class Elsewhere:
    """某一刻別處改的全部

    Attributes:
        to_choose: 要人選的
        unread: 看不懂、沒有收進來的
        on_sheet: 在 Google 試算表上改的，已經收進來
        on_computer: 別台電腦改的，已經收進來
        seen: 人看過的（key）
    """
    to_choose: Tuple[ToChoose, ...] = ()
    unread: Tuple[Unread, ...] = ()
    on_sheet: Tuple[TakenItem, ...] = ()
    on_computer: Tuple[TakenItem, ...] = ()
    seen: FrozenSet[str] = field(default_factory=frozenset)

    @property
    def new_to_choose(self) -> Tuple[ToChoose, ...]:
        """要選的裡，人還沒看過的"""
        return tuple(each for each in self.to_choose if each.key not in self.seen)

    @property
    def new_unread(self) -> Tuple[Unread, ...]:
        """看不懂的裡，人還沒看過的"""
        return tuple(each for each in self.unread if each.key not in self.seen)

    @property
    def is_new(self) -> bool:
        """有人還沒看過的，要在上方提示；別台電腦改的不用提示"""
        return bool(self.new_to_choose or self.new_unread or self.on_sheet)

    @property
    def is_empty(self) -> bool:
        """什麼都沒有"""
        return not (self.to_choose or self.unread or self.on_sheet or self.on_computer)

    @property
    def changed_on_sheet(self) -> int:
        """在試算表上改的有幾處，不算沒收進來的；併成一項的算拆開來的"""
        return sum(len(each.parts) or 1 for each in self.on_sheet)

    @property
    def keys(self) -> FrozenSet[str]:
        """按「看過了」時要記下的：還留在頁上的每一處"""
        return frozenset(each.key for each in (*self.to_choose, *self.unread) if not isinstance(each, Unread) or each.source)


def found(state: CatalogState, pages: FromPages, device: str) -> Elsewhere:
    """現在別處改的全部

    Args:
        state: 這台電腦的譜庫
        pages: 從給人看的頁來的
        device: 這台電腦的代號
    """
    words = CatalogWords(state.rows, (
        (sheet, row_id, row) for conflict in state.conflicts for sheet, rows in conflict.theirs.items() for row_id, row in rows.items()
    ))
    return Elsewhere(
        (
            *(_between(each, state.rows, words, device) for each in state.conflicts),
            *(_undecided(each) for each in pages.undecided if not pages.is_waiting(each) and _is_there(each, state.rows)),
        ),
        (
            *(_unread(each) for each in pages.unread if not pages.is_waiting(each)), *(_discarded(each) for each in pages.discarded),
        ),
        taken_items(state.taken.on_sheet, state.rows), taken_items(state.taken.on_computer, state.rows), state.seen,
    )


def _key(*parts: object) -> str:
    """認得出是同一處的短字串"""
    return hashlib.md5(repr(parts).encode("utf-8")).hexdigest()


# --- 要選的 ---

# 整張換過的工作表，少掉的叫什麼
_UNITS = {
    SHEET_PIECES: "pieces", SHEET_EDITIONS: "editions", SHEET_MOVEMENTS: "movements", SHEET_PARTS: "voices",
    SHEET_PERFORMANCES: "performances", SHEET_COMPOSERS: "composers", SHEET_CONCERTS: "concerts", SHEET_LOANS: "loans",
}


def _between(conflict: Conflict, rows: Rows, words: CatalogWords, device: str) -> ToChoose:
    """兩邊改得不一樣的一處：這台電腦的在前，現在用的就是它"""
    theirs_at = [
        (place, [(key, (conflict.their_row(place) or {}).get(key)) for key in conflict.keys or typed_keys(place[0])])
        for place in conflict.places if not conflict.is_wiped
    ]
    key = _key(conflict.sheet, conflict.row_ids, conflict.keys, conflict.is_wiped, theirs_at)
    if conflict.is_wiped:
        unit = _UNITS.get(conflict.sheet, "rows")
        return ToChoose(
            key, "", phrase("elsewhere.wiped"), phrase(f"elsewhere.wiped.{unit}", count=len(conflict.row_ids)), (
                Option(
                    phrase("elsewhere.wiped.put_back"), value=phrase("elsewhere.wiped.put_back.about"),
                    told=phrase("elsewhere.said.sent_again"),
                ),
                Option(
                    phrase("elsewhere.wiped.follow"), value=phrase("elsewhere.wiped.follow.about"),
                    told=phrase("elsewhere.said.followed"),
                ),
            ), conflict, is_between=False,
        )
    sheet, row_id = conflict.sheet, conflict.row_ids[0]
    mine, theirs = rows[sheet].get(row_id), conflict.their_row((sheet, row_id))
    row = mine or theirs or {}
    order = ordering(sheet)
    if order is not None and conflict.keys == (order.key,):
        name = words.place(row) if sheet == SHEET_PARTS else ""
        both = (rows[sheet], conflict.theirs.get(sheet, {}))
        sides = [_in_order(conflict.row_ids, sheet, side, order.key, words) for side in both]
        what = _of(name, field_words(sheet, order.key))
    elif conflict.keys:
        sides = [words.value(sheet, side or {}, conflict.keys) for side in (mine, theirs)]
        what = _of(_named(sheet, row, words), field_words(sheet, conflict.keys[0]))
        if conflict.keys == REGISTER and mine and theirs and mine["md5"] and theirs["md5"]:
            sides = [phrase("elsewhere.my_score"), phrase("elsewhere.their_score")]
    else:
        sides = [phrase("elsewhere.is_kept") if side is not None else phrase("elsewhere.is_deleted") for side in (mine, theirs)]
        what = phrase("elsewhere.whole_piece_changed") if sheet == SHEET_PIECES else _named(sheet, row, words)
    stamps, title = [_latest(conflict, side) for side in (rows, conflict.theirs)], _title(sheet, row, words)
    return ToChoose(key, words.piece_of(sheet, row), title, what, (
        Option(phrase("elsewhere.keep"), phrase("elsewhere.here"), stamps[0][0], sides[0], told=phrase("elsewhere.said.kept", title=title)),
        Option(
            phrase("elsewhere.use"), _who(stamps[1][1], device), stamps[1][0], sides[1], told=phrase("elsewhere.said.used", title=title),
        ),
    ), conflict)


def _latest(conflict: Conflict, rows: Rows) -> Tuple[str, str]:
    """有關的那幾列最後是什麼時候、在哪裡改的；不知道的是空字串"""
    found_rows = [row for sheet, row_id in conflict.places if (row := rows.get(sheet, {}).get(row_id)) is not None]
    return max(((row.get(STAMPS[0], ""), row.get(STAMPS[1], "")) for row in found_rows), default=("", ""))


def _who(changed_by: str, device: str) -> Phrase:
    """在哪裡改的"""
    if changed_by == CHANGED_ON_SHEET:
        return phrase("elsewhere.on_sheet")
    return phrase("elsewhere.here_too") if changed_by and changed_by == device else phrase("elsewhere.other_computer")


def _in_order(row_ids: Sequence[str], sheet: str, side: Mapping[str, Row], key: str, words: CatalogWords) -> Words:
    """這幾列照這一邊的先後寫成一排名稱"""
    present = sorted((row_id for row_id in row_ids if row_id in side), key=lambda row_id: sort_order_key(side[row_id][key]))
    return _listed([_short_name(sheet, side[row_id], words) for row_id in present], limit=0)


def _short_name(sheet: str, row: Row, words: CatalogWords) -> Words:
    """排成一排時每一列的名稱：聲部不連同樂章，演出寫曲名"""
    if sheet == SHEET_PARTS:
        return words.voice(row)
    return words.title(row.get("piece_id", "")) if sheet == SHEET_PERFORMANCES else words.name(sheet, row)


def _undecided(change: UndecidedChange) -> ToChoose:
    """給人看的頁上判斷不了的一處"""
    spot, title = change.spot, change.spot.title or phrase("elsewhere.untitled")
    is_missing = change.kind is UndecidedKind.MISSING
    return ToChoose(
        _key(spot.page, spot.title, spot.record, spot.key, change.kind.value, change.basis), spot.piece_id, title,
        " ".join(text for text in (spot.record, spot.column) if text),
        tuple(_page_option(change, number, title) for number in range(len(change.choices))), change,
        is_between=change.kind in _DIFFERENT, why=phrase("elsewhere.row_deleted", page=spot.page) if is_missing else change.reason,
    )


# 同一格填了不同的值的種類：一邊一行寫出來
_DIFFERENT = (UndecidedKind.BOTH_CHANGED, UndecidedKind.ROWS_DIFFER)


def _page_option(change: UndecidedChange, number: int, title: Words) -> Option:
    """判斷不了的一處的一個選擇"""
    choice, comparison = change.choices[number], change.comparison
    if change.kind in _DIFFERENT and len(comparison.rows) == 1:
        # 原本的寫在最前面，沒有選擇對到它；其他的跟選擇一樣多、先後也一樣
        skipped = len(comparison.heads) - len(change.choices)
        value = comparison.rows[0][1][skipped + number]
        return Option(phrase("elsewhere.pick"), comparison.heads[skipped + number], value=value or BLANK)
    if removal_of(change, number) is not None:
        return Option(choice.text, value=_side_by_side(choice.note), told=phrase("elsewhere.said.removed", title=title))
    if choice.puts_back:
        return Option(choice.text, value=phrase("elsewhere.put_back_row"))
    return Option(phrase("elsewhere.pick"), value=choice.text, notes=choice.note, fields=choice.fields)


def _side_by_side(notes: Sequence[Phrase]) -> Words:
    """幾句寫成一行"""
    line: Words = notes[0] if notes else ""
    for note in notes[1:]:
        line = phrase("elsewhere.beside", first=line, second=note)
    return line


def _is_there(change: UndecidedChange, rows: Rows) -> bool:
    """試算表上少了的那一列，譜庫裡還有；已經在這台電腦刪掉的不必再問"""
    if change.kind not in (UndecidedKind.MISSING, UndecidedKind.EMPTIED):
        return True
    sheets = {
        SHEET_OVERVIEW: (SHEET_EDITIONS, SHEET_PIECES), SHEET_PARTS_PAGE: (SHEET_PARTS,), SHEET_PERFORMANCES_PAGE: (SHEET_PERFORMANCES,),
    }
    return any(change.spot.row_id in rows[sheet] for sheet in sheets.get(change.spot.page, NUMBERED_SHEETS))


def removal_of(change: UndecidedChange, choice: int) -> Optional[PageSpot]:
    """選了的是「從譜庫移除」時，移除頁上的哪一列；其他時候為 None"""
    removed = any(isinstance(step, Removed) for step in change.choices[choice].steps)
    return change.spot if removed else None


# --- 看不懂的 ---


def _unread(cell: UnreadCell) -> Unread:
    """看不懂的一格"""
    spot = cell.spot
    what = _of(spot.record, spot.column)
    key = _key(spot.page, spot.title, spot.record, spot.key, cell.typed)
    return Unread(key, spot.piece_id, spot.title, what, cell.typed, cell.kept, cell.hint, cell)


def _discarded(cell: DiscardedCell) -> Unread:
    """那一筆已經不在譜庫、沒有地方收的一格"""
    spot = cell.spot
    return Unread(_key("gone", spot.cell, cell.typed), "", spot.title, _of(spot.record, spot.column), cell.typed, "", "", None)


# --- 收進來的 ---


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
        return [_Entry(TakenItem(_key(kind, piece_id), piece_id, title, phrase(kind), changes=tuple(changes)), (kind,))]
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
    what = _of(_named(change.sheet, row, words), field_words(change.sheet, keys[0]))
    return _Entry(TakenItem(
        _key(change.sheet, change.row_id, keys), piece_id, _title(change.sheet, row, words), what, before, after, (change,),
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
    names = [_short_name(sheet, row, words) if sheet == SHEET_PARTS else words.name(sheet, row) for row in listed]
    unit = _UNITS.get(sheet, "rows")
    named = _listed([name for name in names if name])
    what = phrase(f"elsewhere.{how}.{unit}", names=named) if named else phrase(f"elsewhere.{how}.{unit}.unnamed")
    if sheet == SHEET_PARTS and place:
        what = phrase("elsewhere.beside", first=place, second=what)
    title = words.title(piece_id) if piece_id else phrase("elsewhere.no_piece")
    return _Entry(TakenItem(_key(group, piece_id), piece_id, title, what, changes=tuple(changes)), (how, sheet))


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
            what = phrase("elsewhere.score_replaced", voice=_named(change.sheet, row, words))
        else:
            what = _of(_named(change.sheet, row, words), field_words(change.sheet, key))
        entries.append(_Entry(TakenItem(
            _key(change.sheet, change.row_id, keys), piece_id, _title(change.sheet, row, words), what, before, after, (part,),
        ), (change.sheet, key)))
    if unknown:  # 演出在平台上的編號這種，人看不懂、也不是人打的
        entries.append(_Entry(TakenItem(
            _key(change.sheet, change.row_id, "other"), piece_id, _title(change.sheet, row, words),
            _of(_named(change.sheet, row, words), phrase("elsewhere.field.other")), changes=(_only(change, unknown),),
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
        names = [_listed([_short_name(sheet, words.row(sheet, row_id), words) for row_id in side], limit=0) for side in (before, after)]
        what = _of(words.place(first) if sheet == SHEET_PARTS else "", field_words(sheet, key))
        title = words.title(piece_id) if piece_id else _title(sheet, first, words)
        entries.append(_Entry(TakenItem(
            _key(sheet, owner, "order"), piece_id, title, what, *names, tuple(_only(change, (key,)) for change in listed),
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
        _key("folded", [item.key for item in items]), first.piece_id if places else "", title, what, before, first.after if same else None,
        tuple(change for item in items for change in item.changes), tuple(items),
    )


# --- 共用 ---


def _title(sheet: str, row: Row, words: CatalogWords) -> Words:
    """寫在最前面的：曲名；不屬於哪一首的寫那一列叫什麼"""
    piece_id = words.piece_of(sheet, row)
    return words.title(piece_id) if piece_id else words.name(sheet, row) or phrase("elsewhere.no_piece")


def _named(sheet: str, row: Row, words: CatalogWords) -> Words:
    """欄名前面要不要寫是哪一列：曲名已經寫了的不再寫"""
    return words.name(sheet, row) if words.piece_of(sheet, row) and sheet != SHEET_PIECES else ""


def _of(owner: Words, field_name: Words) -> Words:
    """「梆笛的人數」；沒有要寫是誰的時只有欄名"""
    return phrase("elsewhere.of", owner=owner, field=field_name) if owner else field_name


def _listed(names: Sequence[Words], limit: int = _NAMED) -> Words:
    """幾個名稱以頓號隔開；limit 個以上的寫「等 N 個」，0 是全部寫"""
    if not names:
        return ""
    shown = names if not limit or len(names) <= limit else names[:limit]
    joined = tuple(name if isinstance(name, Phrase) else phrase("elsewhere.text", text=name) for name in shown)
    if len(shown) == len(names):
        return phrase("elsewhere.names", names=joined)
    return phrase("elsewhere.names_more", names=joined, count=len(names))
