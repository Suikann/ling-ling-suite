# -*- coding: utf-8 -*-
"""
改了曲名、作曲、樂章、版本名稱、聲部順序或檔名格式之後，Drive 上的資料夾與檔名跟著改

不記「要改哪些」：每次都拿現在該叫什麼（core/catalog_drive_names.py）跟上次對好時的比，不一樣的就是要改的。所以復原、別處改的、改到一半
關掉都走同一條路。上次對好時叫什麼：

    - 一份譜是分譜登記的檔名（file_name），傳上去、改好名稱時寫的
    - 資料夾記在 CatalogState.named；登記的檔名本來就不是照規則取的（舊的泠靈放的）也記在這裡，以現在該叫什麼當成對好了，之後有變才改

只在這台電腦的改動已經寫進試算表之後才改，兩台電腦照的是同一份，不會你改過來我改回去；接連改好幾次也只改一次。人在 Drive 上自己改過
的名稱不動：Drive 上現在叫的不是泠靈取過的（ours）就留著。要改之前先把新的名稱記進 renaming，回應沒收到、關掉之後才認得出是自己改的。

整首改成一個樂章（或改回來）時，譜要搬進那個樂章的子資料夾：換了樂章的分譜由 with_moved 記進 renaming，看過、搬好才拿掉。其他時候
只改名、不搬，人放到別處的不動。

照著做的是 services/catalog_renames.py。

使用範例：
    for task in rename_tasks(state, base, names):
        task.names                     # 哪幾個要叫什麼：((piece_key("p1"), "春天（顧冠仁）"), …)
    state = with_names_tried(state, {file_key("t1"): "01-春天-梆笛.pdf"})
    state = with_looked(state, wanted, {file_key("t1"): "01-春天-梆笛.pdf"})
"""
from dataclasses import dataclass, replace
from typing import Dict, List, Mapping, Optional, Set, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_PARTS, SHEET_PIECES
from core.catalog_drive_names import DriveNames, drive_subfolder, file_key, place_key
from core.catalog_rows import Row, Rows
from core.catalog_scores import ScorePlace
from core.catalog_state import CatalogState
from core.movement_names import movement_numeral, movement_title

# 鍵的開頭（core/catalog_drive_names.py）
_FILE, _PIECE, _EDITION, _MOVEMENT, _PLACE = "file", "piece", "edition", "movement", "place"


@dataclass(frozen=True)
class RenameTask:
    """一首裡名稱跟上次對好時不同的

    Attributes:
        piece_id: 哪一首
        title: 曲名，寫進紀錄檔用
        names: 哪幾個、現在該叫什麼；以 core/catalog_drive_names.py 的鍵認
    """
    piece_id: str
    title: str
    names: Tuple[Tuple[str, str], ...]

    @property
    def key(self) -> Tuple[str, Tuple[Tuple[str, str], ...]]:
        """哪一首、要叫什麼：又改了就是另一件"""
        return self.piece_id, self.names

    @property
    def place(self) -> ScorePlace:
        """在譜庫的哪裡"""
        return ScorePlace(self.piece_id, "", "", self.title, "")

    @property
    def part_ids(self) -> Set[str]:
        """要改檔名、要搬的分譜"""
        return {row_id for kind, row_id in (key.split("/", 1) for key, _name in self.names) if kind in (_FILE, _PLACE)}

    @property
    def moves(self) -> Dict[str, str]:
        """要搬的分譜 → 放在版本資料夾裡的哪個子資料夾；整首的是空字串"""
        return {row_id: name for (kind, row_id), name in ((key.split("/", 1), name) for key, name in self.names) if kind == _PLACE}


def rename_tasks(state: CatalogState, base: Optional[Rows], names: DriveNames) -> List[RenameTask]:
    """要改名稱的每一首

    Args:
        state: 這台電腦的譜庫
        base: 上次同步時的樣子；還沒讀過時為 None
        names: 算過的名稱
    """
    if base is None:
        return []
    there, tasks, moves = names.of(base, state.locale), [], _moves(state, base)
    for piece_id, wanted in names.of(state.rows, state.locale).items():
        settled = there.get(piece_id, {})
        found = (*(
            (key, name) for key, name in wanted.items() if _is_stale(state, base, key, name) and settled.get(key) == name
        ), *moves.get(piece_id, ()))
        if found:
            tasks.append(RenameTask(piece_id, state.rows[SHEET_PIECES][piece_id]["title"].strip(), found))
    return tasks


def _is_stale(state: CatalogState, base: Rows, key: str, name: str) -> bool:
    """跟上次對好時的不同，或改過、不知道成不成"""
    kind, row_id = key.split("/", 1)
    if kind != _FILE:
        known = state.named.get(key)
        return key in state.renaming or known not in (None, name)
    part = state.rows[SHEET_PARTS][row_id]
    if key not in state.renaming and (part["file_name"] == name or state.named.get(key) == name):
        return False
    return bool(part["drive_file_id"]) and base[SHEET_PARTS].get(row_id, {}).get("drive_file_id") == part["drive_file_id"]


def _moves(state: CatalogState, base: Rows) -> Dict[str, List[Tuple[str, str]]]:
    """曲目 → 換了樂章、檔還沒搬的分譜，與放在哪個子資料夾；試算表還沒寫好、沒有登記檔的不算"""
    found: Dict[str, List[Tuple[str, str]]] = {}
    for key in state.renaming:
        kind, part_id = key.split("/", 1)
        part, there = state.rows[SHEET_PARTS].get(part_id), base[SHEET_PARTS].get(part_id)
        if kind != _PLACE or part is None or there is None or not part["drive_file_id"]:
            continue
        if (part["movement_id"], part["drive_file_id"]) == (there["movement_id"], there["drive_file_id"]):
            piece_id = state.rows[SHEET_EDITIONS].get(part["edition_id"], {}).get("piece_id", "")
            found.setdefault(piece_id, []).append((key, drive_subfolder(state.rows, part)))
    return found


def ours(state: CatalogState, key: str) -> Set[str]:
    """這個檔或資料夾，泠靈取過哪些名稱；Drive 上現在叫的是其中之一時才改"""
    tried = set(state.renaming.get(key, ()))
    kind, row_id = key.split("/", 1)
    if kind == _FILE:
        return tried | {state.rows[SHEET_PARTS].get(row_id, {}).get("file_name", "")}
    return {plain_folder(key, name) for name in (*tried, state.named.get(key, "")) if name}


def plain_folder(key: str, name: str) -> str:
    """比對資料夾名稱時的寫法：樂章的編號以前照人打的寫（「4 水鄉綠野」），跟「Ⅳ 水鄉綠野」是同一個；其他的照原樣"""
    if not key.startswith(f"{_MOVEMENT}/"):
        return name
    number, _blank, rest = name.strip().partition(" ")
    return movement_title("", movement_numeral(number), rest.strip())


# --- 記下來 ---

def with_known_names(before: CatalogState, state: CatalogState, base: Rows, names: DriveNames) -> CatalogState:
    """跟 Google 上的合好之後，第一次看到的資料夾與檔：現在的名稱就當成對好了，不去改

    打開舊的譜庫時不會把每一份都改名；登記是別台剛寫的，它自己會改。

    Args:
        before: 合之前的
        state: 合好的
        base: 下次的 base
        names: 算過的名稱
    """
    parts, old_parts = state.rows[SHEET_PARTS], before.rows[SHEET_PARTS]
    found: Dict[str, str] = {}
    for wanted in names.of(base, state.locale).values():
        for key, name in wanted.items():
            if key in state.named:
                continue
            kind, row_id = key.split("/", 1)
            if kind != _FILE:
                if _has_folder(base, kind, row_id):
                    found[key] = name
                continue
            part = parts.get(row_id)
            if part is None or part is old_parts.get(row_id) or not part["drive_file_id"] or part["file_name"] == name:
                continue
            if row_id not in state.uploads and _registered(old_parts.get(row_id)) != _registered(part):
                found[key] = name
    return replace(state, named={**state.named, **found}) if found else state


def with_moved(before: CatalogState, state: CatalogState) -> CatalogState:
    """人改了之後換了樂章的分譜：登記的檔要搬到那個樂章的子資料夾

    Args:
        before: 改之前的
        state: 改之後的
    """
    old_parts = before.rows[SHEET_PARTS]
    moved = {
        place_key(part_id): [] for part_id, part in state.rows[SHEET_PARTS].items()
        if part["drive_file_id"] and (old := old_parts.get(part_id)) is not part and old is not None
        and old["movement_id"] != part["movement_id"]
    }
    return replace(state, renaming={**state.renaming, **moved}) if moved else state


def _registered(part: Optional[Row]) -> Tuple[str, str]:
    """分譜登記的檔與檔名"""
    return ("", "") if part is None else (part["drive_file_id"], part["file_name"])


def _has_folder(rows: Rows, kind: str, row_id: str) -> bool:
    """這個資料夾在的版本已經有 Drive 資料夾"""
    editions = rows[SHEET_EDITIONS]
    if kind == _PIECE:
        return any(row["drive_folder_id"] for row in editions.values() if row["piece_id"] == row_id)
    return bool(editions.get(row_id.split("/", 1)[0], {}).get("drive_folder_id"))


def folder_names(names: Mapping[str, str]) -> Dict[str, str]:
    """建一個版本的資料夾時一起取名的：曲目資料夾與每個版本的子資料夾"""
    return {key: name for key, name in names.items() if key.startswith((f"{_PIECE}/", f"{_EDITION}/"))}


def with_names_tried(state: CatalogState, names: Mapping[str, str]) -> CatalogState:
    """要取這些名稱了（改名，或建新的資料夾）：先記下，回應沒收到時才認得出是自己取的"""
    renaming = {**state.renaming, **{
        key: list(dict.fromkeys((*state.renaming.get(key, ()), name))) for key, name in names.items()
    }}
    return replace(state, renaming=renaming)


def with_new_folders(state: CatalogState, names: Mapping[str, str]) -> CatalogState:
    """資料夾建好了，叫這些名稱。以前取過別的名稱的不知道現在叫什麼，留在 renaming，之後看一下"""
    sure = {
        key: name for key, name in names.items()
        if state.named.get(key, name) == name and set(state.renaming.get(key, ())) <= {name}
    }
    return replace(
        state, named={**state.named, **sure}, renaming={key: tried for key, tried in state.renaming.items() if key not in sure},
    )


def with_looked(
    state: CatalogState, wanted: Mapping[str, str], seen: Mapping[str, Optional[str]], files: Mapping[str, str],
) -> CatalogState:
    """看過、改好了：這幾個對好了

    Args:
        state: 現在的內容
        wanted: 該叫什麼
        seen: 看過的每一個現在叫什麼；不在 Drive 上、在垃圾桶裡的是 None。人自己取的名稱留著，該叫什麼又變了才再看
        files: 看的是哪個 Drive 檔 → 哪一份（files_of）；這段時間換成登記別的檔的不算
    """
    named, parts = dict(state.named), dict(state.rows[SHEET_PARTS])
    looked_at = {key: file_id for file_id, key in files.items()}
    for key, name in seen.items():
        kind, row_id = key.split("/", 1)
        if kind == _PLACE:
            continue
        named[key] = wanted[key]
        if kind == _FILE and name == wanted[key]:
            del named[key]
            if parts.get(row_id, {}).get("drive_file_id") == looked_at[key]:
                parts[row_id] = {**parts[row_id], "file_name": name}
    return replace(
        state, rows={**state.rows, SHEET_PARTS: parts}, named=named,
        renaming={key: tried for key, tried in state.renaming.items() if key not in seen},
    )


def files_of(state: CatalogState, task: RenameTask) -> Dict[str, str]:
    """要改檔名的分譜登記在哪個 Drive 檔 → 它的鍵"""
    parts, keys = state.rows[SHEET_PARTS], {key for key, _name in task.names}
    return {
        parts[part_id]["drive_file_id"]: file_key(part_id) for part_id in task.part_ids
        if part_id in parts and file_key(part_id) in keys
    }
