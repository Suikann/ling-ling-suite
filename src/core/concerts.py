# -*- coding: utf-8 -*-
"""
改演出的規則：開一場、改名稱日期場地、排曲目單、指揮與獨奏、這場人數、刪掉一場

一場演出是場次工作表的一列；它演的每一首（或一個樂章）是演出紀錄的一列，以 concert_id 指到它，先後寫在 program_order。
這場人數工作表只有跟樂譜不同的。每一列原本的日期與場地是還沒有場次時寫的，有了場次就看場次的（core/catalog_performances.py 的 dated）。

每個規則看著 SheetEdits 裡現在的內容放進改動，寫進這台電腦與收進試算表的共用一份（docs/architecture/catalog-core.md）。
同一套連著演的樂章是一項（core/program.py），指揮與獨奏一項各一個：每一列都寫，換了先後而連成一項時跟著原本就在那裡的。

使用範例：
    concert_id = add_concert(edits, "夏季公演 臺北場", "2027-07-17", "中山堂")
    add_to_program(edits, concert_id, [("p1", ""), ("p2", "m4")])
"""
import hashlib
from typing import Collection, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from core.catalog_constants import (
    SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES,
    PerformanceStatus,
)
from core.catalog_display import text_key
from core.catalog_edits import SheetEdits
from core.catalog_models import Concert, ConcertHeadcount, Edition, Movement, Part, Performance, Piece, sort_order_key
from core.catalog_register import active_edition
from core.catalog_rows import numbered_models, read_models
from core.catalog_voices import headcount_cells, part_headcount
from core.models import Headcount
from core.on_huaxia import OnHuaXia
from core.program import Played, items_of, moved_order
from core.typed_date import day_of
from core.voice_edits import NotThere

# 從譜庫挑的一首：曲目與樂章的編號；整首的樂章為空字串
Pick = Tuple[str, str]


# --- 一場 ---

def add_concert(edits: SheetEdits, name: str = "", date: str = "", venue: str = "") -> str:
    """開一場，回傳場次的編號；名稱可以先空著

    Args:
        edits: 這次改動
        name: 演出名稱
        date: 日期，「年-月-日」
        venue: 場地
    """
    return edits.add(SHEET_CONCERTS, {"name": name.strip(), "date": date.strip(), "venue": venue.strip()})


def set_concert(edits: SheetEdits, concert_id: str, **values: str) -> None:
    """改一場的名稱（name）、日期（date，「年-月-日」）或場地（venue）

    Raises:
        NotThere: 這一場已經不在
    """
    row, _concert = _concert_at(edits, concert_id)
    for column, value in values.items():
        edits.set(SHEET_CONCERTS, row, column, value.strip())


def remove_concert(edits: SheetEdits, concert_id: str) -> None:
    """刪掉一場，連同曲目單與這場人數

    Raises:
        NotThere: 這一場已經不在
        OnHuaXia: 有一首的譜還在華夏上，要先收回
    """
    row, _concert = _concert_at(edits, concert_id)
    _delete_performances(edits, _program(edits, concert_id))
    edits.delete(SHEET_CONCERTS, row)


class SeveralConcerts(Exception):
    """分不出是哪一場

    Attributes:
        names: 可能的每一場叫什麼，沒有取名的是空字串
    """

    def __init__(self, names: Sequence[str]):
        """
        Args:
            names: 可能的每一場叫什麼
        """
        super().__init__(", ".join(names))
        self.names = tuple(names)


def find_concert(edits: SheetEdits, name: str, date: str, venue: str, besides: str = "") -> str:
    """試算表上寫的是哪一場（編號）；一場都對不上時為空字串

    沒寫的欄不比；日期沒寫、有寫名稱時照名稱找，三欄都沒寫的是那一場沒有日期、場地也沒寫的。

    Args:
        edits: 這次改動
        name: 演出名稱
        date: 日期
        venue: 場地
        besides: 不算這一場

    Raises:
        SeveralConcerts: 對得上兩場以上，都不是每一欄剛好一樣
    """
    day, place = when_and_where(date, venue)
    found = [concert for concert in read_models(edits.tables.get(SHEET_CONCERTS, []), SHEET_CONCERTS, Concert)
             if concert.id != besides and (when_and_where(concert.date, "")[0] == day or not day and name.strip())]
    exact = [
        each for each in found if when_and_where(each.date, each.venue) == (day, place) and text_key(each.name) == text_key(name)
    ]
    if exact or not (day or name.strip()):
        return exact[0].id if exact else ""
    close = [
        each for each in found
        if (not place or text_key(each.venue) == place) and (not name.strip() or text_key(each.name) == text_key(name))
    ]
    if len(close) > 1:
        raise SeveralConcerts([each.name.strip() for each in close])
    return close[0].id if close else ""


# --- 曲目單 ---

def add_to_program(edits: SheetEdits, concert_id: str, picks: Sequence[Pick]) -> Tuple[str, ...]:
    """把從譜庫挑的加在最後，用現在使用中的版本；接著同一套的樂章時，指揮與獨奏跟著那一項

    Args:
        edits: 這次改動
        concert_id: 哪一場
        picks: 挑了哪幾首、哪幾個樂章，依要演的先後

    Returns:
        新增的每一列（演出紀錄的編號）

    Raises:
        NotThere: 這一場、曲目或樂章已經不在
    """
    _concert_at(edits, concert_id)
    pieces = {each.id: each for each in read_models(edits.tables[SHEET_PIECES], SHEET_PIECES, Piece)}
    movements = {(each.piece_id, each.id) for each in read_models(edits.tables[SHEET_MOVEMENTS], SHEET_MOVEMENTS, Movement)}
    editions = read_models(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)
    order = [each.id for _row, each in _program(edits, concert_id)]
    added = []
    for piece_id, movement_id in picks:
        if piece_id not in pieces or movement_id and (piece_id, movement_id) not in movements:
            raise NotThere(piece_id)
        edition = active_edition(pieces[piece_id], [each for each in editions if each.piece_id == piece_id])
        added.append(edits.add(SHEET_PERFORMANCES, {
            "concert_id": concert_id, "piece_id": piece_id, "movement_id": movement_id, "edition_id": edition.id if edition else "",
            "status": PerformanceStatus.PLANNED.value,
        }))
    edits.show_changes()
    _put_order(edits, concert_id, [*order, *added])
    _share_credits(edits, concert_id, order)
    return tuple(added)


def move_in_program(edits: SheetEdits, performance_ids: Sequence[str], follows: str) -> None:
    """把一整項（它的每一列）或單一樂章移到 follows 那一列後面；最前面為空字串

    Raises:
        NotThere: 要移的或要接著的已經不在，或不在同一場
    """
    concert_id = _performance_at(edits, performance_ids[0])[1].concert_id
    order = [each.id for _row, each in _program(edits, concert_id)]
    if not {*performance_ids, *filter(None, (follows,))} <= set(order):
        raise NotThere(follows)
    _put_order(edits, concert_id, moved_order(order, performance_ids, follows))
    _share_credits(edits, concert_id, [each for each in order if each not in performance_ids])


def settle_program(edits: SheetEdits, concert_id: str, moved: Collection[str]) -> None:
    """人在試算表上改過一場的節目序或加了曲目之後，排成一個先後：序一樣的，改過的在前；沒寫的在最後

    Args:
        edits: 這次改動
        concert_id: 哪一場
        moved: 改過的與新增的那幾列；連成一項時指揮與獨奏跟著原本就在那裡的
    """
    program = _program(edits, concert_id)
    order = sorted(program, key=lambda pair: (*sort_order_key(pair[1].program_order), pair[1].id not in moved))
    _put_order(edits, concert_id, [each.id for _row, each in order])
    _share_credits(edits, concert_id, [each.id for _row, each in program if each.id not in moved])


def remove_from_program(edits: SheetEdits, performance_ids: Sequence[str]) -> None:
    """從這場拿掉幾列，連同它們的這場人數；譜庫的曲目不動

    Raises:
        NotThere: 已經不在
        OnHuaXia: 譜還在華夏上，要先收回
    """
    found = [_performance_at(edits, each) for each in performance_ids]
    _delete_performances(edits, found)
    edits.show_changes()
    for concert_id in dict.fromkeys(each.concert_id for _row, each in found):
        _share_credits(edits, concert_id, ())  # 拿掉中間的一首，前後可能連成一項


def set_credits(edits: SheetEdits, performance_id: str, **values: str) -> None:
    """改指揮（conductor）或獨奏（soloist）；一項一個，同一套連著演的樂章一起改

    Raises:
        NotThere: 這一列已經不在
    """
    item = item_with(edits, performance_id)
    for row, performance in item:
        for column, value in values.items():
            if getattr(performance, column) != value.strip():
                edits.set(SHEET_PERFORMANCES, row, column, value.strip())


def item_with(edits: SheetEdits, performance_id: str) -> List[Tuple[int, Performance]]:
    """跟這一列合成一項的每一列（連同列號），依先後

    Raises:
        NotThere: 這一列已經不在
    """
    _row, performance = _performance_at(edits, performance_id)
    return next(
        item for item in _items(_program(edits, performance.concert_id)) if any(each.id == performance_id for _row, each in item)
    )


# --- 這場人數 ---

def set_stage_headcount(edits: SheetEdits, performance_id: str, part_id: str, headcount: Optional[Headcount]) -> None:
    """改一個聲部這場幾個人，不影響別場與譜庫

    Args:
        edits: 這次改動
        performance_id: 哪一場的哪一首
        part_id: 哪個聲部
        headcount: 幾個人，Headcount(0) 是這場不用；None、空的或跟樂譜要求的一樣時回到沿用樂譜的

    Raises:
        NotThere: 這一列或聲部已經不在
    """
    _performance_at(edits, performance_id)
    part = next((each for each in read_models(edits.tables[SHEET_PARTS], SHEET_PARTS, Part) if each.id == part_id), None)
    if part is None:
        raise NotThere(part_id)
    others = {each: count for each, count in _stage_headcounts(edits, performance_id).items() if each != part_id}
    is_same = headcount in (None, Headcount(), part_headcount(part))
    put_stage_headcounts(edits, performance_id, others if is_same else {**others, part_id: headcount})


def put_stage_headcounts(edits: SheetEdits, performance_id: str, chosen: Mapping[str, Headcount]) -> None:
    """一首在一場的這場人數整份換成 chosen（分譜的編號 → 幾個人）；不在裡面的沿用樂譜的"""
    there = {
        each.part_id: (row, each) for row, each in numbered_models(
            edits.tables.get(SHEET_CONCERT_HEADCOUNTS, []), SHEET_CONCERT_HEADCOUNTS, ConcertHeadcount,
        ) if each.performance_id == performance_id
    }
    for part_id, (row, _each) in there.items():
        if part_id not in chosen:
            edits.delete(SHEET_CONCERT_HEADCOUNTS, row)
    for part_id, count in chosen.items():
        if part_id not in there:
            # 編號由哪一首、哪個聲部算出來：兩台電腦同時設同一個聲部時是同一列，才看得出改到同一格
            edits.add(SHEET_CONCERT_HEADCOUNTS, {
                "id": _made_id(performance_id, part_id), "performance_id": performance_id, "part_id": part_id, **headcount_cells(count),
            })
            continue
        row, each = there[part_id]
        for column, value in headcount_cells(count).items():
            if getattr(each, column) != value:
                edits.set(SHEET_CONCERT_HEADCOUNTS, row, column, value)


def _stage_headcounts(edits: SheetEdits, performance_id: str) -> Dict[str, Headcount]:
    """一首在一場的這場人數：分譜的編號 → 幾個人"""
    return {
        each.part_id: part_headcount(each)
        for each in read_models(edits.tables.get(SHEET_CONCERT_HEADCOUNTS, []), SHEET_CONCERT_HEADCOUNTS, ConcertHeadcount)
        if each.performance_id == performance_id
    }


# --- 原有的演出紀錄併成場次 ---

def place_in_concerts(edits: SheetEdits) -> None:
    """還沒有場次的演出紀錄，日期與場地都一樣的併成一場，名稱留空；一列都不少，原本寫的日期與場地留在那一列

    同一天、同一個場地已經有一場時放進那一場。新的一場的編號由日期與場地算出來，所以中斷了重做、兩台電腦各做一次都是同一場。
    """
    unplaced = [
        (row, each) for row, each in numbered_models(edits.tables.get(SHEET_PERFORMANCES, []), SHEET_PERFORMANCES, Performance)
        if not each.concert_id.strip()
    ]
    if not unplaced:
        return
    concerts = read_models(edits.tables.get(SHEET_CONCERTS, []), SHEET_CONCERTS, Concert)
    known: Dict[Tuple[str, str], str] = {}
    for concert in concerts:
        known.setdefault(when_and_where(concert.date, concert.venue), concert.id)
    used = {concert.id for concert in concerts}
    for row, performance in unplaced:
        place = when_and_where(performance.performance_date, performance.venue)
        if place not in known:
            made = next(each for each in (_made_id(*place, *again) for again in _tries()) if each not in used)
            used.add(made)
            day = day_of(performance.performance_date)
            known[place] = edits.add(SHEET_CONCERTS, {
                "id": made, "date": day.isoformat() if day else performance.performance_date.strip(), "venue": performance.venue.strip(),
            })
        edits.set(SHEET_PERFORMANCES, row, "concert_id", known[place])


def when_and_where(date: str, venue: str) -> Tuple[str, str]:
    """比對是不是同一場：同一天的寫法不同（2026/12/11、2026-12-11）也算同一天，場地不看前後空白與大小寫"""
    day = day_of(date)
    return day.isoformat() if day else text_key(date), text_key(venue)


def _tries() -> Iterable[Tuple[str, ...]]:
    """算出來的編號已經有別場在用（那一場後來改了日期）時，加什麼再算一次"""
    yield ()
    number = 1
    while True:
        yield (str(number),)
        number += 1


def _made_id(*words: str) -> str:
    """由內容算出來的編號，跟泠靈抽的一樣是 16 碼十六進位"""
    return hashlib.md5("\n".join(words).encode("utf-8")).hexdigest()[:16]


# --- 找到要改的 ---

_Rows = List[Tuple[int, Performance]]


def _concert_at(edits: SheetEdits, concert_id: str) -> Tuple[int, Concert]:
    """一場與它的列號

    Raises:
        NotThere: 已經不在
    """
    found = numbered_models(edits.tables.get(SHEET_CONCERTS, []), SHEET_CONCERTS, Concert)
    concert = next((pair for pair in found if pair[1].id == concert_id), None)
    if concert is None:
        raise NotThere(concert_id)
    return concert


def _performance_at(edits: SheetEdits, performance_id: str) -> Tuple[int, Performance]:
    """演出紀錄的一列與它的列號

    Raises:
        NotThere: 已經不在
    """
    found = numbered_models(edits.tables.get(SHEET_PERFORMANCES, []), SHEET_PERFORMANCES, Performance)
    performance = next((pair for pair in found if pair[1].id == performance_id), None)
    if performance is None:
        raise NotThere(performance_id)
    return performance


def _program(edits: SheetEdits, concert_id: str) -> _Rows:
    """一場的曲目單，依先後"""
    found = numbered_models(edits.tables.get(SHEET_PERFORMANCES, []), SHEET_PERFORMANCES, Performance)
    return sorted((pair for pair in found if pair[1].concert_id == concert_id), key=lambda pair: sort_order_key(pair[1].program_order))


def _items(program: _Rows) -> List[_Rows]:
    """曲目單的一項一項"""
    pairs = iter(program)
    items = items_of([Played(each.piece_id, each.edition_id, each.movement_id, "") for _row, each in program])
    return [[next(pairs) for _each in item] for item in items]


def _put_order(edits: SheetEdits, concert_id: str, order: Sequence[str]) -> None:
    """把一場的曲目單排成這個先後；原本的數字排得出來就不重寫"""
    program = {each.id: (row, each) for row, each in _program(edits, concert_id)}
    numbers = [program[each][1].program_order.strip() for each in order]
    for place, number in enumerate(numbers):
        if not number and place and numbers[place - 1].isdigit() and not any(numbers[place:]):
            numbers[place] = str(int(numbers[place - 1]) + 1)  # 加在最後的接著編，不必全部重寫
    if not all(number.isdigit() for number in numbers) or any(int(a) >= int(b) for a, b in zip(numbers, numbers[1:])):
        numbers = [str(number) for number in range(1, len(order) + 1)]
    for performance_id, number in zip(order, numbers):
        row, performance = program[performance_id]
        if performance.program_order != number:
            edits.set(SHEET_PERFORMANCES, row, "program_order", number)
    edits.show_changes()


def _share_credits(edits: SheetEdits, concert_id: str, stayed: Sequence[str]) -> None:
    """一項的指揮與獨奏寫成同一個：先看原本就在那裡的（stayed），它們沒寫才用移過來的"""
    for item in _items(_program(edits, concert_id)):
        first = sorted(item, key=lambda pair: pair[1].id not in stayed)
        for column in ("conductor", "soloist"):
            value = next((text for text in (getattr(each, column).strip() for _row, each in first) if text), "")
            for row, performance in item:
                if getattr(performance, column).strip() != value:
                    edits.set(SHEET_PERFORMANCES, row, column, value)


def _delete_performances(edits: SheetEdits, found: _Rows) -> None:
    """刪掉幾列演出紀錄，連同它們的這場人數

    Raises:
        OnHuaXia: 譜還在華夏上，要先收回
    """
    kept = [each for _row, each in found if each.huaxia_piece_id.strip()]
    if kept:
        concerts = {each.id: each for each in read_models(edits.tables.get(SHEET_CONCERTS, []), SHEET_CONCERTS, Concert)}
        names = (concerts.get(each.concert_id, Concert(date=each.performance_date)) for each in kept)
        raise OnHuaXia(list(dict.fromkeys(each.name.strip() or each.date.strip() for each in names)))
    gone = {each.id for _row, each in found}
    for row, _performance in found:
        edits.delete(SHEET_PERFORMANCES, row)
    for row, count in numbered_models(edits.tables.get(SHEET_CONCERT_HEADCOUNTS, []), SHEET_CONCERT_HEADCOUNTS, ConcertHeadcount):
        if count.performance_id in gone:
            edits.delete(SHEET_CONCERT_HEADCOUNTS, row)
