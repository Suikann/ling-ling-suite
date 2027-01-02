# -*- coding: utf-8 -*-
"""
改演出的規則：開一場、改名稱日期場地、排曲目單、指揮與獨奏、這場人數、刪掉一場

一場演出是場次工作表的一列；它演的每一首（或一個樂章）是演出紀錄的一列，以 concert_id 指到它，先後寫在 program_order。
這場人數工作表只有跟樂譜不同的。每一列原本的日期與場地是還沒有場次時寫的，有了場次就看場次的（core/catalog_performances.py 的 dated）。

每個規則看著 SheetEdits 裡現在的內容放進改動，寫進這台電腦與收進試算表的共用一份（docs/architecture/catalog-core.md）。
同一套連著演的樂章是一項（core/program.py），指揮與獨奏一項各一個：每一列都寫。換了先後而連起來時只補空白的，兩邊寫的不同就還是兩項：
拖一首經過中間時暫時連起來，不能把另一項寫的蓋掉。

使用範例：
    concert_id = add_concert(edits, "夏季公演 臺北場", "2027-07-17", "中山堂")
    add_to_program(edits, concert_id, [Pick("p1"), Pick("p2", "m4")])
"""
import hashlib
import itertools
from typing import Collection, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from core.catalog_constants import (
    ITEM_COLUMNS, PERFORMANCE_STATUS_LABELS, SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS,
    SHEET_PERFORMANCES, SHEET_PIECES, PerformanceStatus,
)
from core.catalog_display import text_key
from core.catalog_edits import SheetEdits
from core.catalog_headers import in_language
from core.catalog_models import (
    Concert, ConcertHeadcount, Edition, Movement, Part, Performance, Piece, edition_played, sort_order_key,
)
from core.catalog_rows import models_where, numbered_models, read_models
from core.catalog_voices import asked_headcount, headcount_cells
from core.models import Headcount
from core.on_huaxia import OnHuaXia
from core.program import Played, items_of, moved_order
from core.stage_headcounts import chosen_headcounts
from core.typed_date import day_of
from core.voice_edits import NotThere

# 由日期與場地算出來的編號（is_placed）最多認到第幾個：前面的後來改了日期才會往後算，平常是第一個
_TRIES = 10


class Pick(NamedTuple):
    """排進曲目單的一首：曲目、樂章（整首為空字串）、版本（使用中的為空字串）的編號；從別場複製的連同指揮與獨奏"""
    piece_id: str
    movement_id: str = ""
    edition_id: str = ""
    conductor: str = ""
    soloist: str = ""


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
        concerts: 可能的每一場
    """

    def __init__(self, concerts: Sequence[Concert]):
        """
        Args:
            concerts: 可能的每一場
        """
        super().__init__(", ".join(each.name for each in concerts))
        self.concerts = tuple(concerts)


def find_concert(edits: SheetEdits, name: str, date: str, venue: str, besides: str = "") -> str:
    """試算表上寫的是哪一場（編號）；一場都對不上時為空字串

    沒寫的欄不比；日期沒寫、有寫名稱時照名稱找。名稱與日期都沒寫的只是還沒填，在 is_unfilled 的那一場。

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
    concerts = [each for each in read_models(edits.tables.get(SHEET_CONCERTS, []), SHEET_CONCERTS, Concert) if each.id != besides]
    if not (day or name.strip()):
        return next((each.id for each in concerts if is_unfilled(each) and text_key(each.venue) == place), "")
    found = [each for each in concerts if when_and_where(each.date, "")[0] == day or not day]
    exact = [
        each for each in found if when_and_where(each.date, each.venue) == (day, place) and text_key(each.name) == text_key(name)
    ]
    if exact:
        return exact[0].id
    close = [
        each for each in found
        if (not place or text_key(each.venue) == place) and (not name.strip() or text_key(each.name) == text_key(name))
    ]
    if len(close) > 1:
        raise SeveralConcerts(close)
    return close[0].id if close else ""


def add_typed_concert(edits: SheetEdits, name: str, date: str, venue: str, performances: Sequence[Performance] = ()) -> str:
    """試算表上寫的那一場還沒有，新開一場，回傳編號；名稱與日期都沒寫的是 is_unfilled 的那一場

    Args:
        edits: 這次改動
        name: 演出名稱
        date: 日期
        venue: 場地
        performances: 移過來的那幾列；原本標了已取消的寫進備註
    """
    known = {"name": name.strip(), "date": date.strip(), "venue": venue.strip(), "notes": _cancelled_note(edits, performances)}
    if name.strip() or date.strip():
        return edits.add(SHEET_CONCERTS, known)
    used = {each.id for each in read_models(edits.tables.get(SHEET_CONCERTS, []), SHEET_CONCERTS, Concert)}
    return edits.add(SHEET_CONCERTS, {"id": placed_id(("", text_key(venue)), used), **known})


def is_unfilled(concert: Concert) -> bool:
    """只是還沒填的列放在一起，不是同一場演出：沒有名稱也沒有日期，編號是照沒有日期算出來的

    人開的、後來才清空日期的不是：先清掉再打新的日期，那一場的每一首還在一起。
    """
    return not (concert.name.strip() or concert.date.strip()) and is_placed(concert)


def is_placed(concert: Concert) -> bool:
    """這一場是由日期與場地算出編號的（placed_id），不是人開的；之後日期或場地改過的算不出來"""
    place = when_and_where(concert.date, concert.venue)
    return concert.id in {_made_id(*place, *again) for again in itertools.islice(_tries(), _TRIES)}


# --- 曲目單 ---

def add_to_program(edits: SheetEdits, concert_id: str, picks: Sequence[Pick]) -> Tuple[str, ...]:
    """把從譜庫挑的加在最後；接著同一套的樂章時，指揮與獨奏跟著那一項

    Args:
        edits: 這次改動
        concert_id: 哪一場
        picks: 挑了哪幾首、哪幾個樂章，依要演的先後；沒寫版本、或那個版本已經不在的用現在使用中的

    Returns:
        每一個 picks 新增的那一列（演出紀錄的編號）；曲目或樂章已經從譜庫刪掉的不加，是空字串

    Raises:
        NotThere: 這一場已經不在
    """
    _concert_at(edits, concert_id)
    picks = [Pick(*each) for each in picks]
    wanted = {each.piece_id for each in picks}
    pieces = {each.id: each for _row, each in models_where(edits.tables[SHEET_PIECES], SHEET_PIECES, Piece, "id", wanted)}
    movements = {
        (each.piece_id, each.id)
        for _row, each in models_where(edits.tables[SHEET_MOVEMENTS], SHEET_MOVEMENTS, Movement, "piece_id", wanted)
    }
    editions = models_where(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition, "piece_id", wanted)
    order = [each.id for _row, each in _program(edits, concert_id)]
    added = []
    for piece_id, movement_id, edition_id, conductor, soloist in picks:
        if piece_id not in pieces or movement_id and (piece_id, movement_id) not in movements:
            added.append("")
            continue
        edition = edition_played(edition_id, pieces[piece_id], [each for _row, each in editions if each.piece_id == piece_id])
        added.append(edits.add(SHEET_PERFORMANCES, {
            "concert_id": concert_id, "piece_id": piece_id, "movement_id": movement_id, "edition_id": edition.id if edition else "",
            "status": PerformanceStatus.PLANNED.value, "conductor": conductor.strip(), "soloist": soloist.strip(),
        }))
    edits.show_changes()
    _put_order(edits, concert_id, [*order, *filter(None, added)])
    _share_credits(edits, concert_id)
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
    _share_credits(edits, concert_id)


def settle_program(edits: SheetEdits, concert_id: str, moved: Collection[str], later: Collection[str] = ()) -> None:
    """人在試算表上改過一場的節目序或加了曲目之後，排成一個先後：序一樣的，往前移的與新增的在前，往後移的在後；沒寫的在最後

    1 到 5 的第 1 首改成 3，要排在原本的第 3 首後面，才會是第 3 首。

    Args:
        edits: 這次改動
        concert_id: 哪一場
        moved: 改過的與新增的那幾列
        later: 其中節目序改大了的
    """
    def place(performance: Performance) -> Tuple[object, ...]:
        """排在哪裡"""
        aside = 0 if performance.id not in moved else 1 if performance.id in later else -1
        return (*sort_order_key(performance.program_order), aside)
    order = sorted(_program(edits, concert_id), key=lambda pair: place(pair[1]))
    _put_order(edits, concert_id, [each.id for _row, each in order])
    _share_credits(edits, concert_id)


def put_among(edits: SheetEdits, concert_id: str, listed: Sequence[str], new: Collection[str]) -> None:
    """從別處帶進一場的幾列，放回原本的先後：接在原本排在它前面、現在也在的那一列後面；前面的都不在時放在後面那一列的前面。這裡後來排的
    照舊，不會夾在中間

    Args:
        edits: 這次改動；帶進來的已經看得到
        concert_id: 哪一場
        listed: 原本的曲目單，依先後，不在這裡的也列
        new: 剛帶進來的那幾列
    """
    program = [each.id for _row, each in _program(edits, concert_id)]
    order = [each for each in program if each not in new]
    for place, row_id in enumerate(listed):
        if row_id not in new or row_id not in program:
            continue
        above = next((order.index(each) + 1 for each in reversed(listed[:place]) if each in order), None)
        below = next((order.index(each) for each in listed[place + 1:] if each in order), len(order))
        order.insert(below if above is None else above, row_id)
    _put_order(edits, concert_id, order)
    _share_credits(edits, concert_id)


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
        _share_credits(edits, concert_id)  # 拿掉中間的一首，前後可能連成一項


def set_credits(edits: SheetEdits, performance_id: str, **values: str) -> None:
    """改指揮（conductor）或獨奏（soloist）；一項一個，同一套連著演的樂章一起改

    Raises:
        NotThere: 這一列已經不在
    """
    _row, asked = _performance_at(edits, performance_id)
    items = _items(edits, _program(edits, asked.concert_id))
    for row, performance in next(item for item in items if any(each.id == performance_id for _row, each in item)):
        for column, value in values.items():
            if getattr(performance, column) != value.strip():
                edits.set(SHEET_PERFORMANCES, row, column, value.strip())
    edits.show_changes()
    _share_credits(edits, asked.concert_id)  # 改成跟旁邊那一項同一位，就連成一項


def items_together(edits: SheetEdits) -> Dict[str, Tuple[str, ...]]:
    """每一場的每一筆演出紀錄跟哪幾列合成一項：編號 → 那一項的每一列，依先後"""
    programs: Dict[str, _Rows] = {}
    for pair in numbered_models(edits.tables.get(SHEET_PERFORMANCES, []), SHEET_PERFORMANCES, Performance):
        programs.setdefault(pair[1].concert_id, []).append(pair)
    found = {}
    for program in programs.values():
        for item in _items(edits, _in_order(program)):
            ids = tuple(each.id for _row, each in item)
            found.update(dict.fromkeys(ids, ids))
    return found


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
    parts = models_where(edits.tables[SHEET_PARTS], SHEET_PARTS, Part, "id", (part_id,))
    if not parts:
        raise NotThere(part_id)
    there = _stage_rows(edits, performance_id)
    chosen = chosen_headcounts(each for _row, each in there.values()).get(performance_id, {})
    if headcount in (None, Headcount(), asked_headcount(parts[0][1])):
        chosen.pop(part_id, None)
    else:
        chosen[part_id] = headcount
    _put_stage_rows(edits, performance_id, there, chosen)


def put_stage_headcounts(edits: SheetEdits, performance_id: str, chosen: Mapping[str, Headcount]) -> None:
    """一首在一場的這場人數整份換成 chosen（分譜的編號 → 幾個人，每一個都有寫）；不在裡面的沿用樂譜的"""
    _put_stage_rows(edits, performance_id, _stage_rows(edits, performance_id), chosen)


def _stage_rows(edits: SheetEdits, performance_id: str) -> Dict[str, Tuple[int, ConcertHeadcount]]:
    """一首在一場的這場人數：分譜的編號 → 列號與那一列"""
    return {each.part_id: (row, each) for row, each in models_where(
        edits.tables.get(SHEET_CONCERT_HEADCOUNTS, []), SHEET_CONCERT_HEADCOUNTS, ConcertHeadcount, "performance_id", (performance_id,),
    )}


def _put_stage_rows(
    edits: SheetEdits, performance_id: str, there: Mapping[str, Tuple[int, ConcertHeadcount]], chosen: Mapping[str, Headcount],
) -> None:
    """put_stage_headcounts 的內裡；there 是 _stage_rows"""
    # 回到沿用的留著那一列、人數空白：編號是算出來的，刪了再加會是同一列，復原時分不清先後
    for part_id, count in {**dict.fromkeys(there, Headcount()), **chosen}.items():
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


# --- 原有的演出紀錄併成場次 ---

def place_in_concerts(edits: SheetEdits) -> None:
    """還沒有場次的演出紀錄，日期與場地都一樣的併成一場，名稱留空；一列都不少，原本寫的日期與場地留在那一列

    同一天、同一個場地已經有一場時放進那一場。新的一場的編號由日期與場地算出來，所以中斷了重做、兩台電腦各做一次都是同一場。
    場次沒有狀態，原本標了已取消的寫進它的備註，不會看起來像演過。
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
        if concert.date.strip() or is_unfilled(concert):
            known.setdefault(when_and_where(concert.date, concert.venue), concert.id)
    used = {concert.id for concert in concerts}
    placed: Dict[Tuple[str, str], List[Tuple[int, Performance]]] = {}
    for pair in unplaced:
        placed.setdefault(when_and_where(pair[1].performance_date, pair[1].venue), []).append(pair)
    for place, listed in placed.items():
        if place not in known:
            first, day = listed[0][1], day_of(listed[0][1].performance_date)
            known[place] = edits.add(SHEET_CONCERTS, {
                "id": placed_id(place, used), "date": day.isoformat() if day else first.performance_date.strip(),
                "venue": first.venue.strip(), "notes": _cancelled_note(edits, [each for _row, each in listed]),
            })
            used.add(known[place])
        for row, _performance in listed:
            edits.set(SHEET_PERFORMANCES, row, "concert_id", known[place])


def _cancelled_note(edits: SheetEdits, performances: Sequence[Performance]) -> str:
    """原本標了已取消的，場次的備註寫什麼：「已取消」，只有幾首的寫「已取消：望春風」；都沒有時為空字串"""
    cancelled = [each for each in performances if each.status.strip() == PerformanceStatus.CANCELLED.value]
    if not cancelled:
        return ""
    words = in_language(PERFORMANCE_STATUS_LABELS[PerformanceStatus.CANCELLED], edits.locale)
    if len(cancelled) == len(performances):
        return words
    titles = {each.id: each.title.strip() for each in read_models(edits.tables[SHEET_PIECES], SHEET_PIECES, Piece)}
    names = dict.fromkeys(filter(None, (titles.get(each.piece_id, each.piece_title.strip()) for each in cancelled)))
    return in_language(("：", ": "), edits.locale).join((words, in_language(("、", ", "), edits.locale).join(names))) if names else words


def placed_id(place: Tuple[str, str], used: Collection[str]) -> str:
    """由日期與場地（when_and_where）算出來的編號；已經有別場在用時再算一個"""
    return next(each for each in (_made_id(*place, *again) for again in _tries()) if each not in used)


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
    found = models_where(edits.tables.get(SHEET_CONCERTS, []), SHEET_CONCERTS, Concert, "id", (concert_id,))
    if not found:
        raise NotThere(concert_id)
    return found[0]


def _performance_at(edits: SheetEdits, performance_id: str) -> Tuple[int, Performance]:
    """演出紀錄的一列與它的列號

    Raises:
        NotThere: 已經不在
    """
    found = models_where(edits.tables.get(SHEET_PERFORMANCES, []), SHEET_PERFORMANCES, Performance, "id", (performance_id,))
    if not found:
        raise NotThere(performance_id)
    return found[0]


def _program(edits: SheetEdits, concert_id: str) -> _Rows:
    """一場的曲目單，依先後"""
    return _in_order(models_where(
        edits.tables.get(SHEET_PERFORMANCES, []), SHEET_PERFORMANCES, Performance, "concert_id", (concert_id,),
    ))


def _in_order(program: _Rows) -> _Rows:
    """照節目序排"""
    return sorted(program, key=lambda pair: sort_order_key(pair[1].program_order))


def _items(edits: SheetEdits, program: _Rows) -> List[_Rows]:
    """曲目單的一項一項；跟檢視（core/concert_view.py）一樣，版本沒寫或已經不在的看使用中的"""
    suites = {each.piece_id for _row, each in program if each.movement_id}
    pieces = {each.id: each for _row, each in models_where(edits.tables[SHEET_PIECES], SHEET_PIECES, Piece, "id", suites)}
    editions = [each for _row, each in models_where(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition, "piece_id", suites)]
    pairs = iter(program)
    return [[next(pairs) for _each in item] for item in items_of([as_played(each, pieces, editions) for _row, each in program])]


def as_played(performance: Performance, pieces: Mapping[str, Piece], editions: Sequence[Edition]) -> Played:
    """演出紀錄的一列，只比對是不是同一項（items_of）用的

    Args:
        performance: 哪一列
        pieces: 曲目的編號 → 那一首
        editions: 這幾首的每一個版本
    """
    piece = pieces.get(performance.piece_id)
    edition = edition_played(performance.edition_id, piece, [each for each in editions if each.piece_id == piece.id]) if piece else None
    return Played(
        performance.piece_id, edition.id if edition else performance.edition_id, performance.movement_id, "",
        conductor=performance.conductor.strip(), soloist=performance.soloist.strip(),
    )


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


def _share_credits(edits: SheetEdits, concert_id: str) -> None:
    """一項的指揮與獨奏每一列都寫：只補空白的，寫了不同的本來就不是一項"""
    for item in _items(edits, _program(edits, concert_id)):
        for column in ITEM_COLUMNS:
            value = next((text for text in (getattr(each, column).strip() for _row, each in item) if text), "")
            for row, performance in item:
                if value and not getattr(performance, column).strip():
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
        raise OnHuaXia(list(dict.fromkeys(each.name.strip() or each.date.strip() for each in names)), is_program=True)
    gone = {each.id for _row, each in found}
    for row, _performance in found:
        edits.delete(SHEET_PERFORMANCES, row)
    for row, count in numbered_models(edits.tables.get(SHEET_CONCERT_HEADCOUNTS, []), SHEET_CONCERT_HEADCOUNTS, ConcertHeadcount):
        if count.performance_id in gone:
            edits.delete(SHEET_CONCERT_HEADCOUNTS, row)
