# -*- coding: utf-8 -*-
"""
發譜發到哪裡了，只記在這台電腦（CatalogState.publishing）：發到一半的是哪幾首、開始了還不知道成不成的、還沒送到 Google 的發譜紀錄

發一首的先後，每一步都先寫進這台電腦，當掉、關掉再開都接得下去：

    1. started：要動華夏了，記下要做什麼（「開始發譜」那一列）與發成之後 published 要寫什麼，那一首先算在華夏上，才刪不掉
    2. 動華夏
    3. finished：發成了、沒發成，或沒收到回應（留在 started，之後看華夏上有沒有才知道）

這裡都是純函式，吃一份 CatalogState、交出另一份；寫下由 services/publish_notes.py。

使用範例：
    state = with_started(state, started)
    state = with_finished(state, finished)
    state.publishing.unfinished_of(concert_id).left
"""
import json
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any, Dict, Mapping, NamedTuple, Optional, Sequence, Tuple

from core.catalog_constants import SHEET_CONCERTS, SHEET_EDITIONS, SHEET_HEADERS, SHEET_MOVEMENTS, SHEET_PERFORMANCES, SHEET_PIECES, SHEET_PUBLISH_LOG
from core.catalog_rows import Row
from core.publish_contents import later
from core.voice_edits import NotThere

if TYPE_CHECKING:
    from core.catalog_state import CatalogState


class CountChoice(NamedTuple):
    """人數跟華夏上的不同時，人選了哪一邊

    Attributes:
        uses_ours: 照泠靈的
        theirs: 選的時候看到華夏上是幾個人；之後又變了的等於沒有問過
    """
    uses_ours: bool
    theirs: str


class KeptCount(NamedTuple):
    """發的時候才看到華夏上的人數不同、沒有問過人，先留著沒動的一個聲部：曲名、聲部名稱、華夏上幾個人"""
    title: str
    name: str
    count: str


@dataclass(frozen=True)
class Unfinished:
    """發到一半的一場

    Attributes:
        concert_id: 哪一場
        left: 還沒發好的（演出紀錄的編號）；空的是都發好了，只剩資料夾與公演行程
        total: 這次一共要發幾首
        event_id: 掛在哪個公演行程；不掛時為空字串
        choices: 人數跟華夏上的不同時人選的：演出紀錄的編號 → 分譜的編號 → 選了哪一邊；同一首在一場可以排兩次，各選各的
        lost: 發譜頁上寫著華夏上不見了、人看過的：演出紀錄的編號 → 哪幾份（services/publish_plan.py 的 lost_there）
        why: 為什麼停下來（services/publish_desk.py 的 Halt 的值）；還在發，或關掉、當掉了的是空字串
    """
    concert_id: str
    left: Tuple[str, ...]
    total: int
    event_id: str = ""
    choices: Mapping[str, Mapping[str, CountChoice]] = field(default_factory=dict)
    why: str = ""
    lost: Mapping[str, Tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class Started:
    """開始了、還不知道成不成的一首

    Attributes:
        row: 發譜紀錄的「開始發譜」那一列
        published: 發成之後演出紀錄的 published 寫什麼
        before: 開始之前的 HuaXia 曲目編號；還不在華夏上時為空字串
        was: 開始之前的 published；with_started 填
        is_over: 這一次沒有發成，只是還看不到華夏上有沒有這個曲目（別台可能發了）；with_finished 填
    """
    row: Row
    published: str
    before: str = ""
    was: str = ""
    is_over: bool = False


@dataclass(frozen=True)
class Publishing:
    """發譜發到哪裡了

    Attributes:
        unfinished: 發到一半的，一場一個
        started: 演出紀錄的編號 → 開始了、還不知道成不成的
        log: 還沒送到 Google 的發譜紀錄，依先後；只在這台電腦的譜庫全部都在這裡
    """
    unfinished: Tuple[Unfinished, ...] = ()
    started: Mapping[str, Started] = field(default_factory=dict)
    log: Tuple[Row, ...] = ()

    def unfinished_of(self, concert_id: str) -> Optional[Unfinished]:
        """這一場發到一半的；沒有時為 None"""
        return next((each for each in self.unfinished if each.concert_id == concert_id), None)


@dataclass(frozen=True)
class Finished:
    """一首發完了

    Attributes:
        performance_id: 演出紀錄的編號
        rows: 要記進發譜紀錄的列
        is_published: 發成了
        parts: 發成了的，分譜的編號 → HuaXia 上的聲部（JSON）
        is_absent: 沒發成時，華夏上沒有這個曲目；看不到（連不上、不是幹部了）時為 None，之後看得到了再記一次
    """
    performance_id: str
    rows: Tuple[Row, ...]
    is_published: bool
    parts: str = ""
    is_absent: Optional[bool] = False


def with_unfinished(state: "CatalogState", concert_id: str, unfinished: Optional[Unfinished]) -> "CatalogState":
    """換掉一場發到一半的；None 是沒有發到一半的了"""
    others = tuple(each for each in state.publishing.unfinished if each.concert_id != concert_id)
    return _with(state, unfinished=(*others, unfinished) if unfinished is not None else others)


def with_started(state: "CatalogState", performance_id: str, started: Started, piece_id: str, edition_id: str) -> "CatalogState":
    """要動華夏了：記下「開始發譜」，那一首先算在華夏上

    Args:
        state: 現在的內容
        performance_id: 演出紀錄的編號
        started: 要做什麼
        piece_id: HuaXia 的曲目編號
        edition_id: 要發的是哪個版本的

    Raises:
        NotThere: 這一首已經從曲目單拿掉，或要發的曲目、樂章、版本已經從譜庫刪掉，不能再發：發了就沒有地方記它在華夏上，也收不回來
    """
    _check_there(state, performance_id, edition_id)
    started = replace(started, was=state.rows[SHEET_PERFORMANCES][performance_id]["published"])
    state = _with(
        state, started={**state.publishing.started, performance_id: started}, log=(*state.publishing.log, _whole(started.row)),
    )
    return _with_cells(state, SHEET_PERFORMANCES, performance_id, huaxia_piece_id=piece_id)


def with_finished(state: "CatalogState", finished: Finished) -> "CatalogState":
    """一首發完了：記下結果

    別台電腦可能在這中間發成了同一首（編號一樣）：沒發成時，華夏上沒有這個曲目、這一列也還是這台自己寫的樣子，才當作沒發過；
    發成了，而記著的是別台之後才發的，留著那一份。
    """
    started = dict(state.publishing.started)
    begun = started.pop(finished.performance_id, None)
    state = _with(state, started=started, log=(*state.publishing.log, *map(_whole, finished.rows)))
    now = state.rows[SHEET_PERFORMANCES].get(finished.performance_id)
    if begun is None or now is None:
        return state
    if not finished.is_published and finished.is_absent is None:
        return _with(state, started={**started, finished.performance_id: replace(begun, is_over=True)})
    if not finished.is_published:
        is_ours = now["huaxia_piece_id"] == begun.row["piece_id"] and now["published"] == begun.was
        is_unsent = finished.is_absent and is_ours and not begun.before
        return _with_cells(state, SHEET_PERFORMANCES, finished.performance_id, huaxia_piece_id="") if is_unsent else state
    done = _with_cells(
        state, SHEET_PERFORMANCES, finished.performance_id, huaxia_piece_id=begun.row["piece_id"],
        published=begun.published if now["published"] == begun.was else later(begun.published, now["published"]),
        huaxia_parts=parts_cell({**parts_of(now["huaxia_parts"]), **parts_of(finished.parts)}),
    )
    return _without_left(done, finished.performance_id)


def with_found(state: "CatalogState", pieces: Mapping[str, str]) -> "CatalogState":
    """這幾首其實在華夏上，記下來才收得回、那一列才刪不掉：演出紀錄的編號 → HuaXia 的曲目編號"""
    for performance_id, piece_id in pieces.items():
        state = _with_cells(state, SHEET_PERFORMANCES, performance_id, huaxia_piece_id=piece_id)
    return state


def unfindable(state: "CatalogState") -> Tuple[str, ...]:
    """記著發過，或還不知道成不成，卻沒有曲目編號的每一首（演出紀錄的編號）：一台剛當作沒發過，另一台同時在發，合起來就會這樣"""
    return tuple(
        row_id for row_id, row in state.rows[SHEET_PERFORMANCES].items()
        if not row["huaxia_piece_id"] and (row["published"] or row_id in state.publishing.started)
    )


def with_published(
    state: "CatalogState", performance_id: str, piece_id: str, published: str, parts: str, edition_id: str,
) -> "CatalogState":
    """不必動華夏、跟要發的已經一樣的一首：只記下發的是什麼；參數同 Finished 與 Started，例外同 with_started"""
    _check_there(state, performance_id, edition_id)
    return _without_left(_with_cells(
        state, SHEET_PERFORMANCES, performance_id, huaxia_piece_id=piece_id, published=published, huaxia_parts=parts,
    ), performance_id)


def with_folder(state: "CatalogState", concert_id: str, **cells: str) -> "CatalogState":
    """記下一場在華夏上的資料夾（huaxia_folder_id）、掛的公演行程（huaxia_event_ids）"""
    return _with_cells(state, SHEET_CONCERTS, concert_id, **cells)


def without_logged(state: "CatalogState", row_ids: Sequence[str]) -> "CatalogState":
    """這幾列發譜紀錄已經在 Google 上了"""
    gone = set(row_ids)
    return _with(state, log=tuple(row for row in state.publishing.log if row["id"] not in gone)) if gone else state


def with_publishing(state: "CatalogState", other: Publishing) -> "CatalogState":
    """另一份譜庫的發譜也放進來；已經有的不放兩次，發到一半的只留曲目單上有的"""
    now, known, played = state.publishing, {row["id"] for row in state.publishing.log}, state.rows[SHEET_PERFORMANCES]
    halves = (replace(each, left=tuple(left for left in each.left if left in played)) for each in other.unfinished)
    return _with(
        state, unfinished=(*now.unfinished, *(
            each for each in halves if each.concert_id in state.rows[SHEET_CONCERTS] and now.unfinished_of(each.concert_id) is None
        )),
        started={**other.started, **now.started}, log=(*now.log, *(row for row in other.log if row["id"] not in known)),
    )


def without_publishing(state: "CatalogState", other: Publishing) -> "CatalogState":
    """with_publishing 的反方向：還沒送的紀錄拿掉，已經在 Google 上的是真的發過，不動；之後又發過的那幾首也不動"""
    now, gone = state.publishing, {row["id"] for row in other.log}
    concerts = {each.concert_id for each in other.unfinished} - state.rows[SHEET_CONCERTS].keys()
    return _with(
        state, unfinished=tuple(each for each in now.unfinished if each.concert_id not in concerts),
        started={key: each for key, each in now.started.items() if other.started.get(key) != each},
        log=tuple(row for row in now.log if row["id"] not in gone),
    )


def moved_parts(cell: str, moved: Mapping[str, str]) -> str:
    """huaxia_parts 欄，分譜換成另一個編號：兩首併成一首時；沒有換的照原樣

    Args:
        cell: 原本的
        moved: 原本的編號 → 換成哪一個
    """
    parts = parts_of(cell)
    return parts_cell({moved.get(part_id, part_id): there for part_id, there in parts.items()}) if parts.keys() & moved.keys() else cell


def parts_of(cell: str) -> Dict[str, str]:
    """讀演出紀錄的 huaxia_parts 欄：分譜的編號 → HuaXia 上的聲部；看不懂（人在試算表上改過）時是空的，之後以名稱對"""
    try:
        return {str(part_id): str(there) for part_id, there in json.loads(cell).items()}
    except (ValueError, AttributeError):
        return {}


def parts_cell(parts: Mapping[str, str]) -> str:
    """parts_of 的反方向"""
    return json.dumps(parts, separators=(",", ":"))


def _check_there(state: "CatalogState", performance_id: str, edition_id: str) -> None:
    """曲目單上還有這一首，要發的那一份也還在譜庫；沒有了時丟 NotThere"""
    row = state.rows[SHEET_PERFORMANCES].get(performance_id)
    places = ((SHEET_PIECES, row["piece_id"]), (SHEET_MOVEMENTS, row["movement_id"]), (SHEET_EDITIONS, edition_id)) if row else ()
    if row is None or any(place_id and place_id not in state.rows[sheet] for sheet, place_id in places):
        raise NotThere(performance_id)


def _without_left(state: "CatalogState", performance_id: str) -> "CatalogState":
    """這一首發好了，不算還沒發的；都發好了的留著，還有資料夾與公演行程"""
    return _with(state, unfinished=tuple(
        replace(each, left=tuple(left for left in each.left if left != performance_id)) for each in state.publishing.unfinished
    ))


def _with(state: "CatalogState", **parts: Any) -> "CatalogState":
    """換掉 publishing 的幾項"""
    return replace(state, publishing=replace(state.publishing, **parts))


def _with_cells(state: "CatalogState", sheet: str, row_id: str, **cells: str) -> "CatalogState":
    """換掉一列的幾格；那一列已經不在，或本來就一樣時不變"""
    row = state.rows[sheet].get(row_id)
    if row is None or all(row[key] == value for key, value in cells.items()):
        return state
    return replace(state, rows={**state.rows, sheet: {**state.rows[sheet], row_id: {**row, **cells}}})


def _whole(row: Row) -> Row:
    """發譜紀錄的一列，每一欄都有"""
    return {key: row.get(key, "") for key in SHEET_HEADERS[SHEET_PUBLISH_LOG]}


# --- 存成檔案 ---

_UNFINISHED, _STARTED, _LOG = "unfinished", "started", "log"
PUBLISHING_KEYS = (_UNFINISHED, _STARTED, _LOG)


def packed_publishing(publishing: Publishing) -> Dict[str, Any]:
    """換成可以存成 JSON 的樣子；空白的欄不寫"""
    return {
        _UNFINISHED: [asdict(each) for each in publishing.unfinished],
        _STARTED: {key: {**asdict(each), "row": _packed(each.row)} for key, each in publishing.started.items()},
        _LOG: [_packed(row) for row in publishing.log],
    }


def unpacked_publishing(data: Any) -> Publishing:
    """packed_publishing 的反方向

    Raises:
        ValueError: 內容壞了
    """
    try:
        return Publishing(
            tuple(Unfinished(**{
                **each, "left": tuple(each["left"]), "choices": {  # 以前沒有記是哪一列的，當作還沒問過
                    row_id: {part_id: CountChoice(*picked) for part_id, picked in chosen.items()}
                    for row_id, chosen in each["choices"].items() if isinstance(chosen, dict)
                }, "lost": {row_id: tuple(slots) for row_id, slots in each.get("lost", {}).items()},
            }) for each in data.get(_UNFINISHED, [])),
            {str(key): Started(**{**each, "row": _whole(each["row"])}) for key, each in data.get(_STARTED, {}).items()},
            tuple(_whole(row) for row in data.get(_LOG, [])),
        )
    except (AttributeError, KeyError, TypeError) as error:
        raise ValueError("unreadable publishing") from error


def _packed(row: Row) -> Dict[str, str]:
    """空白的欄不寫"""
    return {key: value for key, value in row.items() if value}
