# -*- coding: utf-8 -*-
"""
曲目、樂章與版本刪掉之後，用到它的演出與外借記得它叫什麼（piece_title、movement_title、edition_title）

外借只指著版本：版本刪掉之後另外記是哪一首（piece_id），曲目還在時照樣看得到它借出過、跟著改名。

刪的時候由 core/score_edits.py 記下。刪的當時那一列還不在的來不及記：另一台同時把它排進演出，或演出先刪掉、之後才拿回來。
這裡在合併（core/catalog_reconcile.py）與改回去（復原、拿回來）之後補上；編號照樣留著，曲目拿回來時就接得上。

使用範例：
    rows = with_gone_titles(rows, [base, local, remote], locale)
    rows = with_gone_titles(reverted(step, rows).rows, rows_thrown(state.thrown), locale)
"""
from typing import Dict, Iterable, Iterator, List, Mapping, Optional, Sequence

from core.catalog_constants import (
    GONE_TITLES, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_LOANS, SHEET_MOVEMENTS, SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_display import movement_text, piece_text
from core.catalog_models import Composer, Movement, Piece
from core.catalog_rows import Row, Rows, as_model, models_of
from core.catalog_thrown import Thrown


def gone_edition(piece_title: str, edition_title: str, piece_id: str) -> Dict[str, str]:
    """版本刪掉之後外借要記的那幾欄：曲目、版本叫什麼，是哪一首；接到還在的版本時都是空字串"""
    return dict(zip(GONE_TITLES[SHEET_LOANS], (piece_title, edition_title, piece_id)))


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

    def text(piece: Row) -> str:
        """一首的顯示文字"""
        return piece_text(as_model(piece, Piece), pieces, composers, locale)

    def titles(sheet: str, row: Row) -> Dict[str, str]:
        """這一列要補什麼；找不到叫什麼的不補"""
        if sheet == SHEET_LOANS:
            edition = find(SHEET_EDITIONS, row["edition_id"])
            piece = find(SHEET_PIECES, edition["piece_id"]) if edition is not None else None
            return {} if piece is None else gone_edition(
                row["piece_title"].strip() or text(piece), edition["edition_label"].strip(), piece["id"],
            )
        piece = find(SHEET_PIECES, row["piece_id"])
        found = {}
        if piece is not None and not row["piece_title"].strip() and row["piece_id"] not in rows[SHEET_PIECES]:
            found["piece_title"] = text(piece)
        movement = find(SHEET_MOVEMENTS, row["movement_id"])
        if movement is not None and not row["movement_title"].strip() and row["movement_id"] not in rows[SHEET_MOVEMENTS]:
            found["movement_title"] = movement_text(as_model(movement, Movement))
        return found
    pieces = models_of(rows[SHEET_PIECES].values(), Piece)
    composers = models_of(rows[SHEET_COMPOSERS].values(), Composer)
    filled = {sheet: {row["id"]: {**row, **found} for row in listed if (found := titles(sheet, row))} for sheet, listed in lost.items()}
    return {**rows, **{sheet: {**rows[sheet], **found} for sheet, found in filled.items() if found}} if any(filled.values()) else rows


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
            if row["edition_id"] and row["edition_id"] not in editions and not (row["piece_title"].strip() and row["piece_id"])
        ]
    return [
        row for row in rows[sheet].values()
        if row["piece_id"] and row["piece_id"] not in pieces and not row["piece_title"].strip()
        or row["movement_id"] and row["movement_id"] not in movements and not row["movement_title"].strip()
    ]
