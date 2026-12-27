# -*- coding: utf-8 -*-
"""
要匯入的跟譜庫裡的同名時怎麼辦：要不要問、問什麼、答了沒有（規格 #155 的〈匯入〉）

    - 譜庫已有同名而且有譜的一律問，沒有預設：就是它，換成修正過的；就是它，另一個版本；不是，只是同名
    - 同名的不只一首時先問是哪一首的；寫了作曲家、只對得上一首的，就是問那一首
    - 已有同名但還沒有譜的（先建的）不問，直接放進去；兩邊都寫了作曲家而且不同的不算
    - 同名是曲名一樣，「春天組曲」就是體裁寫著組曲的《春天》。差一點的（「漁舟唱晚新編」）只提示，不當成同一首

匯入一首、整批搬進來、把別處的併進譜庫都照這裡問。規則只讀內容，經 Find 取列：畫面用 in_rows，寫入時用 in_edits。

使用範例：
    asked = question(in_rows(state.rows), Wanted("四季", "", ""), Choice())
    asked.asks                       # Asks.WHICH
    [each.composer for each in asked.pieces]              # ["盧亮輝", "彭修文"]
    question(in_rows(state.rows), Wanted("四季", "", ""), Choice(piece_id="p2", way=Way.REPLACE, edition_id="e2")).answer
"""
from dataclasses import dataclass
from enum import Enum
from itertools import zip_longest
from typing import Callable, Collection, List, Mapping, Optional, Sequence, Tuple

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES,
)
from core.catalog_display import composer_name, edition_names, indistinct_piece, text_key
from core.catalog_edits import SheetEdits
from core.catalog_models import Composer, Edition, Movement, Part, Piece, sort_order_key
from core.catalog_register import active_edition
from core.catalog_rows import Rows, as_model
from core.catalog_voices import has_file
from core.loose_words import loose_key

# 新的那個版本在 edition_names 裡的鍵
_NEW = "new"
# 差一點的曲名最短幾個字才提示：「春」不會提示每一首有春字的
_SHORTEST_ALIKE = 2


class Way(Enum):
    """跟譜庫裡同名的那一首是什麼關係"""
    FILL = "fill"          # 就是它，它還沒有譜：直接放進去
    REPLACE = "replace"    # 就是它，換成修正過的
    EDITION = "edition"    # 就是它，另一個版本
    NAMESAKE = "namesake"  # 不是，只是同名


@dataclass(frozen=True)
class Answer:
    """決定好怎麼放

    Attributes:
        way: 是什麼關係
        piece_id: 就是哪一首；NAMESAKE 時為空字串
        edition_id: FILL、REPLACE 放進哪個版本；那一首還沒有版本時為空字串
        name: EDITION 時這一份叫什麼
        old_name: EDITION 時原本那一份叫什麼；原本就有名稱時為空字串
    """
    way: Way
    piece_id: str = ""
    edition_id: str = ""
    name: str = ""
    old_name: str = ""


@dataclass(frozen=True)
class Choice:
    """人選到哪裡了；還沒選的是 None

    Attributes:
        piece_id: 就是哪一首；都不是時為空字串
        way: 是什麼關係
        edition_id: 換掉哪個版本的
        name: 這一份叫什麼
        old_name: 原本那一份叫什麼
    """
    piece_id: Optional[str] = None
    way: Optional[Way] = None
    edition_id: str = ""
    name: str = ""
    old_name: str = ""


@dataclass(frozen=True)
class Wanted:
    """要放進來的是哪一首；不知道的為空字串

    Attributes:
        title: 曲名
        composer: 作曲家
        arranger: 編曲者
        itself: 它已經在譜庫裡時的編號（core/catalog_twins.py），不跟自己比；還沒放進來時為空字串
    """
    title: str
    composer: str = ""
    arranger: str = ""
    itself: str = ""


@dataclass(frozen=True)
class Namesake:
    """譜庫裡同名的一首

    Attributes:
        piece: 曲目
        composer: 作曲家；沒填時為空字串
        composers: 作曲家的全名與簡稱，比對用的寫法
        editions: 版本
        movements: 樂章，依順序
        parts: 全部版本的分譜列
    """
    piece: Piece
    composer: str
    composers: Tuple[str, ...]
    editions: Tuple[Edition, ...]
    movements: Tuple[Movement, ...]
    parts: Tuple[Part, ...]

    @property
    def has_scores(self) -> bool:
        """有譜：任何一個版本、任何一份都算"""
        return any(has_file(part) for part in self.parts)

    @property
    def active(self) -> str:
        """使用中的版本；一個版本都沒有時為空字串"""
        edition = active_edition(self.piece, self.editions)
        return edition.id if edition else ""

    @property
    def unnamed(self) -> Optional[Edition]:
        """再加一個版本時要補上名稱的：唯一的那個版本，還沒有名稱也沒有出版社"""
        sole = self.editions[0] if len(self.editions) == 1 else None
        return sole if sole and not edition_label(sole) else None


class Asks(Enum):
    """要問什麼"""
    NOTHING = "nothing"
    WHICH = "which"  # 是哪一首的
    WAY = "way"      # 是什麼關係


class Lacks(Enum):
    """選了，但還缺什麼才能放"""
    NOTHING = "nothing"
    CHOICE = "choice"          # 還沒選
    NAME = "name"              # 版本要有名稱
    SAME_NAME = "same_name"    # 跟別的版本同名
    WHOSE = "whose"            # 作曲家或編曲者至少一個
    SAME_PIECE = "same_piece"  # 跟譜庫裡的一首分不出來


@dataclass(frozen=True)
class Question:
    """要問什麼，與答了沒有

    Attributes:
        asks: 要問什麼
        pieces: 同名的：問是哪一首時是全部，問是什麼關係時只有那一首；不必問而直接放進去的也是那一首
        answer: 可以放了時怎麼放；沒有同名的、還不能放的都是 None
        lacks: 還缺什麼
    """
    asks: Asks
    pieces: Tuple[Namesake, ...] = ()
    answer: Optional[Answer] = None
    lacks: Lacks = Lacks.NOTHING


Row = Mapping[str, str]
# 取一張工作表的列：（工作表，看哪一欄，要哪些值）；欄是空字串時是全部
Find = Callable[[str, str, Collection[str]], Sequence[Row]]


def in_rows(rows: Rows) -> Find:
    """從譜庫的內容（CatalogState.rows）取列"""
    def find(sheet: str, column: str, values: Collection[str]) -> Sequence[Row]:
        """這一欄是這些值的列"""
        return [row for row in rows[sheet].values() if not column or row[column] in values]
    return find


def in_edits(edits: SheetEdits) -> Find:
    """從正在改的內容取列；已經放進來的改動要先 show_changes 才看得到"""
    def find(sheet: str, column: str, values: Collection[str]) -> Sequence[Row]:
        """這一欄是這些值的列"""
        names = SHEET_HEADERS[sheet]
        place = names.index(column) if column else 0
        return [
            dict(zip_longest(names, row[:len(names)], fillvalue="")) for row in edits.tables[sheet][1:]
            if row and (not column or len(row) > place and row[place] in values)
        ]
    return find


def edition_label(edition: Edition) -> str:
    """一個版本叫什麼：沒有填名稱的叫出版社；都沒有時為空字串"""
    return edition.edition_label.strip() or edition.publisher.strip()


def namesakes(find: Find, title: str) -> List[Namesake]:
    """譜庫裡同名的每一首，照譜庫的先後

    Args:
        find: 從哪裡取列
        title: 曲名；空白時沒有同名的
    """
    key = text_key(title)
    pieces = [as_model(row, Piece) for row in find(SHEET_PIECES, "", ()) if key and key in _titles(row)]
    if not pieces:
        return []
    ids = {piece.id for piece in pieces}
    composers = [as_model(row, Composer) for row in find(SHEET_COMPOSERS, "id", {piece.composer_id for piece in pieces})]
    editions = [as_model(row, Edition) for row in find(SHEET_EDITIONS, "piece_id", ids)]
    movements = [as_model(row, Movement) for row in find(SHEET_MOVEMENTS, "piece_id", ids)]
    parts = [as_model(row, Part) for row in find(SHEET_PARTS, "edition_id", {edition.id for edition in editions})]

    def whole(piece: Piece) -> Namesake:
        """一首連同它的版本、樂章與分譜"""
        own = tuple(each for each in editions if each.piece_id == piece.id)
        composer = next((each for each in composers if each.id == piece.composer_id), Composer())
        return Namesake(
            piece, composer_name(piece, composers),
            tuple(filter(None, (text_key(composer.name), text_key(composer.name_short)))), own,
            tuple(sorted((each for each in movements if each.piece_id == piece.id), key=lambda each: sort_order_key(each.sort_order))),
            tuple(part for part in parts if part.edition_id in {each.id for each in own}),
        )
    return [whole(piece) for piece in pieces]


def question(find: Find, wanted: Wanted, choice: Choice = Choice()) -> Question:
    """要問什麼、答了沒有

    Args:
        find: 從哪裡取列
        wanted: 要放進來的是哪一首
        choice: 人選到哪裡了；選的那一首已經不在時當成還沒選
    """
    found = _possible([
        each for each in namesakes(find, wanted.title) if each.piece.id != wanted.itself
    ], text_key(wanted.composer))
    chosen = next((each for each in found if each.piece.id == choice.piece_id), None)
    if not found:
        return Question(Asks.NOTHING)
    if len(found) > 1 and chosen is None:
        if choice.piece_id != "":
            return Question(Asks.WHICH, tuple(found), lacks=Lacks.CHOICE)
        return Question(Asks.WHICH, tuple(found), *_as_namesake(find, wanted))
    one = chosen or found[0]
    if not one.has_scores:
        return Question(Asks.NOTHING, (one,), Answer(Way.FILL, one.piece.id, one.active))
    if choice.way is Way.REPLACE and choice.edition_id in {each.id for each in one.editions}:
        return Question(Asks.WAY, (one,), Answer(Way.REPLACE, one.piece.id, choice.edition_id))
    if choice.way is Way.EDITION:
        return Question(Asks.WAY, (one,), *_as_edition(one, choice))
    if choice.way is Way.NAMESAKE:
        return Question(Asks.WAY, (one,), *_as_namesake(find, wanted))
    return Question(Asks.WAY, (one,), lacks=Lacks.CHOICE)


def alike_titles(find: Find, title: str) -> List[str]:
    """譜庫裡曲名差一點的：標點、空白、書名號不同，或一個包含另一個；只拿來提示，曲名一樣的不算

    Args:
        find: 從哪裡取列
        title: 要放進來的曲名
    """
    key, found = loose_key(title), []
    if len(key) < _SHORTEST_ALIKE:
        return []
    for row in find(SHEET_PIECES, "", ()):
        other = loose_key(row["title"])
        if len(other) >= _SHORTEST_ALIKE and (key in other or other in key):
            found.append(row["title"].strip())
    return list(dict.fromkeys(found))


def _titles(piece: Row) -> Tuple[str, ...]:
    """曲目的一列的曲名，比對用的寫法；有體裁的，連著寫的也是"""
    title, form = piece["title"].strip(), piece["form"].strip()
    return (text_key(title), text_key(title + form)) if form else (text_key(title),)


def _possible(found: Sequence[Namesake], composer: str) -> List[Namesake]:
    """同名的裡面可能是的

    寫了作曲家時：有對得上的就只看它們；都對不上時，沒寫作曲家的與有譜的還是要問，還沒有譜、作曲家又不同的不是。

    Args:
        found: 同名的
        composer: 作曲家，比對用的寫法；不知道時為空字串
    """
    if not composer:
        return list(found)
    exact = [each for each in found if composer in each.composers]
    return exact or [each for each in found if not each.composers or each.has_scores]


def _as_edition(one: Namesake, choice: Choice) -> Tuple[Optional[Answer], Lacks]:
    """當成另一個版本：每個版本都要有名稱，不能同名"""
    names = {each.id: edition_label(each) for each in one.editions}
    if one.unnamed:
        names[one.unnamed.id] = choice.old_name
    checked = edition_names({**names, _NEW: choice.name}, {_NEW, *([one.unnamed.id] if one.unnamed else [])})
    if checked.missing:
        return None, Lacks.NAME
    if checked.same:
        return None, Lacks.SAME_NAME
    old_name = choice.old_name.strip() if one.unnamed else ""
    return Answer(Way.EDITION, one.piece.id, name=choice.name.strip(), old_name=old_name), Lacks.NOTHING


def _as_namesake(find: Find, wanted: Wanted) -> Tuple[Optional[Answer], Lacks]:
    """當成只是同名：作曲家或編曲者要寫一個，而且跟譜庫裡的每一首都分得出來"""
    if not wanted.composer.strip() and not wanted.arranger.strip():
        return None, Lacks.WHOSE
    pieces = [as_model(row, Piece) for row in find(SHEET_PIECES, "", ())]
    composers = [as_model(row, Composer) for row in find(SHEET_COMPOSERS, "", ())]
    if indistinct_piece(wanted.title, wanted.composer, wanted.arranger, "", pieces, composers, wanted.itself):
        return None, Lacks.SAME_PIECE
    return Answer(Way.NAMESAKE), Lacks.NOTHING
