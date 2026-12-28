# -*- coding: utf-8 -*-
"""
改樂器對照：一種樂器的全名、英文、譜上也會寫成什麼、聲部組

樂器以編號認。只改樂器對照的那一列那一欄，不改每一首的聲部：聲部怎麼寫、在哪個聲部組都是查對照得到的（core/instrument_book.py），
所以全部的曲目一起換、復原也只有一格，兩台電腦各改不同的欄合得起來。跟內建的一樣的欄空著；還沒有那一列時加一列。

一個寫法只屬於一種樂器。聲部存的那個名稱（stored）改了全名也留在「譜上也會寫成」，已經在譜庫裡的聲部才認得出來；把別的寫法拿掉時，
譜庫裡這樣寫的聲部先換成 stored，還是同一種樂器。

使用範例：
    pieces = set_words(edits, book.entry_of("高音嗩吶").id, InstrumentField.NAME, "大嗩吶").pieces
    pieces = choose_section(edits, book.entry_of("二胡").id, OrchestraType.CHINESE, "低音")
"""
from enum import Enum
from typing import Dict, Iterator, List, Mapping, NamedTuple, Sequence, Set, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_HEADERS, SHEET_INSTRUMENTS, SHEET_PARTS, SHEET_SECTIONS
from core.catalog_edits import SheetEdits
from core.catalog_models import Edition, is_true
from core.catalog_rows import core_records, read_models
from core.constants import OrchestraType
from core.instrument_book import BETWEEN_WAYS, SECTION_COLUMNS, InstrumentBook, InstrumentEntry, book_in_tables, split_aliases

Place = Tuple[str, str]  # （版本，樂章；整首為空字串）


class InstrumentField(Enum):
    """一種樂器改得了的字；值是樂器對照工作表的欄"""
    NAME = "name_zh"
    ENGLISH = "name_en"
    ALIASES = "aliases"


class NameProblem(Enum):
    """一個名稱為什麼不能用"""
    BLANK = "blank"        # 全名不能空白
    UNCLEAR = "unclear"    # 有頓號、逗號，或結尾是編號：跟聲部的寫法分不開
    THERE = "there"        # 就是另一種樂器的名稱
    TAKEN = "taken"        # 已經是另一種樂器的寫法
    ORIGINAL = "original"  # 聲部存的就是它，拿不掉


class BadName(ValueError):
    """這個名稱不能用"""

    def __init__(self, problem: NameProblem, words: str = "", owner: str = ""):
        """
        Args:
            problem: 為什麼
            words: 哪一個寫法
            owner: 已經是哪種樂器的（中文全名）；THERE、TAKEN 以外為空字串
        """
        super().__init__(f"{problem.value}: {words}")
        self.problem, self.words, self.owner = problem, words, owner


class NoInstrument(LookupError):
    """譜庫裡已經沒有這種樂器：最後用到它的曲目被刪掉了"""


class Changed(NamedTuple):
    """改好了

    Attributes:
        pieces: 有幾首曲目的聲部名稱跟著換
        refused: 打的幾個寫法裡沒有收的，與為什麼
    """
    pieces: int
    refused: Tuple[BadName, ...] = ()


def book_in(edits: SheetEdits) -> InstrumentBook:
    """這次改動看到的樂器對照；已經放進來的要先 show_changes 才算"""
    return book_in_tables(edits.tables, edits.locale)


def add_instrument(edits: SheetEdits, name: str) -> str:
    """在樂器對照加一種樂器，其他的先照內建的；打的是內建的一種的寫法（低嗩、Tuba）時，加的就是那一種

    Returns:
        那一列的編號

    Raises:
        BadName: 這個名稱不能用，或譜庫裡已經有這種樂器
    """
    book, name = book_in(edits), " ".join(name.split())
    _check(name, book)
    entry = book.owner_of(name) or book.new_entry(name)
    _check_free(book, _here(edits, book), entry, name, is_new=True)
    edits.add(SHEET_INSTRUMENTS, {"id": entry.id, "stored_name": entry.stored, "sort_order": _next_order(edits)})
    edits.show_changes()
    return entry.id


def remove_instrument(edits: SheetEdits, instrument_id: str) -> None:
    """從樂器對照拿掉一種樂器，連同舊的聲部組對照上的；已經不在時不動"""
    book = book_in(edits)
    for number, record in core_records(edits.tables[SHEET_SECTIONS], SHEET_SECTIONS).values():
        if record["instrument"].strip() and book.instrument_of(record["instrument"]) == instrument_id:
            edits.delete(SHEET_SECTIONS, number)
    row = core_records(edits.tables[SHEET_INSTRUMENTS], SHEET_INSTRUMENTS).get(instrument_id)
    if row:
        edits.delete(SHEET_INSTRUMENTS, row[0])


def choose_section(edits: SheetEdits, instrument_id: str, orchestra: OrchestraType, section: str) -> int:
    """把一種樂器在一種樂團換到另一個聲部組，全部的曲目一起換；每一首的先後不動

    Args:
        edits: 這次改動
        instrument_id: 哪種樂器（樂器對照的編號）
        orchestra: 哪一種樂團
        section: 聲部組（中文名稱）；空字串是照內建的

    Returns:
        有幾首曲目一起換：是這種樂團、有這種樂器的；本來就在那一組時是 0

    Raises:
        NoInstrument: 譜庫裡已經沒有這種樂器
    """
    book = book_in(edits)
    entry = _entry(edits, book, instrument_id)
    if entry.section(orchestra) == section:
        return 0
    _put(edits, entry, {SECTION_COLUMNS[orchestra]: section})
    pieces = _piece_of(edits)
    return len({
        pieces.get(edition_id) for (edition_id, _movement_id), voices in voices_of_places(edits).items()
        if any(book.instrument_of(voice) == entry.id for voice in voices) and book.orchestra_of(voices) is orchestra
    } - {None, ""})


def set_words(edits: SheetEdits, instrument_id: str, field: InstrumentField, text: str) -> Changed:
    """改一種樂器的全名、英文，或譜上也會寫成什麼（幾個寫法以頓號或逗號分開）；英文與別的寫法清空是照內建的

    打了幾個寫法、其中有不能用的時，其他的照收。寫進「譜上也會寫成」的是社團自己加的另一種樂器時，兩種併成一種。

    Args:
        edits: 這次改動
        instrument_id: 哪種樂器（樂器對照的編號）
        field: 哪一欄
        text: 改成什麼

    Raises:
        BadName: 這個名稱不能用
        NoInstrument: 譜庫裡已經沒有這種樂器
    """
    before = book_in(edits)
    entry, refused = _entry(edits, before, instrument_id), []
    if field is InstrumentField.ALIASES:
        ways, refused = _ways(edits, before, entry, text)
        joined = _joined(edits, before, entry, ways)
        value, built_in = "、".join((*ways, *joined)), "、".join(before.built_in_aliases(entry))
    else:
        value = " ".join(text.split())
        if not value and field is InstrumentField.NAME:
            raise BadName(NameProblem.BLANK)
        if value:
            _check(value, before)
            _check_free(before, _here(edits, before), entry, value)
        built_in = entry.stored if field is InstrumentField.NAME else before.built_in_english(entry)
    names = _names_of_editions(edits, before)
    if not _put(edits, entry, {field.value: "" if value == built_in else value}):
        return Changed(0, tuple(refused))
    edits.show_changes()
    after = book_in(edits)
    if field is InstrumentField.ALIASES:
        _keep_voices(edits, before, after, entry)
        _keep_sections(edits, after, entry)
        edits.show_changes()
    pieces, now = _piece_of(edits), _names_of_editions(edits, after)
    return Changed(
        len({pieces.get(edition_id) for edition_id, found in now.items() if names.get(edition_id) != found} - {None, ""}), tuple(refused),
    )


def check_ways(edits: SheetEdits, instrument_id: str, text: str) -> None:
    """「譜上也會寫成」打的每一個寫法都能用

    Raises:
        BadName: 第一個不能用的
        NoInstrument: 譜庫裡已經沒有這種樂器
    """
    book = book_in(edits)
    _found, problems = _ways(edits, book, _entry(edits, book, instrument_id), text)
    refused = [error for error in problems if error.problem is not NameProblem.ORIGINAL]
    if refused:
        raise refused[0]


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

def _check(name: str, book: InstrumentBook) -> None:
    """跟聲部的寫法分得開

    Raises:
        BadName: 是空白的，有頓號、逗號，或結尾是編號
    """
    if not name:
        raise BadName(NameProblem.BLANK)
    if BETWEEN_WAYS.search(name) or not book.key_of(name) or book.is_numbered(name):
        raise BadName(NameProblem.UNCLEAR, name)


def _check_free(book: InstrumentBook, here: Set[str], entry: InstrumentEntry, name: str, is_new: bool = False) -> None:
    """不是另一種樂器的

    內建的、還沒有用到的，它的名稱還可以用；entry 自己也是內建的時不行，不然兩種會分不開。

    Args:
        book: 現在的樂器對照
        here: 譜庫裡有的每一種樂器（_here）
        entry: 要用這個名稱的
        name: 哪個名稱
        is_new: entry 是正要加的，譜庫裡已經有就不行

    Raises:
        BadName: 已經是另一種的
    """
    owner = book.entry_for(name)
    if owner.id in here and (is_new or owner.id != entry.id) or (
        owner.id != entry.id and entry.is_built_in and book.is_built_in_name(name)
    ):
        is_name = book.key_of(name) in map(book.key_of, (owner.name, owner.english))
        raise BadName(NameProblem.THERE if is_name else NameProblem.TAKEN, name, owner.name)


def _ways(
    edits: SheetEdits, book: InstrumentBook, entry: InstrumentEntry, text: str,
) -> Tuple[List[str], List[BadName]]:
    """「譜上也會寫成」打的每一個寫法：（能用的，不能用的）；去掉重複的，與它自己的全名、英文、存的名稱

    社團自己加的另一種的名稱能用，會併進來（_joined）。
    """
    typed = {book.key_of(way): way for way in reversed(split_aliases(text))}
    here, found, refused = _here(edits, book), [], []
    own = {book.key_of(words) for words in (entry.name, entry.english, entry.stored)}
    for key, way in reversed(typed.items()):
        if key in own:
            continue
        try:
            _check(way, book)
            owner = book.entry_for(way)
            if owner.is_built_in or key not in (book.key_of(owner.name), book.key_of(owner.stored)):
                _check_free(book, here, entry, way)
        except BadName as error:
            refused.append(error)
        else:
            found.append(way)
    if text.strip() and book.key_of(entry.stored) not in {book.key_of(entry.name), *typed}:
        refused.append(BadName(NameProblem.ORIGINAL, entry.stored))
    return found, refused


def _joined(edits: SheetEdits, book: InstrumentBook, entry: InstrumentEntry, ways: Sequence[str]) -> List[str]:
    """寫進來的是社團自己加的別種樂器時併進來：刪掉那一列，交出它另外的寫法"""
    here = _here(edits, book)
    joining = {
        owner.id: owner for way in ways if (owner := book.owner_of(way)) and owner.id != entry.id and owner.id in here
    }
    rows = core_records(edits.tables[SHEET_INSTRUMENTS], SHEET_INSTRUMENTS)
    for owner_id in joining:
        if owner_id in rows:
            edits.delete(SHEET_INSTRUMENTS, rows[owner_id][0])
    known = {book.key_of(way) for way in ways}
    joined = [way for owner in joining.values() for way in (owner.english, *owner.aliases) if way]
    return [way for way in dict.fromkeys(joined) if book.key_of(way) not in known]


def _here(edits: SheetEdits, book: InstrumentBook) -> Set[str]:
    """譜庫裡有的每一種樂器（編號）；內建的、還沒有用到的不算"""
    return {entry.id for entry in _listed(edits, book)}


def _listed(edits: SheetEdits, book: InstrumentBook) -> List[InstrumentEntry]:
    """譜庫裡有的每一種樂器"""
    return book.listed(voice for voices in voices_of_places(edits).values() for voice in voices)


def _entry(edits: SheetEdits, book: InstrumentBook, instrument_id: str) -> InstrumentEntry:
    """編號是 instrument_id 的那一種；只有曲目用到、還沒有寫在樂器對照上的也找得到

    Raises:
        NoInstrument: 沒有
    """
    found = book.entry(instrument_id) or next((entry for entry in _listed(edits, book) if entry.id == instrument_id), None)
    if found is None:
        raise NoInstrument(instrument_id)
    return found


# --- 寫下 ---

def _put(edits: SheetEdits, entry: InstrumentEntry, values: Mapping[str, str]) -> bool:
    """寫樂器對照的那一列，還沒有那一列時加一列；回傳有沒有變"""
    rows = core_records(edits.tables[SHEET_INSTRUMENTS], SHEET_INSTRUMENTS)
    if entry.id not in rows:
        if any(values.values()):  # 空著的本來就照內建的，不必為它加一列
            edits.add(SHEET_INSTRUMENTS, {
                "id": entry.id, "stored_name": entry.stored, "sort_order": _next_order(edits), **values,
            })
        return any(values.values())
    number, record = rows[entry.id]
    changed = {column: value for column, value in values.items() if record[column].strip() != value}
    if changed and not record["stored_name"].strip():  # 人直接在工作表上加的列
        changed["stored_name"] = entry.stored
    for column, value in changed.items():
        edits.set(SHEET_INSTRUMENTS, number, column, value)
    return bool(changed)


def _next_order(edits: SheetEdits) -> str:
    """樂器對照的下一個排序"""
    orders = [
        int(record["sort_order"]) for _number, record in core_records(edits.tables[SHEET_INSTRUMENTS], SHEET_INSTRUMENTS).values()
        if record["sort_order"].strip().isdigit()
    ]
    return str(max(orders, default=0) + 1)


def _keep_voices(edits: SheetEdits, before: InstrumentBook, after: InstrumentBook, entry: InstrumentEntry) -> None:
    """拿掉了一個寫法，譜庫裡卻有聲部這樣寫的：換成全名，還是同一種樂器"""
    beside: Dict[str, List[str]] = {}  # 版本 → 它的每一個聲部
    for _number, edition_id, _movement_id, voice, _score in _part_cells(edits):
        beside.setdefault(edition_id, []).append(voice)
    for number, edition_id, _movement_id, voice, _score in _part_cells(edits):
        if voice.strip() and before.instrument_of(voice) == entry.id != after.instrument_of(voice):
            names = [before.full(each, beside[edition_id]) for each in beside[edition_id]]
            edits.set(SHEET_PARTS, number, "instrument_name", after.full(before.full(voice, beside[edition_id]), names))


def _keep_sections(edits: SheetEdits, after: InstrumentBook, entry: InstrumentEntry) -> None:
    """改的是名稱，聲部組不跟著變：原本看名稱認出來的，與併進來的那一種在舊的聲部組對照上寫著別組的，把原本的寫下"""
    now = after.entry(entry.id)
    _put(edits, now, {
        column: entry.section(orchestra) for orchestra, column in SECTION_COLUMNS.items()
        if entry.section(orchestra) and now.section(orchestra) != entry.section(orchestra)
    })


def _piece_of(edits: SheetEdits) -> Dict[str, str]:
    """版本 → 曲目"""
    return {edition.id: edition.piece_id for edition in read_models(edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)}


def _names_of_editions(edits: SheetEdits, book: InstrumentBook) -> Dict[str, List[str]]:
    """每個版本的聲部名稱現在寫成什麼"""
    voices: Dict[str, List[str]] = {}
    for (edition_id, _movement_id), found in voices_of_places(edits).items():
        voices.setdefault(edition_id, []).extend(found)
    return {edition_id: list(map(book.writer(found), found)) for edition_id, found in voices.items()}
