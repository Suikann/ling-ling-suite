# -*- coding: utf-8 -*-
"""
收進演出：既有的列改過的格子，與新增的列登記成演出

頁上一列是一場的一首（或一個樂章），對到兩張工作表：演出名稱、日期、場地是那一場的，在它的哪一列改都是改那一場；指揮與獨奏是
曲目單那一項的，同一套連著演的樂章一起改；其他是那一列自己的。幾列改成不同的由人選。沒有名稱也沒有日期的那一場只是還沒填的列
放在一起，在那裡改日期與名稱只移走改的那一列。

日期怎麼讀在 core/catalog_performances.py，曲名與版本是哪一首、哪個版本在 core/catalog_take_in_titles.py，這場人數怎麼讀在
core/stage_headcounts.py，改的規則跟泠靈裡同一份（core/concerts.py）。

使用範例：
    from core.catalog_take_in_performances import take_performances
    take_performances(turn)
"""
import unicodedata
from dataclasses import dataclass
from typing import Collection, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_CONCERTS, SHEET_PERFORMANCES, PerformanceStatus
from core.catalog_decisions import Choice, Typed, UndecidedKind
from core.catalog_display import movements_named, says_whole
from core.catalog_models import Concert, Performance, sort_order_key
from core.catalog_pages import CatalogContent, LinkedText
from core.catalog_performances import parse_performance_date, parse_performance_status
from core.catalog_rows import numbered_models, read_models
from core.catalog_take_in_report import AddedKind
from core.catalog_take_in_titles import Titles
from core.catalog_take_in_turn import EditedCell, Groups, NewRow, Turn, required_text
from core.concerts import (
    SeveralConcerts, add_concert, add_typed_concert, find_concert, is_unfilled, items_together, place_in_concerts,
    put_stage_headcounts, set_concert, settle_program,
)
from core.locale import phrase, t
from core.stage_headcounts import read_headcounts
from core.typed_date import day_text

# 欄的鍵 → 那一場（場次工作表）的欄
_CONCERT_FIELDS = {"concert": "name", "date": "date", "venue": "venue"}
# 欄的鍵 → 曲目單那一項的欄
_ITEM_FIELDS = {"conductor": "conductor", "soloist": "soloist"}
# 欄的鍵 → 演出紀錄那一列自己的欄
_ROW_FIELDS = {"ensemble": "ensemble", "status": "status", "order": "program_order", "notes": "notes"}
# 曲名與版本要先對到曲目
_TITLE_FIELDS = ("piece", "label")


@dataclass(frozen=True)
class _Placed:
    """一場演出改成哪首曲目的哪個版本，與改了的格子"""
    piece_id: str
    edition_id: str
    edits: Tuple[EditedCell, ...]


def take_performances(turn: Turn) -> None:
    """收進演出；曲目總覽先收，同一次新增的曲目這裡就對得到"""
    place_in_concerts(turn.edits)  # 不是打開譜庫時沒有先整理
    turn.edits.show_changes()
    readers = {
        "piece": required_text, "date": lambda cell: parse_performance_date(cell.text),
        "status": lambda cell: parse_performance_status(cell.text), "order": _order,
    }
    titles, there = Titles(turn), _Before(turn)
    cells = there.still_placed(turn, turn.edited(readers))
    groups = turn.agreed([edit for edit in cells if edit.column.key not in _TITLE_FIELDS], there.owner_of, is_one=True)
    placed = _placed_performances(turn, titles, [edit for edit in cells if edit.column.key in _TITLE_FIELDS])
    touched = _take_plain(turn, there, groups)
    _take_titles(turn, placed)
    _take_movements(turn, groups)
    other_voices = {*placed, *(row_id for row_id, key in groups if key == "movement")}
    _take_headcounts(turn, groups, other_voices)
    registered = _register_performances(turn, titles, turn.added(readers, ("piece",)))
    touched |= {*other_voices, *registered}
    after = _performances(turn)
    later = {row_id for row_id in touched if there.is_later(after[row_id])}
    credited = {owner for owner, key in groups if key in _ITEM_FIELDS}
    for concert_id in dict.fromkeys(after[row_id].concert_id for row_id in (*touched, *credited)):
        settle_program(turn.edits, concert_id, touched, later)
    turn.edits.show_changes()
    turn.ask_about_missing()
    content = CatalogContent(turn.edits.tables, turn.edits.locale)
    for group in (*groups.values(), *([edit] for each in placed.values() for edit in each.edits)):
        turn.accept(group, content, {})
    for performance_id, (row, ignored) in registered.items():
        # 沒填的狀態存成已規劃，不算人填的
        typed = {key for key, cell in row.shown.cells.items() if cell.displayed}
        turn.accept_added(row, performance_id, AddedKind.PERFORMANCE, content, typed - {"piece"}, ignored=ignored)


def _order(cell: LinkedText) -> str:
    """節目序：數字，或沒寫

    Raises:
        ValueError: 不是數字
    """
    text = unicodedata.normalize("NFKC", cell.text).strip()
    if text and not text.isdecimal():
        raise ValueError(f"not a number: {cell.text}")
    return text


def _performances(turn: Turn) -> Dict[str, Performance]:
    """現在的每一筆演出紀錄"""
    return {each.id: each for each in read_models(turn.edits.tables.get(SHEET_PERFORMANCES, []), SHEET_PERFORMANCES, Performance)}


class _Before:
    """收進之前：哪一列屬於哪一場、跟哪幾列合成一項"""

    def __init__(self, turn: Turn):
        """
        Args:
            turn: 這次收進；每一筆演出紀錄都有場次了
        """
        self.performances, self.items = _performances(turn), items_together(turn.edits)
        self.concerts = {each.id: each for each in read_models(turn.edits.tables.get(SHEET_CONCERTS, []), SHEET_CONCERTS, Concert)}

    def is_later(self, performance: Performance) -> bool:
        """在同一場往後移了"""
        before = self.performances.get(performance.id)
        return before is not None and before.concert_id == performance.concert_id and (
            sort_order_key(performance.program_order) > sort_order_key(before.program_order)
        )

    def still_placed(self, turn: Turn, edits: Sequence[EditedCell]) -> List[EditedCell]:
        """場次的那一列已經不在的，重填了日期、名稱或場地的再開一場；沒有重填的不收：那一列接著會跟著拿掉，收了就無聲不見"""
        refilled, kept = {edit.row.id for edit in edits if edit.column.key in _CONCERT_FIELDS}, []
        for edit in edits:
            if edit.row.id in refilled or self.performances[edit.row.id].concert_id in self.concerts:
                kept.append(edit)
            else:
                turn.refuse(edit, t("take_in.no_concert"))
        return kept

    def owner_of(self, edit: EditedCell) -> str:
        """這一格是誰的：那一場、曲目單的那一項（以它的第一列認），或那一列自己"""
        performance = self.performances[edit.row.id]
        concert = self.concerts.get(performance.concert_id)
        if edit.column.key in _CONCERT_FIELDS and concert is not None and not is_unfilled(concert):
            return concert.id
        if edit.column.key in _ITEM_FIELDS:
            return self.items[performance.id][0]
        return performance.id


def _take_plain(turn: Turn, there: _Before, groups: Groups) -> Set[str]:
    """收進那一場的、那一項的與那一列自己的欄；回傳換了先後或換到別場的列"""
    rows = {each.id: row for row, each in numbered_models(
        turn.edits.tables.get(SHEET_PERFORMANCES, []), SHEET_PERFORMANCES, Performance,
    )}
    moved: Set[str] = set()
    leaving: Dict[str, Dict[str, str]] = {}  # 還沒填的那一堆裡改了的列 → 改了的欄
    for (owner, key), group in groups.items():
        value = str(group[0].value)
        if key in _CONCERT_FIELDS and owner in there.concerts:
            set_concert(turn.edits, owner, **{_CONCERT_FIELDS[key]: value})
        elif key in _CONCERT_FIELDS:
            leaving.setdefault(owner, {})[_CONCERT_FIELDS[key]] = value
        elif key in _ITEM_FIELDS:
            for row_id in there.items[owner]:
                if value.strip() != getattr(there.performances[row_id], _ITEM_FIELDS[key]):
                    turn.edits.set(SHEET_PERFORMANCES, rows[row_id], _ITEM_FIELDS[key], value.strip())
        elif key in _ROW_FIELDS and value != getattr(there.performances[owner], _ROW_FIELDS[key]):
            turn.edits.set(SHEET_PERFORMANCES, rows[owner], _ROW_FIELDS[key], value)
            moved |= {owner} if key == "order" else set()
    turn.edits.show_changes()
    for row_id, typed in leaving.items():
        concert = there.concerts.get(there.performances[row_id].concert_id, Concert())  # 場次的那一列可能被人刪掉了
        words = {"name": "", "date": "", "venue": concert.venue, **typed}
        try:
            concert_id = find_concert(turn.edits, **words, besides=concert.id)
        except SeveralConcerts:
            concert_id = ""  # 分不出是哪一場的自己一場，不猜
        turn.edits.set(
            SHEET_PERFORMANCES, rows[row_id], "concert_id", concert_id or add_typed_concert(
                turn.edits, **words, performances=[there.performances[row_id]],
            ),
        )
        turn.edits.show_changes()
    _drop_emptied(turn, {there.performances[row_id].concert_id for row_id in leaving})
    return moved | set(leaving)


def _drop_emptied(turn: Turn, concerts: Collection[str]) -> None:
    """還沒填的那一堆都移走之後，那一場不留"""
    used = {each.concert_id for each in _performances(turn).values()}
    for row, concert in numbered_models(turn.edits.tables.get(SHEET_CONCERTS, []), SHEET_CONCERTS, Concert):
        if concert.id in concerts and concert.id not in used:
            turn.edits.delete(SHEET_CONCERTS, row)
    turn.edits.show_changes()


def _take_titles(turn: Turn, placed: Mapping[str, _Placed]) -> None:
    """換成哪一首、哪個版本；換了曲目而樂章不是它的，變成整首"""
    movements = {movement.id: movement.piece_id for movement in turn.content.movements}
    for row, performance in numbered_models(turn.edits.tables.get(SHEET_PERFORMANCES, []), SHEET_PERFORMANCES, Performance):
        if performance.id not in placed:
            continue
        piece_id = placed[performance.id].piece_id
        for column, value in (("piece_id", piece_id), ("edition_id", placed[performance.id].edition_id)):
            if value != getattr(performance, column):
                turn.edits.set(SHEET_PERFORMANCES, row, column, value)
        if performance.movement_id and movements.get(performance.movement_id) != piece_id:
            turn.edits.set(SHEET_PERFORMANCES, row, "movement_id", "")
    turn.edits.show_changes()


def _take_movements(turn: Turn, groups: Groups) -> None:
    """換成哪個樂章；對不到的當成看不懂，從 groups 拿掉"""
    rows = {each.id: (row, each) for row, each in numbered_models(
        turn.edits.tables.get(SHEET_PERFORMANCES, []), SHEET_PERFORMANCES, Performance,
    )}
    for key in [key for key in groups if key[1] == "movement"]:
        (edit,), (row, performance) = groups[key], rows[key[0]]
        movement_id = _movement_of(turn, performance.piece_id, str(edit.value))
        if movement_id is None:
            turn.refuse(edit, t("take_in.no_movement"))
            del groups[key]
        elif movement_id != performance.movement_id and performance.huaxia_piece_id.strip():
            _recall_first(turn, edit, ("movement",))
            del groups[key]
        else:
            turn.edits.set(SHEET_PERFORMANCES, row, "movement_id", movement_id)
    turn.edits.show_changes()


def _recall_first(turn: Turn, edit: EditedCell, undone: Sequence[str]) -> None:
    """譜還在華夏上的一列在頁上換成別首、別的樂章：先不收，華夏上的那一份不能變成另一首的。收回之後照頁上的收，或改回原本的

    Args:
        turn: 這次收進
        edit: 改了的那一格
        undone: 改回原本的時要改回的欄
    """
    turn.undecide(lambda content: turn.unplaced(
        edit.shown, edit.row, content, UndecidedKind.ON_HUAXIA, edit.column.key, phrase("decide.why.on_huaxia"), (), undone,
    ))


def _movement_of(turn: Turn, piece_id: str, text: str) -> Optional[str]:
    """人寫的是這一首的哪個樂章；沒寫或寫「整首」時為空字串，對不到或對到兩個以上時為 None"""
    if not text.strip() or says_whole(text):
        return ""
    found = movements_named(text, [each for each in turn.content.movements if each.piece_id == piece_id])
    return found[0] if len(found) == 1 else None


def _take_headcounts(turn: Turn, groups: Groups, other_voices: Collection[str]) -> None:
    """收進這場人數；看不懂的從 groups 拿掉。換了曲目、版本或樂章的，原本那幾個聲部的不留；頁上寫不出來的（聲部刪掉了、還拿得回來）
    照樣留著

    Args:
        turn: 這次收進
        groups: 改了的
        other_voices: 換了曲目、版本或樂章的列
    """
    typed = {row_id: group[0] for (row_id, key), group in groups.items() if key == "headcount"}
    if not typed and not other_voices:
        return
    content = CatalogContent(turn.edits.tables, turn.edits.locale)
    for performance in content.performances:
        voices = content.stage_voices(performance)
        if performance.id in typed:
            shown = {voice.part_id for voice in voices}
            unseen = {} if performance.id in other_voices else {
                part_id: count for part_id, count in content.stage_headcounts.get(performance.id, {}).items() if part_id not in shown
            }
            try:
                chosen = read_headcounts(str(typed[performance.id].value), voices, content.book)
                put_stage_headcounts(turn.edits, performance.id, {**unseen, **chosen})
            except ValueError:
                turn.refuse(typed[performance.id])
                del groups[(performance.id, "headcount")]
            else:
                continue
        if performance.id in other_voices:
            kept = {voice.part_id: voice.chosen for voice in voices if voice.chosen is not None}
            put_stage_headcounts(turn.edits, performance.id, kept)
    turn.edits.show_changes()


def _placed_performances(turn: Turn, titles: Titles, edits: Sequence[EditedCell]) -> Dict[str, _Placed]:
    """改了曲名或版本的演出（編號）改成哪首的哪個版本；對不上的等人選，曲名與版本都先不收

    改了曲名、沒改版本時，版本照頁上寫的在新的曲目裡找。
    """
    performances = {performance.id: performance for performance in turn.content.performances}
    of_row: Dict[str, Dict[str, EditedCell]] = {}
    for edit in edits:
        of_row.setdefault(edit.row.id, {})[edit.column.key] = edit
    placed = {}
    for row_id, typed in of_row.items():
        performance, first = performances[row_id], next(iter(typed.values()))
        record = turn.record_of(first.shown.id)
        last = record.cells if record else {}
        clashing = [edit for edit in typed.values() if titles.clash(edit, performance, last.get(edit.column.key))]
        for edit in clashing:
            turn.ask_which_value(
                UndecidedKind.BOTH_CHANGED, edit.column, [(edit.row, edit.shown.cells[edit.column.key])], shared=False,
            )
        if clashing:
            continue
        piece_id: Optional[str] = performance.piece_id
        if "piece" in typed:
            piece_id = titles.piece(first.shown, str(typed["piece"].value), first.row)
        if piece_id is None:
            continue
        edition_id: Optional[str] = performance.edition_id
        if "label" in typed or piece_id != performance.piece_id:
            label = first.shown.cells["label"]
            edition_id = titles.edition(first.shown, piece_id, "" if label.formula else label.text, first.row)
        if edition_id is None:
            continue
        if piece_id != performance.piece_id and performance.huaxia_piece_id.strip():
            _recall_first(turn, typed["piece"], ("piece", "label"))
        else:
            placed[row_id] = _Placed(piece_id, edition_id, tuple(typed.values()))
    return placed


def _register_performances(turn: Turn, titles: Titles, rows: Sequence[NewRow]) -> Dict[str, Tuple[NewRow, Dict[str, str]]]:
    """把人新增的列登記成演出；曲名、版本或哪一場對不上的整列不收，等人選

    狀態沒填（或看不懂）的是已規劃。

    Returns:
        登記好的編號 → 哪一列，與它看不懂的欄 → 原因
    """
    registered = {}
    for row in rows:
        piece_id = titles.piece(row.shown, str(row.values["piece"]))
        edition_id = titles.edition(row.shown, piece_id, str(row.values.get("label", ""))) if piece_id is not None else None
        if piece_id is None or edition_id is None:
            continue
        concert_id = _concert_of(turn, row)
        if concert_id is None:
            continue
        movement_id, ignored = _movement_of(turn, piece_id, str(row.values["movement"])), {}
        if movement_id is None:
            movement_id, ignored["movement"] = "", t("take_in.no_movement")
        values = {column: str(row.values.get(key, "")) for key, column in (*_ITEM_FIELDS.items(), *_ROW_FIELDS.items())}
        performance_id = turn.edits.add(SHEET_PERFORMANCES, {
            **values, "status": values["status"] or PerformanceStatus.PLANNED.value, "piece_id": piece_id, "edition_id": edition_id,
            "concert_id": concert_id, "movement_id": movement_id,
        })
        registered[performance_id] = (row, ignored)
    turn.edits.show_changes()
    counted = {row_id: words for row_id, (row, _ignored) in registered.items() if (words := str(row.values["headcount"]).strip())}
    content = CatalogContent(turn.edits.tables, turn.edits.locale) if counted else None
    for performance in content.performances if content else ():
        if performance.id in counted:
            try:
                chosen = read_headcounts(counted[performance.id], content.stage_voices(performance), content.book)
                put_stage_headcounts(turn.edits, performance.id, chosen)
            except ValueError:
                registered[performance.id][1]["headcount"] = ""
    turn.edits.show_changes()
    return registered


def _concert_of(turn: Turn, row: NewRow) -> Optional[str]:
    """新增的一列是哪一場（編號）；分不出是哪一場時為 None，等人選。日期看不懂的自己一場，改好日期時才不會動到別場"""
    name, venue = str(row.values["concert"]), str(row.values["venue"])
    if "date" not in row.values:
        return add_concert(turn.edits, name, "", venue)
    date = str(row.values["date"])
    try:
        concert_id = find_concert(turn.edits, name, date, venue) or add_typed_concert(turn.edits, name, date, venue)
    except SeveralConcerts as error:
        choices = [_joining(row.shown.id, each) for each in error.concerts]
        reason = phrase("decide.why.concert_many", count=len(choices))
        turn.undecide(lambda content: turn.unplaced(row.shown, None, content, UndecidedKind.CONCERT, "concert", reason, choices))
        return None
    turn.edits.show_changes()
    return concert_id


def _joining(row_id: str, concert: Concert) -> Choice:
    """選這一場：頁上那一列的名稱、日期與場地補打成它的；同名的看日期與場地分得出來"""
    words = {"concert": concert.name.strip(), "date": day_text(concert.date), "venue": concert.venue.strip()}
    return Choice(
        phrase("decide.this_concert", concert="　".join(filter(None, (words["date"], words["concert"], words["venue"])))),
        tuple(Typed(row_id, key, LinkedText(text)) for key, text in words.items()),
    )
