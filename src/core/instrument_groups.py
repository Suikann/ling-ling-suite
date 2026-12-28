# -*- coding: utf-8 -*-
"""
設定的「樂器」要列哪幾種、分成哪幾段：一個聲部組一段，照總譜由上往下，國樂團的在前、西樂團的在後

列出譜庫裡用到的，與寫在樂器對照、舊的聲部組對照上的；一個人兼兩樣的不是一種樂器，不列。是哪種樂團看用到它的樂器表，
兩種樂團都用到的（大提琴）兩邊各列一次，因為聲部組各有一個；沒有用到的看它在哪種樂團有聲部組。

使用範例：
    for group in instrument_groups(state.rows, state.locale):
        group.orchestra, group.section, [entry.name for entry in group.entries]
"""
from dataclasses import dataclass, replace
from typing import Collection, Dict, List, Sequence, Set, Tuple

from core.catalog_constants import SHEET_PARTS
from core.catalog_models import is_true
from core.catalog_rows import Rows
from core.constants import OrchestraType
from core.instrument_book import SECTION_COLUMNS, InstrumentBook, InstrumentEntry, book_of
from core.score_order import is_listed, section_names


@dataclass(frozen=True)
class InstrumentGroup:
    """一段：一種樂團的一個聲部組

    Attributes:
        orchestra: 哪種樂團
        section: 聲部組（中文名稱）；未設定的是空字串
        entries: 這一組的樂器，照總譜由上往下
        choices: 能換到哪幾個聲部組，依總譜的順序；現在的不在裡面時接在最後
    """
    orchestra: OrchestraType
    section: str
    entries: Tuple[InstrumentEntry, ...]
    choices: Tuple[str, ...]


def instrument_groups(rows: Rows, locale: str) -> Tuple[InstrumentGroup, ...]:
    """設定的「樂器」的每一段

    Args:
        rows: 譜庫的內容（core/catalog_state.py）
        locale: 譜庫目錄的欄位語言
    """
    book, places = book_of(rows, locale), _places(rows)
    used: Dict[str, Set[OrchestraType]] = {}
    for voices in places:
        orchestra = book.orchestra_of(voices)
        for voice in voices:
            used.setdefault(book.instrument_of(voice), set()).add(orchestra)
    found: Dict[Tuple[OrchestraType, str], List[InstrumentEntry]] = {}
    for entry in book.listed(voice for voices in places for voice in voices):
        for orchestra in used.get(entry.id) or {_likely(entry)}:
            found.setdefault((orchestra, entry.section(orchestra)), []).append(entry)
    groups = []
    for orchestra in SECTION_COLUMNS:
        names = section_names(orchestra)
        others = [section for each, section in found if each is orchestra and section and section not in names]
        for section in (*names, *others, ""):
            entries = found.get((orchestra, section))
            if entries:
                choices = names if section in names or not section else (*names, section)
                groups.append(InstrumentGroup(orchestra, section, tuple(_in_order(book, entries, orchestra)), choices))
    return tuple(groups)


def found_in(
    groups: Sequence[InstrumentGroup], words: str, kept: Collection[Tuple[OrchestraType, str]] = (),
) -> Tuple[InstrumentGroup, ...]:
    """只留找得到 words 的樂器：全名、英文、譜上也會寫成的裡面有它；空白時全部

    Args:
        groups: instrument_groups 交出的
        words: 找什麼
        kept: 找不到也留著的：（哪種樂團，樂器對照的編號）
    """
    key = InstrumentBook.key_of(words)
    if not key:
        return tuple(groups)

    def is_found(entry: InstrumentEntry) -> bool:
        """這一種找得到"""
        return any(key in InstrumentBook.key_of(way) for way in (entry.name, entry.english, *entry.aliases))
    found = (
        replace(group, entries=tuple(entry for entry in group.entries if (group.orchestra, entry.id) in kept or is_found(entry)))
        for group in groups
    )
    return tuple(group for group in found if group.entries)


def _places(rows: Rows) -> List[List[str]]:
    """每一處（版本、樂章）的聲部名稱"""
    places: Dict[Tuple[str, str], List[str]] = {}
    for part in rows[SHEET_PARTS].values():
        if part["instrument_name"].strip() and not is_true(part["is_score"]):
            places.setdefault((part["edition_id"], part["movement_id"]), []).append(part["instrument_name"])
    return list(places.values())


def _likely(entry: InstrumentEntry) -> OrchestraType:
    """譜庫沒有用到的樂器算哪種樂團的：表上有它的，其次有聲部組的；都沒有時是國樂團"""
    orchestras = tuple(SECTION_COLUMNS)
    return next(
        (each for each in orchestras if is_listed(entry.known, each)),
        next((each for each in orchestras if entry.section(each)), orchestras[0]),
    )


def _in_order(book: InstrumentBook, entries: List[InstrumentEntry], orchestra: OrchestraType) -> List[InstrumentEntry]:
    """一組裡照總譜的先後；總譜上沒有的照原本的先後，接在最後"""
    return sorted(entries, key=lambda entry: book.placement(entry.stored, orchestra))
