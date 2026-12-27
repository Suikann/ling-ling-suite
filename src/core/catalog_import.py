# -*- coding: utf-8 -*-
"""
把一首新的曲目放進譜庫：要放什麼（PieceImport），與它是哪幾列（add_import）

檔案先由譜庫核心抄進譜庫，這裡只看內容的 MD5。

使用範例：
    chosen = PieceImport("望春風", "", "/u/00.pdf", (VoiceImport("梆笛", "/u/01.pdf"), VoiceImport("高胡", "")))
    piece_id = add_import(edits, chosen, {"/u/00.pdf": "9e10…", "/u/01.pdf": "77d2…"})
"""
import os
from dataclasses import dataclass
from typing import Mapping, Optional, Sequence, Tuple

from core.catalog_constants import SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_PARTS, SHEET_PIECES
from core.catalog_cuts import add_combined
from core.catalog_display import composer_named, text_key
from core.catalog_edits import SheetEdits
from core.catalog_models import Composer, Piece
from core.catalog_register import add_editions, add_score
from core.catalog_rows import read_models


class PieceExists(Exception):
    """譜庫已經有同名的一首，看不出是不是同一首"""


@dataclass(frozen=True)
class VoiceImport:
    """要放進樂器表的一個聲部

    Attributes:
        name: 聲部名稱
        path: 譜在使用者電腦上的位置；缺譜時為空字串
    """
    name: str
    path: str


@dataclass(frozen=True)
class PieceImport:
    """要放進譜庫的一首

    Attributes:
        title: 曲名
        composer: 作曲家；不知道時為空字串
        score: 總譜在使用者電腦上的位置；沒有時為空字串
        voices: 聲部，依樂器表的順序
        combined: 還沒切的合併譜
    """
    title: str
    composer: str
    score: str
    voices: Tuple[VoiceImport, ...]
    combined: Tuple[str, ...] = ()

    @property
    def paths(self) -> Tuple[str, ...]:
        """要抄進譜庫的檔"""
        return tuple(path for path in (self.score, *self.combined, *(voice.path for voice in self.voices)) if path)


def namesake(title: str, composer: str, pieces: Sequence[Piece], composers: Sequence[Composer]) -> Optional[Piece]:
    """譜庫裡同名、可能就是這一首的：兩邊都寫了作曲家而且不同的才確定不是

    Args:
        title: 要放進去的曲名
        composer: 作曲家（全名或簡稱都認）；不知道時為空字串
        pieces: 譜庫裡全部的曲目
        composers: 作曲家工作表的全部作曲家

    Returns:
        第一首可能就是的；沒有時為 None
    """
    names = {each.id: {text_key(each.name), text_key(each.name_short)} - {""} for each in composers}
    for piece in pieces:
        theirs = names.get(piece.composer_id, set())
        if text_key(piece.title) == text_key(title) and (not text_key(composer) or not theirs or text_key(composer) in theirs):
            return piece
    return None


def add_import(edits: SheetEdits, chosen: PieceImport, contents: Mapping[str, str]) -> str:
    """新增一首曲目、它的版本、總譜、合併譜與聲部

    Args:
        edits: 這次改動
        chosen: 要放什麼
        contents: 每個檔的位置 → 內容的 MD5

    Returns:
        曲目的編號

    Raises:
        PieceExists: 譜庫已經有同名的一首（namesake）
    """
    pieces = read_models(edits.tables[SHEET_PIECES], SHEET_PIECES, Piece)
    composers = read_models(edits.tables[SHEET_COMPOSERS], SHEET_COMPOSERS, Composer)
    title, composer = chosen.title.strip(), chosen.composer.strip()
    if namesake(title, composer, pieces, composers):
        raise PieceExists(title)
    known = composer_named(composer, composers)
    composer_id = known.id if known else edits.add(SHEET_COMPOSERS, {"name": composer}) if composer else ""
    piece_id, edition_id = edits.new_id(SHEET_PIECES), edits.new_id(SHEET_EDITIONS)
    add_editions(
        edits, [{"id": edition_id, "piece_id": piece_id}], [{"id": piece_id, "title": title, "composer_id": composer_id}],
    )
    if chosen.score:
        add_score(edits, edition_id, "", md5=contents[chosen.score])
    for path in chosen.combined:
        add_combined(edits, edition_id, "", contents[path], os.path.basename(path))
    for number, voice in enumerate(chosen.voices, start=1):
        edits.add(SHEET_PARTS, {
            "edition_id": edition_id, "instrument_name": voice.name.strip(), "sort_order": str(number),
            "md5": contents.get(voice.path, ""),
        })
    return piece_id
