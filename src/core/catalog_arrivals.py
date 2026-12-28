# -*- coding: utf-8 -*-
"""
沒登入時整理的那一份，接上 Google 的譜庫之後併進去：每一件有哪些列，哪些直接放、哪些要先問人

一件（unit）是一首曲目、一場演出，或其他的（THE_REST：樂器對照、社團設定、曲目已經不在的外借紀錄）。每一列照原本的編號放，所以同一件不會
放成兩份；放過的、拿回去的記在 CatalogState.brought，跟著內容一次寫下。

    - 曲目連同版本、樂章、樂器表、時長、外借與曲目單上的那幾列。譜庫沒有同名的直接放；不必問就知道怎麼放的（core/catalog_twins.py 的
      plain_answer）放進那一首；其他的先不放，照匯入的規則問人
    - 作曲家跟譜庫的同名時就是那一位
    - 演出照原本的放成另一場，譜庫剛好有同一天的也不併：同一份曲目單演兩天是兩場
    - 樂器對照與聲部組照譜庫的；譜庫沒有、內建的也認不得的才帶過去。社團設定照譜庫的。譜庫還沒有曲目時整份帶過去
    - 刪掉與換掉的、切過的切法、說過不要的檔跟著曲目走；復原紀錄不帶：放進來是一步，復原就是整個拿回去

只吃內容、交出另一份；來源那一份不改。做的時機與抄譜檔在 services/catalog_arrivals.py。

使用範例：
    source = Source(local_state)
    plan = first_plan(state, source, edit)
    plan.state.brought                       # {"p1": "p1", "p2": ""}：p2 有同名的，要問
    plan.needs                               # 要先抄過去的譜檔
"""
from dataclasses import replace
from typing import Any, Callable, Collection, Dict, FrozenSet, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from core.catalog_constants import (
    CLUB_SETTING_VALUE, SHEET_CLUB_SETTINGS, SHEET_COMPOSERS, SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_DURATIONS,
    SHEET_EDITIONS, SHEET_INSTRUMENTS, SHEET_LOANS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES, SHEET_SECTIONS,
    STAMPS,
)
from core.catalog_cuts import CutDraft
from core.catalog_display import composer_named
from core.catalog_edits import SheetEdits
from core.catalog_import import PieceExists, Placed
from core.catalog_models import Composer
from core.catalog_namesakes import Titles, Wanted, in_rows, question
from core.catalog_rows import Row, Rows, as_model
from core.catalog_state import CatalogState, as_json, mentioned_scores
from core.catalog_steps import RowChange, Step
from core.catalog_thrown import Thrown, packed_thrown
from core.catalog_twins import Undecided, plain_answer, settle_twin
from core.concerts import settle_program
from core.instrument_book import InstrumentBook, book_of
from core.score_edits import OnHuaXia
from core.voice_edits import NotThere

# 曲目與場次以外的，在 CatalogState.brought 的鍵
THE_REST = "*"
# 一首連同它的這幾張；作曲家另外看是不是同一位
_WITH_PIECE = (
    SHEET_PIECES, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_DURATIONS, SHEET_LOANS, SHEET_PERFORMANCES,
    SHEET_CONCERT_HEADCOUNTS,
)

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
        for sheet in (*_WITH_PIECE, SHEET_CONCERTS):
            for row_id, row in rows[sheet].items():
                self._rows.setdefault(self._unit_of(sheet, row), {}).setdefault(sheet, {})[row_id] = row
        shared = any(rows[sheet] for sheet in (SHEET_INSTRUMENTS, SHEET_SECTIONS, SHEET_CLUB_SETTINGS))
        has_rest = shared or THE_REST in self._rows or any(self._unit_of_thrown(each) == THE_REST for each in state.thrown)
        self.units: Tuple[str, ...] = (*self.concerts, *self.pieces, *((THE_REST,) if has_rest else ()))
        self.marks = frozenset(each.mark for each in state.thrown)
        self.scores = frozenset(row["md5"] for row in rows[SHEET_PARTS].values() if row["md5"])

    def title(self, piece_id: str) -> str:
        """一首的曲名"""
        return self.state.rows[SHEET_PIECES][piece_id]["title"].strip()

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

    def concerts_of(self, piece_id: str) -> List[str]:
        """這一首排在哪幾場"""
        rows = self._rows.get(piece_id, {}).get(SHEET_PERFORMANCES, {}).values()
        return [each for each in dict.fromkeys(row["concert_id"] for row in rows) if each in self.state.rows[SHEET_CONCERTS]]

    def thrown_of(self, units: Collection[str]) -> List[Thrown]:
        """這幾件裡換掉、刪掉過的"""
        return [each for each in self.state.thrown if self._unit_of_thrown(each) in units]

    def cuts_of(self, units: Collection[str]) -> list:
        """這幾件裡切過的"""
        return [each for each in self.state.cuts if self._piece_of.get(each.edition_id) in units]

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
        return self._unit_of(thrown.sheet, row) if thrown.sheet in (*_WITH_PIECE, SHEET_CONCERTS) else THE_REST


class Plan(NamedTuple):
    """放好之後會是什麼樣子，還沒寫下

    Attributes:
        state: 這台電腦接下來的內容
        placed: 放好的每一件 → 放到哪裡了
        needs: 要先抄進來的譜檔（內容的 MD5）→ 是哪幾件的
    """
    state: CatalogState
    placed: Mapping[str, str]
    needs: Mapping[str, FrozenSet[str]]


# --- 放進去 ---

def first_plan(state: CatalogState, source: Source, edit: Edit, units: Collection[str]) -> Plan:
    """把這幾件放進去：不必問的都放，有同名、要問人的先留著

    Args:
        state: 譜庫現在的內容
        source: 沒登入時整理的
        edit: 做一次改動
        units: 哪幾件
    """
    brought, rows = dict(state.brought), state.rows
    find, titles, is_new = in_rows(rows), Titles(in_rows(rows)), not rows[SHEET_PIECES]
    plain: List[str] = [each for each in source.concerts if each in units]
    named: List[str] = []
    for piece_id in source.pieces:
        if piece_id in units:
            wanted = source.wanted(piece_id)
            is_there = piece_id in rows[SHEET_PIECES]
            has_same = not is_there and titles.has(wanted) and bool(question(find, wanted).pieces)
            (named if has_same else plain).append(piece_id)
    if THE_REST in units:
        plain.append(THE_REST)
        rows, _nothing = edit(rows, lambda edits: _take_shared(edits, source, is_new))
    rows = with_units(rows, source, plain)
    brought.update({unit: unit for unit in plain})
    for piece_id in named:
        both = with_units(rows, source, [piece_id])
        placed_in = _placed_plainly(both, book_of(both, state.locale), source.wanted(piece_id), edit)
        rows, brought[piece_id] = placed_in or (rows, "")
    placed = {unit: brought[unit] for unit in units if brought.get(unit)}
    return _planned(state, rows, brought, source, placed, [unit for unit, into in placed.items() if unit == into])


def settled_plan(
    state: CatalogState, source: Source, edit: Edit, piece_id: str, settle: Callable[[SheetEdits], Placed],
    thrown_by: Callable[[Rows, Rows], Sequence[Thrown]], lost: Collection[str] = (),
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

    Raises:
        NotThere, PieceExists, Undecided: 同 settle_twin
    """
    concerts = [each for each in source.concerts_of(piece_id) if not state.brought.get(each)]
    both = with_units(state.rows, source, [*concerts, piece_id])
    own = source.rows_of([piece_id]).get(SHEET_PARTS, {}).keys()
    both = {**both, SHEET_PARTS: {
        row_id: {**row, "md5": ""} if row_id in own and row["md5"] in lost else row for row_id, row in both[SHEET_PARTS].items()
    }}

    def settle_all(edits: SheetEdits) -> Placed:
        """放好，曲目單上的那幾列也回到原本的先後"""
        placed = settle(edits)
        edits.show_changes()
        played = source.rows_of([piece_id]).get(SHEET_PERFORMANCES, {}).keys() & both[SHEET_PERFORMANCES].keys()
        for concert_id in dict.fromkeys(both[SHEET_PERFORMANCES][each]["concert_id"] for each in sorted(played)):
            if concert_id:
                settle_program(edits, concert_id, played)
        return placed
    rows, placed = edit(both, settle_all)
    units = {**{each: each for each in concerts}, piece_id: placed.piece_id}
    is_itself = placed.piece_id == piece_id
    plan = _planned(state, rows, {**state.brought, **units}, source, units, [*concerts, *([piece_id] if is_itself else [])])
    if not is_itself:
        thrown = [each for each in thrown_by(both, rows) if (each.sheet, each.row_id) == (SHEET_PIECES, piece_id)]
        needs = _add_needs(dict(plan.needs), piece_id, as_json([packed_thrown(each) for each in thrown]))
        plan = Plan(replace(plan.state, thrown=(*plan.state.thrown, *thrown)), plan.placed, needs)
    return plan, placed


def _planned(
    state: CatalogState, rows: Rows, brought: Mapping[str, str], source: Source, placed: Mapping[str, str], whole: Sequence[str],
) -> Plan:
    """改好的列加上跟著走的，與要先抄哪些譜檔

    Args:
        state: 譜庫原本的內容
        rows: 改好的列
        brought: 接下來的 CatalogState.brought
        source: 沒登入時整理的
        placed: 這次放好的 → 放到哪裡了
        whole: 其中照原樣放的（不是併進別首的）
    """
    after = with_history(replace(state, rows=rows, brought=brought), source, whole)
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
    return Plan(after, placed, needs)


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


def with_units(rows: Rows, source: Source, units: Collection[str]) -> Rows:
    """這幾件的列放進去，照原本的編號接在最後；已經有的那一列不動

    曲目用到的作曲家在譜庫已經有同名的就換成那一位。那一場已經不在譜庫裡的（放進來之後又刪掉了），曲目單上的那一列不放。

    Args:
        rows: 譜庫的內容
        source: 沒登入時整理的
        units: 哪幾件
    """
    new = source.rows_of(units)
    thrown = [change for each in source.thrown_of(units) for change in each.step.changes]
    used = [row["composer_id"] for row in new.get(SHEET_PIECES, {}).values()]
    used += [side["composer_id"] for change in thrown for side in (change.before, change.after) if side and side.get("composer_id")]
    names, composers = _composers(rows, source, used)
    concerts = {**rows[SHEET_CONCERTS], **new.get(SHEET_CONCERTS, {})}
    played = {
        row_id: row for row_id, row in new.get(SHEET_PERFORMANCES, {}).items() if not row["concert_id"] or row["concert_id"] in concerts
    }
    new = {
        **new, SHEET_COMPOSERS: composers, SHEET_PERFORMANCES: played,
        SHEET_PIECES: {row_id: _with_composer(row, names) for row_id, row in new.get(SHEET_PIECES, {}).items()},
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


def _take_shared(edits: SheetEdits, source: Source, is_new: bool) -> None:
    """樂器對照、聲部組與社團設定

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

def with_history(state: CatalogState, source: Source, units: Collection[str]) -> CatalogState:
    """這幾件換掉、刪掉過的，切過的切法與說過不要的檔也帶過去；過了幾天的照算"""
    if not units:
        return state
    known = {each.mark for each in state.thrown}
    names, _new = _composers(state.rows, source, source.state.rows[SHEET_COMPOSERS])
    thrown = [
        replace(each, step=_renamed(each.step, names)) for each in source.thrown_of(units) if each.mark not in known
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
        state, thrown=tuple(each for each in state.thrown if each.mark not in marks), cuts=tuple(each for each in state.cuts if each not in cuts),
    )


def _renamed(step: Step, names: Mapping[str, str]) -> Step:
    """刪掉的曲目那一步，作曲家換成譜庫裡的那一位"""
    def side(change: RowChange, row: Optional[Row]) -> Optional[Row]:
        """一列改之前或之後"""
        return _with_composer(row, names) if row is not None and change.sheet == SHEET_PIECES else row
    return replace(step, changes=tuple(
        change._replace(before=side(change, change.before), after=side(change, change.after)) for change in step.changes
    )) if names else step


# --- 復原、還沒放的、放完了 ---

def undone(state: CatalogState, step: Step) -> Dict[str, str]:
    """復原了放進來的那一步之後，每一件放到哪裡了；別台電腦已經改過、沒有拿回去的照樣算放著

    Args:
        state: 復原之後的內容，brought 還是復原之前的
        step: 復原的那一步
    """
    there = {*state.rows[SHEET_PIECES], *state.rows[SHEET_CONCERTS]}
    return {**state.brought, **{unit: into if unit == into and unit in there else "" for unit, into in step.brought}}


def left(state: CatalogState, source: Source) -> List[str]:
    """還沒放進去的每一件"""
    return [unit for unit in source.units if not state.brought.get(unit)]


def without_brought(state: CatalogState) -> CatalogState:
    """來源那一份清掉了：不必再記放過哪些；放進來的那幾步也不能復原了，不然會無處可回"""
    return replace(
        state, brought={}, steps=tuple(each for each in state.steps if not each.brought),
        undone=tuple(each for each in state.undone if not each.brought),
    )
