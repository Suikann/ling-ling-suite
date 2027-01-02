# -*- coding: utf-8 -*-
"""
換掉與刪掉的，留 30 天：記下什麼、哪些還看得到、怎麼拿回來

人改的與別台電腦改的都記，30 天從這台電腦看到它不見的那天算。記的是那一次改動（core/catalog_steps.py 的 Step），拿回來就是把
它改回去，跟復原同一套規則，所以回到原本的樂章、聲部與順序，之後別的改動留著。重做的跟做的時候一樣記，30 天重新算；復原的只記以前就換掉、
刪掉過的（拿回來又復原），復原掉的匯入不算刪掉。

記著的不一定還不見：復原、換回來之後又在譜庫裡的不列出來（thrown_entries），再重做就又看得到。主人不在的也不列，例如聲部刪掉
之後整首也刪了，要先把那一首拿回來。拿回來時主人不在、沒放回去的那幾列等主人回來（core/catalog_left_out.py）。

使用範例：
    thrown = with_new(thrown, step, before, after, now, new_id)
    entries = thrown_entries(thrown, after, state.locale)
    rows, skipped = brought_back(found_thrown(thrown, after, entries[0].mark), after)
"""
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Callable, Collection, Dict, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_conflicts import Place
from core.catalog_constants import (
    GONE_TITLES, REGISTER, SHEET_CONCERTS, SHEET_EDITIONS, SHEET_LOANS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_cuts import combined_labels
from core.catalog_gone_titles import rows_thrown, with_gone_titles
from core.catalog_left_out import THINGS, left_out_of, reachable
from core.catalog_models import Concert, is_true
from core.catalog_owners import owners_of
from core.catalog_rows import Row, Rows, as_model
from core.catalog_scores import score_place
from core.catalog_steps import RowChange, Spot, Step
from core.catalog_thrown import Thrown
from core.catalog_undo import Reverted, reverted, step_between, steps_removing
from core.concerts import is_placed
from core.instrument_book import VoiceWords
from core.movement_names import movement_numeral, movement_title
from core.score_rows import without_scores

# _same 裡，不是一份譜、是整列的
_WHOLE = "whole"


class OldScore(NamedTuple):
    """一份譜的內容，與在哪個 Drive 檔裡找得到：換掉、刪掉了的，或要讀出來寫出去、發出去的（CatalogCore.supplied）"""
    md5: str
    file_id: str


@dataclass(frozen=True)
class ThrownEntry:
    """「刪掉和換掉的」的一列

    Attributes:
        mark: 拿回來時用的編號
        at: 什麼時候不見的
        sheet: 是什麼：曲目、版本、樂章、分譜（一個聲部或它的一份譜）、場次（一場演出）或外借紀錄
        name: 叫什麼：曲名、版本的名稱、樂章、聲部或演出名稱；總譜、沒有名稱的版本與還沒取名的演出是空字串，合併譜有好幾份時是
            分得出哪一份的字，外借的是借給誰
        title: 在哪一首，是樂章的寫到那個樂章；曲目自己的是空字串；演出的是存著的日期
        piece_id: 哪一首；演出的、曲目已經不在的外借是空字串
        movement_id: 哪個樂章；整首的是空字串
        part_id: 哪個聲部；不是聲部的是空字串
        is_score: 只是一份譜，聲部還在
        is_replaced: 那個聲部現在有別的譜，要先看過再換回來
        was_replaced: 那時是換成別的，不是刪掉
        scores: 連同哪幾份譜；只有一份譜的是那一份
        is_combined: 是還沒切的合併譜；切好了、從樂器表拿掉的也是
        edition: 聲部在哪個版本；那一首只有一個版本、那個版本沒有名稱時是空字串
        concert_id: 哪一場；不是演出的是空字串
        loan_id: 哪一筆外借紀錄；不是外借的是空字串
    """
    mark: str
    at: datetime
    sheet: str
    name: str
    title: str
    piece_id: str
    movement_id: str = ""
    part_id: str = ""
    is_score: bool = False
    is_replaced: bool = False
    was_replaced: bool = False
    scores: Tuple[OldScore, ...] = ()
    is_combined: bool = False
    edition: str = ""
    concert_id: str = ""
    loan_id: str = ""

    @property
    def is_only_score(self) -> bool:
        """就是一份譜：內容沒有了就沒有東西可以拿回來。聲部的譜沒有了，聲部還是拿得回來"""
        return self.is_score or self.is_combined


# --- 記下 ---

def thrown_steps(step: Step, before: Rows, after: Rows) -> List[Tuple[Place, Step]]:
    """這一次改動換掉、刪掉了哪幾件：（是哪一列，要記的那一步）

    刪掉整首時只有那一首，不是每個聲部一件；兩個聲部對調、搬到別處的譜還在譜庫裡，不算。要記的那一步連同跟著刪掉改的（演出記著的
    曲名）；同時還換了別的聲部的，例如收下切好的譜，只記刪掉的那幾列，拿回合併譜時切出來的才不會跟著不見。

    Args:
        step: 改了什麼
        before: 改之前的內容
        after: 改之後的內容
    """
    gone = {(change.sheet, change.row_id): change.before for change in step.changes if change.after is None}

    def top(place: Place) -> Place:
        """跟著哪一列一起刪掉的；上面沒有刪掉的時是它自己"""
        owner = next((owner for owner in owners_of(place[0], gone[place]) if owner in gone), None)
        return top(owner) if owner else place
    tops: Dict[Place, Set[Place]] = {}
    for place in gone:
        tops.setdefault(top(place), set()).add(place)
    elsewhere = _combined_elsewhere(step, before, after)
    things = {
        place: found for place, found in tops.items()
        if place[0] in THINGS and place not in elsewhere and not _is_emptied(place, step)
    }
    scores = _lost_scores(step, before, after)
    found = [((SHEET_PARTS, change.row_id), Step(step.spot, (change,))) for change in scores]
    is_only_deleting = not any(
        change.sheet == SHEET_PARTS and change.after is not None and change.before != change.after for change in step.changes
    )
    if len(things) == 1 and is_only_deleting:
        return [(next(iter(things)), _along(step))]
    return [*zip(things, steps_removing(before, things.values())), *found]


def _along(step: Step) -> Step:
    """一步裡只留刪掉的與跟著刪掉改的：指到刪掉那一列的（使用中的版本、演出用的版本）、演出與外借記下的曲名，與記下當時排在哪裡的

    一次做好幾件、復原又重做的是同一步，裡面另外新增、改的不是跟著刪掉的，拿回來時不能跟著改回去。
    """
    gone = {change.row_id for change in step.changes if change.after is None}

    def kept(change: RowChange) -> Optional[RowChange]:
        """這一列留下哪幾欄；都不是跟著刪掉改的時為 None"""
        if change.after is None or change.before == change.after:
            return change
        titles = GONE_TITLES.get(change.sheet, ())
        keys = [key for key, value in (change.before or {}).items() if value in gone or key in titles]
        if not keys:
            return None
        return change._replace(before={key: change.before[key] for key in keys}, after={key: change.after[key] for key in keys})
    return replace(step, changes=tuple(change for change in map(kept, step.changes) if change is not None))


def _combined_elsewhere(step: Step, before: Rows, after: Rows) -> Set[Place]:
    """還沒切的合併譜移到別首的：原本的那一列刪掉了，同一份在這次新放的一列上"""
    gone = {
        change.row_id: change.before["md5"] for change in step.changes
        if change.sheet == SHEET_PARTS and change.after is None and is_true(change.before["is_combined"])
    }
    if not gone:
        return set()
    placed = {
        row["md5"] for row_id, row in after[SHEET_PARTS].items() if is_true(row["is_combined"]) and row_id not in before[SHEET_PARTS]
    }
    return {(SHEET_PARTS, row_id) for row_id, md5 in gone.items() if md5 and md5 in placed}


def _is_emptied(place: Place, step: Step) -> bool:
    """唯一的樂章改回整首：樂章那一列不在了，樂器表與譜都還在，沒有刪掉什麼"""
    return place[0] == SHEET_MOVEMENTS and any(
        change.sheet == SHEET_PARTS and change.before is not None and change.after is not None
        and change.before.get("movement_id") == place[1] != change.after.get("movement_id") for change in step.changes
    )


def _lost_scores(step: Step, before: Rows, after: Rows) -> List[RowChange]:
    """聲部還在、譜不在譜庫裡了的，登記的三欄改了什麼"""
    # 前後一樣的沒有改，只是記下當時排在哪裡
    changed = [
        change.row_id for change in step.changes
        if change.sheet == SHEET_PARTS and change.after is not None and change.before != change.after
    ]
    parts = before[SHEET_PARTS]
    placed = {row["md5"] for row_id, row in after[SHEET_PARTS].items() if parts.get(row_id) is not row and parts.get(row_id) != row}
    found = []
    for row_id in changed:
        old, now = before[SHEET_PARTS].get(row_id), after[SHEET_PARTS][row_id]
        if old is None:
            continue
        is_lost = old["md5"] not in (*placed, "") or not old["md5"] and old["drive_file_id"] and not (now["md5"] or now["drive_file_id"])
        if is_lost:
            found.append(RowChange(SHEET_PARTS, row_id, *({key: side[key] for key in REGISTER} for side in (old, now))))
    return found


def gone_between(before: Rows, after: Rows) -> Step:
    """從 Google 讀到的跟原本的差在哪裡，不連同新增的列：第一次讀進整個譜庫時有幾千列，都不必看"""
    kept = {
        sheet: rows if rows is before[sheet] else {row_id: row for row_id, row in rows.items() if row_id in before[sheet]}
        for sheet, rows in after.items()
    }
    return step_between(before, kept, Spot())


def with_new(
    thrown: Sequence[Thrown], step: Step, before: Rows, after: Rows, now: datetime, new_mark: Callable[[], str],
    only: Optional[Collection[Tuple[str, str, str]]] = None,
) -> Tuple[Thrown, ...]:
    """加上這一次改動換掉、刪掉的；同一件以前也記過的只留新的

    Args:
        thrown: 原本記著的
        step: 這一次改了什麼
        before: 改之前的內容
        after: 改之後的內容
        now: 現在幾點，帶時區
        new_mark: 抽一個編號
        only: 只記這幾件（once_thrown）；省略時都記
    """
    found = tuple(
        Thrown(new_mark(), now.isoformat(timespec="seconds"), *place, each) for place, each in thrown_steps(step, before, after)
    )
    found = tuple(each for each in found if only is None or _same(each) in only)
    if not found:
        return tuple(thrown)
    old = {_same(each): each for each in thrown}
    found = tuple(
        replace(each, step=replace(each.step, changes=(*each.step.changes, *left_out_of(old[_same(each)], thrown, before))))
        if each.score is None and _same(each) in old else each for each in found
    )
    again = {_same(each) for each in found}
    return (*(each for each in thrown if _same(each) not in again), *found)


def once_thrown(thrown: Sequence[Thrown], steps: Sequence[Step]) -> Set[Tuple[str, str, str]]:
    """以前換掉、刪掉過的是哪幾件：拿回來之後又復原，它就又不見了，要重新記；復原掉的匯入、放上的譜以前沒有不見過，不記

    Args:
        thrown: 記著的
        steps: 做過、還沒復原的每一步：記著的可能滿 30 天拿掉了，那一步還在
    """
    found = {_same(each) for each in thrown}
    for change in (change for step in steps for change in step.changes if change.before is not None):
        if change.after is None:
            found.add((change.sheet, change.row_id, _WHOLE))
        elif change.before.get("md5") and change.before["md5"] != change.after.get("md5"):
            found.add((change.sheet, change.row_id, change.before["md5"]))
    return found


def _same(thrown: Thrown) -> Tuple[str, str, str]:
    """是不是同一件：同一列，換掉的譜還要是同一個內容"""
    return thrown.sheet, thrown.row_id, thrown.score["md5"] if thrown.score is not None else _WHOLE


def with_returned_empty(
    thrown: Sequence[Thrown], before: Rows, after: Rows, now: datetime, new_mark: Callable[[], str], is_here: Callable[[str], bool],
) -> Tuple[Thrown, ...]:
    """別台拿回來的聲部是缺譜的（那一台沒有內容，Drive 上也清掉了），這台電腦卻還有：記成那個聲部刪掉的一份譜，才拿得回來

    Args:
        thrown: 原本記著的
        before: 合之前的內容
        after: 合好的內容
        now: 現在幾點，帶時區
        new_mark: 抽一個編號
        is_here: 這份內容（MD5）在不在這台電腦上
    """
    empty = {
        row_id: row for row_id, row in after[SHEET_PARTS].items()
        if row_id not in before[SHEET_PARTS] and not (row["md5"] or row["drive_file_id"])
    }
    lost = {
        change.row_id: change.before for each in thrown if empty and each.score is None for change in each.step.changes
        if change.sheet == SHEET_PARTS and change.after is None and change.row_id in empty
    }
    return (*thrown, *(
        Thrown(new_mark(), now.isoformat(timespec="seconds"), SHEET_PARTS, row_id, Step(Spot(), (
            RowChange(SHEET_PARTS, row_id, *({key: side[key] for key in REGISTER} for side in (old, empty[row_id]))),
        ))) for row_id, old in lost.items() if old["md5"] and is_here(old["md5"])
    ))


# --- 列出來 ---

def thrown_entries(thrown: Sequence[Thrown], rows: Rows, locale: str) -> Tuple[ThrownEntry, ...]:
    """還拿得回來的，新的在前；又在譜庫裡的、主人不在的不列。滿 30 天的已經不記著了（core/catalog_expiry.py）

    Args:
        thrown: 記著的
        rows: 現在的內容
        locale: 譜庫目錄的欄位語言
    """
    several = {piece_id for piece_id, count in Counter(row["piece_id"] for row in rows[SHEET_EDITIONS].values()).items() if count > 1}
    loans = {each.row_id: each.change.before for each in thrown if each.sheet == SHEET_LOANS}
    # 刪掉外借之後那個版本、那一首才刪掉的：從一起記著的找出叫什麼
    loans = with_gone_titles({**rows, SHEET_LOANS: loans}, rows_thrown(thrown), locale)[SHEET_LOANS] if loans else {}
    entries = [_entry(each, rows, locale, several, loans) for each in reversed(reachable(thrown, rows))]  # 同一秒的也是後記的在前
    return tuple(sorted(_told_apart([entry for entry in entries if entry], rows), key=lambda entry: entry.at, reverse=True))


def found_thrown(thrown: Sequence[Thrown], rows: Rows, mark: str) -> Optional[Thrown]:
    """thrown_entries 列出來的那一件，連同等著它的那幾列；滿 30 天、已經沒有時為 None"""
    return next((each for each in reachable(thrown, rows) if each.mark == mark), None)


def _told_apart(entries: Sequence[ThrownEntry], rows: Rows) -> List[ThrownEntry]:
    """合併譜的名稱由匯入時的檔名換成分得出是哪一份的字；同一處只有一份時不必寫

    Args:
        entries: 要列的；合併譜的 name 是檔名
        rows: 現在的內容
    """
    names: Dict[Tuple[str, str], Dict[str, str]] = {}  # 曲目與樂章 → 哪一件 → 檔名
    for entry in entries:
        if entry.is_combined:
            names.setdefault((entry.piece_id, entry.movement_id), {})[entry.mark] = entry.name
    labels: Dict[str, str] = {}
    for (piece_id, _movement_id), found in names.items():
        labels.update(zip(found, combined_labels(rows[SHEET_PIECES][piece_id]["title"].strip(), list(found.values()))))
    return [replace(entry, name=labels[entry.mark]) if entry.is_combined else entry for entry in entries]


def _edition_label(rows: Rows, edition_id: str, several: Collection[str]) -> str:
    """一個聲部在哪個版本，那一首有好幾個版本時（several）才寫：同名的聲部才分得出來"""
    edition = rows[SHEET_EDITIONS][edition_id]
    return (edition["edition_label"].strip() or edition["publisher"].strip()) if edition["piece_id"] in several else ""


def _entry(
    thrown: Thrown, rows: Rows, locale: str, several: Collection[str], loans: Mapping[str, Row],
) -> Optional[ThrownEntry]:
    """一件列出來的樣子；不列的是 None。several 是有好幾個版本的曲目，loans 是刪掉的外借，版本也刪掉了的寫著叫什麼"""
    now, change = rows[thrown.sheet].get(thrown.row_id), thrown.change
    if thrown.score is not None:
        score = thrown.score
        key = "md5" if score["md5"] else "drive_file_id"  # 不知道內容是什麼的，看是不是同一個檔
        if now is None or score[key] == now[key]:
            return None
        place = score_place(rows, locale, thrown.row_id)
        return ThrownEntry(
            thrown.mark, thrown.date, SHEET_PARTS, place.voice, place.title, place.piece_id, place.movement_id, thrown.row_id,
            True, bool(now["md5"] or now["drive_file_id"]), any(change.after.values()), (OldScore(score["md5"], score["drive_file_id"]),),
            edition=_edition_label(rows, now["edition_id"], several),
        ) if place.piece_id else None
    row = change.before
    if now is not None and not _is_made_again(thrown, now, rows):
        return None
    if any(row_id not in rows[sheet] for sheet, row_id in owners_of(thrown.sheet, row)):
        return None
    scores = tuple(
        OldScore(each.before["md5"], each.before["drive_file_id"]) for each in thrown.step.changes
        if each.sheet == SHEET_PARTS and each.after is None and (each.before["md5"] or each.before["drive_file_id"])
    )
    if thrown.sheet == SHEET_CONCERTS:
        return ThrownEntry(thrown.mark, thrown.date, SHEET_CONCERTS, row["name"].strip(), row["date"].strip(), "", concert_id=thrown.row_id)
    if thrown.sheet == SHEET_LOANS:
        row, is_there = loans[thrown.row_id], row["edition_id"] in rows[SHEET_EDITIONS]
        piece = rows[SHEET_PIECES].get(rows[SHEET_EDITIONS][row["edition_id"]]["piece_id"] if is_there else row["piece_id"])
        return ThrownEntry(
            thrown.mark, thrown.date, SHEET_LOANS, row["borrower"].strip(), (piece["title"] if piece else row["piece_title"]).strip(),
            piece["id"] if piece else "", loan_id=thrown.row_id,
            edition=_edition_label(rows, row["edition_id"], several) if is_there else row["edition_title"].strip(),
        )
    piece_id = thrown.row_id if thrown.sheet == SHEET_PIECES else row.get("piece_id") or rows[SHEET_EDITIONS][row["edition_id"]]["piece_id"]
    title = row["title"].strip() if thrown.sheet == SHEET_PIECES else rows[SHEET_PIECES][piece_id]["title"].strip()
    if thrown.sheet == SHEET_PIECES:
        return ThrownEntry(thrown.mark, thrown.date, SHEET_PIECES, title, "", piece_id, scores=scores)
    if thrown.sheet == SHEET_EDITIONS:
        return ThrownEntry(thrown.mark, thrown.date, SHEET_EDITIONS, row["edition_label"].strip(), title, piece_id, scores=scores)
    if thrown.sheet == SHEET_MOVEMENTS:
        name = movement_title("", movement_numeral(row["movement_number"]), row["name"].strip())
        return ThrownEntry(thrown.mark, thrown.date, SHEET_MOVEMENTS, name, title, piece_id, thrown.row_id, scores=scores)
    movement = rows[SHEET_MOVEMENTS].get(row["movement_id"])
    if movement is not None:
        title = movement_title(title, movement_numeral(movement["movement_number"]), movement["name"].strip())
    is_combined = is_true(row["is_combined"])
    name = row["notes"] if is_combined else "" if is_true(row["is_score"]) else VoiceWords(rows, locale).of(row)
    return ThrownEntry(
        thrown.mark, thrown.date, SHEET_PARTS, name, title, piece_id, row["movement_id"], thrown.row_id, scores=scores,
        is_combined=is_combined, edition=_edition_label(rows, row["edition_id"], several),
    )


def _is_made_again(thrown: Thrown, now: Row, rows: Rows) -> bool:
    """刪掉的那一場又有了，不是拿回來的：舊版泠靈加了同一天、同一個場地的一筆，算出來的編號一樣；原本的曲目單一首都不在"""
    program = [change.row_id for change in thrown.step.changes if change.sheet == SHEET_PERFORMANCES and change.after is None]
    return thrown.sheet == SHEET_CONCERTS and bool(program) and is_placed(as_model(now, Concert)) and not any(
        row_id in rows[SHEET_PERFORMANCES] for row_id in program
    )


# --- 拿回來 ---

def brought_back(thrown: Thrown, rows: Rows, lost: Sequence[OldScore] = ()) -> Reverted:
    """拿回來之後的內容，與有幾處之後改過、沒有動

    一份譜放回那個聲部：現在有別的譜時只換內容，登記的檔不動；沒有時連同原本登記的檔，連結才不會變。

    Args:
        thrown: 要拿回來的
        rows: 現在的內容
        lost: 這台電腦與 Drive 都沒有了的譜：那幾個聲部回來時是缺譜，合併譜不回來
    """
    score = thrown.score
    if score is not None:
        part = rows[SHEET_PARTS].get(thrown.row_id)
        if part is None:
            return Reverted(rows, 1)
        used = {each["drive_file_id"] for each in rows[SHEET_PARTS].values()}
        whole = not (part["md5"] or part["drive_file_id"]) and score["drive_file_id"] not in used
        cells = score if whole else {"md5": score["md5"]}
        return Reverted(_with(rows, {thrown.row_id: {**part, **cells}}), 0)
    found, skipped, _stayed = reverted(thrown.step, rows)
    gone = {each.md5 or each.file_id for each in lost}
    emptied = [
        change.row_id for change in thrown.step.changes
        if gone and change.sheet == SHEET_PARTS and change.after is None and change.row_id in found[SHEET_PARTS]
        and (change.before["md5"] or change.before["drive_file_id"]) in gone
    ]
    return Reverted(without_scores(found, emptied), skipped)


def _with(rows: Rows, parts: Mapping[str, Row]) -> Rows:
    """換掉幾列分譜"""
    return {**rows, SHEET_PARTS: {**rows[SHEET_PARTS], **parts}} if parts else rows
