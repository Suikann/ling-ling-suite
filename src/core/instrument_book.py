# -*- coding: utf-8 -*-
"""
樂器對照：每種樂器的全名、英文、譜上也會寫成什麼、聲部組，與聲部名稱怎麼統一

一個譜庫一份，把三處合起來：樂器對照工作表（人在設定或試算表上改的）、舊的聲部組對照、內建的（core/instrument_table.py、
core/score_order.py）。前面的有寫就照它，空著的照後面的。

- 匯入、手動輸入與試算表上打的，存進譜庫之前都經 full：換成那種樂器的中文全名，結尾編號寫羅馬數字，兩部印在同一份的寫「新笛 I、II」；
  認不得的照原樣
- 畫面、檔名與試算表上的名稱都經 writer：照譜庫選的語言寫，沒有英文的照中文寫。存的一直是同一個，所以換語言不必改任何一列，換回來一字不差；
  改全名也是改對照的一列，舊的全名成為別的寫法，每一首就跟著換
- 「加鍵」只在那個版本有傳統中音嗩吶時才標在中音嗩吶上，看有哪些聲部決定，不存
- 聲部組跟著樂器走，國樂團與西樂團各一個；人沒有選過、內建的也認不得的是空字串，畫面寫「未設定」，不亂猜

使用範例：
    book = book_of(state.rows)
    book.full("高嗩1")                                  # 高音嗩吶 I
    [book.writer(names)(name) for name in names]        # 這一首的聲部怎麼寫
    book.section_of("二胡 II", OrchestraType.CHINESE)    # 拉弦
"""
import hashlib
import re
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from typing import Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_CLUB_SETTINGS, SHEET_INSTRUMENTS, SHEET_PARTS, SHEET_SECTIONS
from core.catalog_rows import Row, Rows, core_records, row_id_of
from core.club_settings import voice_language
from core.constants import LOCALE_EN, LOCALE_ZH_TW, OrchestraType
from core.instrument_table import KNOWN_INSTRUMENTS, KnownInstrument
from core.score_order import is_listed, orchestra_of, placement, section_names, section_of
from core.voice_names import bare_instrument_key, bare_instrument_name, voice_key, words_key
from core.voice_spelling import names_several, numbered, split_note, split_numbers, with_note, with_numerals

# 樂器對照工作表記這種樂團的聲部組的欄
SECTION_COLUMNS: Mapping[OrchestraType, str] = {
    OrchestraType.CHINESE: "section_chinese", OrchestraType.WESTERN: "section_western",
}
# 「譜上也會寫成」一格裡幾個寫法之間
_BETWEEN = re.compile("[、,，;；]")
# 哪一種出現時，哪一種要標出「加鍵」
_TRADITIONAL, _KEYED = "傳統中音嗩吶", "中音嗩吶"
_KEYED_WORDS = {LOCALE_ZH_TW: "加鍵", LOCALE_EN: "Keyed "}


@dataclass(frozen=True)
class InstrumentEntry:
    """一種樂器現在的樣子

    Attributes:
        id: 樂器對照那一列的編號；還沒有那一列時是加進去之後的
        name: 中文全名；社團自己取、只有英文的是英文
        english: 英文全名；沒有時為空字串
        aliases: 譜上也會寫成什麼
        sections: 樂團 → 聲部組（中文名稱）；未設定的是空字串
        known: 是內建的哪一種（中文全名）；不是內建的為空字串
        is_written: 樂器對照上已經有這一列
    """
    id: str
    name: str
    english: str = ""
    aliases: Tuple[str, ...] = ()
    sections: Tuple[str, str] = ("", "")
    known: str = ""
    is_written: bool = False

    def section(self, orchestra: OrchestraType) -> str:
        """在這種樂團的聲部組；未設定的是空字串"""
        return self.sections[tuple(SECTION_COLUMNS).index(orchestra)]


class _Read(NamedTuple):
    """看懂的聲部名稱：哪種樂器、編號、後面的括號與括號後面的編號"""
    entry: InstrumentEntry
    numbers: Tuple[int, ...] = ()
    note: str = ""
    after: Tuple[int, ...] = ()

    def written(self, name: str, is_english: bool = False) -> str:
        """樂器寫成 name，拼回聲部名稱"""
        words = numbered(name, self.numbers, is_english)
        return with_note(words, self.note, self.after, is_english) if self.note else words


class InstrumentBook:
    """某一刻的樂器對照；內容不會變"""

    def __init__(
        self, instruments: Iterable[Mapping[str, str]] = (), sections: Iterable[Mapping[str, str]] = (), language: str = LOCALE_ZH_TW,
    ):
        """
        Args:
            instruments: 樂器對照工作表的列
            sections: 舊的聲部組對照的列
            language: 聲部名稱寫哪種語言（介面語言的代碼）
        """
        self.language = language
        self._entries: Dict[str, InstrumentEntry] = {}  # 編號 → 一種樂器，依工作表、內建的先後
        self._by_key: Dict[str, str] = {}               # 每一種寫法 → 編號；先登記的為準
        self._read_already: Dict[str, Optional[_Read]] = {}
        self.words: Dict[str, str] = {}                 # 查過的聲部名稱 → 寫成什麼；要看別的聲部的不在裡面（VoiceWords）
        self._from_old: Set[str] = set()                # 舊的聲部組對照有寫的
        rows = list(instruments)
        self._taken = {row["id"] for row in rows}
        chosen = set()
        for row in rows:
            self._add(_entry_of(row, self._known_of(row), is_written=True))
            chosen.update((row["id"], orchestra) for orchestra, column in SECTION_COLUMNS.items() if row[column].strip())
        for known in KNOWN_INSTRUMENTS:
            if words_key(known.name) not in self._by_key:  # 人改了名稱、又把它寫成別的寫法的，已經在上面
                self._add(_entry_of({"id": self.id_for(known.name)}, known))
        for entry in self._entries.values():  # 照規則認得的排在最後：人把它寫成別種的寫法時照人的
            known = _BY_NAME.get(entry.known)
            self._know(entry, known.unlisted if known else ())
        self._take_old(sections, chosen)
        # 名稱怎麼寫只看這些：一樣時，寫出來的也一樣（換聲部組不算）
        self.wording = (language, tuple((each.name, each.english, each.aliases, each.known) for each in self._entries.values()))

    # --- 名稱 ---

    @staticmethod
    def key_of(words: str) -> str:
        """一個寫法的比對鍵：大小寫、全形半形、空白與分隔符號不分"""
        return words_key(words)

    def full(self, name: str) -> str:
        """存進譜庫的寫法：中文全名加上編號；認不得的照原樣"""
        read = self._read(name)
        return read.written(read.entry.name) if read else with_numerals(name.strip())

    def writer(self, names: Iterable[str]) -> Callable[[str], str]:
        """一個版本的聲部名稱怎麼寫，照譜庫選的語言

        Args:
            names: 這個版本的全部聲部；有傳統中音嗩吶時，其他的中音嗩吶標出「加鍵」

        Returns:
            聲部名稱 → 寫成什麼
        """
        tells_keys = any(read and read.entry.known == _TRADITIONAL for read in map(self._read, names))

        def written(name: str) -> str:
            """一個聲部寫成什麼"""
            read = self._read(name)
            if read is None:
                return with_numerals(name.strip())
            is_english = self.language == LOCALE_EN and self._is_told_by_english(read.entry)
            words = read.entry.english if is_english else read.entry.name
            if tells_keys and read.entry.known == _KEYED:
                words = _KEYED_WORDS[LOCALE_EN if is_english else LOCALE_ZH_TW] + words
            return read.written(words, is_english)
        return written

    def _is_told_by_english(self, entry: InstrumentEntry) -> bool:
        """有英文名稱，而且打它就認得是這一種：兩台同時取了一樣的英文時，後面那一種照中文寫，才不會分不出來"""
        return bool(entry.english) and self._by_key.get(words_key(entry.english)) == entry.id

    def knows(self, words: str) -> bool:
        """words 整個就是一種樂器，可以帶結尾編號與括號"""
        return self._read(words) is not None

    def depends_on_others(self, name: str) -> bool:
        """這個聲部怎麼寫要看同一個版本還有哪些聲部（writer）"""
        read = self._read(name)
        return read is not None and read.entry.known == _KEYED

    # --- 是哪種樂器 ---

    def entry_of(self, voice: str) -> Optional[InstrumentEntry]:
        """聲部是哪種樂器；認不得的為 None"""
        read = self._read(voice)
        return read.entry if read else self._entries.get(self._by_key.get(bare_instrument_key(voice)))

    def entry(self, entry_id: str) -> Optional[InstrumentEntry]:
        """編號是 entry_id 的那一種；沒有時為 None"""
        return self._entries.get(entry_id)

    def entry_for(self, voice: str) -> InstrumentEntry:
        """聲部是哪種樂器；認不得的是照它的名稱另外算一種，還沒有寫在樂器對照上"""
        name = bare_instrument_name(voice)
        return self.entry_of(voice) or _entry_of({"id": self.id_for(name), "name_zh": name})

    def instrument_of(self, voice: str) -> str:
        """聲部是哪種樂器：同一種的交出一樣的（比對用，不是名稱）"""
        entry = self.entry_of(voice)
        return entry.id if entry else self.id_for(bare_instrument_name(voice))

    def listed(self, voices: Iterable[str]) -> List[InstrumentEntry]:
        """要列出來的每一種，照總譜由上往下：寫在樂器對照或舊的聲部組對照上的，與 voices 用到的；一個人兼兩樣的不是一種樂器"""
        found = {entry.id: entry for entry in self._entries.values() if entry.is_written or entry.id in self._from_old}
        for voice in dict.fromkeys(voices):
            if voice.strip() and (self.entry_of(voice) or not names_several(voice)):
                entry = self.entry_for(voice)
                found.setdefault(entry.id, entry)
        return sorted(found.values(), key=self._place_in_table)

    def owner_of(self, words: str) -> Optional[InstrumentEntry]:
        """這個寫法現在是哪種樂器的；都不是時為 None"""
        return self._entries.get(self._by_key.get(words_key(words)))

    def id_for(self, name: str) -> str:
        """還沒有的樂器加進樂器對照時的編號：由名稱算出來，兩台電腦都離線時各加一次，加的是同一列；那一列已經改成別種樂器時換一個"""
        key, turn = words_key(name), 1
        while (row_id := _digest(key if turn == 1 else f"{key}:{turn}")) in self._taken:
            turn += 1
        return row_id

    # --- 聲部組與先後 ---

    def section_of(self, voice: str, orchestra: OrchestraType) -> str:
        """聲部在這種樂團屬於哪個聲部組（中文名稱）；人沒有選過、內建的也認不得的是空字串（未設定）"""
        entry = self.entry_of(voice)
        return entry.section(orchestra) if entry else section_of(voice, orchestra)

    def orchestra_of(self, voices: Iterable[str]) -> OrchestraType:
        """這些聲部是國樂團還是西樂團（core/score_order.py）"""
        return orchestra_of(self._known_as(voice) for voice in voices)

    def placement(self, voice: str, orchestra: OrchestraType) -> Tuple[int, int, int]:
        """聲部在總譜上的先後，拿來排序：聲部組、組裡的樂器、結尾編號；人換過聲部組的照換過的，接在那一組的最後"""
        built_in = placement(self._known_as(voice), orchestra)
        section, names, number = self.section_of(voice, orchestra), section_names(orchestra), voice_key(voice)[1] or 0
        place = names.index(section) if section in names else len(names)
        return place, built_in[1] if place == built_in[0] else len(KNOWN_INSTRUMENTS), number

    # --- 內部 ---

    def _known_as(self, voice: str) -> str:
        """內建的規則認得的名稱：社團改過全名的，換回內建的那一種"""
        entry = self.entry_of(voice)
        return entry.known or entry.name if entry else voice

    def _place_in_table(self, entry: InstrumentEntry) -> Tuple:
        """在樂器對照上的先後：國樂團的聲部組、西樂團的聲部組，組裡照總譜；都沒有的在最後"""
        places = [
            (not is_listed(entry.known, orchestra), order, *self.placement(entry.name, orchestra)[:2])
            for order, orchestra in enumerate(SECTION_COLUMNS) if entry.section(orchestra)
        ]
        return min(places, default=(True, len(SECTION_COLUMNS), 0, 0)), entry.name

    def _known_of(self, row: Mapping[str, str]) -> Optional[KnownInstrument]:
        """樂器對照的一列是內建的哪一種：編號是由它算出來的，或寫著它的名稱；都不是時為 None"""
        if row["id"] in _BY_ID:
            return _BY_ID[row["id"]]
        words = (row["name_zh"], row["name_en"], *split_aliases(row["aliases"]))
        return next((_BY_KEY[key] for key in map(words_key, words) if key in _BY_KEY), None)

    def _add(self, entry: InstrumentEntry) -> None:
        """記下一種樂器與它列出來的每一種寫法"""
        self._entries[entry.id] = entry
        self._know(entry, (entry.name, entry.english, *entry.aliases))

    def _know(self, entry: InstrumentEntry, ways: Iterable[str]) -> None:
        """記下一種樂器的幾種寫法；前面記過的寫法為準"""
        keyed = [_KEYED_WORDS[LOCALE_ZH_TW] + entry.name, _KEYED_WORDS[LOCALE_EN] + entry.english] if entry.known == _KEYED else []
        for words in (*ways, *keyed):
            if words_key(words):
                self._by_key.setdefault(words_key(words), entry.id)

    def _take_old(self, sections: Iterable[Mapping[str, str]], chosen: Set[Tuple[str, OrchestraType]]) -> None:
        """舊的聲部組對照：樂器對照沒有寫的照它，前面的為準；認不得的名稱另外算一種

        Args:
            sections: 舊的聲部組對照的列
            chosen: 樂器對照上已經寫了的（哪種樂器，哪種樂團）
        """
        orchestras = {orchestra.value: orchestra for orchestra in SECTION_COLUMNS}
        for row in sections:
            orchestra, section = orchestras.get(row["orchestra_type"].strip()), row["section"].strip()
            if orchestra is None or not section or not row["instrument"].strip():
                continue
            entry = self.entry_for(row["instrument"])
            if entry.id not in self._entries:
                self._add(entry)
                self._taken.add(entry.id)
            self._from_old.add(entry.id)
            if (entry.id, orchestra) not in chosen:
                chosen.add((entry.id, orchestra))
                self._entries[entry.id] = replace(entry, sections=tuple(
                    section if each is orchestra else entry.section(each) for each in SECTION_COLUMNS
                ))
            self._read_already.clear()  # 剛才查的是改之前的

    def _read(self, name: str) -> Optional[_Read]:
        """看懂一個聲部名稱；認不得是哪種樂器時為 None"""
        if name not in self._read_already:
            self._read_already[name] = self._read_now(name.strip())
        return self._read_already[name]

    def _read_now(self, name: str) -> Optional[_Read]:
        """同 _read，不看之前看過的"""
        found = self._numbered(name)
        if found:
            return found
        head, note, tail = split_note(name)
        found = self._numbered(head) if note else None
        after = split_numbers(f"聲部 {tail}")
        if found is None or tail and after.words != "聲部":
            return None
        return _Read(found.entry, found.numbers, note, after.numbers)

    def _numbered(self, words: str) -> Optional[_Read]:
        """整個是一種樂器，或樂器加上結尾的編號"""
        whole = self.owner_of(words)
        if whole:
            return _Read(whole)
        found = split_numbers(words)
        entry = self.owner_of(found.words) if found.numbers else None
        return _Read(entry, found.numbers) if entry else None


class VoiceWords:
    """一份譜庫裡，分譜的每一列是哪個聲部、怎麼寫"""

    def __init__(self, rows: Rows):
        """
        Args:
            rows: 譜庫的內容（core/catalog_state.py）
        """
        self._book, self._parts = book_of(rows), rows[SHEET_PARTS]

    def of(self, part: Row) -> str:
        """分譜的一列寫成什麼，照譜庫選的語言；總譜與沒有名稱的是空字串"""
        name = part.get("instrument_name", "")
        words = self._book.words.get(name)
        if words is not None:
            return words
        if self._book.depends_on_others(name):
            return self._book.writer((_TRADITIONAL,) if part.get("edition_id") in self._told_apart else ())(name)
        words = self._book.words[name] = self._book.writer(())(name)
        return words

    @cached_property
    def _told_apart(self) -> Set[str]:
        """有傳統中音嗩吶的版本（編號）：那裡的中音嗩吶要標出「加鍵」"""
        names = {row["instrument_name"] for row in self._parts.values()}
        traditional = {name for name in names if (entry := self._book.entry_of(name)) and entry.known == _TRADITIONAL}
        return {row["edition_id"] for row in self._parts.values() if row["instrument_name"] in traditional} if traditional else set()


def book_of(rows: Rows) -> InstrumentBook:
    """譜庫現在的樂器對照；內容一樣時是同一份

    Args:
        rows: 譜庫的內容（core/catalog_state.py）
    """
    return shared_book(rows[SHEET_INSTRUMENTS].values(), rows[SHEET_SECTIONS].values(), voice_language(rows))


def book_in_tables(tables: Mapping[str, Sequence[Sequence[str]]]) -> InstrumentBook:
    """同 book_of，內容是工作表的列（含標題列）；還沒建立的工作表可以沒有"""
    instruments, sections, settings = (
        [record for _number, record in core_records(tables.get(sheet, []), sheet).values()]
        for sheet in (SHEET_INSTRUMENTS, SHEET_SECTIONS, SHEET_CLUB_SETTINGS)
    )
    return shared_book(
        instruments, sections, voice_language({SHEET_CLUB_SETTINGS: {row_id_of(row): row for row in settings}}),
    )


def shared_book(
    instruments: Iterable[Mapping[str, str]], sections: Iterable[Mapping[str, str]], language: str = LOCALE_ZH_TW,
) -> InstrumentBook:
    """同 InstrumentBook，內容一樣時是同一份，查過的不必再查"""
    return _book(_frozen(instruments), _frozen(sections), language)


@lru_cache(maxsize=8)
def _book(instruments: Tuple, sections: Tuple, language: str) -> InstrumentBook:
    """同 shared_book"""
    return InstrumentBook(map(dict, instruments), map(dict, sections), language)


def _frozen(rows: Iterable[Mapping[str, str]]) -> Tuple:
    """可以拿來比的一份"""
    return tuple(tuple(row.items()) for row in rows)


def _entry_of(row: Mapping[str, str], known: Optional[KnownInstrument] = None, is_written: bool = False) -> InstrumentEntry:
    """樂器對照的一列，空著的照內建的；只有編號時整個是內建的

    Args:
        row: 那一列，至少有編號
        known: 內建的哪一種；都不是時為 None
        is_written: 樂器對照上已經有這一列
    """
    typed = {key: value.strip() for key, value in row.items()}
    name = typed.get("name_zh") or (known.name if known else typed.get("name_en", ""))
    english = typed.get("name_en") or (known.english if known else "")
    aliases = split_aliases(typed.get("aliases", "")) or (list(known.aliases) if known else [])
    return InstrumentEntry(
        typed["id"], name, english, tuple(dict.fromkeys(aliases)), tuple(
            typed.get(column) or section_of(known.name if known else name, orchestra) or section_of(english, orchestra)
            for orchestra, column in SECTION_COLUMNS.items()
        ), known.name if known else "", is_written,
    )


def split_aliases(aliases: str) -> List[str]:
    """「譜上也會寫成」一格裡的每一個寫法"""
    return [words.strip() for words in _BETWEEN.split(aliases) if words.strip()]


def _digest(key: str) -> str:
    """樂器的編號"""
    return hashlib.md5(f"instrument:{key}".encode("utf-8")).hexdigest()[:16]


_BY_NAME = {known.name: known for known in KNOWN_INSTRUMENTS}
_BY_ID = {_digest(words_key(known.name)): known for known in KNOWN_INSTRUMENTS}
_BY_KEY = {
    words_key(words): known for known in KNOWN_INSTRUMENTS
    for words in (known.name, known.english, *known.aliases, *known.unlisted) if words
}
