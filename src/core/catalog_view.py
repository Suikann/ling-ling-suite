# -*- coding: utf-8 -*-
"""
譜庫的檢視：某一刻的內容，畫面照它畫

交出來的都不會變；譜庫改了之後，譜庫核心交出另一份。一首缺幾份的算法跟譜庫目錄的曲目總覽相同（core/catalog_pages.py 的
missing_text）：每個版本、每個樂章，沒有譜的聲部與總譜各算一份，還沒有樂器表的不算。

使用範例：
    view = CatalogView(state)
    [(entry.title, entry.missing) for entry in view.pieces]
    piece = view.piece(view.pieces[0].id)
    [voice.name for voice in piece.voices if voice.missing]
"""
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from core.catalog_display import composer_name
from core.catalog_import import namesake
from core.catalog_models import Edition, Part, Piece
from core.catalog_pages import CatalogContent
from core.catalog_state import CatalogState
from core.catalog_voices import PlaceParts, has_file
from core.score_order import orchestra_of, section_of


@dataclass(frozen=True)
class PieceEntry:
    """曲目清單的一列

    Attributes:
        id: 曲目的編號
        title: 曲名
        composer: 作曲家；沒填時為空字串
        missing: 缺幾份譜
    """
    id: str
    title: str
    composer: str
    missing: int


@dataclass(frozen=True)
class VoiceEntry:
    """樂器表的一列

    Attributes:
        part_id: 分譜的編號；還沒有總譜那一列時為空字串
        number: 序號，從 1 起算；總譜是 0
        name: 聲部名稱；總譜是空字串
        section: 聲部組；認不得的樂器（未設定）與總譜是空字串
        md5: 譜的內容，以 CatalogCore.score_path 找到這台電腦上的檔
        missing: 缺譜
    """
    part_id: str
    number: int
    name: str
    section: str
    md5: str
    missing: bool


@dataclass(frozen=True)
class PieceView:
    """打開來看的一首

    Attributes:
        id: 曲目的編號
        title: 曲名
        composer: 作曲家；沒填時為空字串
        score: 總譜那一列；沒有樂器表也沒有總譜時不算缺
        voices: 樂器表，依總譜的順序；重名的也在
    """
    id: str
    title: str
    composer: str
    score: VoiceEntry
    voices: Tuple[VoiceEntry, ...]

    @property
    def missing(self) -> int:
        """缺幾份譜"""
        return sum(row.missing for row in (self.score, *self.voices))


class CatalogView:
    """某一刻的譜庫"""

    def __init__(self, state: CatalogState):
        """
        Args:
            state: 譜庫的內容
        """
        self._content = CatalogContent(state.tables(), state.locale)
        self._composers = list(self._content.composers.values())
        self._pieces: Dict[str, Piece] = {piece.id: piece for piece in self._content.pieces}
        self.pieces: Tuple[PieceEntry, ...] = tuple(
            PieceEntry(piece.id, piece.title.strip(), composer_name(piece, self._composers), self._missing(piece))
            for piece in self._content.pieces
        )

    def piece(self, piece_id: str) -> Optional[PieceView]:
        """打開一首：使用中的版本，整首有樂器表就是整首，否則第一個樂章；已經不在譜庫時為 None"""
        piece = self._pieces.get(piece_id)
        if piece is None:
            return None
        editions = self._content.editions_of.get(piece_id, [])
        edition = next((e for e in editions if e.id == piece.active_edition_id), editions[0] if editions else Edition())
        place = next(iter(self._content.voices.places(edition.id)), PlaceParts("", None, (), None, ()))
        orchestra = orchestra_of(part.instrument_name for part in place.named)
        return PieceView(
            piece.id, piece.title.strip(), composer_name(piece, self._composers),
            _entry(place.score or Part(), 0, "", missing=place.is_listed and not has_file(place.score)),
            tuple(
                _entry(part, number, section_of(part.instrument_name, orchestra), missing=not has_file(part))
                for number, part in enumerate(place.named, start=1)
            ),
        )

    def has(self, title: str, composer: str) -> bool:
        """譜庫已經有同名、可能就是這一首的（core/catalog_import.py 的 namesake）"""
        return namesake(title, composer, self._content.pieces, self._composers) is not None

    def _missing(self, piece: Piece) -> int:
        """一首缺幾份：全部版本、全部樂章加起來"""
        places: List[PlaceParts] = [
            place for edition in self._content.editions_of.get(piece.id, ())
            for place in self._content.voices.places(edition.id) if place.is_listed
        ]
        return sum(not has_file(part) for place in places for part in (place.score, *place.named))


def _entry(part: Part, number: int, section: str, missing: bool) -> VoiceEntry:
    """分譜的一列換成樂器表的一列"""
    return VoiceEntry(part.id, number, part.instrument_name.strip(), section, part.md5.strip(), missing)
