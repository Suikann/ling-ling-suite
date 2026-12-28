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
from typing import Callable, Collection, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from core.catalog_constants import (
    SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES,
)
from core.catalog_display import composer_name, edition_names, text_key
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
    KEEP = "keep"          # 就是它，留著它的譜，它缺的才補上；兩台都加了同一首時才問（core/catalog_twins.py）
    EDITION = "edition"    # 就是它，另一個版本
    NAMESAKE = "namesake"  # 不是，只是同名


@dataclass(frozen=True)
class Answer:
    """決定好怎麼放

    Attributes:
        way: 是什麼關係
        piece_id: 就是哪一首；NAMESAKE 時為空字串
        edition_id: FILL、REPLACE、KEEP 放進哪個版本；那一首還沒有版本時為空字串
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

    選過的那一首以編號認：別處改了它的曲名也還是它。之後改寫作曲家而變成別首的，選的先不算，改回來又算；版本的名稱一直留著。

    Attributes:
        piece_id: 就是哪一首；都不是時為空字串
        way: 是什麼關係
        edition_id: 換掉哪個版本的
        name: 這一份叫什麼
        old_name: 原本那一份叫什麼
        composer: 選的時候作曲家寫什麼
    """
    piece_id: Optional[str] = None
    way: Optional[Way] = None
    edition_id: str = ""
    name: str = ""
    old_name: str = ""
    composer: str = ""


@dataclass(frozen=True)
class Wanted:
    """要放進來的是哪一首；不知道的為空字串

    Attributes:
        title: 曲名
        composer: 作曲家
        arranger: 編曲者
        itself: 它已經在譜庫裡時的編號（core/catalog_twins.py），不跟自己比；還沒放進來時為空字串
        form: 體裁：《春天》組曲跟譜庫的「春天組曲」是同名的
    """
    title: str
    composer: str = ""
    arranger: str = ""
    itself: str = ""
    form: str = ""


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
    GONE = "gone"    # 選過的那一首不在了，也沒有別首同名的：要不要當成新的一首


class Lacks(Enum):
    """選了，但還缺什麼才能放"""
    NOTHING = "nothing"
    CHOICE = "choice"          # 還沒選
    GONE = "gone"              # 選過的那一首不在了，要再選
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
        taken: 那一首的這幾個版本，自己前面的版本已經放進去了，不能再選（next_edition）
    """
    asks: Asks
    pieces: Tuple[Namesake, ...] = ()
    answer: Optional[Answer] = None
    lacks: Lacks = Lacks.NOTHING
    taken: FrozenSet[str] = frozenset()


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


def title_keys(title: str, form: str) -> FrozenSet[str]:
    """曲名比對用的寫法；有體裁的，連著寫的也是。有一個一樣就是同名；沒有曲名的是空的"""
    return frozenset(filter(None, (text_key(title), text_key(title.strip() + form.strip())))) if title.strip() else frozenset()


def namesakes(find: Find, title: str, form: str = "") -> List[Namesake]:
    """譜庫裡同名的每一首，照譜庫的先後

    Args:
        find: 從哪裡取列
        title: 曲名；空白時沒有同名的
        form: 體裁
    """
    keys = title_keys(title, form)
    pieces = [as_model(row, Piece) for row in find(SHEET_PIECES, "", ()) if keys & title_keys(row["title"], row["form"])]
    return _whole(find, pieces)


def namesake_of(find: Find, piece_id: str) -> Optional[Namesake]:
    """譜庫裡的這一首，不管叫什麼；已經不在時為 None"""
    return next(iter(_whole(find, [as_model(row, Piece) for row in find(SHEET_PIECES, "id", (piece_id,))])), None)


def _whole(find: Find, pieces: Sequence[Piece]) -> List[Namesake]:
    """這幾首連同它們的版本、樂章與分譜"""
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


def is_same_piece(find: Find, wanted: Wanted, distinction: str = "") -> bool:
    """跟譜庫裡的一首分不出來：曲名（連同體裁）、作曲家、編曲者與區別都相同"""
    composer, others = text_key(wanted.composer), (text_key(wanted.arranger), text_key(distinction))
    return any(
        each.piece.id != wanted.itself and others == (text_key(each.piece.arranger), text_key(each.piece.distinction))
        and (composer in each.composers if each.composers else not composer)
        for each in namesakes(find, wanted.title, wanted.form)
    )


def question(find: Find, wanted: Wanted, choice: Choice = Choice()) -> Question:
    """要問什麼、答了沒有

    Args:
        find: 從哪裡取列
        wanted: 要放進來的是哪一首
        choice: 人選到哪裡了；選的那一首已經不在時 lacks 是 GONE，要再選一次
    """
    found = _possible([
        each for each in namesakes(find, wanted.title, wanted.form) if each.piece.id != wanted.itself
    ], text_key(wanted.composer))
    picked = next((each for each in found if each.piece.id == choice.piece_id), None) or (
        namesake_of(find, choice.piece_id) if choice.piece_id else None)
    if picked is not None and not _is_still(picked, wanted, choice):
        picked, choice = None, Choice()
    is_gone = bool(choice.piece_id) and picked is None
    if not found and picked is None:
        return Question(Asks.GONE, lacks=Lacks.GONE) if is_gone else Question(Asks.NOTHING)
    if len(found) > 1 and picked is None:
        if choice.piece_id != "":
            return Question(Asks.WHICH, tuple(found), lacks=Lacks.GONE if is_gone else Lacks.CHOICE)
        return Question(Asks.WHICH, tuple(found), *_as_namesake(find, wanted))
    one = picked or found[0]
    if is_gone:
        return Question(Asks.WAY, (one,), lacks=Lacks.GONE)
    if not one.has_scores and choice.way is not Way.NAMESAKE:
        return Question(Asks.NOTHING, (one,), Answer(Way.FILL, one.piece.id, one.active))
    if choice.way in (Way.REPLACE, Way.KEEP) and choice.edition_id in {each.id for each in one.editions}:
        return Question(Asks.WAY, (one,), Answer(choice.way, one.piece.id, choice.edition_id))
    if choice.way is Way.EDITION:
        return Question(Asks.WAY, (one,), *_as_edition(one, choice))
    if choice.way is Way.NAMESAKE:
        return Question(Asks.WAY, (one,), *_as_namesake(find, wanted))
    return Question(Asks.WAY, (one,), lacks=Lacks.CHOICE)


def next_edition(one: Namesake, taken: Collection[str], choice: Choice) -> Question:
    """自己那一首有好幾個版本、前面的已經放進 one 了，下一個版本要問什麼：換掉它的哪個版本、留著它的，或再加一個

    Args:
        one: 就是這一首，前面的版本已經放進去
        taken: 前面的版本放在哪幾個；再換掉就不見了，不能選
        choice: 人選到哪裡了
    """
    pieces, taken = (one,), frozenset(taken)
    if choice.way in (Way.REPLACE, Way.KEEP) and choice.edition_id in {each.id for each in one.editions} - taken:
        return Question(Asks.WAY, pieces, Answer(choice.way, one.piece.id, choice.edition_id), taken=taken)
    if choice.way is Way.EDITION:
        return Question(Asks.WAY, pieces, *_as_edition(one, choice), taken=taken)
    return Question(Asks.WAY, pieces, lacks=Lacks.CHOICE, taken=taken)


def _is_still(picked: Namesake, wanted: Wanted, choice: Choice) -> bool:
    """選過的還算數：作曲家跟選的時候寫的一樣，或寫的就是那一首的；那一首沒有寫的，寫誰都還是它"""
    composer = text_key(wanted.composer)
    return composer == text_key(choice.composer) or not picked.composers or composer in picked.composers


@dataclass(frozen=True)
class Alike:
    """譜庫裡容易弄混、但不是同一首的

    Attributes:
        piece: 哪一首
        is_same_title: 曲名一樣，是別人的；不是時是曲名差一點
    """
    piece: Namesake
    is_same_title: bool


def alike_pieces(find: Find, wanted: Wanted) -> List[Alike]:
    """譜庫裡容易弄混的，只拿來提示：曲名一樣的在前；再來是標點、空白、書名號不同，或一個包含另一個的

    Args:
        find: 從哪裡取列
        wanted: 要放進來的是哪一首，跟譜庫裡的都不算同一首（question 沒有要問的）
    """
    key = loose_key(wanted.title)
    if len(key) < _SHORTEST_ALIKE:
        return []
    alike = {
        row["id"]: as_model(row, Piece) for row in find(SHEET_PIECES, "", ())
        if len(other := loose_key(row["title"])) >= _SHORTEST_ALIKE and (key in other or other in key) and row["id"] != wanted.itself
    }
    keys = title_keys(wanted.title, wanted.form)
    found = [Alike(each, bool(keys & title_keys(each.piece.title, each.piece.form))) for each in _whole(find, list(alike.values()))]
    return sorted(found, key=lambda each: not each.is_same_title)


class Titles:
    """譜庫每一首的曲名：一次看很多首時先問它，不必問的就跳過，不替每一首都把整個譜庫看一遍"""

    def __init__(self, find: Find):
        """
        Args:
            find: 從哪裡取列
        """
        rows = find(SHEET_PIECES, "", ())
        self._keys = frozenset(key for row in rows for key in title_keys(row["title"], row["form"]))
        self._loose = frozenset(key for key in (loose_key(row["title"]) for row in rows) if len(key) >= _SHORTEST_ALIKE)

    def has(self, wanted: Wanted) -> bool:
        """有同名的（namesakes）"""
        return bool(self._keys & title_keys(wanted.title, wanted.form))

    def has_alike(self, wanted: Wanted) -> bool:
        """有容易弄混的（alike_pieces）；連同名的都算"""
        key = loose_key(wanted.title)
        return len(key) >= _SHORTEST_ALIKE and any(key in other or other in key for other in self._loose)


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
    if is_same_piece(find, wanted):
        return None, Lacks.SAME_PIECE
    return Answer(Way.NAMESAKE), Lacks.NOTHING
