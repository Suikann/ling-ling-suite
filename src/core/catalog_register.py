# -*- coding: utf-8 -*-
"""
登記新的曲目與版本：一次寫入裡新增哪些列

新建版本、舊譜批次登記與收進人在曲目總覽上加的列都經 add_editions，使用中的版本怎麼設只在這裡。分不分得出來與版本名稱
的檢查是 core/catalog_display.py 的 indistinct_piece 與 edition_names，版本資料夾由譜庫服務建立。

使用範例：
    from core.catalog_register import add_editions
    edition_id = edits.new_id(SHEET_EDITIONS)
    add_editions(edits, [{"id": edition_id, "piece_id": "p1", "edition_label": "甲出版社版"}])
"""
from typing import Dict, Mapping, Sequence, Set

from core.catalog_constants import SHEET_EDITIONS, SHEET_PIECES
from core.catalog_edits import SheetEdits
from core.catalog_models import Edition, Piece
from core.catalog_rows import numbered_models, read_models


def add_editions(
    edits: SheetEdits, editions: Sequence[Mapping[str, str]], pieces: Sequence[Mapping[str, str]] = (),
) -> None:
    """新增 pieces 與 editions 的列；曲目還沒有使用中的版本時，設成這次新增的第一個

    Args:
        edits: 這次寫入，讀了曲目與版本工作表全部的欄
        editions: 新版本的列（欄位名稱對值），id 與 piece_id 都要有
        pieces: 新曲目的列，id 要有；它們的版本在 editions 裡
    """
    first: Dict[str, str] = {}
    for edition in editions:
        first.setdefault(edition["piece_id"], edition["id"])
    present: Dict[str, Set[str]] = {}
    for edition in read_models(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition):
        present.setdefault(edition.piece_id, set()).add(edition.id)
    for row, piece in numbered_models(edits.tables[SHEET_PIECES], SHEET_PIECES, Piece):
        if piece.id in first and piece.active_edition_id not in present.get(piece.id, set()):
            edits.set(SHEET_PIECES, row, "active_edition_id", first[piece.id])
    for record in pieces:
        edits.add(SHEET_PIECES, {**record, "active_edition_id": first.get(record["id"], "")})
    for record in editions:
        edits.add(SHEET_EDITIONS, record)
