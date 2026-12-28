# -*- coding: utf-8 -*-
"""
一筆演出演的曲目與樂章還在不在譜庫

刪掉之後演出紀錄留著，照刪的時候叫什麼寫，不能退到整首或別的樂章去看譜、匯出、發譜。版本不一樣：刪掉一個版本時，演它的改成演
使用中的版本（core/catalog_removal.py 的 remove_edition），每一頁看到的都是那一份。

使用範例：
    gone_of(rows[SHEET_PERFORMANCES][performance_id], rows)     # Gone.MOVEMENT；都還在時為 None
"""
from enum import Enum
from typing import Optional

from core.catalog_constants import SHEET_MOVEMENTS, SHEET_PIECES
from core.catalog_rows import Row, Rows


class Gone(Enum):
    """刪掉的是哪一個；值是字串鍵的最後一段"""
    PIECE = "piece"
    MOVEMENT = "movement"


def gone_of(performance: Row, rows: Rows) -> Optional[Gone]:
    """一筆演出演的曲目、樂章哪一個已經不在譜庫；都還在時為 None

    Args:
        performance: 演出紀錄的一列；沒有寫樂章的是整首
        rows: 譜庫的內容
    """
    if performance["piece_id"] not in rows[SHEET_PIECES]:
        return Gone.PIECE
    if performance["movement_id"] and performance["movement_id"] not in rows[SHEET_MOVEMENTS]:
        return Gone.MOVEMENT
    return None
