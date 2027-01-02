# -*- coding: utf-8 -*-
"""
這台電腦上一整份譜庫的內容，與它存成檔案的樣子

內容的形狀就是譜庫目錄裡程式用的工作表（core/catalog_constants.py 的 CORE_SHEETS）：工作表 → 編號 → 欄位鍵 → 文字，
保留列的先後，值全是文字。吃工作表列的規則（CatalogContent、add_editions 等）以 tables 換成列就能直接用，跟 Google 上的
那份比對時也是同一個形狀。

內容一律當成不會變的：要改就以 with_tables 換成另一份。

使用範例：
    from core.catalog_state import CatalogState, packed, unpacked
    state = CatalogState.empty(LOCALE_ZH_TW)
    batch = CatalogBatch(state.tables(), set(), state.locale, new_id)
    state = state.with_tables({sheet: batch.result(sheet) for sheet in CORE_SHEETS})
    unpacked(packed(state)) == state
"""
import json
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from operator import is_
from typing import Any, Callable, Collection, Dict, FrozenSet, Iterable, List, Mapping, Sequence, Set, Tuple, TypeVar

from core.catalog_conflicts import Conflict, NewerConflict, packed_conflict, unpacked_conflict
from core.catalog_constants import CORE_SHEETS, MD5, SHEET_HEADERS
from core.catalog_cuts import CUT_KEYS, Cut, packed_cut, unpacked_cut
from core.catalog_decisions import Decision, PageSpot, packed_decision, unpacked_decision
from core.catalog_headers import header_row
from core.catalog_models import LeftFile
from core.catalog_rows import Row, Rows, core_records, row_id_of
from core.catalog_steps import NewerStep, Step, packed_step, unpacked_step
from core.catalog_take_in_report import DiscardedCell
from core.catalog_taken import Taken
from core.catalog_thrown import Thrown, packed_thrown, unpacked_thrown
from core.cutting import CUTTING_KEYS
from core.publish_state import PUBLISHING_KEYS, Publishing, packed_publishing, unpacked_publishing

S = TypeVar("S")

# 存成檔案的格式。多一欄、一張工作表或一個鍵時不必改：舊版不認得就不打開（_check_known）；原本就有的東西改了意思才加一
FORMAT = 1
_FORMAT_KEY, _LOCALE_KEY, _ROWS_KEY, _NAME_KEY, _BASE_KEY = "format", "locale", "rows", "name", "base"
_UPLOADS_KEY, _FOLDERS_KEY, _SENT_KEY, _KNOWN_KEY, _CONFLICTS_KEY = "uploads", "folders", "sent", "known_on_drive", "conflicts"
_STEPS_KEY, _UNDONE_KEY, _THROWN_KEY, _BIN_KEY, _CUTS_KEY = "steps", "undone", "thrown", "drive_bin", "cuts"
_NAMED_KEY, _RENAMING_KEY, _TWINS_KEY, _PASSED_KEY = "named", "renaming", "twins", "passed"
_TAKEN_KEY, _SEEN_KEY, _TABS_KEY, _DISCARDED_KEY, _WAITING_KEY = "taken", "seen", "tabs", "discarded", "waiting"
_CLEANED_KEY, _PUBLISHING_KEY = "cleaned", "publishing"
_AGES_KEY, _BROUGHT_KEY, _LEFT_KEY = "ages", "brought", "left_on_drive"
# known_on_drive 以前叫 put，只有還沒發行的版本寫過，不讀


class NewerCatalog(Exception):
    """這份譜庫是更新版的泠靈存的：這一版讀了會少東西，所以不打開、也不能蓋掉"""


@dataclass(frozen=True)
class CatalogState:
    """一份譜庫的內容

    Attributes:
        locale: 欄位語言：給人看的頁、資料夾名稱照它，不隨介面語言變
        rows: 每張工作表的列；CORE_SHEETS 每一張都有，每一列每一欄都有
        name: Google 上的譜庫叫什麼；只在這台電腦的、還不知道的是空字串
        base: 上次同步時的樣子存在哪個檔（services/local_catalog.py）；還沒讀過 Google 時是空字串
        uploads: 這台電腦放的、內容還沒到 Drive 的分譜 → 要放在哪個 Drive 檔；還沒要到 ID 的是空字串（core/catalog_unsent_scores.py）。
            刪掉的分譜、只拿掉了譜的聲部（不管哪一台拿掉的）→ 它原本的檔，放回來時才接得上
        folders: 要建的資料夾 → 預先要到的 Drive ID；建好就拿掉（「樂譜」的留著，下次要建時用）
        sent: 上次送出去、還不知道有沒有寫進去的（core/catalog_unsent.py 的 Outgoing.sent）；只有那幾欄
        known_on_drive: 換過內容、試算表還沒寫的分譜 → 登記的那個 Drive 檔裡可能是哪些內容：換之前的，與這台電腦放過的；
            Drive 上是別的時，就是別處也換過。分譜不再登記、試算表還登記著的檔另外以那個檔記著；別台把檔移到這台沒有的那一列的，
            連同是哪一列；被這台電腦換掉的是哪些內容也記著，試算表寫好了才拿掉（core/catalog_scores.py 的 KNOWN_FILE、
            KNOWN_THERE、REPLACED）；要丟的那個檔裡可能是哪些內容、原本是哪一份分譜的、叫什麼也是（SEEN_FILE、FILE_OWNER）；
            換好了還要寫一次讓別台看到的也是（UNTOLD）
        conflicts: 兩邊改到同一格、要人選的；上次跟 Google 上的合在一起時比出來的
        steps: 改過的每一步，最近的在最後（core/catalog_undo.py）
        undone: 復原掉、還可以重做的每一步，最近復原的在最後；又改了別的就清掉
        taken: 從 Google 收進來、人還沒看過的（core/catalog_taken.py）
        seen: 人說看過了、還沒選或還沒改的是哪幾處（core/catalog_elsewhere.py 的 key），上方不再提示
        tabs: 上次同步時每張工作表的 ID；換了就是整張刪掉重建過（core/catalog_lost.py）
        discarded: 人在試算表上打在已經刪掉的那一筆上、沒有地方收的；頁上也沒有了，留到人看過
        cuts: 在這台電腦切過的，依先後，留 30 天（core/catalog_cuts.py）
        thrown: 換掉與刪掉的，留 30 天（core/catalog_take_back.py）
        left_on_drive: 譜庫不要了、裡面卻是人剛換上去的內容，問不了要哪一份，留在 Drive 上的檔；留到人看過
            （core/catalog_strange_files.py）
        drive_bin: 要丟進 Drive 垃圾桶的檔與資料夾 → 什麼時候丟的；還沒丟、要看一下的是空字串（core/catalog_drive_bin.py）
        named: 資料夾與檔上次對好時該叫什麼（core/catalog_renames.py）；檔名跟登記的一樣的不記
        renaming: 要取的名稱，還不知道 Drive 上改成了沒有
        cleaned: 上次看哪些滿 30 天是幾點（core/catalog_expiry.py）；還沒看過時是空字串
        ages: 那時候，會過期的每一件不見之後算過了幾秒；時鐘錯的不算
        waiting: 給人看的頁上判斷不了的，人選好了、重打了，還沒送到 Google 的（core/catalog_decisions.py）
        twins: 別台也離線加了同名的：這台電腦加的那一首 → 另一首（core/catalog_twins.py）
        passed: 搬舊的譜庫時人說不要的檔的內容（core/old_library.py），再選同一個資料夾時才認得出那一首放過了
        publishing: 發譜發到哪裡了，與還沒送到 Google 的發譜紀錄（core/publish_state.py）
        brought: 沒登入時整理的那一份裡的每一件（core/catalog_arrivals.py）→ 放到哪裡了：曲目是放在哪一首；還沒放、復原掉的是空字串。
            連同它的樂器（鍵的開頭是 instrument:）→ 聲部在這裡存成什麼名稱
    """
    locale: str
    rows: Rows
    name: str = ""
    base: str = ""
    uploads: Mapping[str, str] = field(default_factory=dict)
    folders: Mapping[str, str] = field(default_factory=dict)
    sent: Rows = field(default_factory=dict)
    known_on_drive: Mapping[str, Sequence[str]] = field(default_factory=dict)
    conflicts: Tuple[Conflict, ...] = ()
    steps: Tuple[Step, ...] = ()
    undone: Tuple[Step, ...] = ()
    taken: Taken = Taken()
    seen: FrozenSet[str] = frozenset()
    tabs: Mapping[str, str] = field(default_factory=dict)
    discarded: Tuple[DiscardedCell, ...] = ()
    cuts: Tuple[Cut, ...] = ()
    thrown: Tuple[Thrown, ...] = ()
    drive_bin: Mapping[str, str] = field(default_factory=dict)
    named: Mapping[str, str] = field(default_factory=dict)
    renaming: Mapping[str, Sequence[str]] = field(default_factory=dict)
    cleaned: str = ""
    ages: Mapping[str, int] = field(default_factory=dict)
    waiting: Tuple[Decision, ...] = ()
    twins: Mapping[str, str] = field(default_factory=dict)
    passed: FrozenSet[str] = frozenset()
    publishing: Publishing = Publishing()
    brought: Mapping[str, str] = field(default_factory=dict)
    left_on_drive: Tuple[LeftFile, ...] = ()

    @classmethod
    def empty(cls, locale: str) -> "CatalogState":
        """還沒有東西的譜庫"""
        return cls(locale, {sheet: {} for sheet in CORE_SHEETS})

    def tables(self) -> Dict[str, List[List[str]]]:
        """換成工作表的列（含標題列），欄照 SHEET_HEADERS 的順序"""
        return {
            sheet: [header_row(sheet, self.locale)] + [
                [row[key] for key in SHEET_HEADERS[sheet]] for row in self.rows[sheet].values()
            ]
            for sheet in CORE_SHEETS
        }

    def with_tables(self, tables: Mapping[str, Sequence[Sequence[str]]]) -> "CatalogState":
        """列換成 tables、其他照舊的另一份；給的是 CORE_SHEETS 每一張的全部（含標題列）。沒有改到的列與工作表沿用原本那一份"""
        return replace(self, rows={sheet: _reread(sheet, tables[sheet], self.rows[sheet]) for sheet in CORE_SHEETS})

    def scores(self) -> Set[str]:
        """提到的譜檔（內容的 MD5），不管記在哪裡：樂器表、復原與重做、換掉與刪掉的、還沒傳完的、要人選的…不在裡面的才能刪

        從存下來的整份文字找，之後多記一種東西也不會漏掉。收進了什麼只存一部分（taken），還沒關掉時「改回去」用得到，另外加上。
        說過不要的（passed）本來就沒有放進來，不算。
        """
        return mentioned_scores("".join((as_json(packed(replace(self, passed=frozenset()))), *(as_json(packed_step(step)) for step in self.taken))))


def mentioned_scores(text: str) -> Set[str]:
    """一段文字裡像是 MD5 的"""
    return set(MD5.findall(text))


def rows_of(tables: Mapping[str, Sequence[Sequence[str]]]) -> Rows:
    """工作表的列（含標題列）換成內容的形狀；還沒有自己編號的列不算，補好編號之後才有

    Args:
        tables: CORE_SHEETS 每一張的全部
    """
    return {
        sheet: {row_id: record for row_id, (_number, record) in core_records(tables[sheet], sheet).items()}
        for sheet in CORE_SHEETS
    }


def _reread(sheet: str, lines: Sequence[Sequence[str]], before: Mapping[str, Row]) -> Mapping[str, Row]:
    """一張工作表的列（含標題列）換成內容的形狀，跟 rows_of 一樣，只是沒有改到的不必重讀

    Args:
        sheet: 工作表
        lines: 改之後的列
        before: 改之前的
    """
    found: Dict[str, Row] = {}
    for line in lines[1:]:
        row = before.get(line[0]) if line else None
        if row is not None and list(row.values()) == line:
            found.setdefault(line[0], row)
            continue
        for row_id, (_number, read) in core_records([lines[0], line], sheet).items():
            found.setdefault(row_id, read)
    return before if len(found) == len(before) and all(map(is_, found.values(), before.values())) else found


def packed(state: CatalogState) -> Dict[str, Any]:
    """換成可以存成 JSON 的樣子；空白的欄不寫，檔案小很多"""
    return {
        **_packed_rest(state),
        _STEPS_KEY: [packed_step(step) for step in state.steps], _UNDONE_KEY: [packed_step(step) for step in state.undone],
        _THROWN_KEY: [packed_thrown(each) for each in state.thrown], _ROWS_KEY: _packed_rows(state.rows),
    }


def _packed_rest(state: CatalogState) -> Dict[str, Any]:
    """每一列與每一步以外的；都很小"""
    return {
        _FORMAT_KEY: FORMAT, _LOCALE_KEY: state.locale, _NAME_KEY: state.name, _BASE_KEY: state.base,
        _UPLOADS_KEY: state.uploads, _FOLDERS_KEY: state.folders, _SENT_KEY: state.sent, _KNOWN_KEY: state.known_on_drive,
        _BIN_KEY: state.drive_bin, _NAMED_KEY: state.named, _RENAMING_KEY: state.renaming, _TWINS_KEY: state.twins,
        _CONFLICTS_KEY: [packed_conflict(each) for each in state.conflicts],
        # 別台電腦改的只記到關掉為止，不然會一直長
        _TAKEN_KEY: packed_step(state.taken.on_sheet), _SEEN_KEY: sorted(state.seen), _TABS_KEY: state.tabs,
        _DISCARDED_KEY: [[asdict(each.spot), each.typed, each.old] for each in state.discarded],
        _CUTS_KEY: [packed_cut(cut) for cut in state.cuts], _CLEANED_KEY: state.cleaned,
        _AGES_KEY: state.ages, _BROUGHT_KEY: state.brought, _LEFT_KEY: [list(each) for each in state.left_on_drive],
        _WAITING_KEY: [packed_decision(each) for each in state.waiting], _PASSED_KEY: sorted(state.passed),
        _PUBLISHING_KEY: packed_publishing(state.publishing),
    }


def _packed_rows(rows: Rows) -> Rows:
    """空白的欄不寫"""
    return {sheet: {row_id: _packed_row(row) for row_id, row in found.items()} for sheet, found in rows.items()}


def _packed_row(row: Row) -> Row:
    """空白的欄不寫"""
    return {key: value for key, value in row.items() if value}


class Writer:
    """一次一次把同一個譜庫寫成 JSON：沒有改到的列與每一步沿用上次寫的文字，大的譜庫改一格也很快"""

    def __init__(self):
        """還沒寫過；第一次要寫全部，之後才快"""
        self._known: Dict[int, Tuple[Any, str]] = {}  # id(列或一步) → 它（留著才不會有別的用到同一個 id）與寫好的文字

    def text(self, state: CatalogState) -> str:
        """packed 寫成 JSON"""
        known, now = self._known, {}

        def written(each: Any, text: Callable[[Any], str]) -> str:
            """一列或一步"""
            found = now[id(each)] = known.get(id(each)) or (each, text(each))
            return found[1]
        parts = [f"{as_json(key)}:{as_json(value)}" for key, value in _packed_rest(state).items()]
        for key, listed, text in (
            (_STEPS_KEY, state.steps, _step_text), (_UNDONE_KEY, state.undone, _step_text), (_THROWN_KEY, state.thrown, _thrown_text),
        ):
            parts.append(f"{as_json(key)}:[{','.join([written(each, text) for each in listed])}]")
        sheets = [
            f"{as_json(sheet)}:{{{','.join([written(row, _row_text) for row in rows.values()])}}}" for sheet, rows in state.rows.items()
        ]
        self._known = now
        return f"{{{','.join(parts)},{as_json(_ROWS_KEY)}:{{{','.join(sheets)}}}}}"


def _step_text(step: Step) -> str:
    """一步寫成 JSON"""
    return as_json(packed_step(step))


def _thrown_text(thrown: Thrown) -> str:
    """換掉或刪掉的一件寫成 JSON"""
    return as_json(packed_thrown(thrown))


def _row_text(row: Row) -> str:
    """一列寫成 JSON，連同它的編號"""
    return f"{as_json(row_id_of(row))}:{as_json(_packed_row(row))}"


def as_json(value: Any) -> str:
    """寫成 JSON，不排版"""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def unpacked(data: Any) -> CatalogState:
    """packed 的反方向；沒寫的欄是空白

    Raises:
        NewerCatalog: 更新版的泠靈存的：格式比較新，或有這一版不認得的東西
        ValueError: 不是泠靈存的譜庫，或內容壞了
    """
    if not isinstance(data, dict) or type(data.get(_FORMAT_KEY)) is not int:
        raise ValueError("not a catalog")
    if data[_FORMAT_KEY] > FORMAT:
        raise NewerCatalog(f"format {data[_FORMAT_KEY]}")
    _check_known(data, (
        _FORMAT_KEY, _LOCALE_KEY, _ROWS_KEY, _NAME_KEY, _BASE_KEY, _UPLOADS_KEY, _FOLDERS_KEY, _SENT_KEY, _KNOWN_KEY,
        _CONFLICTS_KEY, _STEPS_KEY, _UNDONE_KEY, _TAKEN_KEY, _SEEN_KEY, _TABS_KEY, _DISCARDED_KEY, _CUTS_KEY, _THROWN_KEY, _BIN_KEY,
        _NAMED_KEY, _RENAMING_KEY, _CLEANED_KEY, _AGES_KEY, _WAITING_KEY, _TWINS_KEY, _PASSED_KEY, _PUBLISHING_KEY,
        _BROUGHT_KEY, _LEFT_KEY,
    ))
    publishing = data.get(_PUBLISHING_KEY, {})
    _check_known(publishing if isinstance(publishing, dict) else (), PUBLISHING_KEYS)
    locale, stored = data.get(_LOCALE_KEY), data.get(_ROWS_KEY)
    name, base = data.get(_NAME_KEY, ""), data.get(_BASE_KEY, "")
    if not all(isinstance(text, str) for text in (locale, name, base)) or not isinstance(stored, dict):
        raise ValueError("no rows")
    _check_known(stored, CORE_SHEETS)
    rows = {sheet: _unpacked_rows(sheet, stored.get(sheet, {})) for sheet in CORE_SHEETS}
    sent = data.get(_SENT_KEY, {})
    if not isinstance(sent, dict):
        raise ValueError("unreadable sent")
    _check_known(sent, CORE_SHEETS)
    for sheet, partial in sent.items():
        _check_rows(sheet, partial)
    return CatalogState(
        locale, rows, name, base, _texts(data, _UPLOADS_KEY), _texts(data, _FOLDERS_KEY), sent, _lists(data, _KNOWN_KEY),
        _unpacked_conflicts(data.get(_CONFLICTS_KEY, [])), _listed(data, _STEPS_KEY, unpacked_step),
        _listed(data, _UNDONE_KEY, unpacked_step),
        Taken(*_listed({_TAKEN_KEY: [data[_TAKEN_KEY]] if _TAKEN_KEY in data else []}, _TAKEN_KEY, unpacked_step)), _keys(data, _SEEN_KEY),
        _texts(data, _TABS_KEY), _discarded(data), _unpacked_cuts(data.get(_CUTS_KEY, [])),
        _listed(data, _THROWN_KEY, unpacked_thrown), _texts(data, _BIN_KEY), _texts(data, _NAMED_KEY), _lists(data, _RENAMING_KEY),
        _time(data, _CLEANED_KEY), _ages(data), _listed(data, _WAITING_KEY, unpacked_decision), _texts(data, _TWINS_KEY),
        _keys(data, _PASSED_KEY), unpacked_publishing(publishing), _texts(data, _BROUGHT_KEY),
        _listed(data, _LEFT_KEY, _left_file),
    )


def _left_file(data: Any) -> LeftFile:
    """留在 Drive 上的一個檔"""
    if not isinstance(data, list) or len(data) != len(LeftFile._fields) or not all(isinstance(text, str) for text in data):
        raise ValueError("unreadable file left on Drive")
    return LeftFile(*data)


def _discarded(data: Mapping[str, Any]) -> Tuple[DiscardedCell, ...]:
    """打在已經刪掉的那一筆上的"""
    try:
        return tuple(DiscardedCell(PageSpot(**spot), typed, old) for spot, typed, old in data.get(_DISCARDED_KEY, []))
    except (TypeError, ValueError) as error:
        raise ValueError("unreadable discarded") from error


def with_discarded(state: CatalogState, cells: Sequence[DiscardedCell]) -> CatalogState:
    """又有幾格打在已經刪掉的那一筆上；已經記著的不重複，沒有新的時就是 state"""
    new = tuple(each for each in cells if each not in state.discarded)
    return replace(state, discarded=(*state.discarded, *new)) if new else state


def _keys(data: Mapping[str, Any], key: str) -> FrozenSet[str]:
    """人看過的是哪幾處，或說過不要的是哪些內容"""
    found = data.get(key, [])
    if not isinstance(found, list) or not all(isinstance(each, str) for each in found):
        raise ValueError(f"unreadable {key}")
    return frozenset(found)


def _listed(data: Mapping[str, Any], key: str, unpack: Callable[[Any], S]) -> Tuple[S, ...]:
    """復原、重做的每一步，或換掉與刪掉的每一件；沒有寫的是空的"""
    found = data.get(key, [])
    if not isinstance(found, list):
        raise ValueError(f"unreadable {key}")
    try:
        return tuple(unpack(each) for each in found)
    except NewerStep as error:
        raise NewerCatalog(str(error)) from error


def _unpacked_cuts(stored: Any) -> Tuple[Cut, ...]:
    """切過的每一次"""
    if not isinstance(stored, list) or not all(isinstance(each, dict) for each in stored):
        raise ValueError("unreadable cuts")
    for each in stored:
        _check_known(each, CUT_KEYS)
        _check_known(each["cutting"] if isinstance(each.get("cutting"), dict) else (), CUTTING_KEYS)
    return tuple(unpacked_cut(each) for each in stored)


def _unpacked_conflicts(stored: Any) -> Tuple[Conflict, ...]:
    """要人選的每一處"""
    if not isinstance(stored, list):
        raise ValueError("unreadable conflicts")
    try:
        return tuple(unpacked_conflict(each) for each in stored)
    except NewerConflict as error:
        raise NewerCatalog(str(error)) from error


def _time(data: Mapping[str, Any], key: str) -> str:
    """什麼時候（ISO 8601，帶時區）；沒有寫的是空字串"""
    found = data.get(key, "")
    if found and datetime.fromisoformat(found).tzinfo is None:
        raise ValueError(f"unreadable {key}")
    return found


def _ages(data: Mapping[str, Any]) -> Dict[str, int]:
    """會過期的每一件過了幾秒；沒有寫的是空的"""
    found = data.get(_AGES_KEY, {})
    if not isinstance(found, dict) or not all(type(value) is int and value >= 0 for value in found.values()):
        raise ValueError("unreadable ages")
    return found


def _lists(data: Mapping[str, Any], key: str) -> Dict[str, List[str]]:
    """值都是一串文字的一個對照；沒有寫的是空的"""
    found = data.get(key, {})
    if not isinstance(found, dict) or not all(isinstance(value, list) for value in found.values()):
        raise ValueError(f"unreadable {key}")
    return found


def _texts(data: Mapping[str, Any], key: str) -> Dict[str, str]:
    """值都是文字的一個對照；沒有寫的是空的"""
    found = data.get(key, {})
    if not isinstance(found, dict) or not all(isinstance(value, str) for value in found.values()):
        raise ValueError(f"unreadable {key}")
    return found


def _unpacked_rows(sheet: str, stored: Any) -> Dict[str, Dict[str, str]]:
    """一張工作表的列，補回空白的欄"""
    _check_rows(sheet, stored)
    return {row_id: {key: row.get(key, "") for key in SHEET_HEADERS[sheet]} for row_id, row in stored.items()}


def _check_rows(sheet: str, stored: Any) -> None:
    """是不是一張工作表的列：編號 → 欄 → 文字

    Raises:
        NewerCatalog: 有不認得的欄
        ValueError: 內容壞了
    """
    if not isinstance(stored, dict) or not all(isinstance(row, dict) for row in stored.values()):
        raise ValueError(f"unreadable rows in {sheet}")
    if not all(isinstance(value, str) for row in stored.values() for value in row.values()):
        raise ValueError(f"unreadable values in {sheet}")
    _check_known((key for row in stored.values() for key in row), SHEET_HEADERS[sheet])


def _check_known(names: Iterable[str], known: Collection[str]) -> None:
    """有不認得的名稱就是更新版存的：讀進來會少掉它，存回去就不見了"""
    strange = set(names) - set(known)
    if strange:
        raise NewerCatalog(f"unknown: {', '.join(sorted(strange))}")
