# -*- coding: utf-8 -*-
"""
沒登入時整理的那一份的樂器，在接上的譜庫裡是哪一種：兩邊各有一份樂器對照（core/instrument_book.py），寫法可以不同

每一個聲部都還是原本那種樂器，譜庫原本的聲部也是。兩邊這樣算同一種，一種只對一種：

    - 編號一樣。內建的一定一樣，全名、英文、譜上的寫法改得不同也是
    - 編號不同、現在的全名一樣（兩邊各自加的）
    - 其他的在譜庫裡是另一種，照原本的加進去。它的名稱在譜庫已經是別種樂器的寫法時加上「另一種」；之後要併成一種，在設定把它寫進那一種的
      「譜上也會寫成」就好，併錯了卻分不開

沒登入時還不認得的名稱照譜庫認：譜庫說它是哪種樂器的寫法就是那一種，跟匯入時一樣。同一處有另一個聲部會因此變成同名時不照，當成另一種。

聲部換成譜庫那種樂器存的名稱（stored），跟匯入時一樣。譜庫已經有的樂器照譜庫的，只補還沒有的聲部組與別的寫法；譜庫還沒有
曲目時（is_new）空著的欄都補。會讓別的聲部變成別種的寫法不帶。

使用範例：
    moved = InstrumentMove(Voices(book_of(source_rows, locale), {("e1", ""): ["大嗩 I"]}), book_of(rows, locale))
    moved.add_to(edits, moved.kinds, is_new=False)      # 譜庫沒有的加進樂器對照
    moved.name("大嗩 I", ["大嗩 I"], book_in(edits))     # 存進譜庫時寫什麼
"""
from types import MappingProxyType
from typing import Callable, Collection, Dict, FrozenSet, Hashable, Iterable, List, Mapping, NamedTuple, Optional, Set, Tuple

from core.catalog_constants import SHEET_INSTRUMENTS
from core.catalog_edits import SheetEdits
from core.catalog_rows import core_records
from core.instrument_book import SECTION_COLUMNS, InstrumentBook, InstrumentEntry
from core.instrument_edits import next_order
from core.score_order import section_of

# 名稱在譜庫已經是別種樂器的寫法時，加在前面
_ANOTHER = "另一種"


class Voices(NamedTuple):
    """沒登入時整理的那一份的聲部

    Attributes:
        book: 它的樂器對照
        places: 每一處（版本與樂章）→ 那裡的聲部名稱，連同刪掉的、切到一半新增的
    """
    book: InstrumentBook
    places: Mapping[Hashable, Collection[str]]


class _Kind(NamedTuple):
    """在譜庫裡是哪一種：樂器對照的編號，與聲部存的名稱"""
    id: str
    stored: str


class InstrumentMove:
    """沒登入時整理的那一份的每一種樂器，在譜庫裡是哪一種"""

    def __init__(
        self, voices: Voices, here: InstrumentBook, heard: Iterable[str] = (), placed: Mapping[str, str] = MappingProxyType({}),
    ):
        """
        Args:
            voices: 沒登入時整理的那一份的
            here: 譜庫現在的樂器對照
            heard: 譜庫裡的每一個聲部名稱，連同刪掉的、切到一半新增的
            placed: 之前放進來過的：哪一種（沒登入時的編號）→ 那時聲部存的名稱。之後譜庫把它改名、併進別種，也還跟著同一種
        """
        self._from, self._here, self._places = voices.book, here, voices.places
        self._heard = _looked_up(heard, here)
        spoken = list(dict.fromkeys(name for names in voices.places.values() for name in names if name.strip()))
        listed = {entry.id: entry for entry in (*self._from.listed(spoken), *map(self._from.entry_for, spoken))}
        self._known = {entry_id: entry for entry_id, entry in listed.items() if self._from.entry(entry_id)}
        self._unknown = {entry_id: entry for entry_id, entry in listed.items() if entry_id not in self._known}
        self._kinds: Dict[str, _Kind] = {}
        self._used: Set[str] = set()  # 已經有哪一種對到的
        self._heard_kinds = frozenset(kind for kinds in self._heard.values() for kind in kinds)  # 譜庫的聲部用到的
        for entry_id, stored in placed.items():
            if entry_id in listed:
                self._match(entry_id, _Kind(here.entry_for(stored).id, stored))
        self._settled = frozenset(self._kinds)
        self._match_known()
        self._match_unknown()

    # --- 對到哪一種 ---

    @property
    def kinds(self) -> FrozenSet[str]:
        """沒登入時整理的那一份認得的每一種樂器（那一份的編號）"""
        return frozenset(self._known)

    @property
    def matched(self) -> FrozenSet[Tuple[str, str]]:
        """每一種（那一份的編號）在譜庫存成什麼名稱"""
        return frozenset((entry_id, kind.stored) for entry_id, kind in self._kinds.items())

    def kinds_in(self, names: Iterable[str]) -> FrozenSet[str]:
        """這些聲部是哪幾種樂器（那一份的編號）"""
        return frozenset(self._from.instrument_of(name) for name in names if name.strip())

    def stored(self, kinds: Iterable[str]) -> Dict[str, str]:
        """要記住的：這幾種各存成什麼名稱（__init__ 的 placed）；內建的、名稱沒有換的不會變，不必記"""
        found = {kind: self._kinds[kind].stored for kind in kinds if kind in self._kinds}
        return {
            kind: stored for kind, stored in found.items()
            if kind not in self._known or not self._known[kind].is_built_in or stored != self._known[kind].stored
        }

    def _match(self, entry_id: str, kind: _Kind) -> None:
        """記下一種對到哪一種"""
        self._kinds[entry_id] = kind
        self._used.add(kind.id)

    def _match_known(self) -> None:
        """編號一樣的先，不認得的也算；認得的再來是全名一樣的，剩下的是譜庫沒有的"""
        for entry in (*self._known.values(), *self._unknown.values()):
            there = self._here.entry(entry.id)
            if entry.id not in self._kinds and (there or entry.id in self._heard_kinds):
                self._match(entry.id, _Kind(entry.id, there.stored if there else entry.stored))
        left = [entry for entry_id, entry in self._known.items() if entry_id not in self._kinds]
        for entry in left:
            same = self._named(entry.name) if entry.id not in self._kinds else None
            if same is not None and same.id not in self._used:
                self._match(entry.id, same)
        for entry in left:
            if entry.id not in self._kinds:
                self._match(entry.id, self._new_kind(entry))

    def _match_unknown(self) -> None:
        """不認得的照譜庫認；同一處會跟別的聲部變成同名的，是另一種"""
        beside: Dict[str, List[Collection[str]]] = {}  # 哪一種 → 有它的每一處
        for names in self._places.values():
            for kind in self.kinds_in(names) & self._unknown.keys():
                beside.setdefault(kind, []).append(names)
        for entry_id, entry in self._unknown.items():
            if entry_id in self._kinds:
                continue
            there = self._here.entry_of(entry.stored)
            if there is not None and not any(self._is_mixed_up(entry_id, there, names) for names in beside.get(entry_id, ())):
                self._kinds[entry_id] = _Kind(there.id, there.stored)
            else:
                self._match(entry_id, _Kind(entry_id, entry.stored) if there is None else self._new_kind(entry))

    def _is_mixed_up(self, entry_id: str, there: InstrumentEntry, names: Collection[str]) -> bool:
        """這一處，把這一種當成 there 時會跟別的聲部變成同一個

        Args:
            entry_id: 哪一種
            there: 譜庫說它是哪一種
            names: 這一處的聲部
        """
        mine, others = set(), set()
        for name in names:
            kind = self._from.instrument_of(name)
            if kind == entry_id:
                mine.add(self._here.full(name))
            elif kind in self._kinds and self._kinds[kind].id == there.id:
                others.add(self._here.full(self._from.restored(name, there.stored)))
        return bool(mine & others)

    def _named(self, name: str) -> Optional[_Kind]:
        """譜庫裡全名就是 name 的那一種；沒有時為 None"""
        there, own_id = self._here.owner_of(name), self._here.id_for(name)
        if there is not None:
            return _Kind(there.id, there.stored) if self._here.key_of(there.name) == self._here.key_of(name) else None
        return _Kind(own_id, name) if own_id in self._heard_kinds else None

    def _new_kind(self, entry: InstrumentEntry) -> _Kind:
        """譜庫沒有的一種存成什麼：原本的，不行就現在的全名；都已經是別種的寫法時加上「另一種」"""
        for kind in (_Kind(entry.id, entry.stored), _Kind(self._here.id_for(entry.name), entry.name)):
            if self._here.entry(kind.id) is None and self._is_open(kind, entry.id):
                return kind
        words = _ANOTHER + entry.name
        while True:
            same, own_id = self._named(words), self._here.id_for(words)  # 叫這個的是之前放進來過的（復原了、又放一次）：同一種
            kind = same or _Kind(own_id, words)
            if (same or self._here.entry(own_id) is None) and self._is_free(words, kind.id) and self._is_open(kind, entry.id):
                return kind
            words = _ANOTHER + words

    def _is_open(self, kind: _Kind, own_id: str) -> bool:
        """這一種還沒有對到別的：那一份的別種沒有用到，存的名稱在譜庫也不是別種的寫法

        Args:
            kind: 譜庫的哪一種
            own_id: 那一份的哪一種要用
        """
        is_other = kind.id != own_id and (kind.id in self._known or kind.id in self._unknown)
        return not is_other and kind.id not in self._used and self._is_free(kind.stored, kind.id)

    # --- 不能帶的寫法 ---

    def _is_free(self, words: str, kind_id: str) -> bool:
        """這個寫法可以是這一種的：譜庫裡不是別種的，也沒有別種的聲部這樣寫"""
        owner = self._here.owner_of(words)
        return (owner is None or owner.id == kind_id) and self._heard.get(self._here.key_of(words), {kind_id}) <= {kind_id}

    # --- 加進樂器對照 ---

    def add_to(self, edits: SheetEdits, kinds: Collection[str], is_new: bool) -> None:
        """譜庫沒有的樂器加進樂器對照，已經有的補上空著的；之前放進來過的不再補，那之後改的都照譜庫的

        Args:
            edits: 這次改動
            kinds: 那一份的哪幾種（編號）
            is_new: 譜庫還沒有曲目：空著的欄都照那一份的
        """
        for entry_id, entry in self._known.items():
            if entry_id in kinds and entry_id not in self._settled:
                self._add(edits, entry, is_new)
        edits.show_changes()

    def _add(self, edits: SheetEdits, entry: InstrumentEntry, is_new: bool) -> None:
        """一種樂器：已經有那一列時補上，沒有就加一列；沒有東西要寫時不加"""
        kind = self._kinds[entry.id]
        number, record = core_records(edits.tables[SHEET_INSTRUMENTS], SHEET_INSTRUMENTS).get(kind.id, (0, {}))
        there = self._here.entry(kind.id) or self._here.new_entry(kind.stored)
        takes_all = is_new or not (self._here.entry(kind.id) or kind.id in self._heard_kinds)

        def free(words: str) -> str:
            """可以帶的寫法；在那一份就是別種的、譜庫是別種的都不行，為空字串"""
            owner = self._from.owner_of(words)
            return words if owner is not None and owner.id == entry.id and self._is_free(words, kind.id) else ""
        wanted: Dict[str, str] = {}
        if takes_all:
            wanted["name_zh"] = free(entry.name) if self._here.key_of(entry.name) != self._here.key_of(kind.stored) else ""
            wanted["name_en"] = free(entry.english) if entry.english != there.english else ""
        if takes_all or not there.is_built_in:
            wanted["aliases"] = self._ways(entry, kind, there, free)
        for orchestra, column in SECTION_COLUMNS.items():
            section, now = entry.section(orchestra), there.section(orchestra)
            is_open = not now or takes_all and now == section_of(there.known or there.stored, orchestra)
            wanted[column] = section if section != now and is_open else ""
        wanted = {column: value for column, value in wanted.items() if value and not record.get(column, "").strip()}
        if number:
            if wanted and not record["stored_name"].strip():  # 人直接在工作表上加的列
                wanted["stored_name"] = kind.stored
            for column, value in wanted.items():
                edits.set(SHEET_INSTRUMENTS, number, column, value)
        elif wanted:
            edits.add(SHEET_INSTRUMENTS, {"id": kind.id, "stored_name": kind.stored, "sort_order": next_order(edits), **wanted})
            edits.show_changes()  # 下一種的排序接在它後面

    def _ways(self, entry: InstrumentEntry, kind: _Kind, there: InstrumentEntry, free: Callable[[str], str]) -> str:
        """「譜上也會寫成」那一格：可以帶的寫法；跟譜庫的一樣、沒有可以帶的時為空字串。譜庫的聲部這樣寫的留著，才還認得

        Args:
            entry: 那一份的
            kind: 在譜庫是哪一種
            there: 譜庫現在的那一種
            free: 可以帶的寫法
        """
        own = {self._here.key_of(words) for words in (kind.stored, there.name, entry.name)}
        ways = [words for words in map(free, entry.aliases) if words and self._here.key_of(words) not in own]
        if not ways or set(ways) == set(there.aliases):
            return ""
        used = [words for words in there.aliases if self._here.key_of(words) in self._heard and self._here.key_of(words) not in own]
        return "、".join(dict.fromkeys((*ways, *used)))

    # --- 聲部 ---

    def name(self, name: str, among: Collection[str], book: InstrumentBook) -> str:
        """一個聲部存進譜庫時寫什麼

        Args:
            name: 那一份存的名稱
            among: 同一個版本的聲部，照那一份存的名稱
            book: 譜庫的樂器對照，連同剛加的
        """
        entry_id = self._from.instrument_of(name) if name.strip() else ""
        kind = self._kinds.get(entry_id)
        if kind is None or kind.id == entry_id in self._unknown:
            return name
        if entry_id in self._unknown and book.instrument_of(name) == kind.id:
            return book.full(name, among)
        return self._from.restored(name, kind.stored, among)


def _looked_up(voices: Iterable[str], book: InstrumentBook) -> Dict[str, Set[str]]:
    """認這些聲部時會查的每一個寫法 → 是哪幾種樂器的聲部：樂器對照多了那個寫法，它們就可能變成別種"""
    found: Dict[str, Set[str]] = {}
    for name in dict.fromkeys(voices):
        if name.strip():
            kind = book.instrument_of(name)
            for key in book.keys_of(name):
                found.setdefault(key, set()).add(kind)
    return found
