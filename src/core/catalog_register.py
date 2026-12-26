# -*- coding: utf-8 -*-
"""
登記新的曲目與版本，與把檔登記到分譜列：一次寫入裡新增哪些列、改哪些格子

新建版本、舊譜批次登記與收進人在曲目總覽上加的列都經 add_editions，使用中的版本怎麼設只在這裡。分不分得出來與版本名稱
的檢查是 core/catalog_display.py 的 indistinct_piece 與 edition_names，版本資料夾由譜庫服務建立。
版本頁、存入譜庫、舊譜批次登記與收進人貼上的分譜連結，登記檔都經 register_file 與 add_score，要寫哪幾欄是 file_cells；被換掉的舊檔要不要丟由呼叫端
決定，這裡不碰 Drive。

使用範例：
    from core.catalog_register import add_editions
    edition_id = edits.new_id(SHEET_EDITIONS)
    add_editions(edits, [{"id": edition_id, "piece_id": "p1", "edition_label": "甲出版社版"}])
"""
from typing import Dict, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_constants import CATALOG_TRUE, REGISTER, SHEET_EDITIONS, SHEET_PARTS, SHEET_PIECES
from core.catalog_edits import SheetEdits
from core.catalog_models import DriveFile, Edition, Part, Piece
from core.catalog_rows import numbered_models, read_models


def active_edition(piece: Piece, editions: Sequence[Edition]) -> Optional[Edition]:
    """曲目使用中的版本：記的那一個，已經不在時是第一個；一個版本都沒有時為 None

    Args:
        piece: 曲目
        editions: 它的版本
    """
    return next((each for each in editions if each.id == piece.active_edition_id), next(iter(editions), None))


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


def file_cells(file: Optional[DriveFile]) -> Dict[str, str]:
    """分譜列登記一份檔的三欄：Drive 檔案 ID、檔名與內容，要一起寫，內容才不會指著上一份檔；沒有登記檔時三欄都是空白"""
    return dict(zip(REGISTER, (file.id, file.name, file.md5) if file else ("", "", "")))


def register_file(edits: SheetEdits, target: Tuple[int, Part], file: Optional[DriveFile]) -> str:
    """把分譜列改登記成一份檔，只寫跟原本不同的欄

    Args:
        edits: 這次寫入
        target: 分譜列的列號與內容
        file: 要登記的檔；None 是拿掉登記

    Returns:
        被換掉的舊檔 ID；沒有時為空字串
    """
    row, part = target
    old = part.drive_file_id.strip()
    cells = file_cells(file)
    for column, value in cells.items():
        if getattr(part, column).strip() != value:
            edits.set(SHEET_PARTS, row, column, value)
    return old if old != cells["drive_file_id"] else ""


def add_score(edits: SheetEdits, edition_id: str, movement_id: str, **values: str) -> str:
    """一處還沒有總譜列時新增一列，回傳它的編號：只以 is_score 標記，聲部名稱留空；values 是其他要填的欄（登記的檔、備註）"""
    return edits.add(SHEET_PARTS, {"edition_id": edition_id, "movement_id": movement_id, "is_score": CATALOG_TRUE, **values})
