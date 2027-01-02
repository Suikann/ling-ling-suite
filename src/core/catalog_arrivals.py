# -*- coding: utf-8 -*-
"""
沒登入時整理的那一份，接上 Google 的譜庫之後併進去：每一件有哪些列，哪些直接放、哪些要先問人

一件（unit）是一首曲目、一場演出，或其他的（THE_REST：樂器對照、社團設定、曲目已經不在的外借紀錄）。每一列照原本的編號放，所以同一件不會
放成兩份；放過的、拿回去的記在 CatalogState.brought，跟著內容一次寫下。

    - 曲目連同版本、樂章、樂器表、時長、外借與曲目單上的那幾列。譜庫沒有同名的直接放；不必問就知道怎麼放的（core/catalog_twins.py 的
      plain_answer）放進那一首；其他的先不放，照匯入的規則問人
    - 作曲家跟譜庫的同名時就是那一位
    - 演出照原本的放成另一場，譜庫剛好有同一天的也不併：同一份曲目單演兩天是兩場
    - 樂器對照照譜庫的；譜庫沒有的樂器才加進去，每一個聲部都還是原本那種樂器（core/instrument_arrivals.py）。社團設定照譜庫的。譜庫還沒有
      曲目時整份帶過去
    - 刪掉與換掉的、切過的切法、說過不要的檔跟著曲目走；發過譜的，發譜紀錄與發到哪裡了跟著那一首（core/publish_state.py）
    - 復原紀錄不帶：放進來是一步，復原就是整個拿回去

只吃內容、交出另一份；來源那一份不改。做的時機與抄譜檔在 services/catalog_arrivals.py。

使用範例：
    source = Source(local_state)
    plan = first_plan(state, source, edit)
    plan.state.brought                       # {"p1": "p1", "p2": ""}：p2 有同名的，要問
    plan.needs                               # 要先抄過去的譜檔
"""
from dataclasses import replace
from functools import cached_property
from typing import Any, Callable, Collection, Dict, FrozenSet, Hashable, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from core.arrival_steps import INSTRUMENT, THE_REST, WITH_PIECE
from core.catalog_conflicts import Place
from core.catalog_constants import (
    CLUB_SETTING_VALUE, SHEET_CLUB_SETTINGS, SHEET_COMPOSERS, SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_DURATIONS,
    SHEET_EDITIONS, SHEET_INSTRUMENTS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES, SHEET_SECTIONS,
    STAMPS,
)
from core.catalog_cuts import CutDraft
from core.catalog_display import composer_named
from core.catalog_edits import SheetEdits
from core.catalog_import import PieceExists, Placed
from core.catalog_models import Composer, sort_order_key
from core.catalog_namesakes import Titles, Wanted, in_rows, question
from core.catalog_rows import Row, Rows, as_model
from core.catalog_state import CatalogState, as_json, mentioned_scores
from core.catalog_steps import RowChange, Step
from core.catalog_thrown import Thrown, packed_thrown
from core.catalog_twins import Undecided, plain_answer, settle_twin
from core.concerts import put_among
from core.instrument_arrivals import InstrumentMove, Voices
from core.instrument_book import InstrumentBook, book_of
from core.publish_state import Publishing, with_publishing, without_publishing
from core.score_edits import OnHuaXia
from core.voice_edits import NotThere

# 在這份內容上做一次改動，交出改好的與它的回傳值（services/catalog_core.py 給）
Edit = Callable[[Rows, Callable[[SheetEdits], Any]], Tuple[Rows, Any]]


class Source:
    """沒登入時整理的那一份，一件一件分開；內容不會變"""

    def __init__(self, state: CatalogState, drafts: Sequence[CutDraft] = ()):
        """
        Args:
            state: 那一份的內容
            drafts: 切到一半、還沒收下的切法
        """
        self.state, self._drafts = state, tuple(drafts)
        rows = state.rows
        self.pieces, self.concerts = tuple(rows[SHEET_PIECES]), tuple(rows[SHEET_CONCERTS])
        self._piece_of = {row_id: row["piece_id"] for row_id, row in rows[SHEET_EDITIONS].items()}
        self._rows: Dict[str, Dict[str, Dict[str, Row]]] = {}
        for sheet in (*WITH_PIECE, SHEET_CONCERTS):
            for row_id, row in rows[sheet].items():
                self._rows.setdefault(self._unit_of(sheet, row), {}).setdefault(sheet, {})[row_id] = row
        shared = any(rows[sheet] for sheet in (SHEET_INSTRUMENTS, SHEET_SECTIONS, SHEET_CLUB_SETTINGS))
        has_rest = shared or THE_REST in self._rows or any(self._unit_of_thrown(each) == THE_REST for each in state.thrown)
        has_rest = has_rest or any(self._unit_of_published(row["group_id"]) == THE_REST for row in state.publishing.log)
        self.units: Tuple[str, ...] = (*self.concerts, *self.pieces, *((THE_REST,) if has_rest else ()))
        self.marks = frozenset(each.mark for each in state.thrown)
        self.scores = frozenset(row["md5"] for row in rows[SHEET_PARTS].values() if row["md5"])

    @cached_property
    def voices(self) -> Voices:
        """每一處的聲部，連同刪掉的、切到一半新增的"""
        places: Dict[Hashable, List[str]] = {}
        parts = self.state.rows[SHEET_PARTS]

        def add(part_id: str, row: Row, names: Iterable[str]) -> None:
            """這一列在的那一處有這幾個聲部；只記了幾欄的看它現在在哪裡"""
            row = {**parts.get(part_id, {}), **row}
            places.setdefault((row.get("edition_id", ""), row.get("movement_id", "")), []).extend(names)
        for row_id, row in parts.items():
            add(row_id, row, [row["instrument_name"]])
        for each in self.state.thrown:
            for change in _changes_with_voices(each.step):
                add(change.row_id, change.before or change.after, _names_in(Step(each.step.spot, (change,))))
        for draft in self._drafts:
            add(draft.part_id, {}, [voice.name for voice in draft.added])
        return Voices(book_of(self.state.rows, self.state.locale), places)

    def names_of(self, units: Collection[str]) -> List[str]:
        """這幾件用到的聲部名稱，連同跟著走的"""
        parts = self.rows_of(units).get(SHEET_PARTS, {}).values()
        return [
            *(row["instrument_name"] for row in parts), *(name for each in self.thrown_of(units) for name in _names_in(each.step)),
            *(voice.name for each in self.drafts_of(units) for voice in each.added),
        ]

    @cached_property
    def beside(self) -> Mapping[str, List[str]]:
        """版本 → 它的每一個聲部"""
        found: Dict[str, List[str]] = {}
        for row in self.state.rows[SHEET_PARTS].values():
            found.setdefault(row["edition_id"], []).append(row["instrument_name"])
        return found

    def title(self, piece_id: str) -> str:
        """一首的曲名"""
        return self.state.rows[SHEET_PIECES][piece_id]["title"].strip()

    def name(self, unit: str) -> str:
        """一件跟人說時叫什麼：曲名，或演出的名稱、日期"""
        if unit in self.state.rows[SHEET_PIECES]:
            return self.title(unit)
        concert = self.state.rows[SHEET_CONCERTS][unit]
        return concert["name"].strip() or concert["date"]

    def wanted(self, piece_id: str) -> Wanted:
        """一首拿去跟譜庫裡的比"""
        rows = self.state.rows
        piece = rows[SHEET_PIECES][piece_id]
        composer = rows[SHEET_COMPOSERS].get(piece["composer_id"], {}).get("name", "")
        return Wanted(piece["title"], composer.strip(), piece["arranger"].strip(), piece_id, piece["form"].strip())

    def rows_of(self, units: Collection[str]) -> Dict[str, Dict[str, Row]]:
        """這幾件的每一列；作曲家與共用的另外看"""
        found: Dict[str, Dict[str, Row]] = {}
        for unit in units:
            for sheet, rows in self._rows.get(unit, {}).items():
                found.setdefault(sheet, {}).update(rows)
        return found

    @cached_property
    def unit_of_row(self) -> Mapping[Place, str]:
        """（工作表，哪一列）→ 跟著哪一件走"""
        return {(sheet, row_id): unit for unit, sheets in self._rows.items() for sheet, rows in sheets.items() for row_id in rows}

    def concerts_of(self, piece_id: str) -> List[str]:
        """這一首排在哪幾場"""
        rows = self._rows.get(piece_id, {}).get(SHEET_PERFORMANCES, {}).values()
        return [each for each in dict.fromkeys(row["concert_id"] for row in rows) if each in self.state.rows[SHEET_CONCERTS]]

    def program_of(self, concert_id: str) -> List[str]:
        """一場的曲目單，依先後"""
        rows = {row_id: row for row_id, row in self.state.rows[SHEET_PERFORMANCES].items() if row["concert_id"] == concert_id}
        return sorted(rows, key=lambda row_id: sort_order_key(rows[row_id]["program_order"]))

    def thrown_of(self, units: Collection[str]) -> List[Thrown]:
        """這幾件裡換掉、刪掉過的"""
        return [each for each in self.state.thrown if self._unit_of_thrown(each) in units]

    def cuts_of(self, units: Collection[str]) -> list:
        """這幾件裡切過的"""
        return [each for each in self.state.cuts if self._piece_of.get(each.edition_id) in units]

    def publishing_of(self, units: Collection[str]) -> Publishing:
        """這幾件的發譜：還沒送的紀錄、開始了不知道成不成的、發到一半的"""
        now = self.state.publishing
        return Publishing(
            tuple(each for each in now.unfinished if each.concert_id in units),
            {played: each for played, each in now.started.items() if self._unit_of_published(played) in units},
            tuple(row for row in now.log if self._unit_of_published(row["group_id"]) in units),
        )

    def _unit_of_published(self, performance_id: str) -> str:
        """發過的一首跟著哪一件走；已經從曲目單拿掉的算其他的"""
        played = self.state.rows[SHEET_PERFORMANCES].get(performance_id)
        return self._unit_of(SHEET_PERFORMANCES, played) if played is not None else THE_REST

    def drafts_of(self, units: Collection[str]) -> List[CutDraft]:
        """這幾件裡切到一半的"""
        return [each for each in self._drafts if each.piece_id in units]

    def _unit_of(self, sheet: str, row: Row) -> str:
        """一列跟著哪一件走"""
        if sheet in (SHEET_PIECES, SHEET_CONCERTS):
            return row["id"] if row["id"] in self.state.rows[sheet] else THE_REST  # 刪掉的整首、整場
        if sheet == SHEET_CONCERT_HEADCOUNTS:
            played = self.state.rows[SHEET_PERFORMANCES].get(row["performance_id"])
            return self._unit_of(SHEET_PERFORMANCES, played) if played is not None else THE_REST
        piece_id = row.get("piece_id") or self._piece_of.get(row.get("edition_id", ""), "")
        if piece_id in self.state.rows[SHEET_PIECES]:
            return piece_id
        concert_id = row.get("concert_id", "")  # 曲目刪掉了的演出紀錄，跟著那一場
        return concert_id if concert_id in self.state.rows[SHEET_CONCERTS] else THE_REST

    def _unit_of_thrown(self, thrown: Thrown) -> str:
        """換掉、刪掉的一件跟著哪一件走；它的曲目、場次也刪掉了的算其他的"""
        row = self.state.rows[thrown.sheet].get(thrown.row_id) or thrown.change.before
        return self._unit_of(thrown.sheet, row) if thrown.sheet in (*WITH_PIECE, SHEET_CONCERTS) else THE_REST


class Plan(NamedTuple):
    """放好之後會是什麼樣子，還沒寫下

    Attributes:
        state: 這台電腦接下來的內容
        placed: 放好的每一件 → 放到哪裡了
        needs: 要先抄進來的譜檔（內容的 MD5）→ 是哪幾件的
        drafts: 切到一半、跟著帶過去的切法
    """
    state: CatalogState
    placed: Mapping[str, str]
    needs: Mapping[str, FrozenSet[str]]
    drafts: Tuple[CutDraft, ...] = ()


class VoiceNames:
    """沒登入時整理的那一份的聲部，放進譜庫時寫成什麼：還是原本那種樂器（core/instrument_arrivals.py）"""

    def __init__(self, state: CatalogState, source: Source, heard: Collection[str] = ()):
        """
        Args:
            state: 譜庫現在的內容
            source: 沒登入時整理的
            heard: 譜庫切到一半、新增的聲部名稱
        """
        names = [row["instrument_name"] for row in state.rows[SHEET_PARTS].values()]
        names += [name for each in state.thrown for name in _names_in(each.step)]
        placed = {key[len(INSTRUMENT):]: stored for key, stored in state.brought.items() if key.startswith(INSTRUMENT)}
        self.book, self._source = book_of(state.rows, state.locale), source
        self._move, self._locale = InstrumentMove(source.voices, self.book, (*names, *heard), placed), state.locale

    @property
    def wording(self) -> Hashable:
        """一樣時，每一個聲部寫出來的也一樣"""
        return self.book.wording, self._move.matched

    def taken(self, rows: Rows, edit: Edit, units: Collection[str], is_new: bool) -> Rows:
        """這幾件用到、譜庫沒有的樂器加進樂器對照；其他的（THE_REST）是全部的

        Args:
            rows: 譜庫的內容
            edit: 做一次改動
            units: 哪幾件
            is_new: 譜庫還沒有曲目
        """
        rows, _nothing = edit(rows, lambda edits: self._move.add_to(edits, self._kinds(units), is_new))
        self.book = book_of(rows, self._locale)
        return rows

    def stored(self, units: Collection[str]) -> Dict[str, str]:
        """這幾件用到的樂器各存成什麼，記在 CatalogState.brought 裡的：之後才放的跟著同一種"""
        return {INSTRUMENT + kind: stored for kind, stored in self._move.stored(self._kinds(units)).items()}

    def _kinds(self, units: Collection[str]) -> FrozenSet[str]:
        """這幾件用到哪幾種樂器"""
        kinds = self._move.kinds_in(self._source.names_of(units))
        return kinds | self._move.kinds if THE_REST in units else kinds

    def in_row(self, row_id: str, row: Row) -> Row:
        """分譜的一列（或其中幾欄），聲部換好名稱"""
        if "instrument_name" not in row:
            return row
        here = self._source.state.rows[SHEET_PARTS].get(row_id, row)
        name = self._move.name(row["instrument_name"], self._source.beside.get(here.get("edition_id", ""), ()), self.book)
        return row if name == row["instrument_name"] else {**row, "instrument_name": name}

    def in_draft(self, draft: CutDraft) -> CutDraft:
        """切到一半的切法，新增的聲部換好名稱"""
        return replace(draft, added=tuple(each._replace(name=self._move.name(each.name, (), self.book)) for each in draft.added))


def _names_in(step: Step) -> List[str]:
    """一步裡提到的聲部名稱"""
    sides = (side for change in _changes_with_voices(step) for side in (change.before, change.after))
    return [side["instrument_name"] for side in sides if side and side.get("instrument_name")]


def _changes_with_voices(step: Step) -> List[RowChange]:
    """一步裡改到樂器表的"""
    return [change for change in step.changes if change.sheet == SHEET_PARTS]


# --- 放進去 ---

def first_plan(state: CatalogState, source: Source, edit: Edit, units: Collection[str], heard: Collection[str] = ()) -> Plan:
    """把這幾件放進去：不必問的都放，有同名、要問人的先留著，排在拿回去的那一場裡的也跟著等

    Args:
        state: 譜庫現在的內容
        source: 沒登入時整理的
        edit: 做一次改動
        units: 哪幾件
        heard: 同 VoiceNames
    """
    brought, rows, names = dict(state.brought), state.rows, VoiceNames(state, source, heard)
    find, titles, is_new = in_rows(rows), Titles(in_rows(rows)), not rows[SHEET_PIECES]
    plain: List[str] = [each for each in source.concerts if each in units]
    named: List[str] = []
    for piece_id in source.pieces:
        if piece_id not in units:
            continue
        if any(not brought.get(each) and each not in units for each in source.concerts_of(piece_id)):
            brought[piece_id] = ""  # 排在的那一場拿回去了：跟著它等，曲目單那一列才有地方放
            continue
        wanted = source.wanted(piece_id)
        has_same = piece_id not in rows[SHEET_PIECES] and titles.has(wanted) and bool(question(find, wanted).pieces)
        (named if has_same else plain).append(piece_id)
    if THE_REST in units:
        plain.append(THE_REST)
        rows, _nothing = edit(rows, lambda edits: _take_settings(edits, source, is_new))
    rows = names.taken(rows, edit, units, is_new)
    rows = with_units(rows, source, plain, names)
    brought.update({unit: unit for unit in plain})
    for piece_id in named:
        placed_in = _placed_plainly(with_units(rows, source, [piece_id], names), names.book, source.wanted(piece_id), edit)
        rows, brought[piece_id] = placed_in or (rows, "")
    played = {  # 放進已經在譜庫裡的那一場
        row_id: row for row_id, row in rows[SHEET_PERFORMANCES].items()
        if row_id not in state.rows[SHEET_PERFORMANCES] and row["concert_id"] in state.rows[SHEET_CONCERTS]
    }
    if played:
        rows, _nothing = edit(rows, lambda edits: _put_in_program(edits, source, played))
    placed = {unit: brought[unit] for unit in units if brought.get(unit)}
    return _planned(state, rows, brought, source, names, placed, [unit for unit, into in placed.items() if unit == into])


def settled_plan(
    state: CatalogState, source: Source, edit: Edit, piece_id: str, settle: Callable[[SheetEdits], Placed],
    thrown_by: Callable[[Rows, Rows], Sequence[Thrown]], lost: Collection[str] = (), heard: Collection[str] = (),
) -> Tuple[Plan, Placed]:
    """人說好同名的一首是哪一種了：照選的放好

    Args:
        state: 譜庫現在的內容
        source: 沒登入時整理的
        edit: 做一次改動
        piece_id: 哪一首
        settle: 照選的放好（core/catalog_twins.py 的 settle_twin）；自己的那一首這時已經在裡面
        thrown_by: 從一份內容到另一份，刪掉、換掉了哪幾件：合成一首之後自己的那一首跟刪掉的一樣，30 天內拿得回來
        lost: 這一首的譜檔裡，不見了、壞了的（內容的 MD5）：當成缺譜，不會把譜庫裡好的換掉
        heard: 同 VoiceNames

    Raises:
        NotThere, PieceExists, Undecided: 同 settle_twin
    """
    concerts = [each for each in source.concerts_of(piece_id) if not state.brought.get(each)]
    names = VoiceNames(state, source, heard)
    both = with_units(names.taken(state.rows, edit, [piece_id], False), source, [*concerts, piece_id], names)
    own = source.rows_of([piece_id]).get(SHEET_PARTS, {}).keys()
    both = {**both, SHEET_PARTS: {
        row_id: {**row, "md5": ""} if row_id in own and row["md5"] in lost else row for row_id, row in both[SHEET_PARTS].items()
    }}

    def settle_all(edits: SheetEdits) -> Placed:
        """放好，曲目單上的那幾列也回到原本的先後"""
        placed = settle(edits)
        edits.show_changes()
        played = source.rows_of([piece_id]).get(SHEET_PERFORMANCES, {}).keys() & both[SHEET_PERFORMANCES].keys()
        _put_in_program(edits, source, {row_id: both[SHEET_PERFORMANCES][row_id] for row_id in sorted(played)})
        return placed
    rows, placed = edit(both, settle_all)
    units = {**{each: each for each in concerts}, piece_id: placed.piece_id}
    is_itself = placed.piece_id == piece_id
    plan = _planned(state, rows, {**state.brought, **units}, source, names, units, [*concerts, *([piece_id] if is_itself else [])])
    if not is_itself:
        thrown = [each for each in thrown_by(both, rows) if (each.sheet, each.row_id) == (SHEET_PIECES, piece_id)]
        needs = _add_needs(dict(plan.needs), piece_id, as_json([packed_thrown(each) for each in thrown]))
        plan = plan._replace(state=replace(plan.state, thrown=(*plan.state.thrown, *thrown)), needs=needs)
    return plan, placed


def _put_in_program(edits: SheetEdits, source: Source, played: Mapping[str, Row]) -> None:
    """剛放進來的演出紀錄，在曲目單上回到原本的先後

    Args:
        edits: 這次改動
        source: 沒登入時整理的
        played: 放進來的那幾列
    """
    for concert_id in dict.fromkeys(row["concert_id"] for row in played.values()):
        if concert_id:
            put_among(edits, concert_id, source.program_of(concert_id), played)


def with_piece(state: CatalogState, source: Source, edit: Edit, piece_id: str, heard: Collection[str] = ()) -> CatalogState:
    """試著放放看用的：譜庫的內容連同還沒放進來的這一首。參數同 settled_plan"""
    names = VoiceNames(state, source, heard)
    return replace(state, rows=with_units(names.taken(state.rows, edit, [piece_id], False), source, [piece_id], names))


def named_rows(source: Source, names: VoiceNames, piece_id: str) -> Rows:
    """沒登入時整理的那一份的內容，這一首的聲部照放進譜庫時的名稱"""
    rows = source.state.rows
    parts = {row_id: names.in_row(row_id, row) for row_id, row in source.rows_of([piece_id]).get(SHEET_PARTS, {}).items()}
    return {**rows, SHEET_PARTS: {**rows[SHEET_PARTS], **parts}}


def _planned(
    state: CatalogState, rows: Rows, brought: Mapping[str, str], source: Source, names: VoiceNames, placed: Mapping[str, str],
    whole: Sequence[str],
) -> Plan:
    """改好的列加上跟著走的，與要先抄哪些譜檔

    Args:
        state: 譜庫原本的內容
        rows: 改好的列
        brought: 接下來的 CatalogState.brought
        source: 沒登入時整理的
        names: 聲部寫成什麼
        placed: 這次放好的 → 放到哪裡了
        whole: 其中照原樣放的（不是併進別首的）
    """
    after = with_history(replace(state, rows=rows, brought={**brought, **names.stored(list(placed))}), source, whole, names)
    after = with_publishing(after, source.publishing_of(placed))
    needs: Dict[str, FrozenSet[str]] = {}
    for unit in placed:
        parts = source.rows_of([unit]).get(SHEET_PARTS, {}).values()
        _add_needs(needs, unit, " ".join(row["md5"] for row in parts))
        if unit in whole:
            history = [packed_thrown(each) for each in source.thrown_of([unit])]
            _add_needs(needs, unit, as_json(history))
            cuts = source.cuts_of([unit])
            _add_needs(needs, unit, " ".join((*(each.source for each in cuts), *(md5 for each in cuts for md5 in each.results.values()))))
            _add_needs(needs, unit, " ".join(each.source for each in source.drafts_of([unit])))
    return Plan(after, placed, needs, tuple(map(names.in_draft, source.drafts_of(whole))))


def _add_needs(needs: Dict[str, FrozenSet[str]], unit: str, text: str) -> Dict[str, FrozenSet[str]]:
    """這段文字提到的譜檔，是這一件要用的"""
    for md5 in mentioned_scores(text):
        needs[md5] = needs.get(md5, frozenset()) | {unit}
    return needs


def _placed_plainly(both: Rows, book: InstrumentBook, wanted: Wanted, edit: Edit) -> Optional[Tuple[Rows, str]]:
    """不必問就知道怎麼放進同名的那一首時，放好的列與放到哪一首；要問人的是 None

    Args:
        both: 譜庫的內容，連同這一首的列
        book: 譜庫的樂器對照
        wanted: 是哪一首（Source.wanted）
        edit: 做一次改動
    """
    find = in_rows(both)
    same = question(find, wanted).pieces
    answer = plain_answer(find, book, wanted.itself, same[0].piece.id) if len(same) == 1 else None
    if answer is None:
        return None
    near = _only_these(both, {wanted.itself, answer.piece_id})
    try:
        after, placed = edit(near, lambda edits: settle_twin(edits, wanted.itself, answer))
    except (Undecided, PieceExists, NotThere, OnHuaXia):
        return None
    rows = {sheet: _put_back(found, near[sheet], after[sheet]) for sheet, found in both.items()}
    return rows, placed.piece_id


def _only_these(rows: Rows, pieces: Collection[str]) -> Rows:
    """只留這幾首的版本、樂章、樂器表與時長，其他的工作表照舊：一次併很多首時，不必每一首都把整個譜庫看一遍"""
    editions = {row_id: row for row_id, row in rows[SHEET_EDITIONS].items() if row["piece_id"] in pieces}
    return {
        **rows, SHEET_EDITIONS: editions, SHEET_PIECES: {row_id: row for row_id, row in rows[SHEET_PIECES].items() if row_id in pieces},
        SHEET_MOVEMENTS: {row_id: row for row_id, row in rows[SHEET_MOVEMENTS].items() if row["piece_id"] in pieces},
        SHEET_PARTS: {row_id: row for row_id, row in rows[SHEET_PARTS].items() if row["edition_id"] in editions},
        SHEET_DURATIONS: {
            row_id: row for row_id, row in rows[SHEET_DURATIONS].items() if row["piece_id"] in pieces or row["edition_id"] in editions
        },
    }


def _put_back(whole: Mapping[str, Row], before: Mapping[str, Row], after: Mapping[str, Row]) -> Mapping[str, Row]:
    """一張工作表的一部分（before）改成了 after，放回整張；先後照原本的，新的接在最後"""
    if after is before or dict(after) == dict(before):
        return whole
    kept = {row_id: after.get(row_id, row) for row_id, row in whole.items() if row_id not in before or row_id in after}
    return {**kept, **{row_id: row for row_id, row in after.items() if row_id not in kept}}


def with_units(rows: Rows, source: Source, units: Collection[str], names: VoiceNames) -> Rows:
    """這幾件的列放進去，照原本的編號接在最後；已經有的那一列不動

    曲目用到的作曲家在譜庫已經有同名的就換成那一位。那一場已經不在譜庫裡的（放進來之後又刪掉了），曲目單上的那一列不放。

    Args:
        rows: 譜庫的內容
        source: 沒登入時整理的
        units: 哪幾件
        names: 聲部寫成什麼
    """
    new = source.rows_of(units)
    thrown = [change for each in source.thrown_of(units) for change in each.step.changes]
    used = [row["composer_id"] for row in new.get(SHEET_PIECES, {}).values()]
    used += [side["composer_id"] for change in thrown for side in (change.before, change.after) if side and side.get("composer_id")]
    people, composers = _composers(rows, source, used)
    concerts = {**rows[SHEET_CONCERTS], **new.get(SHEET_CONCERTS, {})}
    played = {
        row_id: row for row_id, row in new.get(SHEET_PERFORMANCES, {}).items() if not row["concert_id"] or row["concert_id"] in concerts
    }
    new = {
        **new, SHEET_COMPOSERS: composers, SHEET_PERFORMANCES: played,
        SHEET_PIECES: {row_id: _with_composer(row, people) for row_id, row in new.get(SHEET_PIECES, {}).items()},
        SHEET_PARTS: {row_id: names.in_row(row_id, row) for row_id, row in new.get(SHEET_PARTS, {}).items()},
        SHEET_CONCERT_HEADCOUNTS: {
            row_id: row for row_id, row in new.get(SHEET_CONCERT_HEADCOUNTS, {}).items()
            if row["performance_id"] in played or row["performance_id"] not in source.state.rows[SHEET_PERFORMANCES]
        },
    }
    return {
        sheet: {**found, **{row_id: row for row_id, row in new[sheet].items() if row_id not in found}} if new.get(sheet) else found
        for sheet, found in rows.items()
    }


def _composers(rows: Rows, source: Source, used: Iterable[str]) -> Tuple[Dict[str, str], Dict[str, Row]]:
    """曲目用到的作曲家：（原本的編號 → 譜庫裡同名的那一位，要加的那幾列）。另外填過簡稱、年代的照留成一位，不默默丟掉"""
    known = [as_model(row, Composer) for row in rows[SHEET_COMPOSERS].values()]
    names: Dict[str, str] = {}
    new: Dict[str, Row] = {}
    for composer_id in dict.fromkeys(used):
        row = source.state.rows[SHEET_COMPOSERS].get(composer_id)
        if row is None or composer_id in rows[SHEET_COMPOSERS]:
            continue
        same = composer_named(row["name"], known)
        if same is not None and not any(value for key, value in row.items() if key not in ("id", "name", *STAMPS)):
            names[composer_id] = same.id
        else:
            new[composer_id] = row
    return names, new


def _with_composer(row: Row, names: Mapping[str, str]) -> Row:
    """曲目的一列（或其中幾欄）換成譜庫裡的那一位作曲家"""
    composer_id = row.get("composer_id", "")
    return {**row, "composer_id": names[composer_id]} if composer_id in names else row


def _take_settings(edits: SheetEdits, source: Source, is_new: bool) -> None:
    """社團設定

    Args:
        edits: 這次改動
        source: 沒登入時整理的
        is_new: 譜庫還沒有曲目：整份帶過去。有的話那是大家在用的，已經有的都照它
    """
    rows = source.state.rows
    there = {row[0].strip() for row in edits.tables[SHEET_CLUB_SETTINGS][1:] if row}
    for key, row in rows[SHEET_CLUB_SETTINGS].items():
        if is_new and key not in there and row[CLUB_SETTING_VALUE].strip():
            edits.add(SHEET_CLUB_SETTINGS, row)


# --- 跟著走的 ---

def with_history(state: CatalogState, source: Source, units: Collection[str], names: Optional[VoiceNames] = None) -> CatalogState:
    """這幾件換掉、刪掉過的，切過的切法與說過不要的檔也帶過去；過了幾天的照算

    Args:
        state: 譜庫的內容，這幾件的列已經放進去了
        source: 沒登入時整理的
        units: 哪幾件
        names: 聲部寫成什麼；省略時照 state
    """
    if not units:
        return state
    names = names or VoiceNames(state, source)
    known = {each.mark for each in state.thrown}
    people, _new = _composers(state.rows, source, source.state.rows[SHEET_COMPOSERS])
    thrown = [
        replace(each, step=_renamed(each.step, people, names)) for each in source.thrown_of(units) if each.mark not in known
    ]
    cuts = [each for each in source.cuts_of(units) if each not in state.cuts]
    return replace(
        state, thrown=(*state.thrown, *thrown), cuts=(*cuts, *state.cuts), passed=state.passed | source.state.passed,
        ages={**source.state.ages, **state.ages},
    )


def without_history(state: CatalogState, source: Source, units: Collection[str]) -> CatalogState:
    """這幾件拿回去了：跟著帶過來的也拿掉"""
    cuts = source.cuts_of(units)
    marks = {each.mark for each in source.thrown_of(units)}
    return replace(
        state, thrown=tuple(each for each in state.thrown if each.mark not in marks),
        cuts=tuple(each for each in state.cuts if each not in cuts),
    )


def _renamed(step: Step, people: Mapping[str, str], names: VoiceNames) -> Step:
    """刪掉、換掉的那一步，作曲家換成譜庫裡的那一位，聲部換好名稱"""
    def side(change: RowChange, row: Optional[Row]) -> Optional[Row]:
        """一列改之前或之後"""
        if row is None or change.sheet not in (SHEET_PIECES, SHEET_PARTS):
            return row
        return _with_composer(row, people) if change.sheet == SHEET_PIECES else names.in_row(change.row_id, row)
    return replace(step, changes=tuple(
        change._replace(before=side(change, change.before), after=side(change, change.after)) for change in step.changes
    ))


# --- 復原、還沒放的、放完了 ---

def again(state: CatalogState, source: Source, step: Step) -> CatalogState:
    """重做了放進來的那一步，列已經放回去了：記下放了哪些，跟著走的也放回去

    Args:
        state: 重做之後的內容
        source: 沒登入時整理的
        step: 重做的那一步，做不了的那幾件已經去掉（core/arrival_steps.py 的 whole_units）
    """
    state = replace(state, brought={**state.brought, **dict(step.brought)})
    state = with_history(state, source, [unit for unit, into in step.brought if unit == into])
    return with_publishing(state, source.publishing_of(dict(step.brought)))


def taken_back(state: CatalogState, source: Source, step: Step) -> CatalogState:
    """復原了放進來的那一步，列已經拿回去了：記下拿回去了哪些，跟著走的也拿掉。參數同 again

    這一步才對好的樂器也忘掉，下次放時重新對。
    """
    gone = dict(step.brought)
    brought = {key: into for key, into in state.brought.items() if not (key in gone and key.startswith(INSTRUMENT))}
    brought.update({unit: "" for unit in gone if not unit.startswith(INSTRUMENT)})
    state = without_history(replace(state, brought=brought), source, [unit for unit, into in gone.items() if unit == into])
    return without_publishing(state, source.publishing_of(gone))


def placed_by(before: CatalogState, plan: Plan) -> Tuple[Tuple[str, str], ...]:
    """這一步放進來的（Step.brought）：每一件，連同這次才對好的樂器"""
    new = ((key, stored) for key, stored in plan.state.brought.items() if before.brought.get(key) != stored)
    return (*plan.placed.items(), *(each for each in new if each[0].startswith(INSTRUMENT)))


def left(state: CatalogState, source: Source) -> List[str]:
    """還沒放進去的每一件"""
    return [unit for unit in source.units if not state.brought.get(unit)]


def still_there(state: CatalogState, base: Rows, source: Source, units: Iterable[str]) -> List[str]:
    """這幾件裡，譜庫已經沒有、Google 上還有的：跟著它的列或譜還在上次同步的樣子裡，或送出去了不知道成不成

    Args:
        state: 譜庫現在的內容
        base: 上次同步時的樣子
        source: 沒登入時整理的
        units: 看哪幾件
    """
    now = {row["md5"] for row in state.rows[SHEET_PARTS].values()}
    scores = {row["md5"] for row in base[SHEET_PARTS].values()} - now - {""}  # 併進別首的，譜在那一首底下

    def is_left(unit: str) -> bool:
        """這一件還在 Google 上"""
        rows = source.rows_of([unit])
        return any(
            row_id not in state.rows[sheet] and (row_id in base[sheet] or row_id in state.sent.get(sheet, {}))
            for sheet, found in rows.items() for row_id in found
        ) or any(row["md5"] in scores for row in rows.get(SHEET_PARTS, {}).values())
    return [unit for unit in units if is_left(unit)]


def reached_google(state: CatalogState, base: Rows, source: Source, before: Mapping[str, str]) -> Dict[str, str]:
    """state.brought 裡，Google 上已經是這個樣子的：放進來的每一列、每一份譜都在，拿回去的都不在了；還沒送到、要人選而先不寫的照上次的

    到過一次的就算，之後人從譜庫刪掉了也是：那才是要記得的。

    Args:
        state: 譜庫現在的內容
        base: 上次同步時的樣子
        source: 沒登入時整理的
        before: 上次算出來的
    """
    new = {unit: into for unit, into in state.brought.items() if before.get(unit) != into}
    if not new:
        return {unit: into for unit, into in before.items() if unit in state.brought}
    held: Dict[str, List[str]] = {}  # 譜庫裡哪幾列有這份內容
    for part_id, row in state.rows[SHEET_PARTS].items():
        held.setdefault(row["md5"], []).append(part_id)
    here, on_google = ({*rows[SHEET_PIECES], *rows[SHEET_CONCERTS]} for rows in (state.rows, base))
    left = {*still_there(state, base, source, (unit for unit, into in new.items() if not into))}

    def is_there(unit: str, into: str) -> bool:
        """這一件是 Google 上現在的樣子"""
        if unit.startswith(INSTRUMENT):
            return state.rows[SHEET_INSTRUMENTS].keys() <= base[SHEET_INSTRUMENTS].keys()
        if not into:
            return unit not in left
        rows = source.rows_of([unit])
        own = ((sheet, row_id) for sheet, found in rows.items() for row_id in found if row_id in state.rows[sheet])
        scores = {row["md5"] for row in rows.get(SHEET_PARTS, {}).values()} - {""}
        return all(row_id in base[sheet] for sheet, row_id in own) and all(
            base[SHEET_PARTS].get(part_id, {}).get("md5") == md5 for md5 in scores for part_id in held.get(md5, ())
        ) and (into in on_google or into not in here)  # 還沒送到人就刪掉了的，兩邊都沒有，也是一樣了
    return {
        unit: into if unit not in new or is_there(unit, into) else before[unit] for unit, into in state.brought.items()
        if unit not in new or is_there(unit, into) or unit in before
    }


def holds_any(state: CatalogState) -> bool:
    """沒登入時整理的，這個譜庫裡有沒有其中哪一首、哪一場；拿回去了、別台卻留著的也算，才不會又放進另一個譜庫"""
    return any_placed(state.brought) or not state.brought.keys().isdisjoint({*state.rows[SHEET_PIECES], *state.rows[SHEET_CONCERTS]})


def any_placed(brought: Mapping[str, str]) -> bool:
    """CatalogState.brought 裡有沒有放著的；拿回去了的、對好的樂器不算"""
    return any(into and not unit.startswith(INSTRUMENT) for unit, into in brought.items())


def without_brought(state: CatalogState) -> CatalogState:
    """來源那一份清掉了：不必再記放過哪些；放進來的那幾步也不能復原了，不然會無處可回"""
    return replace(
        state, brought={}, steps=tuple(each for each in state.steps if not each.brought),
        undone=tuple(each for each in state.undone if not each.brought),
    )
