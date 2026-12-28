# -*- coding: utf-8 -*-
"""
把一首放進譜庫：要放什麼（PieceImport），與改哪幾列（place_import）

跟譜庫裡同名的怎麼放照人選的（core/catalog_namesakes.py 的 Answer）：新的一首、換成修正過的、另一個版本，或直接放進先建好、還沒有譜的。
換成修正過的只換內容，登記的 Drive 檔不動，跟換一份譜一樣（core/score_edits.py）；這次沒有的聲部留著原本的譜。一整套樂章一次放好。
檔案先由譜庫核心抄進譜庫，這裡只看內容的 MD5。

使用範例：
    chosen = PieceImport("望春風", "", "/u/00.pdf", (VoiceImport("梆笛", "/u/01.pdf"), VoiceImport("高胡", "")))
    placed = place_import(edits, [chosen], {"/u/00.pdf": "9e10…", "/u/01.pdf": "77d2…"})
    suite = [replace(chosen, title="四季", movement=movement_from(name)) for name in ("春", "夏", "秋", "冬")]
    place_import(edits, suite, contents).movement_ids
"""
import os
import unicodedata
from dataclasses import dataclass
from typing import Iterator, List, Mapping, NamedTuple, Optional, Sequence, Tuple, Union

from core.catalog_constants import SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_cuts import add_combined, noted_file_name
from core.catalog_display import composer_named, text_key
from core.catalog_edits import SheetEdits
from core.catalog_models import Composer, Movement, Part, Piece, is_true, sort_order_key
from core.catalog_namesakes import (
    Answer, Asks, Find, Namesake, Wanted, Way, edition_label, in_edits, is_same_piece, namesake_of, namesakes, question, title_keys,
)
from core.catalog_register import add_editions, add_score
from core.catalog_rows import numbered_records, read_models
from core.catalog_voices import has_file, headcount_cells, named_parts, part_headcount, score_part
from core.instrument_book import InstrumentBook
from core.instrument_edits import book_in
from core.models import Headcount
from core.movement_guess import MovementName, listed_movement, matching_movements, movement_order
from core.paths import name_key
from core.voice_edits import NotThere, parts_where, place_voice
from core.voice_names import voice_key


class PieceExists(Exception):
    """譜庫已經有同名的一首，要先問人；問過之後譜庫又變了也是"""


@dataclass(frozen=True)
class KeptScore:
    """已經在譜庫裡的一份，不必再抄進來

    Attributes:
        md5: 內容的 MD5
        name: 檔名；不知道時為空字串
    """
    md5: str
    name: str = ""


# 要放的一份譜：在使用者電腦上的位置，或已經在譜庫裡的；缺譜時為空字串
ScoreSource = Union[str, KeptScore]


@dataclass(frozen=True)
class VoiceImport:
    """要放進樂器表的一個聲部

    Attributes:
        name: 聲部名稱
        path: 它的譜
        headcount: 樂譜要求幾個人；不知道時沒有填
    """
    name: str
    path: ScoreSource
    headcount: Headcount = Headcount()


@dataclass(frozen=True)
class PieceImport:
    """要放進譜庫的一首，或一套裡的一個樂章

    Attributes:
        title: 曲名
        composer: 作曲家；不知道時為空字串
        score: 總譜；沒有時為空字串
        voices: 聲部，依樂器表的順序
        combined: 還沒切的合併譜
        arranger: 編曲者；不知道時為空字串
        form: 體裁（組曲、套曲）；不知道時為空字串
        movement: 哪個樂章；整首時為 None
        answer: 跟譜庫裡同名的怎麼放；沒有同名的、還沒問的是 None
    """
    title: str
    composer: str
    score: ScoreSource
    voices: Tuple[VoiceImport, ...]
    combined: Tuple[ScoreSource, ...] = ()
    arranger: str = ""
    form: str = ""
    movement: Optional[MovementName] = None
    answer: Optional[Answer] = None

    @property
    def wanted(self) -> Wanted:
        """是哪一首，跟譜庫裡的比"""
        return Wanted(self.title, self.composer, self.arranger, form=self.form)

    @property
    def paths(self) -> Tuple[str, ...]:
        """要抄進譜庫的檔"""
        return tuple(
            each for each in (self.score, *self.combined, *(voice.path for voice in self.voices)) if each and isinstance(each, str)
        )


@dataclass(frozen=True)
class PlacedParts:
    """一個 PieceImport 的每一份放在分譜的哪一列：總譜（沒有時為空字串）、合併譜與聲部，先後同 PieceImport"""
    score: str
    combined: Tuple[str, ...]
    voices: Tuple[str, ...]


@dataclass(frozen=True)
class Placed:
    """放到哪裡了

    Attributes:
        piece_id: 曲目
        edition_id: 版本
        movement_ids: 每一個 PieceImport 的樂章；整首的是空字串
        parts: 每一個 PieceImport 的每一份在哪一列
    """
    piece_id: str
    edition_id: str
    movement_ids: Tuple[str, ...]
    parts: Tuple[PlacedParts, ...] = ()


@dataclass(frozen=True)
class Changes:
    """換成修正過的會換掉什麼

    Attributes:
        replaced: 換幾份
        added: 多幾份：原本沒有的聲部，或原本缺譜的
        kept: 這次沒有、留著原本的譜的聲部，照譜庫選的語言寫；總譜是空字串
        kept_in: 一次放好幾個樂章時，kept 在哪幾個樂章；只放一處時是空的
        combined: 換掉還沒切的合併譜裡的哪幾份（檔名）
        more_combined: 多幾份還沒切的合併譜
        is_cut_first: 原本已經切好、這次放的是合併譜：切好才換得到每個聲部
    """
    replaced: int = 0
    added: int = 0
    kept: Tuple[str, ...] = ()
    kept_in: Tuple[str, ...] = ()
    combined: Tuple[str, ...] = ()
    more_combined: int = 0
    is_cut_first: bool = False


class _Pair(NamedTuple):
    """要放的一份，與它放在樂器表的哪一列

    Attributes:
        voice: 要放的；總譜與合併譜沒有名稱
        part: 原本的那一列；樂器表沒有時為 None
    """
    voice: VoiceImport
    part: Optional[Part]


class _Pairs(NamedTuple):
    """一處要放的每一份"""
    score: List[_Pair]  # 有總譜時一份，沒有時是空的
    combined: List[_Pair]
    voices: List[_Pair]


def place_import(edits: SheetEdits, several: Sequence[PieceImport], contents: Mapping[str, str]) -> Placed:
    """放進一首，或同一套的好幾個樂章

    Args:
        edits: 這次改動
        several: 要放什麼；曲名、作曲家與怎麼放以第一個的為準
        contents: 每個檔的位置 → 內容的 MD5

    Returns:
        放到哪裡了

    Raises:
        PieceExists: 譜庫已經有同名的一首，還沒問；或照選的放會分不出來。丟出例外時什麼都還沒改，可以接著放別首
        NotThere: 選的那一首、那個版本已經不在；同上
    """
    edits.show_changes()
    first = several[0]
    piece_id, edition_id = _target(edits, first)
    movement_ids = _movements(edits, piece_id, [each.movement for each in several])
    keeps = first.answer is not None and first.answer.way is Way.KEEP
    voices = [
        *(voice.name for each in several for voice in each.voices),
        *(part.instrument_name for _row, part in parts_where(edits, edition_id=edition_id)),
    ]
    parts = tuple(
        _put(edits, edition_id, movement_id, each, contents, keeps, voices) for each, movement_id in zip(several, movement_ids)
    )
    return Placed(piece_id, edition_id, tuple(movement_ids), parts)


def create_piece(edits: SheetEdits, title: str, composer: str, arranger: str) -> str:
    """先建一首還沒有譜的，回傳曲目的編號

    Raises:
        PieceExists: 跟譜庫裡同名的一首分不出來（is_taken）
    """
    if is_taken(in_edits(edits), Wanted(title, composer, arranger)):
        raise PieceExists(title.strip())
    return _new_piece(edits, PieceImport(title, composer, "", (), arranger=arranger))[0]


def sign_piece(edits: SheetEdits, piece_id: str, composer: str, arranger: str) -> None:
    """寫上一首的作曲家與編曲者，跟同名的才分得出來

    Raises:
        PieceExists: 寫了還是分不出來
    """
    row, record = next(
        (row, record) for row, record in numbered_records(edits.tables[SHEET_PIECES], SHEET_PIECES) if record["id"] == piece_id
    )
    if is_same_piece(in_edits(edits), Wanted(record["title"], composer, arranger, piece_id, record["form"]), record["distinction"]):
        raise PieceExists(record["title"].strip())
    edits.set(SHEET_PIECES, row, "composer_id", _composer_id(edits, composer))
    edits.set(SHEET_PIECES, row, "arranger", arranger.strip())


def is_taken(find: Find, wanted: Wanted) -> bool:
    """譜庫已有同名、分不出來的：兩邊只要有一邊沒寫作曲家，也算分不出來"""
    return not all(_is_other(wanted, each) for each in namesakes(find, wanted.title, wanted.form))


def changes_of(namesake: Namesake, edition_id: str, several: Sequence[PieceImport], book: InstrumentBook) -> Changes:
    """把一個版本換成修正過的會換掉什麼

    Args:
        namesake: 譜庫裡的那一首
        edition_id: 哪個版本
        several: 要放什麼；同一套時是每個樂章
        book: 譜庫的樂器對照：同一種樂器寫法不同也是同一個聲部
    """
    write = book.writer(part.instrument_name for part in namesake.parts if part.edition_id == edition_id)
    replaced = added = more_combined = 0
    kept: List[str] = []
    kept_in: List[str] = []
    combined: List[str] = []
    is_cut_first = False
    for movement, parts, found in _going(namesake, edition_id, several, book):
        pairs = [pair for pair in (*found.score, *found.voices) if pair.voice.path]
        going = {pair.part.id for pair in pairs if pair.part is not None and has_file(pair.part)}
        replaced += len(going)
        added += len(pairs) - len(going)
        named = [part for _place, part in named_parts(list(enumerate(parts))) if has_file(part)]
        if pairs:
            score = score_part(list(enumerate(parts)))
            has_old_score = score is not None and has_file(score[1]) and score[1].id not in going
            old = [*([""] if has_old_score else []), *(write(part.instrument_name) for part in named if part.id not in going)]
            kept += old
            if old and len(several) > 1:
                kept_in.append(movement)
        combined += [_name_of(pair.voice.path) for pair in found.combined if pair.part is not None]
        more_combined += sum(pair.part is None for pair in found.combined)
        is_cut_first |= bool(found.combined and named)
    return Changes(replaced, added, tuple(kept), tuple(kept_in), tuple(combined), more_combined, is_cut_first)


def has_all(namesake: Namesake, edition_id: str, several: Sequence[PieceImport], book: InstrumentBook) -> bool:
    """要放的每一份譜（都已經在譜庫裡，KeptScore）這個版本都有了，內容也一樣；參數同 changes_of"""
    return all(
        pair.part is not None and pair.part.md5 == pair.voice.path.md5
        for _movement, _parts, found in _going(namesake, edition_id, several, book)
        for pair in (*found.score, *found.combined, *found.voices) if pair.voice.path
    )


def _going(
    namesake: Namesake, edition_id: str, several: Sequence[PieceImport], book: InstrumentBook,
) -> Iterator[Tuple[str, List[Part], _Pairs]]:
    """要放的每一處：（譜庫的哪個樂章，那一處原本的分譜列，每一份放在哪一列）；譜庫還沒有那個樂章時沒有原本的"""
    known = [_named(movement) for movement in namesake.movements]
    places = iter(matching_movements([each.movement for each in several if each.movement], known))
    for each in several:
        place = next(places) if each.movement else None
        movement_id = "" if not each.movement else namesake.movements[place].id if place is not None else None
        parts = [part for part in namesake.parts if (part.edition_id, part.movement_id) == (edition_id, movement_id)]
        yield known[place].text if place is not None else "", parts, _paired(parts, each, book)


def movement_of(namesake: Namesake, movement: MovementName) -> Optional[MovementName]:
    """要放的樂章是譜庫裡的哪一個；還沒有時為 None"""
    known = [_named(each) for each in namesake.movements]
    place, = matching_movements([movement], known)
    return None if place is None else known[place]


# --- 放到哪一首、哪個版本 ---

def _target(edits: SheetEdits, chosen: PieceImport) -> Tuple[str, str]:
    """照選的放到哪一首、哪個版本；要新增的先加好"""
    answer = chosen.answer or _unasked(edits, chosen)
    if answer is None or answer.way is Way.NAMESAKE:
        return _new_piece(edits, chosen)
    found = namesake_of(in_edits(edits), answer.piece_id)
    if found is None:
        raise NotThere(answer.piece_id)
    if answer.way is Way.FILL and found.has_scores:
        raise PieceExists(chosen.title)  # 選好之後別台放了譜
    is_there = answer.edition_id in {each.id for each in found.editions}
    if answer.way is Way.EDITION:
        _check_edition(found, answer)
    elif not is_there and (answer.way is not Way.FILL or found.editions):
        raise NotThere(answer.edition_id)
    _fill_in(edits, found, chosen)
    if answer.way is Way.EDITION:
        return found.piece.id, _new_edition(edits, found, answer)
    if is_there:
        return found.piece.id, answer.edition_id
    edition_id = edits.new_id(SHEET_EDITIONS)
    add_editions(edits, [{"id": edition_id, "piece_id": found.piece.id}])
    return found.piece.id, edition_id


def _unasked(edits: SheetEdits, chosen: PieceImport) -> Optional[Answer]:
    """沒有問過的怎麼放：先建好、還沒有譜的直接放進去；分得出來是別首的放成新的一首（None）

    Raises:
        PieceExists: 要問人
    """
    wanted = chosen.wanted
    asked = question(in_edits(edits), wanted)
    if asked.asks is Asks.NOTHING:
        return asked.answer
    if all(_is_other(wanted, each) for each in asked.pieces):
        return None
    raise PieceExists(chosen.title.strip())


def _is_other(wanted: Wanted, namesake: Namesake) -> bool:
    """寫明了是別首：兩邊都寫了作曲家而且不同，或編曲者不同"""
    composer, arranger = text_key(wanted.composer), text_key(wanted.arranger)
    return bool(composer and namesake.composers and composer not in namesake.composers) or bool(
        arranger and arranger != text_key(namesake.piece.arranger)
    )


def _new_piece(edits: SheetEdits, chosen: PieceImport) -> Tuple[str, str]:
    """新增一首與它的版本

    Raises:
        PieceExists: 跟譜庫裡的一首分不出來
    """
    if is_same_piece(in_edits(edits), chosen.wanted):
        raise PieceExists(chosen.title.strip())
    piece_id, edition_id = edits.new_id(SHEET_PIECES), edits.new_id(SHEET_EDITIONS)
    add_editions(edits, [{"id": edition_id, "piece_id": piece_id}], [{
        "id": piece_id, "title": chosen.title.strip(), "composer_id": _composer_id(edits, chosen.composer),
        "arranger": chosen.arranger.strip(), "form": chosen.form.strip(),
    }])
    return piece_id, edition_id


def _composer_id(edits: SheetEdits, name: str) -> str:
    """這位作曲家的編號；還沒有時新增，沒寫時為空字串"""
    if not name.strip():
        return ""
    known = composer_named(name, read_models(edits.tables[SHEET_COMPOSERS], SHEET_COMPOSERS, Composer))
    return known.id if known else edits.add(SHEET_COMPOSERS, {"name": name.strip()})


def _fill_in(edits: SheetEdits, found: Namesake, chosen: PieceImport) -> None:
    """譜庫那一首沒寫、這次知道的補上；寫了的不動。譜庫的曲名已經連著體裁寫（「春天組曲」）時，體裁不另外補"""
    is_written_together = text_key(found.piece.title) not in title_keys(chosen.title, "")
    values = {
        "composer_id": "" if found.composers else _composer_id(edits, chosen.composer),
        "arranger": "" if found.piece.arranger.strip() else chosen.arranger.strip(),
        "form": "" if found.piece.form.strip() or is_written_together else chosen.form.strip(),
    }
    row = next(row for row, record in numbered_records(edits.tables[SHEET_PIECES], SHEET_PIECES) if record["id"] == found.piece.id)
    for column, value in values.items():
        if value:
            edits.set(SHEET_PIECES, row, column, value)


def _check_edition(found: Namesake, answer: Answer) -> None:
    """看能不能照選的名稱再加一個版本

    Raises:
        PieceExists: 選好之後別台加了同名的版本，或原本的又沒有名稱了
    """
    labels = [text_key(edition_label(each)) for each in found.editions if each != found.unnamed]
    if text_key(answer.name) in labels or found.unnamed and not answer.old_name:
        raise PieceExists(found.piece.title.strip())


def _new_edition(edits: SheetEdits, found: Namesake, answer: Answer) -> str:
    """加一個版本，原本的那一個補上名稱；使用中的仍是原本的。先以 _check_edition 看過"""
    if found.unnamed:
        records = numbered_records(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS)
        row = next(row for row, record in records if record["id"] == found.unnamed.id)
        edits.set(SHEET_EDITIONS, row, "edition_label", answer.old_name)
    edition_id = edits.new_id(SHEET_EDITIONS)
    add_editions(edits, [{"id": edition_id, "piece_id": found.piece.id, "edition_label": answer.name}])
    return edition_id


# --- 樂章 ---

def _movements(edits: SheetEdits, piece_id: str, wanted: Sequence[Optional[MovementName]]) -> List[str]:
    """每一個要放的在哪個樂章，還沒有的新增；整首的是空字串"""
    rows = sorted((
        (row, record) for row, record in numbered_records(edits.tables[SHEET_MOVEMENTS], SHEET_MOVEMENTS)
        if record["piece_id"] == piece_id
    ), key=lambda found: sort_order_key(found[1]["sort_order"]))
    known = [_named(Movement(movement_number=record["movement_number"], name=record["name"])) for _row, record in rows]
    named = [movement for movement in wanted if movement]
    places, new = matching_movements(named, known), []
    ids = [record["id"] for _row, record in rows]
    for index, movement in enumerate(named):
        if places[index] is None:
            places[index] = len(ids)
            ids.append(edits.new_id(SHEET_MOVEMENTS))
            new.append(movement)
    order = _order_with(known, new)
    for place, (row, record) in enumerate(rows):
        if new and record["sort_order"] != str(order.index(place) + 1):
            edits.set(SHEET_MOVEMENTS, row, "sort_order", str(order.index(place) + 1))
    for place in order:
        if place >= len(rows):
            movement = new[place - len(rows)]
            edits.add(SHEET_MOVEMENTS, {
                "id": ids[place], "piece_id": piece_id, "movement_number": movement.number, "name": movement.name,
                "sort_order": str(order.index(place) + 1),
            })
    found = iter(places)
    return [ids[next(found)] if movement else "" for movement in wanted]


def _order_with(known: Sequence[MovementName], new: Sequence[MovementName]) -> List[int]:
    """加了新的樂章之後的先後；原本的不是照編號排的（人排過的），新的接在最後"""
    order = movement_order([*known, *new])
    if [place for place in order if place < len(known)] != list(range(len(known))):
        return [*range(len(known)), *(len(known) + place for place in movement_order(new))]
    return order


def _named(movement: Movement) -> MovementName:
    """譜庫裡的一個樂章"""
    return listed_movement(movement.movement_number, movement.name)


# --- 樂器表 ---

def _paired(parts: Sequence[Part], chosen: PieceImport, book: InstrumentBook) -> _Pairs:
    """要放的每一份放在原本的哪一列：總譜對總譜，合併譜看檔名，聲部看是不是同一種樂器的同一部（重名的照先後，一列只對一次）

    Args:
        parts: 那一處原本的分譜列
        chosen: 要放什麼
        book: 譜庫的樂器對照
    """
    rows = list(enumerate(parts))
    score, whole = score_part(rows), [part for part in parts if is_true(part.is_combined)]
    left = [(voice_key(book.full(part.instrument_name)), part) for _row, part in named_parts(rows)]
    voices = []
    for voice in chosen.voices:
        key = voice_key(book.full(voice.name))
        found = next((each for each in left if each[0] == key), None)
        if found is not None:
            left.remove(found)
        voices.append(_Pair(voice, found[1] if found else None))
    combined = []
    for source in chosen.combined:
        # 不照先後對：只補下半場的那一份時，上半場的不能被換掉
        key = name_key(noted_file_name(_name_of(source)))
        part = next((each for each in whole if key and name_key(noted_file_name(each.notes)) == key), None)
        if part is not None:
            whole.remove(part)
        combined.append(_Pair(VoiceImport("", source), part))
    return _Pairs(
        [_Pair(VoiceImport("", chosen.score), score[1] if score else None)] if chosen.score else [], combined, voices,
    )


def _name_of(source: ScoreSource) -> str:
    """一份譜的檔名"""
    return source.name if isinstance(source, KeptScore) else unicodedata.normalize("NFC", os.path.basename(source))


def _content_of(source: ScoreSource, contents: Mapping[str, str]) -> str:
    """一份譜的內容（MD5）；缺譜時為空字串"""
    return source.md5 if isinstance(source, KeptScore) else contents.get(source, "")


def _put(
    edits: SheetEdits, edition_id: str, movement_id: str, chosen: PieceImport, contents: Mapping[str, str], keeps: bool,
    among: Sequence[str],
) -> PlacedParts:
    """放進一處：樂器表有的那一列換上內容，沒有的加上去，名稱換成全名（core/instrument_book.py）；keeps 是已經有譜的不換，among 是一起放的
    與那個版本原本的聲部"""
    rows = parts_where(edits, edition_id=edition_id, movement_id=movement_id)
    book = book_in(edits)
    numbers, pairs = {part.id: row for row, part in rows}, _paired([part for _row, part in rows], chosen, book)
    has_list = bool(named_parts(rows))

    def put(part: Part, source: ScoreSource) -> str:
        """換上內容；缺譜的留著原本的"""
        if source and not (keeps and has_file(part)):
            edits.set(SHEET_PARTS, numbers[part.id], "md5", _content_of(source, contents))
        return part.id
    scores = [
        put(part, voice.path) if part else add_score(edits, edition_id, movement_id, md5=_content_of(voice.path, contents))
        for voice, part in pairs.score
    ]
    combined = [
        put(part, voice.path) if part
        else add_combined(edits, edition_id, movement_id, _content_of(voice.path, contents), _name_of(voice.path))
        for voice, part in pairs.combined
    ]
    known = [put(part, voice.path) if part else "" for voice, part in pairs.voices]
    for voice, part in pairs.voices:
        if part and voice.headcount.filled and not part_headcount(part).filled:
            for column, value in headcount_cells(voice.headcount).items():
                edits.set(SHEET_PARTS, numbers[part.id], column, value)
    voices = []
    for number, ((voice, _part), part_id) in enumerate(zip(pairs.voices, known), start=1):
        if not part_id:
            part_id = edits.add(SHEET_PARTS, {
                "edition_id": edition_id, "movement_id": movement_id, "instrument_name": book.full(voice.name, among),
                "sort_order": "" if has_list else str(number), "md5": _content_of(voice.path, contents), **headcount_cells(voice.headcount),
            })
            if has_list:
                edits.show_changes()
                place_voice(edits, edition_id, movement_id, part_id)
        voices.append(part_id)
    return PlacedParts(next(iter(scores), ""), tuple(combined), tuple(voices))
