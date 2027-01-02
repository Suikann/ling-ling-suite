# -*- coding: utf-8 -*-
"""
找曲目，與曲目清單怎麼排：曲目清單、挑另一首、演出加曲目都用這一套

打曲名、作曲家或樂章名稱的一部分就找得到，不看標點、空白、大小寫與順序：「秦兵馬俑幻想曲」找得到《幻想曲《秦・兵馬俑》》。
打的字從左邊切成一段一段，每一段都要整段出現在曲名、作曲家或同一個樂章裡；切得越少段越像。英文一個字是一整個，不拆成字母；
「台」與「臺」當成同一個字。曲名與作曲家就對得上的，一首一列；要靠樂章的，每個對得上的樂章一列（Found.movement）。

樂章的編號要整個相同，怎麼寫都行：「四季 2」「四季第二樂章」都是 Ⅱ，不會連 Ⅲ 也列。只打編號不算，要連曲名、作曲家或
樂章名稱一起打，才不會每一首的第二樂章都列出來。

有打字時像的在前面：段數少的、曲名開頭就是的、不靠樂章的，再照筆畫。沒打字時照 PieceOrder。

使用範例：
    from core.piece_search import PieceOrder, PieceSearch
    search = PieceSearch(core.view.pieces)              # 譜庫改了再建一次；打字時不必
    [found.title for found in search.found("太平山")]    # ["四季 Ⅱ 夏之夜——太平山下不夜城"]
    search.found(order=PieceOrder.COMPOSER, only_missing=True)
    search.found_places("春天")                          # 挑另一首：每個樂章、每個版本各一列
"""
from dataclasses import dataclass
from enum import Enum
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from core.catalog_view import MovementEntry, PieceEntry, PlaceEntry
from core.loose_words import loose_key, word_units
from core.movement_names import is_movement_numeral, movement_numeral, movement_title
from core.strokes import stroke_key

# 樂章編號最長寫成幾個字：第十二樂章
_NUMBER_UNITS = 5


class PieceOrder(Enum):
    """清單怎麼排"""
    TITLE = "title"        # 曲名的筆畫
    COMPOSER = "composer"  # 作曲家的筆畫，沒填的在最後
    ADDED = "added"        # 最近加入的在前


@dataclass(frozen=True)
class Found:
    """清單的一列

    Attributes:
        piece: 曲目
        movement: 靠哪個樂章找到的；整首時為 None
    """
    piece: PieceEntry
    movement: Optional[MovementEntry] = None

    @property
    def title(self) -> str:
        """第一行：曲名；靠樂章找到的寫到那個樂章"""
        return movement_title(self.piece.title, self.movement.number, self.movement.name) if self.movement else self.piece.title

    @property
    def missing(self) -> int:
        """缺幾份譜：靠樂章找到的，是那個樂章的"""
        return self.movement.missing if self.movement else self.piece.missing


@dataclass(frozen=True)
class FoundPlace:
    """挑一處時清單的一列：一首的一個樂章在一個版本裡，沒有分樂章時是整首

    Attributes:
        piece: 曲目
        at: 哪一處
    """
    piece: PieceEntry
    at: PlaceEntry

    @property
    def title(self) -> str:
        """曲名，寫到那個樂章：「春天 Ⅳ 水鄉綠野」"""
        return Found(self.piece, self.at.movement).title

    @property
    def is_whole(self) -> bool:
        """有分樂章的一首，整首自己的那一處"""
        return self.at.movement is None and bool(self.piece.movements)

    @property
    def has_editions(self) -> bool:
        """有兩個以上版本，要寫是哪一個"""
        return len({each.place.edition_id for each in self.piece.places}) > 1


class PieceSearch:
    """一份曲目清單，隨時可以找、可以換排法"""

    def __init__(self, pieces: Sequence[PieceEntry]):
        """
        Args:
            pieces: 每一首，依加入的先後
        """
        self._rows = [_Row(place, piece) for place, piece in enumerate(pieces)]

    def found(self, words: str = "", order: PieceOrder = PieceOrder.TITLE, only_missing: bool = False) -> List[Found]:
        """要列出來的每一列，由上到下

        Args:
            words: 打的字；空白或只有標點時列出全部
            order: 沒打字時怎麼排
            only_missing: 只列缺譜的；靠樂章找到的，要那個樂章缺
        """
        rows = [row for row in self._rows if row.piece.missing or not only_missing]
        typed = _Typed(words)
        if not typed.units:
            return [Found(row.piece) for row in sorted(rows, key=lambda row: row.place_in(order))]
        matches = [match for row in rows for match in row.matches(typed, only_missing)]
        return [found for _likeness, _row, found in sorted(matches, key=lambda match: (match[0], match[1].by_title))]

    def found_places(self, words: str = "") -> List[FoundPlace]:
        """挑一處時要列出來的每一列：每個樂章、每個版本各一列，先後同 found

        Args:
            words: 打的字；空白時列出全部
        """
        return [
            FoundPlace(found.piece, place) for found in self.found(words) for place in found.piece.places
            if found.movement is None or place.movement == found.movement
        ]


class _Typed:
    """打的字，切成一個一個字"""

    def __init__(self, words: str):
        """
        Args:
            words: 打的字
        """
        self.units = word_units(words)
        # 樂章編號 → 打的字裡哪幾段寫的是它（從第幾個字，到第幾個字之前）；只打了編號時不算
        self._numbers: Dict[str, List[Tuple[int, int]]] = {}
        for start in range(len(self.units)):
            for end in range(start + 1, min(start + _NUMBER_UNITS, len(self.units)) + 1):
                number = movement_numeral("".join(self.units[start:end]))
                if is_movement_numeral(number) and end - start < len(self.units):
                    self._numbers.setdefault(number, []).append((start, end))

    def pieces_in(self, fields: Sequence[str], number: str = "") -> int:
        """最少切成幾段，每一段才都出現在某個欄位裡，或整段就是樂章編號；有哪個字對不上時是 0

        Args:
            fields: 曲名、作曲家等（_plain）
            number: 樂章編號；不看時為空字串
        """
        ways = [_pieces_in(self.units, fields)]
        for start, end in self._numbers.get(number, ()):
            sides = [_pieces_in(side, fields) for side in (self.units[:start], self.units[end:]) if side]
            ways.append(1 + sum(sides) if all(sides) else 0)
        return min((needed for needed in ways if needed), default=0)


class _Row:
    """一首，先整理成比對與排序用的樣子"""

    def __init__(self, place: int, piece: PieceEntry):
        """
        Args:
            place: 第幾個加入的
            piece: 曲目
        """
        self.piece = piece
        self._place = place
        self._title = loose_key(piece.title + piece.form)  # 「春天組曲」找得到《春天》組曲
        self._fields = (self._title, loose_key(piece.composer), loose_key(piece.composer_full))
        # 每個樂章：要連它一起看的欄位，與整個相同才算的編號（編號欄寫的是名稱時當成欄位）
        self._movements = [
            (each, (*self._fields, loose_key(each.name)), each.number) if is_movement_numeral(each.number)
            else (each, (*self._fields, loose_key(each.name), loose_key(each.number)), "")
            for each in piece.movements
        ]
        title, composer = stroke_key(piece.title), stroke_key(piece.composer)
        self.by_title = (title, composer, place)
        self._by_composer = (not composer, composer, title, place)

    def place_in(self, order: PieceOrder) -> tuple:
        """這種排法下的排序鍵"""
        return {
            PieceOrder.TITLE: self.by_title, PieceOrder.COMPOSER: self._by_composer, PieceOrder.ADDED: (-self._place,),
        }[order]

    def matches(self, typed: _Typed, only_missing: bool) -> Iterator[Tuple[tuple, "_Row", Found]]:
        """這一首對得上的：（多像，這一首，要列的一列），越小越像；靠樂章才更像時列樂章，一樣像的每個都列"""
        whole = typed.pieces_in(self._fields)
        movements = [
            (typed.pieces_in(fields, number), each) for each, fields, number in self._movements
            if each.missing or not only_missing
        ]
        fewest = min((needed for needed, _each in movements if needed), default=0)
        if whole and (not fewest or whole <= fewest):
            yield (whole, not self._title.startswith("".join(typed.units)), False), self, Found(self.piece)
            return
        for needed, each in movements:
            if needed and needed == fewest:
                yield (needed, True, True), self, Found(self.piece, each)


def _pieces_in(units: Sequence[str], fields: Sequence[str]) -> int:
    """這些字最少切成幾段，每一段才都出現在某個欄位裡；有哪個字都沒有時是 0

    每次都切到最長就是最少段：一段對得上時，它的前半也對得上。
    """
    needed = start = 0
    while start < len(units):
        piece, end = "", start
        while end < len(units) and any(piece + units[end] in field for field in fields):
            piece += units[end]
            end += 1
        if end == start:
            return 0
        needed, start = needed + 1, end
    return needed
