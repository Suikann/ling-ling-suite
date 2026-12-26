# -*- coding: utf-8 -*-
"""
這台電腦該有哪些譜：分譜裡登記了 Drive 檔的每一份，與說得出是哪一首哪個聲部的位置

使用範例：
    for score in wanted_scores(state):
        score.md5, score.place.title
"""
from dataclasses import dataclass
from typing import List, Mapping

from core.catalog_constants import SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_state import CatalogState, Rows
from core.movement_names import movement_numeral, movement_title


@dataclass(frozen=True)
class ScorePlace:
    """一份譜在譜庫的哪裡

    Attributes:
        piece_id: 哪一首；版本已經不在譜庫的是空字串
        movement_id: 哪個樂章；整首的是空字串
        part_id: 樂器表的哪一列
        title: 曲名；是樂章的寫到那個樂章：「四季 Ⅱ 夏」
        voice: 聲部名稱；總譜是空字串
    """
    piece_id: str
    movement_id: str
    part_id: str
    title: str
    voice: str


@dataclass(frozen=True)
class WantedScore:
    """這台電腦該有的一份譜

    Attributes:
        file_id: Drive 上的檔
        md5: 內容；還不知道的（Drive 上找不到那個檔）是空字串
        place: 在譜庫的哪裡
    """
    file_id: str
    md5: str
    place: ScorePlace


def wanted_scores(state: CatalogState) -> List[WantedScore]:
    """登記了 Drive 檔的每一份，照曲目清單的先後；清單上沒有的在最後

    Args:
        state: 這台電腦的譜庫
    """
    pieces, editions, movements = (state.rows[sheet] for sheet in (SHEET_PIECES, SHEET_EDITIONS, SHEET_MOVEMENTS))
    order = {piece_id: number for number, piece_id in enumerate(pieces)}
    found = []
    for part_id, part in state.rows[SHEET_PARTS].items():
        file_id = part["drive_file_id"].strip()
        if not file_id:
            continue
        piece_id = editions.get(part["edition_id"], {}).get("piece_id", "")
        piece_id = piece_id if piece_id in pieces else ""
        title = pieces[piece_id]["title"].strip() if piece_id else ""
        movement = movements.get(part["movement_id"])
        if title and movement is not None:
            title = movement_title(title, movement_numeral(movement["movement_number"]), movement["name"].strip())
        place = ScorePlace(piece_id, part["movement_id"], part_id, title, part["instrument_name"].strip())
        found.append(WantedScore(file_id, part["md5"].strip(), place))
    return sorted(found, key=lambda score: order.get(score.place.piece_id, len(order)))


def with_contents(rows: Rows, contents: Mapping[str, str]) -> Rows:
    """分譜的內容指紋換成 Drive 上那份檔現在的；不在 contents 裡的照舊

    Args:
        rows: 譜庫的列
        contents: Drive 檔的 ID → MD5
    """
    def row_now(row: Mapping[str, str]) -> Mapping[str, str]:
        """一列；沒有變的交回原本那一份"""
        md5 = contents.get(row["drive_file_id"].strip(), "")
        return {**row, "md5": md5} if md5 and md5 != row["md5"] else row
    return {**rows, SHEET_PARTS: {row_id: row_now(row) for row_id, row in rows[SHEET_PARTS].items()}}

