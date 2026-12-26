# -*- coding: utf-8 -*-
"""
收進演出：既有的列改過的格子，與新增的列登記成演出

日期與狀態怎麼讀在 core/catalog_performances.py，曲名與版本是哪一首、哪個版本在 core/catalog_take_in_titles.py。

使用範例：
    from core.catalog_take_in_performances import take_performances
    take_performances(turn)
"""
from dataclasses import dataclass
from typing import Dict, Optional, Sequence, Tuple

from core.catalog_constants import SHEET_PERFORMANCES, PerformanceStatus
from core.catalog_decisions import UndecidedKind
from core.catalog_models import Performance
from core.catalog_pages import CatalogContent
from core.catalog_performances import parse_performance_date, parse_performance_status
from core.catalog_rows import numbered_models
from core.catalog_take_in_report import AddedKind
from core.catalog_take_in_titles import Titles
from core.catalog_take_in_turn import EditedCell, NewRow, Turn, required_text

# 欄的鍵 → 演出紀錄工作表的欄；曲名與版本要先對到曲目，另外處理
_PERFORMANCE_FIELDS = {
    "date": "performance_date", "venue": "venue", "conductor": "conductor", "ensemble": "ensemble", "status": "status",
    "order": "program_order", "notes": "notes", "soloist": "soloist",
}
# 還沒有收法的欄：人打的字原樣留在頁上，有了收法之後照樣收得到
_LEFT_AS_TYPED = ("concert", "movement", "headcount")


@dataclass(frozen=True)
class _Placed:
    """一場演出改成哪首曲目的哪個版本，與改了的格子"""
    piece_id: str
    edition_id: str
    edits: Tuple[EditedCell, ...]


def take_performances(turn: Turn) -> None:
    """收進演出；曲目總覽先收，同一次新增的曲目這裡就對得到"""
    readers = {
        "piece": required_text, "date": lambda cell: parse_performance_date(cell.text),
        "status": lambda cell: parse_performance_status(cell.text),
    }
    titles = Titles(turn)
    cells = [edit for edit in turn.edited(readers) if edit.column.key not in _LEFT_AS_TYPED]
    groups = turn.agreed([edit for edit in cells if edit.column.key in _PERFORMANCE_FIELDS], lambda edit: edit.row.id)
    placed = _placed_performances(turn, titles, [edit for edit in cells if edit.column.key not in _PERFORMANCE_FIELDS])
    for row, performance in numbered_models(turn.edits.tables.get(SHEET_PERFORMANCES, []), SHEET_PERFORMANCES, Performance):
        values = {
            column: str(groups[(performance.id, key)][0].value) for key, column in _PERFORMANCE_FIELDS.items()
            if (performance.id, key) in groups
        }
        if performance.id in placed:
            values.update(piece_id=placed[performance.id].piece_id, edition_id=placed[performance.id].edition_id)
        for column, value in values.items():
            if value != getattr(performance, column):
                turn.edits.set(SHEET_PERFORMANCES, row, column, value)
    registered = _register_performances(turn, titles, turn.added(readers, ("piece",)))
    turn.edits.show_changes()
    turn.ask_about_missing()
    after = CatalogContent(turn.edits.tables, turn.edits.locale)
    for group in (*groups.values(), *([edit] for each in placed.values() for edit in each.edits)):
        turn.accept(group, after, {})
    for performance_id, row in registered.items():
        # 沒填的狀態存成已規劃，不算人填的
        typed = {key for key, cell in row.shown.cells.items() if cell.displayed}
        turn.accept_added(
            row, performance_id, AddedKind.PERFORMANCE, after, typed - {"piece"},
            left=dict.fromkeys(typed.intersection(_LEFT_AS_TYPED), UndecidedKind.BOTH_CHANGED),
        )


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
        if edition_id is not None:
            placed[row_id] = _Placed(piece_id, edition_id, tuple(typed.values()))
    return placed


def _register_performances(turn: Turn, titles: Titles, rows: Sequence[NewRow]) -> Dict[str, NewRow]:
    """把人新增的列登記成演出，交回登記好的編號 → 哪一列；曲名或版本對不上的整列不收，等人選

    狀態沒填（或看不懂）的是已規劃。
    """
    registered = {}
    for row in rows:
        piece_id = titles.piece(row.shown, str(row.values["piece"]))
        edition_id = titles.edition(row.shown, piece_id, str(row.values.get("label", ""))) if piece_id is not None else None
        if piece_id is None or edition_id is None:
            continue
        values = {column: str(row.values.get(key, "")) for key, column in _PERFORMANCE_FIELDS.items()}
        performance_id = turn.edits.add(SHEET_PERFORMANCES, {
            **values, "status": values["status"] or PerformanceStatus.PLANNED.value, "piece_id": piece_id, "edition_id": edition_id,
        })
        registered[performance_id] = row
    return registered
