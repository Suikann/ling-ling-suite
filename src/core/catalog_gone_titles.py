# -*- coding: utf-8 -*-
"""
曲目、樂章刪掉之後，用到它的演出與外借記得它叫什麼（piece_title、movement_title）

刪的時候由 core/score_edits.py 記下。刪的當時那一列還不在的來不及記：另一台同時把它排進演出，或演出先刪掉、之後才拿回來。
這裡在合併（core/catalog_reconcile.py）與改回去（復原、拿回來）之後補上；編號照樣留著，曲目拿回來時就接得上。

使用範例：
    rows = with_gone_titles(rows, [base, local, remote], locale)
    rows = with_gone_titles(reverted(step, rows).rows, rows_thrown(state.thrown), locale)
"""
from typing import Dict, Iterable, Iterator, List, Mapping, Optional, Sequence

from core.catalog_constants import SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_LOANS, SHEET_MOVEMENTS, SHEET_PERFORMANCES, SHEET_PIECES
from core.catalog_display import movement_text, piece_text
from core.catalog_models import Composer, Movement, Piece
from core.catalog_rows import Row, Rows, model_of, models_of
from core.catalog_thrown import Thrown


def with_gone_titles(rows: Rows, earlier: Iterable[Mapping[str, Mapping[str, Row]]], locale: str) -> Rows:
    """指到的曲目、樂章已經不在、又沒記著叫什麼的，補上

    Args:
        rows: 現在的內容
        earlier: 還在的時候的內容，可以不完整；先找到的算
        locale: 譜庫目錄的語言，同名的曲目後面加的說明用

    Returns:
        補好的內容；沒有要補的時就是 rows
    """
    lost = {sheet: _untitled(rows, sheet) for sheet in (SHEET_PERFORMANCES, SHEET_LOANS)}
    if not any(lost.values()):
        return rows
    earlier = list(earlier)

    def find(sheet: str, row_id: str) -> Optional[Row]:
        """一列現在的樣子，或還在的時候的樣子"""
        return next((side[sheet][row_id] for side in (rows, *earlier) if row_id in side.get(sheet, ())), None)

    def titles(sheet: str, row: Row) -> Dict[str, str]:
        """這一列要補什麼；找不到叫什麼的不補"""
        edition = find(SHEET_EDITIONS, row["edition_id"]) if sheet == SHEET_LOANS else None
        piece_id = (edition or {}).get("piece_id", "") if sheet == SHEET_LOANS else row["piece_id"]
        piece = find(SHEET_PIECES, piece_id)
        found = {}
        if piece is not None and not row["piece_title"].strip() and (sheet == SHEET_LOANS or piece_id not in rows[SHEET_PIECES]):
            found["piece_title"] = piece_text(model_of(piece, Piece), pieces, composers, locale)
        movement = find(SHEET_MOVEMENTS, row["movement_id"]) if sheet == SHEET_PERFORMANCES else None
        if movement is not None and not row["movement_title"].strip() and row["movement_id"] not in rows[SHEET_MOVEMENTS]:
            found["movement_title"] = movement_text(model_of(movement, Movement))
        return found
    pieces = models_of(rows[SHEET_PIECES].values(), Piece)
    composers = models_of(rows[SHEET_COMPOSERS].values(), Composer)
    return {**rows, **{
        sheet: {**rows[sheet], **{row["id"]: {**row, **titles(sheet, row)} for row in listed}} for sheet, listed in lost.items() if listed
    }}


def rows_thrown(thrown: Sequence[Thrown]) -> Iterator[Mapping[str, Mapping[str, Row]]]:
    """30 天內刪掉的每一件，刪掉之前的列，最近的在前；給 with_gone_titles 的 earlier"""
    for each in reversed(thrown):
        rows: Dict[str, Dict[str, Row]] = {}
        for change in each.step.changes:
            if change.after is None:
                rows.setdefault(change.sheet, {})[change.row_id] = change.before
        yield rows


def _untitled(rows: Rows, sheet: str) -> List[Row]:
    """指到的已經不在、又沒記著叫什麼的列"""
    pieces, movements, editions = (rows[each] for each in (SHEET_PIECES, SHEET_MOVEMENTS, SHEET_EDITIONS))
    if sheet == SHEET_LOANS:
        return [
            row for row in rows[sheet].values()
            if row["edition_id"] and row["edition_id"] not in editions and not row["piece_title"].strip()
        ]
    return [
        row for row in rows[sheet].values()
        if row["piece_id"] and row["piece_id"] not in pieces and not row["piece_title"].strip()
        or row["movement_id"] and row["movement_id"] not in movements and not row["movement_title"].strip()
    ]
