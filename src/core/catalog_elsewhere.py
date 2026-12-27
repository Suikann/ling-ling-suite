# -*- coding: utf-8 -*-
"""
別處改的：要人選的、看不懂沒收進來的、已經收進來的，寫成「別處改的」那一頁要的樣子

Elsewhere 是某一刻的全部，由譜庫核心交出來（CatalogCore.elsewhere）。資料來自三個地方：

    - 兩邊改到同一格的，與整張工作表換過的：CatalogState.conflicts，跟內容一起存
    - 給人看的頁上判斷不了的、看不懂的：最近一次讀或送時收進的結果（FromPages），不存；字還在頁上，下次讀又會列出來
    - 已經收進來的：CatalogState.taken，收進來之後又改過的格子不列；怎麼列成一項一項見 core/catalog_taken_items.py

使用範例：
    elsewhere = found(state, FromPages(), device="9f2c61d0")
    [(each.title, each.what, [side.value for side in each.options]) for each in elsewhere.to_choose]
    elsewhere.is_new        # 要不要在上方提示
"""
from dataclasses import dataclass, field
from typing import FrozenSet, Mapping, Optional, Sequence, Tuple, Union

from core.catalog_conflicts import Conflict, typed_keys
from core.catalog_constants import (
    CHANGED_ON_SHEET, NUMBERED_SHEETS, REGISTER, SHEET_EDITIONS, SHEET_OVERVIEW, SHEET_PARTS, SHEET_PARTS_PAGE, SHEET_PERFORMANCES,
    SHEET_PERFORMANCES_PAGE, SHEET_PIECES, STAMPS,
)
from core.catalog_decisions import (
    ChoiceField, Decision, PageSpot, Picked, Removed, Retyped, UndecidedChange, UndecidedKind,
)
from core.catalog_merge import ordering
from core.catalog_models import sort_order_key
from core.catalog_rows import Row, Rows
from core.catalog_state import CatalogState
from core.catalog_take_in_report import DiscardedCell, TakeInReport, UnreadCell
from core.catalog_taken_items import TakenItem, item_key, taken_items
from core.catalog_words import BLANK, UNITS, CatalogWords, Words, field_words, names_listed, of
from core.locale import Phrase, phrase


# --- 給人看的頁上的 ---


@dataclass(frozen=True)
class FromPages:
    """最近一次從給人看的頁收進時，沒有收的

    Attributes:
        undecided: 判斷不了、等人選的
        unread: 看不懂的
        waiting: 人選好、重打了的，還沒送到 Google
    """
    undecided: Tuple[UndecidedChange, ...] = ()
    unread: Tuple[UnreadCell, ...] = ()
    waiting: Tuple[Decision, ...] = ()

    def after(self, report: TakeInReport, done: Sequence[Decision] = ()) -> "FromPages":
        """又讀或送了一次

        Args:
            report: 這次收進的結果
            done: 這次一起送去的
        """
        return FromPages(
            report.undecided, report.unread, tuple(each for each in self.waiting if each not in done),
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
            *(_unread(each) for each in pages.unread if not pages.is_waiting(each)), *(_discarded(each) for each in state.discarded),
        ),
        taken_items(state.taken.on_sheet, state.rows), taken_items(state.taken.on_computer, state.rows), state.seen,
    )


# --- 要選的 ---

def _between(conflict: Conflict, rows: Rows, words: CatalogWords, device: str) -> ToChoose:
    """兩邊改得不一樣的一處：這台電腦的在前，現在用的就是它"""
    theirs_at = [
        (place, [(key, (conflict.their_row(place) or {}).get(key)) for key in conflict.keys or typed_keys(place[0])])
        for place in conflict.places if not conflict.is_wiped
    ]
    key = item_key(conflict.sheet, conflict.row_ids, conflict.keys, conflict.is_wiped, theirs_at)
    if conflict.is_wiped:
        unit = UNITS.get(conflict.sheet, "rows")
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
        what = of(name, field_words(sheet, order.key))
    elif conflict.keys:
        sides = [words.value(sheet, side or {}, conflict.keys) for side in (mine, theirs)]
        what = of(words.which(sheet, row), field_words(sheet, conflict.keys[0]))
        if conflict.keys == REGISTER and mine and theirs and mine["md5"] and theirs["md5"]:
            sides = [phrase("elsewhere.my_score"), phrase("elsewhere.their_score")]
    else:
        sides = [phrase("elsewhere.is_kept") if side is not None else phrase("elsewhere.is_deleted") for side in (mine, theirs)]
        what = phrase("elsewhere.whole_piece_changed") if sheet == SHEET_PIECES else words.which(sheet, row)
    stamps, title = [_latest(conflict, side) for side in (rows, conflict.theirs)], words.title_of(sheet, row)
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
    return names_listed([words.short_name(sheet, side[row_id]) for row_id in present], limit=0)


def _undecided(change: UndecidedChange) -> ToChoose:
    """給人看的頁上判斷不了的一處"""
    spot, title = change.spot, change.spot.title or phrase("elsewhere.untitled")
    is_missing = change.kind is UndecidedKind.MISSING
    return ToChoose(
        item_key(spot.page, spot.title, spot.record, spot.key, change.kind.value, change.basis), spot.piece_id, title,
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
    what = of(spot.record, spot.column)
    key = item_key(spot.page, spot.title, spot.record, spot.key, cell.typed)
    return Unread(key, spot.piece_id, spot.title, what, cell.typed, cell.kept, cell.hint, cell)


def _discarded(cell: DiscardedCell) -> Unread:
    """那一筆已經不在譜庫、沒有地方收的一格"""
    spot = cell.spot
    return Unread(item_key("gone", spot.cell, cell.typed), "", spot.title, of(spot.record, spot.column), cell.typed, "", "", None)
