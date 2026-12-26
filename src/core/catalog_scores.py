# -*- coding: utf-8 -*-
"""
這台電腦該有哪些譜：分譜裡登記了 Drive 檔的每一份，與說得出是哪一首哪個聲部的位置

使用範例：
    for score in wanted_scores(state):
        score.md5, score.place.title
"""
from dataclasses import dataclass
from typing import Dict, List, Mapping, NamedTuple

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


def score_place(rows: Rows, part_id: str) -> ScorePlace:
    """分譜的一列在譜庫的哪裡"""
    pieces, part = rows[SHEET_PIECES], rows[SHEET_PARTS][part_id]
    piece_id = rows[SHEET_EDITIONS].get(part["edition_id"], {}).get("piece_id", "")
    piece_id = piece_id if piece_id in pieces else ""
    title = pieces[piece_id]["title"].strip() if piece_id else ""
    movement = rows[SHEET_MOVEMENTS].get(part["movement_id"])
    if title and movement is not None:
        title = movement_title(title, movement_numeral(movement["movement_number"]), movement["name"].strip())
    return ScorePlace(piece_id, part["movement_id"], part_id, title, part["instrument_name"].strip())


def wanted_scores(state: CatalogState) -> List[WantedScore]:
    """登記了 Drive 檔的每一份，照曲目清單的先後；清單上沒有的在最後

    Args:
        state: 這台電腦的譜庫
    """
    order = {piece_id: number for number, piece_id in enumerate(state.rows[SHEET_PIECES])}
    found = []
    for part_id, part in state.rows[SHEET_PARTS].items():
        file_id = part["drive_file_id"].strip()
        if not file_id:
            continue
        found.append(WantedScore(file_id, part["md5"].strip(), score_place(state.rows, part_id)))
    return sorted(found, key=lambda score: order.get(score.place.piece_id, len(order)))


class SeenContent(NamedTuple):
    """讀譜庫目錄時，登記的一個檔：分譜工作表寫的內容，與 Drive 上真的是什麼"""
    sheet: str
    drive: str


def seen_contents(rows: Rows, contents: Mapping[str, str]) -> Dict[str, SeenContent]:
    """每個登記的檔兩邊各是什麼內容

    Args:
        rows: 試算表上的列
        contents: Drive 檔的 ID → MD5
    """
    found = {}
    for part in rows[SHEET_PARTS].values():
        file_id = part["drive_file_id"].strip()
        if contents.get(file_id):
            found[file_id] = SeenContent(part["md5"], contents[file_id])
    return found


def as_on_drive(rows: Rows, seen: Mapping[str, SeenContent]) -> Rows:
    """試算表上的內容指紋換成 Drive 上真的內容；試算表上的跟讀的時候不同的，是那之後傳好才寫的，照試算表的

    舊版泠靈換檔時不改分譜工作表的內容指紋，人也可能直接在 Drive 換掉檔案，所以不能只看試算表。
    """
    return with_contents(rows, {
        part["drive_file_id"].strip(): content.drive for part in rows[SHEET_PARTS].values()
        if (content := seen.get(part["drive_file_id"].strip())) is not None and content.sheet == part["md5"]
    })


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

