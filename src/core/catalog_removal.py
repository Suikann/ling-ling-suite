# -*- coding: utf-8 -*-
"""
從譜庫移除一首曲目、一個版本、一個聲部或一場演出：連同哪些登記一起移除，與移除前告訴人的那一句

移除一個聲部只移除它；登記了檔案的不能移除，總譜那一列也一直都在，少了就直接放回（Removal.kept）。
移除一首曲目連同它的版本、樂章、版本的分譜與演出紀錄（譜庫視窗的刪除曲目也以 belongings 決定）。移除其中一個版本只
移除它與它的分譜：曲目與其他版本的資料不變，寫著這個版本的演出留著、不再寫版本（新視窗的照樣指著它）；它是最後一個版本時移除曲目。
Drive 上的檔都不動。

REMOVALS 是每一頁一個做法（頁的名稱 → Removal）：頁上少了一列而人選了移除時，由收進（core/catalog_take_in.py）照著做。

使用範例：
    from core.catalog_removal import REMOVALS
    note = REMOVALS[SHEET_OVERVIEW].note(content, row_id, missing, False)      # 「一起移除：14 個聲部、2 場演出。」…
    REMOVALS[SHEET_OVERVIEW].remove(edits, row_id)                      # 只改 edits，Drive 不動
"""
from dataclasses import dataclass
from typing import Callable, Collection, Dict, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_constants import (
    KEPT_DAYS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_INSTRUMENTATION_LOG, SHEET_INSTRUMENTS_PAGE, SHEET_LOANS_PAGE,
    SHEET_MOVEMENTS, SHEET_OVERVIEW, SHEET_PARTS, SHEET_PARTS_PAGE, SHEET_PERFORMANCES, SHEET_PERFORMANCES_PAGE, SHEET_PIECES,
)
from core.catalog_durations import PieceDurations, keep_durations
from core.catalog_edits import SheetEdits
from core.catalog_models import Duration, Edition, Movement, Part, Piece
from core.catalog_owners import owner_of
from core.catalog_pages import CatalogContent, LinkedText, PageRow, is_score_row
from core.catalog_rows import numbered_models, numbered_records, read_models
from core.catalog_sync import spreadsheet_voice_records
from core.catalog_voices import has_file
from core.concerts import remove_from_program
from core.instrument_edits import remove_instrument
from core.loans import remove_loan
from core.locale import Phrase, phrase

# 跟著曲目一起移除的工作表
PIECE_SHEETS: Tuple[str, ...] = (SHEET_PIECES, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES)


@dataclass(frozen=True)
class Removal:
    """一頁上的一列怎麼從譜庫移除

    Attributes:
        note: （譜庫內容，那一列的編號，頁上少了的每一列的編號，是不是由譜庫核心收進）→ 選之前告訴人的：連同什麼一起移除
        remove: （這次寫入，那一列的編號）→ 改掉譜庫的資料；已經不在時不動
        kept: （譜庫內容，頁上應該有的那一列，是不是由譜庫核心收進）→ 不能移除、要直接放回的原因；可以由人選時為 None
    """
    note: Callable[[CatalogContent, str, Collection[str], bool], Tuple[Phrase, ...]]
    remove: Callable[[SheetEdits, str], None]
    kept: Callable[[CatalogContent, PageRow, bool], Optional[Phrase]] = lambda content, row, by_core: None


def belongings(records: Mapping[str, Sequence[Mapping[str, str]]], piece_id: str) -> Dict[str, Set[str]]:
    """一首曲目與跟著它的紀錄：工作表 → 編號

    Args:
        records: PIECE_SHEETS 各工作表的紀錄；還沒建立的可以沒有
        piece_id: 曲目的編號
    """
    found = {SHEET_PIECES: {piece_id}}
    for sheet in (SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS):
        found[sheet] = {
            r["id"] for r in records.get(sheet, ()) if (owner := owner_of(sheet, r)) and owner[1] in found.get(owner[0], ())
        }
    found[SHEET_PERFORMANCES] = {r["id"] for r in records.get(SHEET_PERFORMANCES, ()) if r["piece_id"] == piece_id}
    return found


# --- 曲目總覽 ---


def _remove_overview_row(edits: SheetEdits, row_id: str) -> None:
    """曲目總覽的一列：那個版本；是最後一個版本，或列的編號是曲目的（還沒有版本）時整首曲目"""
    editions = read_models(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)
    piece_id = next((edition.piece_id for edition in editions if edition.id == row_id), row_id)
    others = [edition for edition in editions if edition.piece_id == piece_id and edition.id != row_id]
    if others and piece_id != row_id:
        remove_edition(edits, row_id)
        return
    records = {sheet: numbered_records(edits.tables.get(sheet, []), sheet) for sheet in PIECE_SHEETS}
    doomed = belongings({sheet: [record for _, record in rows] for sheet, rows in records.items()}, piece_id)
    for sheet, rows in records.items():
        for row, record in rows:
            if record["id"] in doomed[sheet]:
                edits.delete(sheet, row)


def remove_edition(edits: SheetEdits, edition_id: str, by_core: bool = False) -> None:
    """曲目的其中一個版本與它的分譜；曲目的時長、演出與其他版本留著

    Args:
        edits: 這次寫入
        edition_id: 要移除的版本；曲目還有別的版本
        by_core: 新視窗做的：演出照樣指著它，看得出演的那個版本刪掉了，不會變成在演別的版本
    """
    pieces = numbered_models(edits.tables[SHEET_PIECES], SHEET_PIECES, Piece)
    movements = read_models(edits.tables.get(SHEET_MOVEMENTS, []), SHEET_MOVEMENTS, Movement)
    editions = read_models(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)
    piece_id = next(edition.piece_id for edition in editions if edition.id == edition_id)
    others = [edition for edition in editions if edition.piece_id == piece_id and edition.id != edition_id]
    # 舊版泠靈寫的時長只記著版本，幾個版本的值也可能不同：先認到曲目，版本不在了才不會跟著變
    durations = PieceDurations(
        numbered_models(edits.tables.get(SHEET_DURATIONS, []), SHEET_DURATIONS, Duration), [piece for _, piece in pieces],
        editions, movements,
    )
    keep_durations(edits, durations, piece_id, [movement.id for movement in movements if movement.piece_id == piece_id])
    for row, piece in pieces:
        if piece.id == piece_id and piece.active_edition_id == edition_id:
            edits.set(SHEET_PIECES, row, "active_edition_id", others[0].id)
    for row, record in () if by_core else numbered_records(edits.tables.get(SHEET_PERFORMANCES, []), SHEET_PERFORMANCES):
        if record["edition_id"] == edition_id:
            edits.set(SHEET_PERFORMANCES, row, "edition_id", "")
    for sheet, column in ((SHEET_PARTS, "edition_id"), (SHEET_EDITIONS, "id")):
        for row, record in numbered_records(edits.tables.get(sheet, []), sheet):
            if record[column] == edition_id:
                edits.delete(sheet, row)


def _overview_note(content: CatalogContent, row_id: str, missing: Collection[str], by_core: bool) -> Tuple[Phrase, ...]:
    """移除曲目總覽的一列會連同什麼：聲部、譜的登記，移除曲目時還有樂章與演出；還有別的版本時演出留著

    新視窗（by_core）做的是刪除曲目（core/score_edits.py）：演出是紀錄，都留著，Drive 上的檔進垃圾桶。
    """
    piece_id = next((
        edition.piece_id for editions in content.editions_of.values() for edition in editions if edition.id == row_id
    ), row_id)
    editions = [edition.id for edition in content.editions_of.get(piece_id, [])]
    places = content.voices.places(row_id)
    files = [part for place in places for part in (*place.voices, place.score) if has_file(part)]
    registered = _counted({
        "decide.remove.voices": sum(len(place.voices) for place in places), "decide.remove.files": len(files),
    })
    performances = [record for record in content.performances if record.piece_id == piece_id]
    with_piece = _counted({
        "decide.remove.movements": sum(movement.piece_id == piece_id for movement in content.movements),
        "decide.remove.performances": 0 if by_core else len(performances),
    })
    last = len(editions) < 2
    items = registered + with_piece if last else registered
    note = [phrase("decide.remove.together", items=items)] if items else []
    if not last:
        kept = sum(record.edition_id == row_id for record in performances)
        if kept:
            note.append(phrase("decide.remove.performances_stay" if by_core else "decide.remove.performances_kept", count=kept))
        if set(editions) <= set(missing):
            note.append(
                phrase("decide.remove.every_edition_with", items=with_piece) if with_piece else
                phrase("decide.remove.every_edition"),
            )
    elif by_core and performances:
        note.append(phrase("decide.remove.performances_stay", count=len(performances)))
    return (*note, phrase("decide.remove.drive_trash", days=KEPT_DAYS) if by_core else phrase("decide.remove.drive_kept"))


def _counted(counts: Mapping[str, int]) -> Tuple[Phrase, ...]:
    """有幾個什麼（字串鍵 → 個數），沒有的不寫"""
    return tuple(phrase(key, count=count) for key, count in counts.items() if count)


# --- 編制與分譜 ---


def _remove_voice(edits: SheetEdits, row_id: str) -> None:
    """編制與分譜的一列：那個聲部，連同一列編制寫入紀錄；這時已經有譜的（包含還沒上傳的）不動"""
    for row, part in numbered_models(edits.tables[SHEET_PARTS], SHEET_PARTS, Part):
        if part.id == row_id and not has_file(part):
            edits.delete(SHEET_PARTS, row)
            for record in spreadsheet_voice_records(part.edition_id, part.movement_id, part.instrument_name, ""):
                edits.add(SHEET_INSTRUMENTATION_LOG, record)


def _voice_kept(content: CatalogContent, row: PageRow, by_core: bool) -> Optional[Phrase]:
    """總譜那一列不能移除；有譜的聲部（包含還沒上傳的）只有復原得回來的新視窗（by_core）由人選"""
    if is_score_row(row.id):
        return phrase("take_in.restored.score")
    if by_core:
        return None
    is_held = row.cells["file"] != LinkedText() or any(
        part.id == row.id and has_file(part) for place in content.voices.all_places() for part in place.named
    )
    return phrase("take_in.restored.file") if is_held else None


# --- 演出 ---


def _remove_performance(edits: SheetEdits, row_id: str) -> None:
    """演出的一列：那一場的那一首，連同它的這場人數；那一場還在。譜還在華夏上時丟出 OnHuaXia"""
    remove_from_program(edits, [row_id])


# --- 樂器 ---


def _instrument_kept(content: CatalogContent, row: PageRow, by_core: bool) -> Optional[Phrase]:
    """還有曲目用到的樂器不能移除：那一列是從曲目算出來的"""
    is_used = any(
        content.book.instrument_of(part.instrument_name) == row.id for place in content.voices.all_places() for part in place.voices
    )
    return phrase("take_in.restored.instrument") if is_used else None


# 頁的名稱 → 頁上的一列怎麼從譜庫移除
REMOVALS: Dict[str, Removal] = {
    SHEET_OVERVIEW: Removal(_overview_note, _remove_overview_row),
    # 沒有東西跟著一個聲部、一場演出、一筆外借
    SHEET_PARTS_PAGE: Removal(lambda content, row_id, missing, by_core: (), _remove_voice, _voice_kept),
    SHEET_PERFORMANCES_PAGE: Removal(lambda content, row_id, missing, by_core: (), _remove_performance),
    SHEET_INSTRUMENTS_PAGE: Removal(lambda content, row_id, missing, by_core: (), remove_instrument, _instrument_kept),
    SHEET_LOANS_PAGE: Removal(lambda content, row_id, missing, by_core: (), remove_loan),
}
