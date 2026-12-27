# -*- coding: utf-8 -*-
"""
兩台電腦都離線加了同一首：合在一起之後譜庫有兩首同名的，照匯入的規則問這是哪一種（core/catalog_namesakes.py）

由後來才讀到另一首的那一台問：它自己加的那一首還沒送出，另一首是這次才從 Google 讀到的。先送出的那一台那時已經送完，不會也問。
選了就是同一首的，把自己的那一首當成要匯入的放進另一首（core/catalog_import.py），用到它的演出、外借與時長改指過去，再刪掉它；
只是同名的，寫上作曲家或編曲者。都是一步，復原得回來。

自己的那一首已經有兩個以上版本的不問：合不成一個版本。

使用範例：
    twins = with_new_twins(state.twins, before.rows, base, state.rows)      # {"自己的那一首": "另一首"}
    entry, = open_twins(twins, rows)
    settle_twin(edits, entry.piece_id, Answer(Way.REPLACE, other_id, edition_id))
"""
from dataclasses import dataclass, replace
from typing import Dict, List, Mapping, Optional, Tuple

from core.catalog_constants import SHEET_DURATIONS, SHEET_LOANS, SHEET_PERFORMANCES, SHEET_PIECES
from core.catalog_display import text_key
from core.catalog_edits import SheetEdits
from core.catalog_import import PieceImport, Placed, VoiceImport, place_import, sign_piece
from core.catalog_models import Movement, is_true
from core.catalog_namesakes import Answer, Find, Namesake, Way, in_edits, in_rows, namesakes
from core.catalog_rows import Rows, numbered_records
from core.catalog_voices import has_file, named_parts, part_headcount, score_part
from core.movement_guess import movement_from
from core.score_edits import remove_piece
from core.voice_edits import NotThere


@dataclass(frozen=True)
class Twin:
    """還沒說是哪一種的一首：這台電腦加的，別台也加了同名的

    Attributes:
        piece_id: 自己的那一首
        title: 曲名
        composer: 作曲家；沒寫時為空字串
        arranger: 編曲者；沒寫時為空字串
        suite: 它的內容，當成要匯入的；分樂章時每個樂章一個
    """
    piece_id: str
    title: str
    composer: str
    arranger: str
    suite: Tuple[PieceImport, ...]


def with_new_twins(twins: Mapping[str, str], before: Rows, base: Rows, after: Rows) -> Dict[str, str]:
    """跟 Google 上的合在一起之後，記下多出來的同名的

    Args:
        twins: 已經記下的：自己的那一首 → 另一首
        before: 合在一起之前，這台電腦的內容
        base: 上次同步時的樣子
        after: 合好的
    """
    pieces = after[SHEET_PIECES]
    theirs = [piece_id for piece_id in pieces if piece_id not in before[SHEET_PIECES] and piece_id not in base[SHEET_PIECES]]
    if not theirs:
        return dict(twins)
    mine = [piece_id for piece_id in before[SHEET_PIECES] if piece_id in pieces and piece_id not in base[SHEET_PIECES]]
    found = {}
    for piece_id in mine:
        key = text_key(pieces[piece_id]["title"])
        other = next((each for each in theirs if key and text_key(pieces[each]["title"]) == key), None)
        if other is not None:
            found[piece_id] = other
    return {**found, **twins}


def open_twins(twins: Mapping[str, str], rows: Rows) -> List[Twin]:
    """還要問的：兩首都還在、曲名還是一樣、自己的那一首只有一個版本

    Args:
        twins: 記下的（with_new_twins）
        rows: 現在的內容
    """
    pieces, found = rows[SHEET_PIECES], []
    for piece_id, other in twins.items():
        if piece_id in pieces and other in pieces and text_key(pieces[piece_id]["title"]) == text_key(pieces[other]["title"]):
            one = _whole(in_rows(rows), pieces[piece_id]["title"], piece_id)
            if one is not None and len(one.editions) < 2:
                found.append(Twin(piece_id, one.piece.title.strip(), one.composer, one.piece.arranger.strip(), _suite_of(one)))
    return found


def settle_twin(edits: SheetEdits, piece_id: str, answer: Answer, composer: str = "", arranger: str = "") -> Placed:
    """照選的放好

    Args:
        edits: 這次改動
        piece_id: 自己的那一首
        answer: 跟另一首是什麼關係
        composer: 只是同名時，自己的那一首的作曲家
        arranger: 只是同名時，它的編曲者

    Returns:
        放到哪裡了

    Raises:
        NotThere: 自己的那一首、選的那一首或版本已經不在
        PieceExists: 照選的放會分不出來
    """
    title = next((row["title"] for row in in_edits(edits)(SHEET_PIECES, "id", (piece_id,))), None)
    one = _whole(in_edits(edits), title, piece_id) if title is not None else None
    if one is None:
        raise NotThere(piece_id)
    if answer.way is Way.NAMESAKE:
        sign_piece(edits, piece_id, composer, arranger)
        return Placed(piece_id, one.active, ())
    suite = [replace(each, answer=answer) for each in _suite_of(one)]
    contents = {path: path.split("/")[0] for each in suite for path in each.paths}
    placed = place_import(edits, suite, contents)
    edits.show_changes()
    _move_uses(edits, one, placed, [each.movement is not None for each in suite])
    edits.show_changes()
    remove_piece(edits, piece_id)
    return placed


def _whole(find: Find, title: str, piece_id: str) -> Optional[Namesake]:
    """一首連同它的版本、樂章與分譜"""
    return next((each for each in namesakes(find, title) if each.piece.id == piece_id), None)


def _suite_of(one: Namesake) -> Tuple[PieceImport, ...]:
    """一首的內容當成要匯入的：整首的在前，再來每個樂章；檔的位置寫成「內容的 MD5/檔名」，已經在譜庫裡，不必再抄"""
    places: List[Optional[Movement]] = [None, *one.movements]
    found = []
    for movement in places:
        parts = [part for part in one.parts if part.movement_id == (movement.id if movement else "")]
        if movement is None and not parts and one.movements:
            continue
        rows = list(enumerate(parts))
        score = score_part(rows)
        found.append(PieceImport(
            one.piece.title, one.composer, _content(score[1].md5, "") if score else "",
            tuple(VoiceImport(part.instrument_name, _content(part.md5, part.instrument_name), part_headcount(part))
                  for _row, part in named_parts(rows)),
            tuple(_content(part.md5, part.notes) for part in parts if is_true(part.is_combined) and has_file(part)),
            one.piece.arranger, one.piece.form,
            movement_from(f"{movement.movement_number} {movement.name}".strip()) if movement else None,
        ))
    return tuple(found)


def _content(md5: str, name: str) -> str:
    """已經在譜庫裡的一份當成檔的位置；缺譜時為空字串"""
    return f"{md5}/{name}" if md5 else ""


def _move_uses(edits: SheetEdits, one: Namesake, placed: Placed, has_movement: List[bool]) -> None:
    """用到自己那一首的演出、外借與時長改指到放好的地方；那裡已經有時長的留著原本的

    Args:
        edits: 這次改動，放好的已經看得到
        one: 自己的那一首
        placed: 放到哪裡了
        has_movement: 每一處是不是樂章；順序同 placed.movement_ids
    """
    old = [movement.id for movement in one.movements]
    movements = {"": "", **dict(zip(old, (new for new, is_one in zip(placed.movement_ids, has_movement) if is_one)))}
    editions = {edition.id for edition in one.editions}
    timed = {
        (record["piece_id"], record["movement_id"]) for _row, record in numbered_records(edits.tables[SHEET_DURATIONS], SHEET_DURATIONS)
    }
    for sheet in (SHEET_PERFORMANCES, SHEET_LOANS, SHEET_DURATIONS):
        for row, record in numbered_records(edits.tables[sheet], sheet):
            if record.get("piece_id") != one.piece.id and record["edition_id"] not in editions:
                continue
            target = (placed.piece_id, movements.get(record.get("movement_id", ""), ""))
            if sheet == SHEET_DURATIONS and target in timed:
                continue
            values = {"piece_id": target[0], "movement_id": target[1], "edition_id": placed.edition_id if record["edition_id"] else ""}
            for column, value in values.items():
                if column in record and record[column] != value:
                    edits.set(sheet, row, column, value)
