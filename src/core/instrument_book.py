# -*- coding: utf-8 -*-
"""
樂器對照：每種樂器的全名、英文、譜上也會寫成什麼、聲部組，與聲部名稱怎麼統一

一個譜庫一份，把三處合起來：樂器對照工作表（人在設定或試算表上改的）、舊的聲部組對照、內建的（core/instrument_table.py、
core/score_order.py）。前面的有寫就照它，空著的照後面的。

樂器以編號認。聲部存的是那種樂器的 stored：內建的是內建的全名，社團自己加的是加進來時的名稱，之後改全名也不變。人改的全名、英文只記在
對照的那一列，空著的欄照內建的。

- 匯入、手動輸入與試算表上打的，存進譜庫之前都經 full：換成 stored，結尾編號寫羅馬數字，兩部印在同一份的寫「新笛 I、II」；認不得的照原樣。
  同一批裡有「擊樂 1-1」「擊樂 2-1」時，「擊樂 1-2」是第一部的第二份，照原樣：存的時候、寫的時候都要給旁邊有哪些聲部
- 畫面、檔名與試算表上的名稱都經 writer：照譜庫選的語言寫現在的名稱，沒有英文的照中文寫。存的一直是同一個，所以換語言、改全名都不必改
  任何一首，換回來一字不差；改全名又復原，別台剛加的聲部還是同一種樂器
- 兩種樂器的名稱一樣時（兩台電腦各改各的），後面那一種寫 stored，才分得出來
- 「加鍵」只在那個版本有傳統中音嗩吶時才標在中音嗩吶上，看有哪些聲部決定，不存
- 聲部組跟著樂器走，國樂團與西樂團各一個；人沒有選過、內建的也認不得的是空字串，畫面寫「未設定」，不亂猜

使用範例：
    book = book_of(state.rows, state.locale)
    book.full("高嗩1")                                  # 高音嗩吶 I
    [book.writer(names)(name) for name in names]        # 這一首的聲部怎麼寫
    book.section_of("二胡 II", OrchestraType.CHINESE)    # 拉弦
"""
import hashlib
import re
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from typing import Callable, Dict, FrozenSet, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple, Union

from core.catalog_constants import SHEET_CLUB_SETTINGS, SHEET_HEADERS, SHEET_INSTRUMENTS, SHEET_PARTS, SHEET_SECTIONS
from core.catalog_rows import Row, Rows, core_records, row_id_of
from core.club_settings import voice_language
from core.constants import LOCALE_EN, LOCALE_ZH_TW, OrchestraType
from core.instrument_table import KNOWN_INSTRUMENTS, KnownInstrument
from core.score_order import ends_with_instrument, is_listed, orchestra_of, placement, section_names, section_of
from core.voice_names import bare_instrument_key, bare_instrument_name, voice_key, words_key
from core.voice_spelling import Numbered, names_several, numbered, split_note, split_numbers, with_note, with_numerals

# 樂器對照工作表記這種樂團的聲部組的欄
SECTION_COLUMNS: Mapping[OrchestraType, str] = {
    OrchestraType.CHINESE: "section_chinese", OrchestraType.WESTERN: "section_western",
}
# 「譜上也會寫成」一格裡幾個寫法之間；一個寫法裡不能有
BETWEEN_WAYS = re.compile("[、,，;；]")
# 一部最多分成幾份：排先後時「2-1」在「1-12」後面
_MOST_DESKS = 100
# 哪一種出現時，哪一種要標出「加鍵」
_TRADITIONAL, _KEYED = "傳統中音嗩吶", "中音嗩吶"
_KEYED_WORDS = {LOCALE_ZH_TW: "加鍵", LOCALE_EN: "Keyed "}


@dataclass(frozen=True)
class InstrumentEntry:
    """一種樂器現在的樣子

    Attributes:
        id: 樂器對照那一列的編號；還沒有那一列時是加進去之後的
        name: 中文全名；社團自己取、只有英文的是英文
        stored: 存進譜庫的名稱，改全名也不變
        english: 英文全名；沒有時為空字串
        aliases: 譜上也會寫成什麼；改了全名的，stored 也在裡面
        sections: 樂團 → 聲部組（中文名稱）；未設定的是空字串
        known: 是內建的哪一種（中文全名）；不是內建的為空字串
        is_written: 樂器對照上已經有這一列
        unshown: 樂器對照上寫的全名，已經是另一種的，所以 name 是 stored；平常是空字串
    """
    id: str
    name: str
    stored: str
    english: str = ""
    aliases: Tuple[str, ...] = ()
    sections: Tuple[str, str] = ("", "")
    known: str = ""
    is_written: bool = False
    unshown: str = ""

    def section(self, orchestra: OrchestraType) -> str:
        """在這種樂團的聲部組；未設定的是空字串"""
        return self.sections[tuple(SECTION_COLUMNS).index(orchestra)]

    @property
    def is_built_in(self) -> bool:
        """是內建的那一種，不是社團自己加的"""
        return words_key(self.stored) in _NAMES


class PassedOver(NamedTuple):
    """舊的聲部組對照上，同一種樂器寫了兩列、沒有照它的那一列

    Attributes:
        entry_id: 哪種樂器
        words: 那一列寫的名稱
        orchestra: 哪一種樂團
        section: 那一列的聲部組（中文名稱）
    """
    entry_id: str
    words: str
    orchestra: OrchestraType
    section: str


class _Read(NamedTuple):
    """看懂的聲部名稱：哪種樂器、編號、後面的括號、括號後面的編號，看不懂而照原樣的編號；ranged、is_split 同 voice_spelling.Numbered"""
    entry: InstrumentEntry
    numbers: Tuple[int, ...] = ()
    note: str = ""
    after: Tuple[int, ...] = ()
    unread: str = ""
    ranged: str = ""
    is_split: bool = False

    def written(self, name: str, is_english: bool = False, as_typed: bool = False) -> str:
        """樂器寫成 name，拼回聲部名稱；as_typed 時「1-2」照原樣，不是兩部"""
        kept = self.unread or (self.ranged if as_typed else "")
        words = f"{name} {kept}" if kept else numbered(name, self.numbers, is_english)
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
        self._splits: Dict[str, str] = {}               # 聲部名稱 → 是哪一種的 1-1 這種寫法（_kind_split）
        self.words: Dict[str, str] = {}                 # 查過的聲部名稱 → 寫成什麼；要看別的聲部的不在裡面（VoiceWords）
        self._from_old: Set[str] = set()                # 舊的聲部組對照有寫的
        self.passed_over: List[PassedOver] = []         # 舊的聲部組對照上沒有照的；人在樂器對照選過聲部組就不在裡面
        rows = list(instruments)
        self._write(rows)
        for known in KNOWN_INSTRUMENTS:
            if words_key(known.name) not in self._by_key:  # 社團把自己加的那一種改成這個名稱的，已經在上面
                entry = _entry_of({"id": self.id_for(known.name)}, known)
                self._entries[entry.id] = entry
                self._know(entry, (entry.name, entry.english, *entry.aliases))
        for entry in self._entries.values():  # 照規則認得的排在最後：人把它寫成別種的寫法時照人的
            known = _BY_NAME.get(entry.known)
            self._know(entry, (known.english, *known.unlisted) if known and entry.is_built_in else ())
        self._take_old(sections, {
            (row["id"], orchestra) for row in rows for orchestra, column in SECTION_COLUMNS.items() if row[column].strip()
        })
        # 名稱怎麼寫只看這些：一樣時，寫出來的也一樣（換聲部組不算）
        self.wording = (language, tuple(
            (each.stored, each.name, each.english, each.aliases, each.known) for each in self._entries.values()
        ))

    # --- 名稱 ---

    @staticmethod
    def key_of(words: str) -> str:
        """一個寫法的比對鍵：大小寫、全形半形、空白與分隔符號不分"""
        return words_key(words)

    def full(self, name: str, among: Iterable[str] = ()) -> str:
        """存進譜庫的寫法：樂器的 stored 加上編號；認不得的照原樣

        Args:
            name: 聲部名稱
            among: 同一個版本、同一批放進來的聲部；有「1-1」「2-1」這種寫法時，「1-2」照原樣。只拿來比是不是同一個聲部時不必給
        """
        read = self._read(name)
        if read:
            return self.restored(name, read.entry.stored, among)
        is_as_typed = self._is_as_typed(name, self._split_in(among))
        return name.strip() if is_as_typed else with_numerals(name.strip(), ends_with_instrument)

    def restored(self, name: str, stored: str, among: Iterable[str] = ()) -> str:
        """樂器換成存作 stored 的那一種，編號與括號照原本的；看不懂編號的照原樣接在後面

        Args:
            name: 聲部名稱
            stored: 那種樂器存進譜庫的名稱
            among: 同 full
        """
        read = self._read(name)
        if read:
            return read.written(stored, as_typed=self._is_as_typed(name, self._split_in(among)))
        name = name.strip()
        return stored + name[len(bare_instrument_name(name)):]

    def writer(self, names: Iterable[str]) -> Callable[[str], str]:
        """一個版本的聲部名稱怎麼寫，照譜庫選的語言

        Args:
            names: 這個版本的全部聲部；有傳統中音嗩吶時，其他的中音嗩吶標出「加鍵」；有「1-1」「2-1」時，「1-2」照原樣

        Returns:
            聲部名稱 → 寫成什麼
        """
        beside = list(names)
        tells_keys, split = any(read and read.entry.known == _TRADITIONAL for read in map(self._read, beside)), self._split_in(beside)

        def written(name: str) -> str:
            """一個聲部寫成什麼"""
            read, as_typed = self._read(name), self._is_as_typed(name, split)
            if read is None:
                return name.strip() if as_typed else with_numerals(name.strip(), ends_with_instrument)
            is_english = self.language == LOCALE_EN and self._is_told_by_english(read.entry)
            words = read.entry.english if is_english else read.entry.name
            if tells_keys and read.entry.known == _KEYED:
                words = _KEYED_WORDS[LOCALE_EN if is_english else LOCALE_ZH_TW] + words
            return read.written(words, is_english, as_typed)
        return written

    def _split_in(self, names: Iterable[str]) -> Set[str]:
        """這些聲部裡，哪幾種樂器有「1-1」「2-1」這種寫法"""
        return {self._kind_split(name) for name in names} - {""}

    def _kind_split(self, name: str) -> str:
        """寫著「1-1」這種的是哪一種樂器；不是這種寫法時為空字串"""
        if name not in self._splits:
            self._splits[name] = self._kind_of(name) if self._numbers_of(name).is_split else ""
        return self._splits[name]

    def _kind_of(self, name: str) -> str:
        """同一種樂器的交出一樣的，認不得的看編號前面的字"""
        read = self._read(name)
        return read.entry.id if read else words_key(split_numbers(name).words)

    def _is_as_typed(self, name: str, split: Set[str]) -> bool:
        """「1-2」這種寫法，旁邊同一種樂器有 1-1、2-1：照原樣"""
        return bool(split) and bool(self._numbers_of(name).ranged) and self._kind_of(name) in split

    def _numbers_of(self, name: str) -> Union["_Read", Numbered]:
        """這個名稱的編號怎麼看"""
        return self._read(name) or split_numbers(name)

    def _is_told_by_english(self, entry: InstrumentEntry) -> bool:
        """有英文名稱，而且打它就認得是這一種：兩台同時取了一樣的英文時，後面那一種照中文寫，才不會分不出來"""
        return bool(entry.english) and self._by_key.get(words_key(entry.english)) == entry.id

    @staticmethod
    def keys_of(voice: str) -> FrozenSet[str]:
        """認一個聲部是哪種樂器時會查的每一個寫法（比對鍵）：樂器對照多了其中一個，它就可能變成別種"""
        whole = voice.strip()
        head = split_note(whole)[0]
        ways = (whole, split_numbers(whole).words, head, split_numbers(head).words)
        return frozenset((*map(words_key, ways), bare_instrument_key(voice))) - {""}

    def knows(self, words: str) -> bool:
        """words 整個就是一種樂器，可以帶結尾編號與括號"""
        return self._read(words) is not None

    def depends_on_others(self, name: str) -> bool:
        """這個聲部怎麼寫要看同一個版本還有哪些聲部（writer）"""
        read = self._read(name)
        return read is not None and read.entry.known == _KEYED or bool(self._numbers_of(name).ranged)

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
        return self.entry_of(voice) or _entry_of({"id": self.id_for(name), "stored_name": name})

    def new_entry(self, name: str) -> InstrumentEntry:
        """社團自己加的一種，全名就是 name；還沒有寫在樂器對照上"""
        return _entry_of({"id": self.id_for(name), "stored_name": name})

    def ways_of(self, voice: str) -> Tuple[str, ...]:
        """一個聲部另外還會寫成什麼，連同編號：「高音嗩吶 II」是「高嗩 II」「s.suona II」「Soprano Suona II」；打字時的建議以它們比"""
        read = self._read(voice)
        if read is None:
            return ()
        entry = read.entry
        return tuple(read.written(way) for way in dict.fromkeys((entry.name, entry.english, *entry.aliases)) if way)

    def is_numbered(self, words: str) -> bool:
        """結尾是編號，或看起來是編號：不能當一種樂器的寫法，編號會不見。「萬一」不是"""
        found = split_numbers(words)
        return bool(found.numbers or found.unread) and (not found.is_glued or ends_with_instrument(found.words))

    @staticmethod
    def is_built_in_name(words: str) -> bool:
        """是內建的一種樂器的全名、英文；它別的寫法不算"""
        found = _BY_KEY.get(words_key(words))
        return found is not None and words_key(words) in map(words_key, (found.name, found.english, *found.full_english))

    @staticmethod
    def built_in_english(entry: InstrumentEntry) -> str:
        """樂器對照的英文空著時寫什麼"""
        return _BY_NAME[entry.known].english if entry.known else ""

    @staticmethod
    def built_in_aliases(entry: InstrumentEntry) -> Tuple[str, ...]:
        """樂器對照的「譜上也會寫成」空著時是哪幾個"""
        return _BY_NAME[entry.known].aliases if entry.known else ()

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

    @staticmethod
    def id_for(name: str) -> str:
        """還沒有的樂器加進樂器對照時的編號：由 stored 算出來，兩台電腦都離線時各加一次，加的是同一列"""
        return _digest(words_key(name))

    # --- 聲部組與先後 ---

    def section_of(self, voice: str, orchestra: OrchestraType) -> str:
        """聲部在這種樂團屬於哪個聲部組（中文名稱）；人沒有選過、內建的也認不得的是空字串（未設定）"""
        entry = self.entry_of(voice)
        return entry.section(orchestra) if entry else section_of(voice, orchestra)

    def orchestra_of(self, voices: Iterable[str]) -> OrchestraType:
        """這些聲部是國樂團還是西樂團（core/score_order.py）"""
        return orchestra_of(self._known_as(voice) for voice in voices)

    def placement(self, voice: str, orchestra: OrchestraType) -> Tuple[int, int, int]:
        """聲部在總譜上的先後，拿來排序：聲部組、組裡的樂器、結尾編號（1-1、1-2、2-1）；人換過聲部組的照換過的，接在那一組的最後"""
        built_in = placement(self._known_as(voice), orchestra)
        section, names, desk = self.section_of(voice, orchestra), section_names(orchestra), split_numbers(voice).desk
        number = desk[0] * _MOST_DESKS + desk[1] if desk else (voice_key(voice)[1] or 0) * _MOST_DESKS
        place = names.index(section) if section in names else len(names)
        return place, built_in[1] if place == built_in[0] else len(KNOWN_INSTRUMENTS), number

    # --- 內部 ---

    def _known_as(self, voice: str) -> str:
        """內建的規則認得的名稱：社團改過全名的，換回內建的那一種"""
        entry = self.entry_of(voice)
        return entry.known or entry.stored if entry else voice

    def _place_in_table(self, entry: InstrumentEntry) -> Tuple:
        """在樂器對照上的先後：國樂團的聲部組、西樂團的聲部組，組裡照總譜；都沒有的在最後"""
        places = [
            (not is_listed(entry.known, orchestra), order, *self.placement(entry.stored, orchestra)[:2])
            for order, orchestra in enumerate(SECTION_COLUMNS) if entry.section(orchestra)
        ]
        return min(places, default=(True, len(SECTION_COLUMNS), 0, 0)), entry.name

    def _write(self, rows: Sequence[Mapping[str, str]]) -> None:
        """記下樂器對照的每一列。一個寫法好幾列都有時：存進譜庫的最先，才不會把聲部算成別種；再來是全名、英文、譜上也會寫成的"""
        entries = [_entry_of(row, _known_of(row), is_written=True) for row in rows]
        for ways in (lambda each: (each.stored,), lambda each: (each.name,), lambda each: (each.english,), lambda each: each.aliases):
            for entry in entries:
                self._know(entry, ways(entry), is_plain=True)
        for entry in entries:
            is_own = self._by_key.get(words_key(entry.name)) == entry.id
            self._entries[entry.id] = entry if is_own else replace(entry, name=entry.stored, unshown=entry.name)
            self._know(self._entries[entry.id], ())

    def _know(self, entry: InstrumentEntry, ways: Iterable[str], is_plain: bool = False) -> None:
        """記下一種樂器的幾種寫法，前面記過的寫法為準；is_plain 時不連同標出「加鍵」的"""
        keyed = [_KEYED_WORDS[LOCALE_ZH_TW] + entry.name, _KEYED_WORDS[LOCALE_EN] + entry.english]
        for words in (*ways, *(keyed if entry.known == _KEYED and not is_plain else ())):
            if words_key(words):
                self._by_key.setdefault(words_key(words), entry.id)

    def _take_old(self, sections: Iterable[Mapping[str, str]], chosen: Set[Tuple[str, OrchestraType]]) -> None:
        """舊的聲部組對照：樂器對照沒有寫的照它；認不得的名稱另外算一種。同一種樂器寫了兩列（二胡、Erhu）時，寫著全名的那一列為準，
        都不是時前面的為準，寫得不同的另一列放進 passed_over

        Args:
            sections: 舊的聲部組對照的列
            chosen: 樂器對照上已經寫了的（哪種樂器，哪種樂團）
        """
        orchestras = {orchestra.value: orchestra for orchestra in SECTION_COLUMNS}
        listed = [
            (row["instrument"].strip(), orchestras[row["orchestra_type"].strip()], row["section"].strip()) for row in sections
            if row["orchestra_type"].strip() in orchestras and row["section"].strip() and row["instrument"].strip()
        ]
        taken: Dict[Tuple[str, OrchestraType], str] = {}
        for words, orchestra, section in sorted(
            listed, key=lambda each: words_key(each[0]) != words_key(self.entry_for(each[0]).stored),
        ):
            entry = self.entry_for(words)
            if entry.id not in self._entries:
                self._entries[entry.id] = entry
                self._know(entry, (entry.name,))
                self._read_already.clear()  # 剛才查的是加進來之前的
            self._from_old.add(entry.id)
            place = entry.id, orchestra
            if place in chosen:
                continue
            if taken.setdefault(place, section) != section:
                self.passed_over.append(PassedOver(entry.id, words, orchestra, section))
        for (entry_id, orchestra), section in taken.items():
            entry = self._entries[entry_id]
            self._entries[entry_id] = replace(entry, sections=tuple(
                section if each is orchestra else entry.section(each) for each in SECTION_COLUMNS
            ))
        self._read_already.clear()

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
        if found is None or tail and not after.numbers:
            return None
        return found._replace(note=note, after=after.numbers)

    def _numbered(self, words: str) -> Optional[_Read]:
        """整個是一種樂器，或樂器加上結尾的編號"""
        whole = self.owner_of(words)
        if whole:
            return _Read(whole)
        found = split_numbers(words)
        entry = self.owner_of(found.words) if found.numbers or found.unread else None
        return _Read(entry, found.numbers, unread=found.unread, ranged=found.ranged, is_split=found.is_split) if entry else None


class VoiceWords:
    """一份譜庫裡，分譜的每一列是哪個聲部、怎麼寫"""

    def __init__(self, rows: Rows, locale: str, language: str = ""):
        """
        Args:
            rows: 譜庫的內容（core/catalog_state.py）
            locale: 譜庫目錄的欄位語言
            language: 寫哪種語言（介面語言的代碼）；空字串時照譜庫選的
        """
        self._book, self._parts = book_of(rows, locale, language), rows[SHEET_PARTS]
        self._writers: Dict[str, Callable[[str], str]] = {}  # 版本（編號）→ 那個版本的聲部怎麼寫

    @property
    def language(self) -> str:
        """寫哪種語言（介面語言的代碼）"""
        return self._book.language

    def of(self, part: Row) -> str:
        """分譜的一列寫成什麼，照譜庫選的語言；總譜與沒有名稱的是空字串"""
        name = part.get("instrument_name", "")
        words = self._book.words.get(name)
        if words is not None:
            return words
        if self._book.depends_on_others(name):
            edition_id = part.get("edition_id", "")
            if edition_id not in self._writers:
                self._writers[edition_id] = self._book.writer(self._beside.get(edition_id, ()))
            return self._writers[edition_id](name)
        words = self._book.words[name] = self._book.writer(())(name)
        return words

    @cached_property
    def _beside(self) -> Dict[str, List[str]]:
        """版本（編號）→ 它的每一個聲部"""
        found: Dict[str, List[str]] = {}
        for row in self._parts.values():
            found.setdefault(row["edition_id"], []).append(row["instrument_name"])
        return found


def book_of(rows: Rows, locale: str, language: str = "") -> InstrumentBook:
    """譜庫現在的樂器對照；內容一樣時是同一份

    Args:
        rows: 譜庫的內容（core/catalog_state.py）
        locale: 譜庫目錄的欄位語言：沒有選過聲部名稱的語言時照它
        language: 寫哪種語言（介面語言的代碼）；空字串時照譜庫選的
    """
    return shared_book(rows[SHEET_INSTRUMENTS].values(), rows[SHEET_SECTIONS].values(), language or voice_language(rows, locale))


def book_in_tables(tables: Mapping[str, Sequence[Sequence[str]]], locale: str) -> InstrumentBook:
    """同 book_of，內容是工作表的列（含標題列）；還沒建立的工作表可以沒有"""
    instruments, sections, settings = (
        [record for _number, record in core_records(tables.get(sheet, []), sheet).values()]
        for sheet in (SHEET_INSTRUMENTS, SHEET_SECTIONS, SHEET_CLUB_SETTINGS)
    )
    return shared_book(
        instruments, sections, voice_language({SHEET_CLUB_SETTINGS: {row_id_of(row): row for row in settings}}, locale),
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


def _known_of(row: Mapping[str, str]) -> Optional[KnownInstrument]:
    """樂器對照的一列是內建的哪一種：編號是由它算出來的；社團自己加的看它的名稱。人直接在工作表上加的列（沒有 stored_name）連別的寫法
    也看；都不是時為 None"""
    if row["id"] in _BY_ID:
        return _BY_ID[row["id"]]
    others = () if row.get("stored_name", "").strip() else split_aliases(row["aliases"])
    return next((_BY_KEY[key] for key in map(words_key, (row["name_zh"], row["name_en"], *others)) if key in _BY_KEY), None)


def _entry_of(row: Mapping[str, str], known: Optional[KnownInstrument] = None, is_written: bool = False) -> InstrumentEntry:
    """樂器對照的一列，空著的照內建的；只有編號時整個是內建的

    Args:
        row: 那一列，至少有編號
        known: 內建的哪一種；都不是時為 None
        is_written: 樂器對照上已經有這一列
    """
    typed = {key: value.strip() for key, value in row.items()}
    stored = typed.get("stored_name") or (known.name if known else typed.get("name_zh") or typed.get("name_en", ""))
    name = typed.get("name_zh") or stored
    aliases = split_aliases(typed.get("aliases", "")) or (list(known.aliases) if known else [])
    if words_key(stored) not in map(words_key, (name, *aliases)):
        aliases.append(stored)
    return InstrumentEntry(
        typed["id"], name, stored, typed.get("name_en") or (known.english if known else ""), tuple(dict.fromkeys(aliases)), tuple(
            typed.get(column) or section_of(stored, orchestra) or (section_of(known.name, orchestra) if known else "")
            for orchestra, column in SECTION_COLUMNS.items()
        ), known.name if known else "", is_written,
    )


def instrument_of_row(row: Mapping[str, str]) -> InstrumentEntry:
    """只看樂器對照的一列，是哪種樂器、現在的樣子；沒有的欄是空的。別處改的寫給人看時用"""
    whole = {**dict.fromkeys(SHEET_HEADERS[SHEET_INSTRUMENTS], ""), **row}
    return _entry_of(whole, _known_of(whole), is_written=True)


def split_aliases(aliases: str) -> List[str]:
    """「譜上也會寫成」一格裡的每一個寫法"""
    return [words.strip() for words in BETWEEN_WAYS.split(aliases) if words.strip()]


def _digest(key: str) -> str:
    """樂器的編號"""
    return hashlib.md5(f"instrument:{key}".encode("utf-8")).hexdigest()[:16]


_BY_NAME = {known.name: known for known in KNOWN_INSTRUMENTS}
_NAMES = {words_key(known.name) for known in KNOWN_INSTRUMENTS}
_BY_ID = {_digest(words_key(known.name)): known for known in KNOWN_INSTRUMENTS}
_BY_KEY = {
    words_key(words): known for known in KNOWN_INSTRUMENTS
    for words in (known.name, known.english, *known.aliases, *known.unlisted) if words
}
