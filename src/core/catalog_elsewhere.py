# -*- coding: utf-8 -*-
"""
別處改的：要人選的、看不懂沒收進來的、已經收進來的，寫成「別處改的」那一頁要的樣子

Elsewhere 是某一刻的全部，由譜庫核心交出來（CatalogCore.elsewhere）。資料來自三個地方：

    - 兩邊改到同一格的，與整張工作表換過的：CatalogState.conflicts，跟內容一起存
    - 給人看的頁上判斷不了的、看不懂的：最近一次讀或送時收進的結果（FromPages），不存；字還在頁上，下次讀又會列出來
    - 已經收進來的：CatalogState.taken，收進來之後又改過的格子不列；怎麼列成一項一項見 core/catalog_taken_items.py

每一處有兩個記號：place 是哪一格，裡面的值換了也一樣，畫面以它認得是同一列；key 連同兩邊的值，人看過的記它，又改了才再說。

使用範例：
    elsewhere = found(state, base, FromPages(), device="9f2c61d0")
    [(each.title, each.what, [side.value for side in each.options]) for each in elsewhere.to_choose]
    elsewhere.is_new        # 要不要在上方提示
"""
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Collection, Dict, FrozenSet, Iterator, List, Optional, Sequence, Tuple, Union

from core.catalog_answers import answered
from core.catalog_conflicts import Conflict, Place, sides_of_item, typed_keys, undecided
from core.catalog_constants import (
    CHANGED_ON_SHEET, CLUB_SETTING_VALUE, CLUB_SETTING_VOICE_LANGUAGE, CORE_SHEETS, NUMBERED_SHEETS, REGISTER, SHEET_CLUB_SETTINGS,
    SHEET_EDITIONS, SHEET_INSTRUMENTS, SHEET_INSTRUMENTS_PAGE, SHEET_LOANS, SHEET_LOANS_PAGE, SHEET_MOVEMENTS, SHEET_OVERVIEW,
    SHEET_PARTS, SHEET_PARTS_PAGE, SHEET_PERFORMANCES, SHEET_PERFORMANCES_PAGE, SHEET_PIECES, SHEET_SECTIONS, STAMPS,
)
from core.catalog_decisions import ChoiceField, Decision, PageSpot, Removed, UndecidedChange, UndecidedKind, answers
from core.catalog_merge import ordering
from core.catalog_models import LeftFile, is_true, sort_order_key
from core.catalog_removal import belongings
from core.catalog_rows import Row, Rows
from core.catalog_state import CatalogState
from core.catalog_steps import Area, RowChange, Spot, Step
from core.catalog_take_in_report import DiscardedCell, TakeInReport, UnreadCell
from core.catalog_taken import Taken
from core.catalog_taken_items import TakenItem, item_key, taken_items
from core.catalog_words import BLANK, NAMED, UNITS, CatalogWords, Words, field_words, has_score, names_listed, of, orders_apart
from core.club_settings import language_in
from core.day_and_time import written_day
from core.locale import Phrase, phrase, t


# --- 給人看的頁上的 ---


@dataclass(frozen=True)
class FromPages:
    """最近一次從給人看的頁收進時，沒有收的

    Attributes:
        undecided: 判斷不了、等人選的
        unread: 看不懂的
    """
    undecided: Tuple[UndecidedChange, ...] = ()
    unread: Tuple[UnreadCell, ...] = ()

    @classmethod
    def of(cls, report: TakeInReport) -> "FromPages":
        """一次收進的結果裡的"""
        return cls(report.undecided, report.unread)


# --- 列出來的樣子 ---


class Clash(Enum):
    """要選的是怎麼來的；上方提示照它說（字串鍵 elsewhere.notice.<值>）"""
    COMPUTERS = "computers"    # 兩台電腦改到同一格
    SHEET = "sheet_too"        # 在試算表上，與這台電腦上，改到同一格
    SOMEWHERE = "somewhere"    # 分不出是在哪裡改的，跟這台電腦改到同一格
    ROWS = "rows"              # 試算表上該一樣的幾列填得不同
    NONE = "choose"            # 不是改到同一格：少了一列、對不上這一種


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
        told: 選好之後在下方說的
        is_in_use: 譜庫現在用的就是它
    """
    button: Phrase
    who: Optional[Phrase] = None
    at: str = ""
    value: Words = ""
    notes: Tuple[Phrase, ...] = ()
    fields: Tuple[ChoiceField, ...] = ()
    told: Words = ""
    is_in_use: bool = False


@dataclass(frozen=True)
class ToChoose:
    """要人選的一處

    Attributes:
        key: 認得出是同一處、兩邊的值也沒有變
        place: 認得出是同一處
        piece_id: 哪一首；不屬於哪一首的是空字串
        title: 曲名
        what: 哪一格、怎麼了
        options: 有哪些可以選
        source: 從哪裡來的，選的時候原樣交回去
        clash: 怎麼來的
        why: 為什麼要選；看得出來的為 None
        now: 譜庫現在用的；是其中一個選擇（Option.is_in_use），或沒有什麼好寫的時為 None
    """
    key: str
    place: str
    piece_id: str
    title: Words
    what: Words
    options: Tuple[Option, ...]
    source: Union[Conflict, UndecidedChange]
    clash: Clash = Clash.NONE
    why: Optional[Phrase] = None
    now: Optional[Words] = None

    @property
    def is_between(self) -> bool:
        """同一格有幾個不同的值；其他是在試算表上少了一列這一種"""
        return self.clash is not Clash.NONE


@dataclass(frozen=True)
class Unread:
    """看不懂、沒有收進來的一格

    Attributes:
        key: 認得出是同一處、打的字也沒有變
        place: 認得出是同一處
        piece_id: 哪一首；人新增、還沒收的列是空字串
        title: 曲名
        what: 哪一格
        typed: 打了什麼
        kept: 譜庫現在的；空白的是空字串
        hint: 該怎麼寫；沒有的是空字串
        source: 從哪裡來的，社團設定的是它的鍵；已經沒有地方改的為 None。同一格每讀一次會是另一份，比是不是一樣時不看
    """
    key: str
    place: str
    piece_id: str
    title: Words
    what: Words
    typed: str
    kept: str
    hint: str
    source: Union[UnreadCell, str, None] = field(compare=False)


@dataclass(frozen=True)
class Elsewhere:
    """某一刻別處改的全部

    Attributes:
        to_choose: 要人選的
        unread: 看不懂、沒有收進來的
        on_sheet: 在 Google 試算表上改的，已經收進來
        on_computer: 別台電腦改的，已經收進來
        undone: 剛把「改回去」復原掉、上面沒有列的：現在又是別處改的那樣
        seen: 人看過的（key）
        taken: 列出來的收進來的，照著記的是什麼；按「看過了」時只拿掉它們（CatalogCore.mark_seen）
        discarded: 同上，打在已經刪掉的那一筆上的
        somewhere: 社團設定，已經收進來：沒有記在哪裡改的，分不出是試算表上還是別台電腦改的
        left: 人剛在 Drive 換掉、譜庫已經不要了的檔，留在那裡、沒有收進來；按「看過了」就不再列
    """
    to_choose: Tuple[ToChoose, ...] = ()
    unread: Tuple[Unread, ...] = ()
    on_sheet: Tuple[TakenItem, ...] = ()
    on_computer: Tuple[TakenItem, ...] = ()
    undone: Tuple[TakenItem, ...] = ()
    seen: FrozenSet[str] = frozenset()
    taken: Taken = Taken()
    discarded: Tuple[DiscardedCell, ...] = ()
    somewhere: Tuple[TakenItem, ...] = ()
    left: Tuple[LeftFile, ...] = ()

    @property
    def new_to_choose(self) -> Tuple[ToChoose, ...]:
        """要選的裡，人還沒看過的"""
        return tuple(each for each in self.to_choose if each.key not in self.seen)

    @property
    def new_unread(self) -> Tuple[Unread, ...]:
        """看不懂的裡，人還沒看過的"""
        return tuple(each for each in self.unread if each.key not in self.seen)

    @property
    def new_undone(self) -> Tuple[TakenItem, ...]:
        """剛復原的裡，人還沒看過的"""
        return tuple(each for each in self.undone if each.key not in self.seen)

    @property
    def news(self) -> Tuple[str, ...]:
        """人還沒看過、要在上方提示的是哪幾處；別台電腦改的不用提示"""
        return (
            *(each.key for each in (*self.new_to_choose, *self.new_unread, *self.on_sheet, *self.somewhere)),
            *(item_key(*each) for each in self.left),
        )

    @property
    def is_new(self) -> bool:
        """有要在上方提示的"""
        return bool(self.news)

    @property
    def is_empty(self) -> bool:
        """什麼都沒有"""
        return not (self.to_choose or self.unread or self.on_sheet or self.on_computer or self.somewhere or self.left)

    @property
    def changed_to_tell(self) -> int:
        """要在上方說的有幾處：在試算表上改的與社團設定，不算沒收進來的；併成一項的算拆開來的"""
        return sum(len(each.parts) or 1 for each in (*self.on_sheet, *self.somewhere))

    @property
    def keys(self) -> FrozenSet[str]:
        """按「看過了」時要記下的：之後還會列出來的每一處"""
        return frozenset(
            each.key for each in (*self.to_choose, *self.unread, *self.undone) if not isinstance(each, Unread) or each.source
        )


def found(state: CatalogState, base: Rows, pages: FromPages, device: str) -> Elsewhere:
    """現在別處改的全部

    Args:
        state: 這台電腦的譜庫
        base: 上次同步時的樣子；不知道的是空的
        pages: 從給人看的頁來的
        device: 這台電腦的代號
    """
    words = CatalogWords(state.rows, state.locale, (
        (sheet, row_id, row) for conflict in state.conflicts for sheet, rows in conflict.theirs.items() for row_id, row in rows.items()
    ))
    to_choose = (
        *(_between(each, state.rows, base, words, device) for each in state.conflicts),
        *(
            _undecided(each, state.rows, words) for each in pages.undecided
            if not is_answered(each, state.waiting) and _is_there(each, state.rows)
        ),
    )
    on_sheet, on_computer = (taken_items(_without_asked(each, state.conflicts), state.rows, state.locale) for each in state.taken)
    return Elsewhere(
        to_choose,
        (
            *(_unread(each) for each in pages.unread if not is_answered(each, state.waiting)),
            *(_discarded(each) for each in state.discarded), *_unread_settings(state, words),
        ),
        tuple(each for each in on_sheet if not _is_setting(each)), on_computer,
        _just_undone(state, to_choose, (*on_sheet, *on_computer)), state.seen, state.taken, state.discarded,
        tuple(filter(_is_setting, on_sheet)), state.left_on_drive,
    )


def _is_setting(item: TakenItem) -> bool:
    """改的是社團設定"""
    return all(change.sheet == SHEET_CLUB_SETTINGS for change in item.changes)


def is_answered(each: Union[UndecidedChange, UnreadCell], waiting: Sequence[Decision]) -> bool:
    """人已經選好、重打過，等著送的"""
    return any(answers(decision, each) for decision in waiting)


def _without_asked(step: Step, conflicts: Sequence[Conflict]) -> Step:
    """整個譜庫一套的設定，那一項正要人選的不再列一次：它沒有別的欄，選的就是收進來的那個值"""
    asked = {(sheet, row_id) for sheet, row_id, _column in undecided(conflicts) if sheet == SHEET_CLUB_SETTINGS}
    return replace(step, changes=tuple(change for change in step.changes if (change.sheet, change.row_id) not in asked)) if asked else step


def _just_undone(state: CatalogState, asked: Sequence[ToChoose], listed: Sequence[TakenItem]) -> Tuple[TakenItem, ...]:
    """最近復原的是「改回去」時，現在又是別處改的那樣的每一項；上面已經列著的、又問一次的不算

    Args:
        state: 這台電腦的譜庫
        asked: 要選的
        listed: 收進來的，已經列著的
    """
    step = state.undone[-1] if state.undone else None
    if step is None or step.spot.area is not Area.ELSEWHERE or step.answers:
        return ()
    asked_rows = {each.source.spot.row_id for each in asked if isinstance(each.source, UndecidedChange)}
    if any(change.row_id in asked_rows for change in step.changes):
        return ()
    keys = {each.key for item in listed for each in (item, *item.parts)}
    return tuple(each for each in taken_items(step, state.rows, state.locale) if not keys & {each.key, *(part.key for part in each.parts)})


# --- 兩邊改到同一格的 ---


def _between(conflict: Conflict, rows: Rows, base: Rows, words: CatalogWords, device: str) -> ToChoose:
    """兩邊改得不一樣的一處：這台電腦的在前，現在用的就是它"""
    if conflict.is_wiped:
        return _wiped(conflict, rows, base, words)
    sheet, row_id = conflict.sheet, conflict.row_ids[0]
    theirs_at = [
        (place, [(key, (conflict.their_row(place) or {}).get(key)) for key in conflict.keys or typed_keys(place[0])])
        for place in conflict.places
    ]
    mine, theirs = rows[sheet].get(row_id), conflict.their_row((sheet, row_id))
    row, order = mine or theirs or {}, ordering(sheet)
    notes: Tuple[Tuple[Phrase, ...], Tuple[Phrase, ...]] = ((), ())
    if order is not None and conflict.keys == (order.key,):
        sides = _two_orders(conflict, rows, order.key, words)
        what = of(words.place(row) if sheet == SHEET_PARTS else "", field_words(sheet, order.key))
    elif sheet == SHEET_INSTRUMENTS and len(conflict.row_ids) > 1:
        # 兩種樂器改成同一個名稱：各寫它原本叫什麼
        sides = [
            words.value(sheet, conflict.their_row((sheet, row_id)) or {}, ("name_zh",)),
            words.value(sheet, rows[sheet].get(conflict.row_ids[1], {}), ("name_zh",)),
        ]
        what = phrase("elsewhere.whose_name", name=row.get(conflict.keys[0], "").strip())
    elif conflict.is_shared:
        sides = [_shared_value(conflict, side, words) for side in zip(*(sides_of_item(conflict, rows).values() or [("", "")]))]
        what = words.cell_name(sheet, row, conflict.keys[0])
    elif conflict.keys:
        sides = [words.value(sheet, side or {}, conflict.keys) for side in (mine, theirs)]
        what = words.cell_name(sheet, row, conflict.keys[0])
        if conflict.keys == REGISTER and mine and theirs and mine["md5"] and theirs["md5"]:
            sides = [phrase("elsewhere.my_score"), phrase("elsewhere.their_score")]
    else:
        sides = [
            _what_is_left(conflict, side, other, base, rows, words.locale)
            for side, other in ((rows, conflict.theirs), (conflict.theirs, rows))
        ]
        notes = _what_follows(conflict, rows, base)
        what = phrase("elsewhere.whole_piece") if sheet == SHEET_PIECES else words.which(sheet, row)
    (here_at, _), (there_at, changed_by) = (_latest(conflict, side) for side in (rows, conflict.theirs))
    if changed_by == device and not conflict.is_asked_again:  # 那一列最後是這台寫的，之後才有人直接在 Drive 換掉譜：沒有記是誰、什麼時候
        there_at = changed_by = ""
    title, who = words.title_of(sheet, row), _who(conflict, changed_by, device)
    clash = {_SHEET: Clash.SHEET, _OTHER_COMPUTER: Clash.COMPUTERS}.get(who, Clash.SOMEWHERE)
    return ToChoose(
        item_key(sheet, conflict.row_ids, conflict.keys, theirs_at), item_key(sheet, row_id, conflict.keys), words.piece_of(sheet, row),
        title, what, (
            Option(
                phrase("elsewhere.keep"), phrase("elsewhere.here"), here_at, sides[0], notes[0],
                told=phrase("elsewhere.said.kept", title=title), is_in_use=True,
            ),
            Option(phrase("elsewhere.use"), who, there_at, sides[1], notes[1], told=phrase("elsewhere.said.used", title=title)),
        ), conflict, clash if conflict.keys else Clash.NONE,
    )


# 聲部名稱怎麼寫看這幾張
_WORDING = (SHEET_INSTRUMENTS, SHEET_SECTIONS, SHEET_CLUB_SETTINGS)
_SHEET, _OTHER_COMPUTER = phrase("elsewhere.on_sheet"), phrase("elsewhere.other_computer")


def _shared_value(conflict: Conflict, values: Sequence[str], words: CatalogWords) -> Words:
    """曲目單的一項，一邊的指揮（獨奏）是什麼；那一邊分成兩項、每個樂章不同的都寫"""
    key, = conflict.keys
    listed = [words.value(conflict.sheet, {key: value}, conflict.keys) for value in dict.fromkeys(values)]
    return listed[0] if len(listed) == 1 else names_listed(listed, limit=0)


def _latest(conflict: Conflict, rows: Rows) -> Tuple[str, str]:
    """有關的那幾列最後是什麼時候、在哪裡改的；不知道的是空字串，刪掉的那一邊沒有記是誰刪的"""
    if not conflict.is_shared and conflict.row_ids[0] not in rows.get(conflict.sheet, {}):
        return "", ""
    found_rows = [row for sheet, row_id in conflict.places if (row := rows.get(sheet, {}).get(row_id)) is not None]
    if conflict.is_shared:  # 還沒有寫的樂章是那一項之後才加的
        found_rows = [row for row in found_rows if row[conflict.keys[0]]] or found_rows
    return max(((row.get(STAMPS[0], ""), row.get(STAMPS[1], "")) for row in found_rows), default=("", ""))


def _who(conflict: Conflict, changed_by: str, device: str) -> Phrase:
    """在哪裡改的；記的是整列最後一次，那一列還有別的格也變了時，說不準這一格是不是在試算表上改的。譜沒有記是誰換的，可能是人直接在 Drive
    換的"""
    is_there = conflict.their_row((conflict.sheet, conflict.row_ids[0])) is not None
    if not changed_by and is_there and (conflict.sheet == SHEET_PARTS or not conflict.keys):
        return phrase("elsewhere.somewhere")
    if changed_by == CHANGED_ON_SHEET:
        return phrase("elsewhere.somewhere") if conflict.is_mixed else _SHEET
    return phrase("elsewhere.here") if changed_by and changed_by == device else _OTHER_COMPUTER


def _two_orders(conflict: Conflict, rows: Rows, key: str, words: CatalogWords) -> List[Words]:
    """兩邊的先後，各寫成一排名稱，只寫有差的那一段"""
    sheet = conflict.sheet
    sides = [
        (side, sorted((row_id for row_id in conflict.row_ids if row_id in side), key=lambda row_id: sort_order_key(side[row_id][key])))
        for side in (rows[sheet], conflict.theirs.get(sheet, {}))
    ]
    return orders_apart(*([(row_id, words.short_name(sheet, side[row_id])) for row_id in order] for side, order in sides))


def _what_is_left(conflict: Conflict, side: Rows, other: Rows, base: Rows, here: Rows, locale: str) -> Words:
    """一邊刪掉了整首（整個版本、整個聲部）、另一邊改過：這一邊是刪掉了，還是還在、改了什麼

    Args:
        conflict: 哪一處
        side: 這一邊的
        other: 另一邊的；也有的那一列不是這一邊新增的
        base: 上次同步時的樣子
        here: 這台電腦的：聲部怎麼寫照這裡的樂器對照與社團設定，Google 上的那一份只有改到的那幾列
        locale: 譜庫目錄的欄位語言
    """
    if conflict.row_ids[0] not in side.get(conflict.sheet, {}):
        return phrase("elsewhere.is_deleted")
    rows = {sheet: dict((here if sheet in _WORDING else side).get(sheet, {})) for sheet in CORE_SHEETS}
    changes = []
    for sheet, row_id in conflict.places:
        old, now = base[sheet].get(row_id), rows[sheet].get(row_id)
        if now is None or old == now or old is None and row_id in other.get(sheet, {}):
            continue
        keys = [key for key in typed_keys(sheet) if old is not None and old[key] != now[key]]
        if old is None:
            changes.append(RowChange(sheet, row_id, None, now))
        elif keys:
            changes.append(RowChange(sheet, row_id, {key: old[key] for key in keys}, {key: now[key] for key in keys}))
    if not changes or conflict.row_ids[0] not in base[conflict.sheet]:  # 選過又復原的，上次同步時的樣子已經換過
        return phrase("elsewhere.is_kept")
    items = taken_items(Step(Spot(Area.ELSEWHERE), tuple(changes)), rows, locale)
    listed = tuple(
        phrase("elsewhere.changed_to", field=item.what, after=item.after) if item.after is not None else
        item.what if isinstance(item.what, Phrase) else phrase("elsewhere.text", text=item.what) for item in items[:NAMED]
    )
    return phrase("elsewhere.kept_with" if len(items) <= NAMED else "elsewhere.kept_with_more", changes=listed)


def _what_follows(conflict: Conflict, rows: Rows, base: Rows) -> Tuple[Tuple[Phrase, ...], Tuple[Phrase, ...]]:
    """一邊刪掉了、另一邊改過時，選了這台電腦的、別處的各會怎樣；照選了之後真的多了、少了哪幾列寫"""
    first = conflict.sheet, conflict.row_ids[0]
    after = answered(conflict, True, rows, base).rows
    if first[1] in rows[first[0]]:
        return (phrase("elsewhere.whole.stays"),), (_with(_only_in(rows, after, first), "elsewhere.whole.goes"),)
    there = {sheet: {**found} for sheet, found in rows.items()}
    for sheet, row_id in conflict.places:
        if (row := conflict.their_row((sheet, row_id))) is not None:
            there[sheet].setdefault(row_id, row)
    return (
        (_with(_only_in(there, rows, first), "elsewhere.whole.goes_there"),),
        (_with(_only_in(after, rows, first), "elsewhere.whole.comes"),),
    )


def _only_in(rows: Rows, others: Rows, first: Place) -> Tuple[Phrase, ...]:
    """只有 rows 有的列裡有幾個什麼；first 是在說的那一列，只算跟著它的"""
    found = [(sheet, row_id) for sheet in rows for row_id in rows[sheet].keys() - others[sheet].keys()]
    found.sort(key=lambda each: each != first)
    return _counted([(sheet, rows[sheet][row_id]) for sheet, row_id in found], skips_first=found[:1] == [first])


def _counted(rows: Sequence[Tuple[str, Row]], skips_first: bool = False) -> Tuple[Phrase, ...]:
    """這幾列裡有幾個什麼，只算人看得到的；沒有的不寫，只有一個版本的不寫版本

    Args:
        rows: 每一列（工作表，列）
        skips_first: 第一列就是在說的那一個，只算跟著它的；它的譜照算
    """
    counts: Dict[str, int] = {}
    for sheet, row in rows[1:] if skips_first else rows:
        unit = _COUNTED.get(sheet)
        if unit is not None and not (sheet == SHEET_PARTS and is_true(row.get("is_score", ""))):
            counts[unit] = counts.get(unit, 0) + 1
    counts["scores"] = sum(sheet == SHEET_PARTS and has_score(row) for sheet, row in rows)
    units = ("editions", "movements", "voices", "scores", "performances")
    return tuple(
        phrase(f"elsewhere.count.{unit}", count=counts[unit]) for unit in units if counts.get(unit, 0) > (unit == "editions")
    )


# 算有幾個什麼時看哪幾張工作表
_COUNTED = {sheet: UNITS[sheet] for sheet in (SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES)}


def _with(items: Sequence[Phrase], key: str) -> Phrase:
    """「這台電腦的也拿掉，連同 2 個聲部、3 份譜」；沒有東西跟著時只寫前半"""
    return phrase(f"{key}.with", items=tuple(items)) if items else phrase(key)


def _wiped(conflict: Conflict, rows: Rows, base: Rows, words: CatalogWords) -> ToChoose:
    """整張工作表換過、一次少掉很多列的"""
    sheet, unit = conflict.sheet, UNITS.get(conflict.sheet, "rows")
    lost = [(row_id, rows[sheet][row_id]) for row_id in conflict.row_ids if row_id in rows[sheet]]
    titles = {words.piece_of(sheet, row) or row_id: words.title_of(sheet, row) for row_id, row in lost}  # 一首少了幾個聲部只寫一次
    names = names_listed(list(titles.values()), more="elsewhere.names_first")
    return ToChoose(
        item_key(sheet, conflict.row_ids, "wiped"), item_key(sheet, "wiped"), "", phrase("elsewhere.wiped"),
        phrase(f"elsewhere.wiped.{unit}", count=len(conflict.row_ids)), (
            Option(
                phrase("elsewhere.wiped.put_back"), value=phrase("elsewhere.wiped.put_back.about"),
                told=phrase("elsewhere.said.sent_again"),
            ),
            _follow(conflict, rows, base),
        ), conflict, why=phrase("elsewhere.wiped.why", names=names),
    )


def _follow(conflict: Conflict, rows: Rows, base: Rows) -> Option:
    """照 Google 的：這台電腦的真的會少掉多少，連同屬於它們的；少了曲目的只寫幾首、幾份譜"""
    left = answered(conflict, True, rows, base).rows
    gone = [(sheet, rows[sheet][row_id]) for sheet in rows for row_id in rows[sheet].keys() - left[sheet].keys()]
    pieces, items = sum(sheet == SHEET_PIECES for sheet, _row in gone), _counted(gone)
    if pieces:
        items = (phrase("elsewhere.some_pieces", count=pieces), *(each for each in items if each.key == "elsewhere.count.scores"))
    return Option(
        phrase("elsewhere.wiped.follow"), value=phrase("elsewhere.wiped.goes", items=items) if items else phrase("elsewhere.whole.goes"),
        notes=(phrase("elsewhere.wiped.leaves_nothing"),) if pieces and not left[SHEET_PIECES] else (),
        told=phrase("elsewhere.said.followed"),
    )


# --- 給人看的頁上判斷不了的 ---


def _record(spot: PageSpot) -> str:
    """頁上的一列是哪一筆：演出與外借寫哪一天"""
    return written_day(spot.record) if spot.page in (SHEET_PERFORMANCES_PAGE, SHEET_LOANS_PAGE) else spot.record


def _undecided(change: UndecidedChange, rows: Rows, words: CatalogWords) -> ToChoose:
    """給人看的頁上判斷不了的一處"""
    spot, title = change.spot, change.spot.title or phrase("elsewhere.untitled")
    record = _record(spot)
    options = tuple(_page_option(change, number, title, rows, words) for number in range(len(change.choices)))
    clash = {UndecidedKind.BOTH_CHANGED: Clash.SHEET, UndecidedKind.ROWS_DIFFER: Clash.ROWS}.get(change.kind, Clash.NONE)
    is_missing = change.kind is UndecidedKind.MISSING
    return ToChoose(
        item_key(spot.page, spot.title, spot.record, spot.key, change.kind.value, change.basis, change.comparison),
        item_key(_place(spot), change.kind.value), spot.piece_id, title,
        " ".join(text for text in (record, spot.column) if text), options, change, clash,
        phrase("elsewhere.row_deleted", page=spot.page) if is_missing else change.reason,
        _in_library(change) if change.kind is UndecidedKind.ROWS_DIFFER and not any(each.is_in_use for each in options) else None,
    )


def _place(spot: PageSpot) -> Tuple[str, ...]:
    """認得出是頁上的同一處，曲目改了名稱也認得；人新增、還沒登記的列編號是暫時的，照填的曲名認"""
    return spot.cell if spot.piece_id else (spot.page, spot.title, spot.record, spot.key)


def _in_library(change: UndecidedChange) -> Words:
    """幾列填得不同的那一格，譜庫現在是什麼；寫在比較的最前面，沒有選擇對到它"""
    return _shown(change, change.comparison.rows[0][1][0])


def _shown(change: UndecidedChange, text: str) -> Words:
    """頁上的一個值；日期跟別處同一種寫法，空的寫空白"""
    return (written_day(text) if change.spot.key == "date" else text) or BLANK


def _page_option(change: UndecidedChange, number: int, title: Words, rows: Rows, words: CatalogWords) -> Option:
    """判斷不了的一處的一個選擇"""
    choice, comparison = change.choices[number], change.comparison
    settled = phrase("elsewhere.said.settled", title=title)
    if change.kind in (UndecidedKind.BOTH_CHANGED, UndecidedKind.ROWS_DIFFER) and len(comparison.rows) == 1:
        # 原本的寫在最前面，沒有選擇對到它；其他的跟選擇一樣多、先後也一樣
        texts, skipped = comparison.rows[0][1], len(comparison.heads) - len(change.choices)
        text = texts[skipped + number]
        is_both = change.kind is UndecidedKind.BOTH_CHANGED  # 最後一個選擇是譜庫的
        return Option(
            phrase("elsewhere.pick"), comparison.heads[skipped + number], value=_shown(change, text), told=settled,
            is_in_use=number == len(change.choices) - 1 if is_both else bool(skipped) and text == texts[0],
        )
    if removal_of(change, number) is not None:
        value, notes, told = _removal(change.spot, title, rows, words)
        return Option(choice.text, value=value, notes=notes, told=told)
    if choice.puts_back:
        return Option(choice.text, value=phrase("elsewhere.put_back_row"), told=phrase("elsewhere.said.put_back_row", title=title))
    return Option(phrase("elsewhere.pick"), value=choice.text, notes=choice.note, fields=choice.fields, told=settled)


def _removal(spot: PageSpot, title: Words, rows: Rows, words: CatalogWords) -> Tuple[Words, Tuple[Phrase, ...], Words]:
    """從譜庫移除頁上的一列（core/score_edits.py 的 remove_row）：會拿掉什麼，另外要知道的，做好之後說什麼"""
    drive = phrase("elsewhere.remove.drive")
    if spot.page == SHEET_PARTS_PAGE:
        part = rows[SHEET_PARTS][spot.row_id]
        told = phrase("elsewhere.said.removed_voice", title=title, name=words.name(SHEET_PARTS, part))
        if has_score(part):
            return phrase("elsewhere.remove.voice"), (drive,), told
        return phrase("elsewhere.remove.voice_only"), (), told
    if spot.page == SHEET_PERFORMANCES_PAGE:
        name = words.name(SHEET_PERFORMANCES, rows[SHEET_PERFORMANCES][spot.row_id])
        return phrase("elsewhere.remove.performance"), (), phrase("elsewhere.said.removed_performance", title=title, name=name)
    if spot.page == SHEET_INSTRUMENTS_PAGE:
        return phrase("elsewhere.remove.instrument"), (), phrase("elsewhere.said.removed", title=title)
    if spot.page == SHEET_LOANS_PAGE:
        name = words.name(SHEET_LOANS, rows[SHEET_LOANS][spot.row_id])
        return phrase("elsewhere.remove.loan"), (), phrase("elsewhere.said.removed_loan", title=title, name=name)
    edition = rows[SHEET_EDITIONS].get(spot.row_id)
    piece_id = edition["piece_id"] if edition else spot.row_id
    others = [row for row in rows[SHEET_EDITIONS].values() if row["piece_id"] == piece_id and row["id"] != spot.row_id]
    if edition is None or not others:
        doomed = belongings({sheet: list(found.values()) for sheet, found in rows.items()}, piece_id)
        performed = len(doomed.pop(SHEET_PERFORMANCES, ()))  # 演出是紀錄，留著
        items = _counted([(sheet, rows[sheet][row_id]) for sheet, ids in doomed.items() for row_id in ids])
        notes = (
            *((phrase("elsewhere.remove.piece_performances_stay", count=performed),) if performed else ()),
            *_loans_stay(rows, doomed[SHEET_EDITIONS]),
            *((drive,) if any(has_score(rows[SHEET_PARTS][row_id]) for row_id in doomed[SHEET_PARTS]) else ()),
        )
        return _with(items, "elsewhere.remove.piece"), notes, phrase("elsewhere.said.removed", title=title)
    parts = [row for row in rows[SHEET_PARTS].values() if row["edition_id"] == spot.row_id]
    performed = sum(row["edition_id"] == spot.row_id for row in rows[SHEET_PERFORMANCES].values())
    notes = (
        *((phrase("elsewhere.remove.performances_stay", count=performed),) if performed else ()),
        *_loans_stay(rows, (spot.row_id,)),
        *((drive,) if any(has_score(row) for row in parts) else ()),
    )
    name = words.name(SHEET_EDITIONS, edition)
    told = phrase("elsewhere.said.removed_edition", title=title, name=name or phrase("elsewhere.an_edition"))
    return _with(_counted([(SHEET_PARTS, row) for row in parts]), "elsewhere.remove.edition"), notes, told


def _loans_stay(rows: Rows, editions: Collection[str]) -> Tuple[Phrase, ...]:
    """移除這幾個版本時，借出過的紀錄留著；沒有借出過的不寫"""
    lent = sum(row["edition_id"] in editions for row in rows[SHEET_LOANS].values())
    return (phrase("elsewhere.remove.loans_stay", count=lent),) if lent else ()


def _is_there(change: UndecidedChange, rows: Rows) -> bool:
    """試算表上少了的那一列，譜庫裡還有；已經在這台電腦刪掉的不必再問"""
    if change.kind not in (UndecidedKind.MISSING, UndecidedKind.EMPTIED):
        return True
    sheets = {
        SHEET_OVERVIEW: (SHEET_EDITIONS, SHEET_PIECES), SHEET_PARTS_PAGE: (SHEET_PARTS,), SHEET_PERFORMANCES_PAGE: (SHEET_PERFORMANCES,),
        SHEET_INSTRUMENTS_PAGE: (SHEET_INSTRUMENTS, SHEET_SECTIONS),
        SHEET_LOANS_PAGE: (SHEET_LOANS,),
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
    record = _record(spot)
    where = (spot.page, spot.title, spot.record, spot.key)
    return Unread(
        item_key(*where, cell.typed), item_key(_place(spot)), spot.piece_id, spot.title, of(record, spot.column), cell.typed, cell.kept,
        cell.hint, cell,
    )


def _unread_settings(state: CatalogState, words: CatalogWords) -> Iterator[Unread]:
    """社團設定裡看不懂的：聲部名稱的語言。檔名格式不能用的在設定的「寫法」說為什麼"""
    row = state.rows[SHEET_CLUB_SETTINGS].get(CLUB_SETTING_VOICE_LANGUAGE)
    typed = row[CLUB_SETTING_VALUE].strip() if row else ""
    if typed and not language_in(typed):
        yield Unread(
            item_key(CLUB_SETTING_VOICE_LANGUAGE, typed), item_key(CLUB_SETTING_VOICE_LANGUAGE), "", phrase("elsewhere.no_piece"),
            words.name(SHEET_CLUB_SETTINGS, row), typed,
            words.language_name, t("elsewhere.hint.language"), CLUB_SETTING_VOICE_LANGUAGE,
        )


def _discarded(cell: DiscardedCell) -> Unread:
    """那一筆已經不在譜庫、沒有地方收的一格"""
    spot, key = cell.spot, item_key("gone", cell.spot.cell, cell.typed)
    return Unread(key, key, "", spot.title, of(spot.record, spot.column), cell.typed, "", "", None)
