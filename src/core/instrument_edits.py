# -*- coding: utf-8 -*-
"""
改樂器對照：一種樂器的全名、英文、譜上也會寫成什麼、聲部組

只改樂器對照的那一列，不改每一首的聲部：聲部怎麼寫、在哪個聲部組都是查對照得到的（core/instrument_book.py），所以全部的曲目一起換、
復原也只有一格，兩台電腦各改各的不會打架。還沒有那一列時加一列，沒改的欄空著照內建的：兩台各改不同的欄時合得起來。

一個寫法只屬於一種樂器。改了全名，舊的全名留在「譜上也會寫成」，已經在譜庫裡的聲部才認得出來；把一個寫法拿掉時，
譜庫裡這樣寫的聲部先換成全名，還是同一種樂器。

使用範例：
    pieces = set_words(edits, "高音嗩吶", InstrumentField.NAME, "嗩吶（高）")
    pieces = choose_section(edits, "二胡", OrchestraType.CHINESE, "低音")
"""
import re
from dataclasses import replace
from enum import Enum
from typing import Dict, Iterator, List, Mapping, Optional, Set, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_HEADERS, SHEET_INSTRUMENTS, SHEET_PARTS, SHEET_SECTIONS
from core.catalog_edits import SheetEdits
from core.catalog_models import Edition, is_true
from core.catalog_rows import core_records, read_models
from core.constants import OrchestraType
from core.instrument_book import SECTION_COLUMNS, InstrumentBook, InstrumentEntry, book_in_tables, split_aliases
from core.voice_spelling import split_numbers

# 名稱裡不能有的：「譜上也會寫成」用來分開幾個寫法
_BETWEEN = re.compile("[、,，;；]")

Place = Tuple[str, str]  # （版本，樂章；整首為空字串）


class InstrumentField(Enum):
    """一種樂器改得了的字；值是樂器對照工作表的欄"""
    NAME = "name_zh"
    ENGLISH = "name_en"
    ALIASES = "aliases"


class NameProblem(Enum):
    """一個名稱為什麼不能用"""
    BLANK = "blank"      # 全名不能空白
    UNCLEAR = "unclear"  # 有頓號、逗號，或結尾是編號：跟聲部的寫法分不開
    TAKEN = "taken"      # 已經是另一種樂器的寫法


class BadName(ValueError):
    """這個名稱不能用"""

    def __init__(self, problem: NameProblem, words: str = "", owner: str = ""):
        """
        Args:
            problem: 為什麼
            words: 哪一個寫法
            owner: 已經是哪種樂器的（中文全名）；TAKEN 以外為空字串
        """
        super().__init__(f"{problem.value}: {words}")
        self.problem, self.words, self.owner = problem, words, owner


def book_in(edits: SheetEdits) -> InstrumentBook:
    """這次改動看到的樂器對照；已經放進來的要先 show_changes 才算"""
    return book_in_tables(edits.tables)


def add_instrument(edits: SheetEdits, name: str) -> str:
    """在樂器對照加一種樂器：全名就是 name，其他的先照內建的

    Returns:
        那一列的編號

    Raises:
        BadName: 這個名稱不能用，或譜庫裡已經有這種樂器
    """
    book = book_in(edits)
    entry, name = book.entry_for(name), " ".join(name.split())
    _check(edits, book, replace(entry, id=""), name, InstrumentField.NAME)
    edits.add(SHEET_INSTRUMENTS, {"id": entry.id, "name_zh": entry.name, "sort_order": _next_order(edits)})
    edits.show_changes()
    set_words(edits, entry.name, InstrumentField.NAME, name)
    edits.show_changes()
    return entry.id


def remove_instrument(edits: SheetEdits, entry_id: str) -> None:
    """從樂器對照拿掉一種樂器，連同舊的聲部組對照上的；已經不在時不動"""
    book = book_in(edits)
    for number, record in core_records(edits.tables[SHEET_SECTIONS], SHEET_SECTIONS).values():
        if record["instrument"].strip() and book.instrument_of(record["instrument"]) == entry_id:
            edits.delete(SHEET_SECTIONS, number)
    row = core_records(edits.tables[SHEET_INSTRUMENTS], SHEET_INSTRUMENTS).get(entry_id)
    if row:
        edits.delete(SHEET_INSTRUMENTS, row[0])


def choose_section(edits: SheetEdits, voice: str, orchestra: OrchestraType, section: str) -> int:
    """把一種樂器在一種樂團換到另一個聲部組，全部的曲目一起換；每一首的先後不動

    Args:
        edits: 這次改動
        voice: 那種樂器的名稱，或它的一個聲部
        orchestra: 哪一種樂團
        section: 聲部組（中文名稱）；空字串是照內建的

    Returns:
        有幾首曲目一起換：是這種樂團、有這種樂器的
    """
    book = book_in(edits)
    entry = book.entry_for(voice)
    _put(edits, entry, {SECTION_COLUMNS[orchestra]: section})
    return _pieces_with(edits, book, entry.id, orchestra)


def set_words(edits: SheetEdits, voice: str, field: InstrumentField, text: str) -> int:
    """改一種樂器的全名、英文，或譜上也會寫成什麼（幾個寫法以頓號或逗號分開）；英文與別的寫法清空是照內建的

    寫進「譜上也會寫成」的是社團自己加的另一種樂器時，兩種併成一種。

    Args:
        edits: 這次改動
        voice: 那種樂器的名稱
        field: 哪一欄
        text: 改成什麼

    Returns:
        有幾首曲目的聲部名稱跟著換；改全名時是有這種樂器的都算

    Raises:
        BadName: 這個名稱不能用
    """
    before = book_in(edits)
    entry = before.entry_for(voice)
    if field is InstrumentField.ALIASES:
        ways = _own_ways(before, entry, text)
        joined = _joined(edits, before, entry, ways)
        values = {field.value: "、".join((*ways, *joined))}
    else:
        name = " ".join(text.split())
        _check(edits, before, entry, name, field)
        values = {field.value: name}
        if field is InstrumentField.NAME and before.key_of(name) != before.key_of(entry.name):
            others = [way for way in entry.aliases if before.key_of(way) != before.key_of(name)]
            values[InstrumentField.ALIASES.value] = "、".join((*others, entry.name))
    now = {
        InstrumentField.NAME.value: entry.name, InstrumentField.ENGLISH.value: entry.english,
        InstrumentField.ALIASES.value: "、".join(entry.aliases),
    }
    if all(now[column] == value for column, value in values.items()):
        return 0
    _put(edits, entry, values)
    edits.show_changes()
    after = book_in(edits)
    _keep_voices(edits, before, after, entry)
    _keep_sections(edits, after, entry)
    if field is InstrumentField.ALIASES:
        return len({
            piece for piece, voices in _voices_of_pieces(edits).items()
            if any(before.instrument_of(voice) != entry.id == after.instrument_of(voice) for voice in voices)
        })
    return _pieces_with(edits, after, entry.id)


def voices_of_places(edits: SheetEdits) -> Dict[Place, List[str]]:
    """每一處（版本、樂章）的聲部名稱，照存的寫法；整個譜庫的分譜有幾千列，不換成資料模型"""
    places: Dict[Place, List[str]] = {}
    for _number, edition_id, movement_id, voice, score in _part_cells(edits):
        if voice.strip() and not is_true(score):
            places.setdefault((edition_id, movement_id), []).append(voice)
    return places


def _part_cells(edits: SheetEdits) -> Iterator[Tuple[int, str, str, str, str]]:
    """分譜的每一列：列號、版本、樂章、聲部、是不是總譜。讀到的列結尾的空格可能不在"""
    names = SHEET_HEADERS[SHEET_PARTS]
    places = [names.index(key) for key in ("edition_id", "movement_id", "instrument_name", "is_score")]
    for number, row in enumerate(edits.tables[SHEET_PARTS][1:], start=2):
        yield (number, *(row[place] if place < len(row) else "" for place in places))


# --- 名稱能不能用 ---

def _check(edits: SheetEdits, book: InstrumentBook, entry: InstrumentEntry, name: str, field: InstrumentField) -> None:
    """全名或英文能不能用

    Raises:
        BadName: 不能用
    """
    if not name:
        if field is InstrumentField.NAME:
            raise BadName(NameProblem.BLANK)
        return
    if _BETWEEN.search(name) or split_numbers(name).numbers or not book.key_of(name):
        raise BadName(NameProblem.UNCLEAR, name)
    owner = book.entry_for(name)
    if owner.id != entry.id and owner.id in _here(edits, book):
        raise BadName(NameProblem.TAKEN, name, owner.name)


def _own_ways(book: InstrumentBook, entry: InstrumentEntry, text: str) -> List[str]:
    """「譜上也會寫成」打的每一個寫法，去掉重複的與它自己的全名、英文"""
    found = {book.key_of(way): way for way in reversed(split_aliases(text))}
    own = {book.key_of(entry.name), book.key_of(entry.english), ""}
    return [way for key, way in reversed(found.items()) if key not in own]


def _joined(edits: SheetEdits, book: InstrumentBook, entry: InstrumentEntry, ways: List[str]) -> List[str]:
    """寫進來的是別種樂器的：社團自己加的那一種併進來（刪掉那一列），交出它另外的寫法

    Raises:
        BadName: 已經是內建的另一種，或只是另一種的一個寫法
    """
    here, joining = _here(edits, book), []
    for way in ways:
        owner = book.owner_of(way)
        if owner is None or owner.id == entry.id or owner.id not in here:
            continue
        if owner.known or book.key_of(owner.name) != book.key_of(way):
            raise BadName(NameProblem.TAKEN, way, owner.name)
        joining.append(owner)
    rows = core_records(edits.tables[SHEET_INSTRUMENTS], SHEET_INSTRUMENTS)
    for owner in joining:
        if owner.id in rows:
            edits.delete(SHEET_INSTRUMENTS, rows[owner.id][0])
    known = {book.key_of(way) for way in ways}
    joined = [way for owner in joining for way in (owner.english, *owner.aliases) if way]
    return [way for way in dict.fromkeys(joined) if book.key_of(way) not in known]


def _here(edits: SheetEdits, book: InstrumentBook) -> Set[str]:
    """譜庫裡有的每一種樂器（編號）；內建的、還沒有用到的不算，它的名稱還可以用"""
    return {entry.id for entry in book.listed(voice for voices in voices_of_places(edits).values() for voice in voices)}


# --- 寫下 ---

def _put(edits: SheetEdits, entry: InstrumentEntry, values: Mapping[str, str]) -> None:
    """寫樂器對照的那一列；還沒有那一列時加一列"""
    rows = core_records(edits.tables[SHEET_INSTRUMENTS], SHEET_INSTRUMENTS)
    if entry.id in rows:
        number, record = rows[entry.id]
        for column, value in values.items():
            if record[column].strip() != value:
                edits.set(SHEET_INSTRUMENTS, number, column, value)
    elif any(values.values()):  # 空著的本來就照內建的，不必為它加一列
        edits.add(SHEET_INSTRUMENTS, {"id": entry.id, "name_zh": entry.name, "sort_order": _next_order(edits), **values})


def _next_order(edits: SheetEdits) -> str:
    """樂器對照的下一個排序"""
    orders = [
        int(record["sort_order"]) for _number, record in core_records(edits.tables[SHEET_INSTRUMENTS], SHEET_INSTRUMENTS).values()
        if record["sort_order"].strip().isdigit()
    ]
    return str(max(orders, default=0) + 1)


def _keep_voices(edits: SheetEdits, before: InstrumentBook, after: InstrumentBook, entry: InstrumentEntry) -> None:
    """拿掉了一個寫法，譜庫裡卻有聲部這樣寫的：換成全名，還是同一種樂器"""
    for number, _edition_id, _movement_id, voice, _score in _part_cells(edits):
        if voice.strip() and before.instrument_of(voice) == entry.id != after.instrument_of(voice):
            edits.set(SHEET_PARTS, number, "instrument_name", after.full(before.full(voice)))


def _keep_sections(edits: SheetEdits, after: InstrumentBook, entry: InstrumentEntry) -> None:
    """改的是名稱，聲部組不跟著變：原本看名稱認出來的，與併進來的那一種在舊的聲部組對照上寫著別組的，把原本的寫下"""
    now = after.entry(entry.id)
    _put(edits, now, {
        column: entry.section(orchestra) for orchestra, column in SECTION_COLUMNS.items()
        if entry.section(orchestra) and now.section(orchestra) != entry.section(orchestra)
    })


def _voices_of_pieces(edits: SheetEdits) -> Dict[str, List[str]]:
    """每一首的聲部名稱"""
    pieces = {edition.id: edition.piece_id for edition in read_models(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)}
    found: Dict[str, List[str]] = {}
    for (edition_id, _movement_id), voices in voices_of_places(edits).items():
        if pieces.get(edition_id):
            found.setdefault(pieces[edition_id], []).extend(voices)
    return found


def _pieces_with(edits: SheetEdits, book: InstrumentBook, entry_id: str, orchestra: Optional[OrchestraType] = None) -> int:
    """有幾首曲目有這種樂器；給了樂團時只算是那種樂團的"""
    pieces = {edition.id: edition.piece_id for edition in read_models(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)}
    return len({
        pieces.get(edition_id) for (edition_id, _movement_id), voices in voices_of_places(edits).items()
        if any(book.instrument_of(voice) == entry_id for voice in voices)
        and (orchestra is None or book.orchestra_of(voices) is orchestra)
    } - {None, ""})
