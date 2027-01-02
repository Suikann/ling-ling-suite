# -*- coding: utf-8 -*-
"""
兩台電腦都離線加了同一首：合在一起之後譜庫有兩首同名的，照匯入的規則問這是哪一種（core/catalog_namesakes.py）

由後來才讀到另一首的那一台問：它自己加的那一首還沒送出，另一首是這次才從 Google 讀到的。先送出的那一台那時已經送完，不會也問。
選了就是同一首的，把自己的那一首當成要匯入的放進另一首（core/catalog_import.py），用到它的演出、外借與人數改指過去，再刪掉它；
只是同名的，寫上作曲家或編曲者。都是一步，復原得回來。

合成一首時，自己那首填過的（備註、難度、出版社、時長……）另一首空著的補上；兩邊都填了而不同的是 Difference，要人選留哪一個，不默默丟。
「不可外借」有一邊標了就留著。自己的那首每一份譜另一首都有、內容也一樣，或根本還沒有譜的，不必問（plain_answer）。

自己的那一首有好幾個版本時，一個版本一個版本問（next_question），都答了才一次放好。沒登入時整理的那一份接上譜庫時，同名的也照這裡問
（core/catalog_arrivals.py），那時自己的那一首還不在譜庫裡（Twin.is_arriving）。

使用範例：
    twins = with_new_twins(state.twins, before.rows, base, state.rows)      # {"自己的那一首": "另一首"}
    entry, = open_twins(twins, rows)
    found = differences(edits, entry.piece_id, answer)                      # 兩邊寫的不一樣的
    settle_twin(edits, entry.piece_id, answer, picks={each.place: True for each in found})     # 都用自己的
    next_question(edits, entry.piece_id, [answer], choice)                 # 有好幾個版本時，第二個要問什麼
"""
from dataclasses import dataclass, replace
from typing import Dict, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from core.catalog_constants import (
    SHEET_CONCERT_HEADCOUNTS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_LOANS, SHEET_MOVEMENTS, SHEET_PARTS,
    SHEET_PERFORMANCES, SHEET_PIECES,
)
from core.catalog_conflicts import typed_keys
from core.catalog_display import text_key
from core.catalog_durations import DurationKey, PieceDurations, write_duration
from core.catalog_edits import SheetEdits
from core.catalog_import import (
    KeptScore, PieceExists, PieceImport, Placed, ScoreSource, VoiceImport, has_all, place_import, sign_piece,
)
from core.catalog_merge import cell_of
from core.catalog_models import Duration, Edition, Movement, Part, Piece, is_true
from core.catalog_namesakes import (
    Answer, Asks, Choice, Find, Namesake, Question, Wanted, Way, edition_label, in_edits, in_rows, namesake_of, next_edition, question,
    title_keys,
)
from core.catalog_rows import Row, Rows, as_model, numbered_records, read_models
from core.catalog_voices import has_file, named_parts, part_headcount, score_part
from core.instrument_book import InstrumentBook
from core.movement_guess import listed_movement
from core.publish_contents import LastPublished
from core.publish_state import moved_parts
from core.score_edits import remove_piece
from core.voice_edits import NotThere

# 合成一首時不看的欄：是哪一首、哪一處、先後，與只有程式看得懂的
_STRUCTURE: Mapping[str, Tuple[str, ...]] = {
    SHEET_PIECES: ("id", "title", "active_edition_id"),
    SHEET_EDITIONS: ("id", "piece_id"),
    SHEET_MOVEMENTS: ("id", "piece_id", "sort_order"),
    SHEET_PARTS: ("id", "edition_id", "movement_id", "instrument_name", "sort_order", "is_score", "is_combined", "md5"),
}
# 兩邊不同也不問、照另一首的：同一個樂章的編號只差寫法，其他兩欄人看不懂
_NEVER_ASKED = ((SHEET_MOVEMENTS, "movement_number"), (SHEET_EDITIONS, "source_folder_id"), (SHEET_PARTS, "status"))
_NOT_FOR_LOAN = "not_for_loan"
# 分譜的狀態沒有填時寫的
_NO_STATUS = "unknown"

# 兩邊不同的一處：（工作表，另一首的哪一列，哪幾欄）
DifferencePlace = Tuple[str, str, Tuple[str, ...]]


@dataclass(frozen=True)
class Difference:
    """合成一首時兩邊都填了、而且不同的一處

    Attributes:
        sheet: 哪張工作表
        keys: 哪幾欄；人數的三欄一起是一處
        mine: 自己那一首的那一列
        theirs: 另一首的那一列
    """
    sheet: str
    keys: Tuple[str, ...]
    mine: Row
    theirs: Row

    @property
    def place(self) -> DifferencePlace:
        """是哪一處，選的時候用它認"""
        return self.sheet, self.theirs["id"], self.keys


class Undecided(Exception):
    """還有兩邊不同的沒有選

    Attributes:
        differences: 是哪幾處
    """

    def __init__(self, differences: Sequence[Difference]):
        """
        Args:
            differences: 是哪幾處
        """
        super().__init__(len(differences))
        self.differences = tuple(differences)


@dataclass(frozen=True)
class OwnEdition:
    """自己的那一首的一個版本

    Attributes:
        name: 叫什麼：版本名稱，沒有就出版社；都沒有時為空字串
        suite: 它的內容，當成要匯入的；分樂章時每個樂章一個
    """
    name: str
    suite: Tuple[PieceImport, ...]

    @property
    def scores(self) -> int:
        """有幾份譜"""
        return sum(
            bool(source) for each in self.suite for source in (each.score, *each.combined, *(voice.path for voice in each.voices))
        )


@dataclass(frozen=True)
class Twin:
    """還沒說是哪一種的一首：這台電腦加的，別台也加了同名的

    Attributes:
        piece_id: 自己的那一首
        title: 曲名
        composer: 作曲家；沒寫時為空字串
        arranger: 編曲者；沒寫時為空字串
        form: 體裁；沒寫時為空字串
        editions: 它的每個版本，使用中的在前；至少一個
        is_arriving: 沒登入時整理的，還沒放進譜庫
    """
    piece_id: str
    title: str
    composer: str
    arranger: str
    form: str
    editions: Tuple[OwnEdition, ...]
    is_arriving: bool = False

    def wanted(self, composer: str, arranger: str) -> Wanted:
        """跟譜庫裡的比（question），作曲家與編曲者照人現在打的"""
        return Wanted(self.title, composer, arranger, self.piece_id, self.form)

    @property
    def suite(self) -> Tuple[PieceImport, ...]:
        """使用中的那個版本的內容"""
        return self.editions[0].suite


class _Side(NamedTuple):
    """自己那一首的一處：整首或一個樂章，與它的分譜列"""
    movement: Optional[Movement]
    score: Optional[Part]
    combined: Tuple[Part, ...]
    voices: Tuple[Part, ...]


def with_new_twins(twins: Mapping[str, str], before: Rows, base: Rows, after: Rows) -> Dict[str, str]:
    """跟 Google 上的合在一起之後，記下多出來的同名的

    Args:
        twins: 已經記下的：自己的那一首 → 另一首
        before: 合在一起之前，這台電腦的內容
        base: 上次同步時的樣子
        after: 合好的
    """
    pieces = {row_id: title_keys(row["title"], row["form"]) for row_id, row in after[SHEET_PIECES].items()}
    theirs = [piece_id for piece_id in pieces if piece_id not in before[SHEET_PIECES] and piece_id not in base[SHEET_PIECES]]
    if not theirs:
        return dict(twins)
    mine = [piece_id for piece_id in before[SHEET_PIECES] if piece_id in pieces and piece_id not in base[SHEET_PIECES]]
    found = {}
    for piece_id in mine:
        other = next((each for each in theirs if pieces[each] & pieces[piece_id]), None)
        if other is not None:
            found[piece_id] = other
    return {**found, **twins}


def open_twins(twins: Mapping[str, str], rows: Rows) -> List[Twin]:
    """還要問的：另一首還在、照匯入的規則（question）真的有東西可以選

    Args:
        twins: 記下的（with_new_twins）
        rows: 現在的內容
    """
    find, found = in_rows(rows), []
    for piece_id, other in twins.items():
        one = namesake_of(find, piece_id)
        if one is not None and other in {each.piece.id for each in _asked(find, one).pieces}:
            found.append(_twin(one))
    return found


def arriving_twin(rows: Rows, piece_id: str) -> Twin:
    """沒登入時整理的一首，跟譜庫裡的同名

    Args:
        rows: 沒登入時整理的那一份
        piece_id: 哪一首
    """
    return replace(_twin(namesake_of(in_rows(rows), piece_id)), is_arriving=True)


def _twin(one: Namesake) -> Twin:
    """自己的那一首"""
    return Twin(
        one.piece.id, one.piece.title.strip(), one.composer, one.piece.arranger.strip(), one.piece.form.strip(),
        tuple(OwnEdition("".join(map(edition_label, own.editions)), _suite_of(own)) for own in _each_edition(one)),
    )


def plain_answer(find: Find, book: InstrumentBook, piece_id: str, other_id: str) -> Optional[Answer]:
    """不必問就知道怎麼放的：另一首還沒有譜；自己的還沒有譜，或每一份另一首都有、內容也一樣。其他的是 None

    Args:
        find: 從哪裡取列
        book: 譜庫的樂器對照
        piece_id: 自己的那一首
        other_id: 別台加的那一首
    """
    one = namesake_of(find, piece_id)
    asked = _asked(find, one) if one is not None and len(one.editions) < 2 else Question(Asks.NOTHING)
    if [each.piece.id for each in asked.pieces] != [other_id]:
        return None  # 不在了、不算同名，或同名的不只一首
    if asked.asks is Asks.NOTHING:
        return asked.answer
    other, suite = asked.pieces[0], _suite_of(one)
    for edition_id in (other.active, *(each.id for each in other.editions)):
        if not one.has_scores or has_all(other, edition_id, suite, book):
            return Answer(Way.KEEP, other.piece.id, edition_id)
    return None


def next_question(edits: SheetEdits, piece_id: str, answers: Sequence[Answer], choice: Choice) -> Question:
    """自己的那一首有好幾個版本，前面幾個答好了，下一個版本要問什麼；edits 用過就丟，不要套用。例外同 settle_twin

    Args:
        edits: 這次改動
        piece_id: 自己的那一首
        answers: 前面每個版本怎麼放，先後同 Twin.editions；就是同一首的才會有下一個
        choice: 這個版本人選到哪裡了
    """
    placed = _joined(edits, _mine(edits, piece_id), answers, {}).placed
    edits.show_changes()
    return next_edition(namesake_of(in_edits(edits), placed[0].piece_id), {each.edition_id for each in placed}, choice)


def differences(edits: SheetEdits, piece_id: str, answer: Answer, others: Sequence[Answer] = ()) -> Tuple[Difference, ...]:
    """照選的放好會有哪幾處兩邊不同；edits 用過就丟，不要套用。others 與例外同 settle_twin"""
    if answer.way is Way.NAMESAKE:
        return ()
    return tuple(_joined(edits, _mine(edits, piece_id), (answer, *others), {}).differences)


def settle_twin(
    edits: SheetEdits, piece_id: str, answer: Answer, composer: str = "", arranger: str = "",
    picks: Optional[Mapping[DifferencePlace, bool]] = None, others: Sequence[Answer] = (),
) -> Placed:
    """照選的放好

    Args:
        edits: 這次改動
        piece_id: 自己的那一首
        answer: 跟另一首是什麼關係
        composer: 只是同名時，自己的那一首的作曲家
        arranger: 只是同名時，它的編曲者
        picks: 兩邊不同的（Difference.place）用不用自己的
        others: 自己的那一首還有別的版本時，它們各怎麼放，先後同 Twin.editions

    Returns:
        放到哪裡了；有好幾個版本時是第一個的

    Raises:
        NotThere: 自己的那一首、選的那一首或版本已經不在
        PieceExists: 照選的放會分不出來；或有版本還沒說怎麼放
        Undecided: 有兩邊不同的沒有選
    """
    one, picks = _mine(edits, piece_id), picks or {}
    if answer.way is Way.NAMESAKE:
        sign_piece(edits, piece_id, composer, arranger)
        return Placed(piece_id, one.active, ())
    if len(others) + 1 != len(_each_edition(one)):
        raise PieceExists(one.piece.title.strip())
    joined = _joined(edits, one, (answer, *others), picks)
    left = [each for each in joined.differences if each.place not in picks]
    if left:
        raise Undecided(left)
    edits.show_changes()
    remove_piece(edits, piece_id)
    return joined.placed[0]


def _mine(edits: SheetEdits, piece_id: str) -> Namesake:
    """自己的那一首；不在時丟出 NotThere"""
    one = namesake_of(in_edits(edits), piece_id)
    if one is None:
        raise NotThere(piece_id)
    return one


def _asked(find: Find, one: Namesake) -> Question:
    """照匯入的規則，自己的那一首要問什麼；還沒選"""
    return question(find, Wanted(one.piece.title, one.composer, one.piece.arranger, one.piece.id, one.piece.form))


# --- 內容 ---

def _sides(one: Namesake) -> List[_Side]:
    """一首的每一處：整首的在前，再來每個樂章；分樂章而整首沒有東西的不算"""
    found = []
    for movement in (None, *one.movements):
        parts = [part for part in one.parts if part.movement_id == (movement.id if movement else "")]
        if movement is not None or parts or not one.movements:
            rows = list(enumerate(parts))
            score = score_part(rows)
            found.append(_Side(
                movement, score[1] if score and has_file(score[1]) else None,
                tuple(part for part in parts if is_true(part.is_combined) and has_file(part)), tuple(part for _row, part in named_parts(rows)),
            ))
    return found


def _each_edition(one: Namesake) -> List[Namesake]:
    """自己的那一首，一個版本一份，使用中的在前；還沒有版本的就是它自己"""
    editions = sorted(one.editions, key=lambda each: each.id != one.active)
    return [
        replace(one, editions=(edition,), parts=tuple(part for part in one.parts if part.edition_id == edition.id)) for edition in editions
    ] or [one]


def _suite_of(one: Namesake) -> Tuple[PieceImport, ...]:
    """一首（只有一個版本的）的內容當成要匯入的，先後同 _sides"""
    return tuple(PieceImport(
        one.piece.title, one.composer, _kept(side.score) if side.score else "",
        tuple(VoiceImport(part.instrument_name, _kept(part), part_headcount(part)) for part in side.voices),
        tuple(map(_kept, side.combined)), one.piece.arranger, one.piece.form, 
        listed_movement(side.movement.movement_number, side.movement.name) if side.movement else None,
    ) for side in _sides(one))


def _kept(part: Part) -> ScoreSource:
    """一列的譜，已經在譜庫裡；缺譜時為空字串"""
    return KeptScore(part.md5, part.notes) if part.md5 else ""


# --- 合成一首 ---

class _Joined(NamedTuple):
    """放在一起了：每個版本放到哪裡，與兩邊不同的，連同選過的"""
    placed: List[Placed]
    differences: List[Difference]


def _joined(edits: SheetEdits, one: Namesake, answers: Sequence[Answer], picks: Mapping[DifferencePlace, bool]) -> _Joined:
    """把自己的那一首放進另一首，填過的帶過去；自己的那一首還在

    Args:
        edits: 這次改動
        one: 自己的那一首
        answers: 前幾個版本各怎麼放；只放這幾個

    Raises:
        PieceExists: 兩個版本放進了同一個，前面那個會不見；或不是放進同一首
        NotThere: 同 place_import
    """
    placed: List[Placed] = []
    found: Dict[DifferencePlace, Difference] = {}  # 整首的每個版本都會比到一次
    for own, answer in zip(_each_edition(one), answers):
        place = place_import(edits, [replace(each, answer=answer) for each in _suite_of(own)], {})
        if any(each.piece_id != place.piece_id or each.edition_id == place.edition_id for each in placed):
            raise PieceExists(one.piece.title.strip())
        placed.append(place)
        edits.show_changes()
        for each in (*_carry(edits, own, place, answer, picks), *_carry_durations(edits, own, place, picks)):
            found.setdefault(each.place, each)
        _move_uses(edits, own, place)
    return _Joined(placed, list(found.values()))


def _pairs(one: Namesake, placed: Placed) -> Iterator[Tuple[str, str, str]]:
    """自己那一首的每一列放到了哪一列：（工作表，自己的，放好的）；合併譜的備註是檔名，放的時候就帶過去了"""
    yield SHEET_PIECES, one.piece.id, placed.piece_id
    if one.editions:
        yield SHEET_EDITIONS, one.editions[0].id, placed.edition_id
    for side, movement_id, parts in zip(_sides(one), placed.movement_ids, placed.parts):
        if side.movement:
            yield SHEET_MOVEMENTS, side.movement.id, movement_id
        if side.score:
            yield SHEET_PARTS, side.score.id, parts.score
        for part, part_id in zip(side.voices, parts.voices):
            yield SHEET_PARTS, part.id, part_id


def _carry(
    edits: SheetEdits, one: Namesake, placed: Placed, answer: Answer, picks: Mapping[DifferencePlace, bool],
) -> List[Difference]:
    """把填過的帶過去：另一首空著的補上，兩邊不同的照選的；回傳兩邊不同的"""
    found = []
    tables = {
        sheet: {record["id"]: (row, record) for row, record in numbered_records(edits.tables[sheet], sheet)} for sheet in _STRUCTURE
    }
    for sheet, own_id, other_id in _pairs(one, placed):
        (_row, mine), (row, theirs) = tables[sheet][own_id], tables[sheet][other_id]
        for keys in dict.fromkeys(cell_of(sheet, key) for key in typed_keys(sheet) if key not in _STRUCTURE[sheet]):
            is_new_name = answer.way is Way.EDITION and (sheet, keys[0]) == (SHEET_EDITIONS, "edition_label")  # 剛剛才取的
            is_in_title = keys == ("form",) and text_key(theirs["title"]) not in title_keys(mine["title"], "")  # 那邊連著寫「春天組曲」
            if is_new_name or is_in_title or not _is_filled(sheet, keys, mine) or _is_same(sheet, keys, mine, theirs):
                continue
            takes_mine = not _is_filled(sheet, keys, theirs)
            if not takes_mine and (sheet, keys[0]) not in _NEVER_ASKED:
                difference = Difference(sheet, keys, mine, theirs)
                takes_mine = picks.get(difference.place, False)
                found.append(difference)
            for key in keys if takes_mine else ():
                edits.set(sheet, row, key, mine[key])
    return found


def _is_filled(sheet: str, keys: Tuple[str, ...], row: Row) -> bool:
    """這一處填過；「不可外借」只有標了才算"""
    if keys[0] == _NOT_FOR_LOAN:
        return is_true(row[_NOT_FOR_LOAN])
    return any(row[key].strip() and (sheet, key, row[key]) != (SHEET_PARTS, "status", _NO_STATUS) for key in keys)


def _is_same(sheet: str, keys: Tuple[str, ...], mine: Row, theirs: Row) -> bool:
    """兩邊寫的是同一件事：不看大小寫與前後空白，人數看是幾個人"""
    if sheet == SHEET_PARTS and len(keys) > 1:
        return part_headcount(as_model(mine, Part)) == part_headcount(as_model(theirs, Part))
    return all(text_key(mine[key]) == text_key(theirs[key]) for key in keys)


def _carry_durations(
    edits: SheetEdits, one: Namesake, placed: Placed, picks: Mapping[DifferencePlace, bool],
) -> List[Difference]:
    """整首與每個樂章的時長，同 _carry"""
    durations = PieceDurations(
        [(row, as_model(record, Duration)) for row, record in numbered_records(edits.tables[SHEET_DURATIONS], SHEET_DURATIONS)],
        *(read_models(edits.tables[sheet], sheet, model)
          for sheet, model in ((SHEET_PIECES, Piece), (SHEET_EDITIONS, Edition), (SHEET_MOVEMENTS, Movement))),
    )

    def written(key: DurationKey) -> Optional[Duration]:
        """填過的那一列"""
        return next((line for _row, line in durations.rows(key) if line.seconds.strip()), None)
    found, movements = [], [("", "")] + [
        (side.movement.id, movement_id) for side, movement_id in zip(_sides(one), placed.movement_ids) if side.movement
    ]
    for own_id, other_id in movements:
        key = durations.key(placed.piece_id, other_id)
        mine, theirs = written(durations.key(one.piece.id, own_id)), written(key)
        if mine is None or theirs is not None and theirs.seconds.strip() == mine.seconds.strip():
            continue
        takes_mine = theirs is None
        if theirs is not None:
            sides = [{"id": theirs.id, "movement_id": other_id, "piece_id": placed.piece_id, "seconds": each.seconds} for each in (mine, theirs)]
            difference = Difference(SHEET_DURATIONS, ("seconds",), *sides)
            takes_mine = picks.get(difference.place, False)
            found.append(difference)
        if takes_mine:
            write_duration(edits, durations, key, placed.piece_id, placed.edition_id, int(mine.seconds))
    return found


def _move_uses(edits: SheetEdits, one: Namesake, placed: Placed) -> None:
    """用到自己那一首的演出、外借與這場人數改指到放好的地方

    Args:
        edits: 這次改動，放好的已經看得到
        one: 自己的那一首
        placed: 放到哪裡了
    """
    moved = {own_id: other_id for _sheet, own_id, other_id in _pairs(one, placed)}
    for sheet, keys in (
        (SHEET_PERFORMANCES, ("piece_id", "edition_id", "movement_id")), (SHEET_LOANS, ("edition_id", "piece_id")),
        (SHEET_CONCERT_HEADCOUNTS, ("part_id",)),
    ):
        for row, record in numbered_records(edits.tables[sheet], sheet):
            for key in keys:
                if record[key] in moved:
                    edits.set(sheet, row, key, moved[record[key]])
            # 第二個版本以後，曲目在放第一個版本時就改指過去了
            if sheet == SHEET_PERFORMANCES and record["piece_id"] in (*moved, placed.piece_id):
                _move_published(edits, row, record, moved)


def _move_published(edits: SheetEdits, row: int, played: Row, moved: Mapping[str, str]) -> None:
    """發過的一首：華夏上的聲部、上次發的內容，認的是放好之後的分譜與樂章，才不會當成沒發過又發一份

    Args:
        edits: 這次改動
        row: 演出紀錄的列號
        played: 那一列
        moved: 原本的編號 → 放到哪裡了
    """
    last = LastPublished.from_cell(played["published"])
    cells = {"huaxia_parts": moved_parts(played["huaxia_parts"], moved), "published": last.moved(moved).to_cell() if last else ""}
    for column, cell in cells.items():
        if cell and cell != played[column]:
            edits.set(SHEET_PERFORMANCES, row, column, cell)
