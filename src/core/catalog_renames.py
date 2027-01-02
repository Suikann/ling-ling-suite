# -*- coding: utf-8 -*-
"""
改了曲名、作曲、樂章、版本名稱、聲部順序或檔名格式之後，Drive 上的資料夾與檔名跟著改

不記「要改哪些」：每次都拿現在該叫什麼（core/catalog_drive_names.py）跟上次對好時的比，不一樣的就是要改的。所以復原、別處改的、改到一半
關掉都走同一條路。上次對好時叫什麼：

    - 一份譜是分譜登記的檔名（file_name），傳上去、改好名稱時寫的
    - 資料夾記在 CatalogState.named；登記的檔名本來就不是照規則取的（舊的泠靈放的）也記在這裡，以現在該叫什麼當成對好了，之後有變才改

只在這台電腦的改動已經寫進試算表之後才改，兩台電腦照的是同一份，不會你改過來我改回去；接連改好幾次也只改一次。兩邊改到同一格、會影響
名稱的，選好之前兩台算出來的不同，那一首先不改。

人在 Drive 上自己改過的名稱不動：Drive 上現在叫的不是泠靈取過的（ours）就留著。要改之前先把新的名稱記進 renaming，回應沒收到、關掉之後才
認得出是自己改的。

整首改成一個樂章（或改回來）時，譜要搬進那個樂章的子資料夾：換了樂章的分譜由 with_unsure_places 記進 renaming，看過、搬好才拿掉；同時記在試算表上
（core/movement_folders.py），這台做到一半關掉，別台看得出來、接著搬。其他時候只改名、不搬，人放到別處的不動。

照著做的是 services/catalog_renames.py。

使用範例：
    for task in rename_tasks(state, base, names):
        task.names                     # 哪幾個要叫什麼：((piece_key("p1"), "春天（顧冠仁）"), …)
    state = with_names_tried(state, {file_key("t1"): "01-春天-梆笛.pdf"})
    state = with_looked(state, task, {file_key("t1"): "01-春天-梆笛.pdf"}, {"Drive 檔的 ID": file_key("t1")})
"""
from dataclasses import dataclass, replace
from typing import Collection, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_constants import (
    CHANGED_ON_SHEET, CLUB_SETTING_VALUE, SHEET_CLUB_SETTINGS, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_INSTRUMENTS, SHEET_MOVEMENTS,
    SHEET_PARTS, SHEET_PIECES, STAMPS,
)
from core.catalog_drive_bin import FOLDER
from core.catalog_drive_names import DriveNames, file_names_in, movement_folder
from core.catalog_rows import Row, Rows
from core.catalog_scores import ScorePlace, score_place
from core.catalog_state import CatalogState
from core.club_settings import LANGUAGES, chosen_language
from core.drive_name_keys import Kind, NameKey, file_key, movement_key, place_key, settle_key
from core.movement_folder_steps import unsettled_movements, with_left_over, with_unsettled, without_movement_folders
from core.movement_folders import COLUMN, live_folders, moved_parts, movement_folders
from core.movement_names import movement_words

# 改了會影響名稱的欄：曲目、作曲家、版本、樂章、分譜、社團設定與樂器對照的
_NAMED_BY = frozenset({
    "title", "composer_id", "arranger", "distinction", "name", "name_short", "edition_label", "publisher", "movement_number",
    "instrument_name", "sort_order", "movement_id", "is_score", CLUB_SETTING_VALUE, "name_zh", "name_en", "aliases",
})


@dataclass(frozen=True)
class RenameTask:
    """一首裡名稱跟上次對好時不同的

    Attributes:
        piece_id: 哪一首
        title: 曲名，寫進紀錄檔用
        names: 哪幾個、現在該叫什麼。要搬的分譜（place_key）是放在哪個樂章，整首的是空字串；要看一下的樂章（settle_key）是空字串
    """
    piece_id: str
    title: str
    names: Tuple[Tuple[NameKey, str], ...]

    @property
    def key(self) -> Tuple[str, Tuple[Tuple[NameKey, str], ...]]:
        """哪一首、要叫什麼：又改了就是另一件"""
        return self.piece_id, self.names

    @property
    def place(self) -> ScorePlace:
        """在譜庫的哪裡"""
        return ScorePlace(self.piece_id, "", "", self.title, "")

    @property
    def part_ids(self) -> Set[str]:
        """要改檔名、要搬的分譜"""
        return {key.row_id for key, _name in self.names if key.kind in (Kind.FILE, Kind.PLACE)}

    @property
    def moves(self) -> Dict[str, str]:
        """要搬的分譜 → 放在哪個樂章的子資料夾；整首的是空字串"""
        return {key.row_id: name for key, name in self.names if key.kind is Kind.PLACE}

    @property
    def unsettled(self) -> Dict[str, List[str]]:
        """版本 → 子資料夾要看一下的樂章"""
        found: Dict[str, List[str]] = {}
        for key, _name in self.names:
            if key.kind is Kind.SETTLE:
                found.setdefault(key.row_id, []).append(key.movement_id)
        return found

    def without(self, done: Collection[Tuple[NameKey, str]]) -> "RenameTask":
        """去掉這幾個"""
        return replace(self, names=tuple(each for each in self.names if each not in done))


def rename_tasks(state: CatalogState, base: Optional[Rows], names: DriveNames) -> List[RenameTask]:
    """要改名稱的每一首

    Args:
        state: 這台電腦的譜庫
        base: 上次同步時的樣子；還沒讀過時為 None
        names: 算過的名稱
    """
    if base is None:
        return []
    there, tasks, moves, waiting = names.of(base, state.locale), [], _moves(state, base), _undecided_pieces(state, base)
    for edition in state.rows[SHEET_EDITIONS].values():
        for movement_id in unsettled_movements(state, base, edition):
            if movement_id in state.rows[SHEET_MOVEMENTS] or _is_findable(state, edition, movement_id):
                moves.setdefault(edition["piece_id"], []).append((settle_key(edition["id"], movement_id), ""))
    if waiting is None:
        return []
    waiting |= _in_the_bin(state)
    for piece_id, wanted in names.of(state.rows, state.locale).items():
        if piece_id in waiting:
            continue
        settled = there.get(piece_id, {})
        found = (*(
            (key, name) for key, name in wanted.items() if _is_stale(state, base, key, name) and settled.get(key) == name
        ), *moves.get(piece_id, ()))
        if found:
            tasks.append(RenameTask(piece_id, state.rows[SHEET_PIECES][piece_id]["title"].strip(), found))
    return tasks


def _is_findable(state: CatalogState, edition: Row, movement_id: str) -> bool:
    """樂章已經不在了的，知道它的資料夾是哪一個、或這台電腦知道以前叫什麼；不知道的留給知道的那一台"""
    return bool(movement_folders(edition)[movement_id].folder_id or ours(state, movement_key(edition["id"], movement_id)))


def _undecided_pieces(state: CatalogState, base: Rows) -> Optional[Set[str]]:
    """還沒選好、選了名稱可能會變的是哪幾首；整個譜庫都要等（檔名格式、聲部名稱的語言、樂器的名稱）時為 None"""
    found: Set[str] = set()
    for conflict in state.conflicts:
        if conflict.keys and not set(conflict.keys) & _NAMED_BY:
            continue
        for sheet, row_id in conflict.places:
            row: Dict[str, str] = {}
            for side in (conflict.their_row((sheet, row_id)), base[sheet].get(row_id), state.rows[sheet].get(row_id)):
                row.update(side or {})
            if sheet in (SHEET_CLUB_SETTINGS, SHEET_INSTRUMENTS):
                return None
            if sheet == SHEET_PIECES:
                found.add(row_id)
            elif sheet == SHEET_COMPOSERS:
                found.update(piece_id for piece_id, piece in state.rows[SHEET_PIECES].items() if piece["composer_id"] == row_id)
            elif sheet in (SHEET_EDITIONS, SHEET_MOVEMENTS):
                found.add(row.get("piece_id", ""))
            elif sheet == SHEET_PARTS:
                edition_id = row.get("edition_id", "")
                editions = [side[SHEET_EDITIONS].get(edition_id) for side in (base, state.rows)]
                editions.append(conflict.their_row((SHEET_EDITIONS, edition_id)))
                found.update(edition["piece_id"] for edition in editions if edition)
    return found


def _in_the_bin(state: CatalogState) -> Set[str]:
    """有檔或資料夾要從垃圾桶拿回來、還沒看過的是哪幾首：在垃圾桶裡的不改名，拿回來才改（core/catalog_drive_bin.py）"""
    pending = {key.removeprefix(FOLDER) for key, at in state.drive_bin.items() if not at}
    if not pending:
        return set()
    editions = state.rows[SHEET_EDITIONS]
    inside = {part["edition_id"] for part in state.rows[SHEET_PARTS].values() if part["drive_file_id"] in pending}
    pending &= {row["drive_folder_id"] for row in editions.values()} | live_folders(state.rows)
    return {
        row["piece_id"] for row_id, row in editions.items()
        if row_id in inside or row["drive_folder_id"] in pending
        or pending and any(each.folder_id in pending for each in movement_folders(row).values())
    }


def _is_stale(state: CatalogState, base: Rows, key: NameKey, name: str) -> bool:
    """跟上次對好時的不同，或改過、不知道成不成"""
    if key.kind is not Kind.FILE:
        is_changed = key in state.renaming or state.named.get(key, name) != name
        # 還沒建好、不知道建了沒有的，取過的名稱留著，登記好了再看
        return is_changed and key not in state.folders and _has_folder(state.rows, key)
    row_id = key.row_id
    part = state.rows[SHEET_PARTS][row_id]
    if key not in state.renaming and (part["file_name"] == name or state.named.get(key) == name):
        return False
    return bool(part["drive_file_id"]) and base[SHEET_PARTS].get(row_id, {}).get("drive_file_id") == part["drive_file_id"]


def _moves(state: CatalogState, base: Rows) -> Dict[str, List[Tuple[NameKey, str]]]:
    """曲目 → 換了樂章、檔還沒搬的分譜，與放在哪個樂章的子資料夾；試算表還沒寫好、沒有登記檔的不算"""
    found: Dict[str, List[Tuple[NameKey, str]]] = {}
    for key in map(NameKey, state.renaming):
        if key.kind is not Kind.PLACE:
            continue
        part, there = state.rows[SHEET_PARTS].get(key.row_id), base[SHEET_PARTS].get(key.row_id)
        if part is None or there is None or not part["drive_file_id"]:
            continue
        if (part["movement_id"], part["drive_file_id"]) == (there["movement_id"], there["drive_file_id"]):
            piece_id = state.rows[SHEET_EDITIONS].get(part["edition_id"], {}).get("piece_id", "")
            found.setdefault(piece_id, []).append((key, part["movement_id"]))
    return found


def ours(state: CatalogState, key: NameKey) -> Set[str]:
    """這個檔或資料夾，泠靈取過哪些名稱；Drive 上現在叫的是其中之一時才改"""
    tried = set(state.renaming.get(key, ()))
    if key.kind is Kind.FILE:
        return tried | {state.rows[SHEET_PARTS].get(key.row_id, {}).get("file_name", "")}
    return {plain_folder(key, name) for name in (*tried, state.named.get(key, "")) if name}


def plain_folder(key: NameKey, name: str) -> str:
    """比對資料夾名稱時的寫法：樂章的編號以前照人打的寫（「4 水鄉綠野」），跟「Ⅳ 水鄉綠野」是同一個；其他的照原樣"""
    return movement_words(name) if key.kind is Kind.MOVEMENT else name


def refused_place(state: CatalogState, key: NameKey) -> Optional[ScorePlace]:
    """改不了名的是哪一份：譜是樂器表的哪一列，資料夾是哪一首；已經不在的為 None"""
    if key.kind is Kind.FILE:
        return score_place(state.rows, state.locale, key.row_id) if key.row_id in state.rows[SHEET_PARTS] else None
    piece_id = key.row_id if key.kind is Kind.PIECE else state.rows[SHEET_EDITIONS].get(key.row_id, {}).get("piece_id", "")
    piece = state.rows[SHEET_PIECES].get(piece_id)
    return ScorePlace(piece_id, "", "", piece["title"].strip(), "") if piece is not None else None


# --- 記下來 ---

def with_known_names(
    before: CatalogState, was: Rows, state: CatalogState, base: Rows, names: DriveNames, given: Mapping[str, str],
) -> CatalogState:
    """跟 Google 上的合好之後，第一次看到的資料夾與檔：現在的名稱就當成對好了，不去改

    打開舊的譜庫時不會把每一份都改名，人在試算表上貼的檔也留著原本的名稱。這台電腦記的內容是以前的版本存的、沒有記過名稱，也是第一次看到。
    別台電腦登記的、整首剛改成一個樂章（或改回來）還沒整理好的不算：那台可能還沒改到就關了。
    這台電腦改過名稱的檔，試算表上登記的檔名又成了別台寫的時，Drive 上最後是誰改的說不準，要看一下。分譜整張不見之後放回去的也是：放回去的
    可能是改名之前的那一列。

    Args:
        before: 合之前的
        was: 合之前上次同步時的樣子
        state: 合好的
        base: 下次的 base
        names: 算過的名稱
        given: 打開之後這台電腦取過的檔名：鍵（file_key）→ 最後一次的
    """
    parts, old_parts, is_first = state.rows[SHEET_PARTS], before.rows[SHEET_PARTS], not (before.base and before.named)
    is_remade = before.tabs.get(SHEET_PARTS, "") not in ("", state.tabs.get(SHEET_PARTS))
    unfinished = {row["id"] for row in base[SHEET_EDITIONS].values() if unsettled_movements(state, base, row)}
    found: Dict[str, str] = {}
    unsure = {}
    for part_id, part in parts.items():
        old = old_parts.get(part_id)
        if old is None or old is part or part["drive_file_id"] != old["drive_file_id"] or part["file_name"] == old["file_name"]:
            continue
        key, is_unsent = file_key(part_id), old["file_name"] != was[SHEET_PARTS].get(part_id, {}).get("file_name", "")
        if is_remade or is_unsent or given.get(key, part["file_name"]) != part["file_name"]:
            unsure[key] = given.get(key, old["file_name"])
    for wanted in names.of(base, state.locale).values():
        for key, name in wanted.items():
            if key in state.named:
                continue
            row_id = key.row_id
            if key.kind is not Kind.FILE:
                if _has_folder(base, key):
                    found[key] = name
                continue
            part = parts.get(row_id)
            if part is None or not part["drive_file_id"] or part["file_name"] == name or row_id in state.uploads:
                continue
            is_pasted = part[STAMPS[1]] == CHANGED_ON_SHEET and _registered(old_parts.get(row_id)) != _registered(part)
            if is_first and part["edition_id"] not in unfinished or is_pasted:
                found[key] = name
    state = with_names_tried(state, unsure) if unsure else state
    return replace(state, named={**state.named, **found}) if found else state


def with_language_chosen(before: CatalogState, was: Rows, state: CatalogState, base: Rows) -> CatalogState:
    """人選了聲部名稱的語言（在這台、別台或試算表上），寫進試算表了：跟著語言變的檔名真的要改，第一次打開時當成對好了的也是

    人在 Drive 上取的名稱照樣留著，改之前會再看一次。第一次打開時就選好了的不算。

    Args:
        before: 跟 Google 上的合之前的
        was: 合之前上次同步時的樣子
        state: 合好的
        base: 下次的 base
    """
    language, parts = chosen_language(base), state.rows[SHEET_PARTS]
    if not language or not before.base or language == chosen_language(was):
        return state
    settled = {part_id: state.named[file_key(part_id)] for part_id in parts if file_key(part_id) in state.named}
    if not settled:
        return state
    names, others = (
        file_names_in(base, state.locale, each) for each in (language, next(each for each in LANGUAGES if each != language))
    )
    unsettled = {
        file_key(part_id) for part_id, name in settled.items()
        if names.get(file_key(part_id)) == name not in (others.get(file_key(part_id)), parts[part_id]["file_name"])
    }
    return replace(state, named={key: name for key, name in state.named.items() if key not in unsettled})


def with_moved(before: CatalogState, state: CatalogState) -> CatalogState:
    """人在這台電腦改了之後換了樂章的分譜：記在試算表上，哪一台都接得下去（core/movement_folder_steps.py 的 with_unsettled）

    Args:
        before: 改之前的
        state: 改之後的
    """
    parts, state = moved_parts(before.rows, state.rows), with_left_over(state)
    if not parts:
        return state
    tried: Dict[str, Sequence[str]] = {}
    movements, old_movements = state.rows[SHEET_MOVEMENTS], before.rows[SHEET_MOVEMENTS]
    for part, old in parts:  # 樂章不在了，以前的版本又沒有記是哪個資料夾的，要記得叫什麼才找得到
        gone = old_movements.get(old["movement_id"]) if old["movement_id"] not in movements else None
        if gone is not None:
            key = movement_key(part["edition_id"], gone["id"])
            tried[key] = list(dict.fromkeys((*before.renaming.get(key, ()), movement_folder(gone))))
    return with_unsettled(before.rows, replace(state, renaming={**state.renaming, **tried}))


def with_unsure_places(before: CatalogState, state: CatalogState) -> CatalogState:
    """說不準在不在對的資料夾、要看一下的分譜，不管是人改的還是別台改的

        - 換了樂章的：這台正在傳、還沒寫進試算表的，別的電腦搬的時候看不到它
        - 刪掉、拿掉過又登記回來的，與換成登記另一個檔的：不在的那段時間，那一首可能改成了樂章或改回整首，沒有跟著搬
        - 版本換成別的資料夾的：兩台各替它建了一個，照試算表的，這台放在另一個裡的要搬過去

    Args:
        before: 之前的內容，記得沒有登記的檔（uploads）
        state: 現在的
    """
    old_editions, editions = before.rows[SHEET_EDITIONS], state.rows[SHEET_EDITIONS]
    moved_homes = {
        edition_id for edition_id, edition in editions.items() if edition is not (old := old_editions.get(edition_id)) and old is not None
        and "" != old["drive_folder_id"] != edition["drive_folder_id"] != ""
    } if old_editions is not editions else set()
    if before.rows[SHEET_PARTS] is state.rows[SHEET_PARTS] and not moved_homes:
        return state
    old_parts, parts = before.rows[SHEET_PARTS], state.rows[SHEET_PARTS]
    returned = []
    for part_id, part in parts.items():
        old = old_parts.get(part_id)
        if part is old or not part["drive_file_id"]:
            continue
        was = old["drive_file_id"] if old is not None else ""
        if was != part["drive_file_id"] and (was or before.uploads.get(part_id) == part["drive_file_id"]):
            returned.append(part_id)
    unsure = {place_key(part_id): [] for part_id in (
        *(part["id"] for part, _old in moved_parts(before.rows, state.rows)), *returned,
        *(part_id for part_id, part in parts.items() if part["edition_id"] in moved_homes and part["md5"]),
    )}
    return replace(state, renaming={**state.renaming, **unsure}) if unsure else state


def with_lost_names(before: CatalogState, state: CatalogState, base: Rows) -> CatalogState:
    """分譜刪掉、譜拿掉、換成另一個檔了：原本那個檔的檔名記著，之後放回來時才認得出 Drive 上的是泠靈取的，還是人取的。
    這台刪掉之後才讀到的也記：刪掉之前別台剛改過名稱，這台放回來的還是更早的那一個

    Args:
        before: 之前的內容
        state: 現在的
        base: 剛讀到的 Google 上的
    """
    old_parts, parts, there = before.rows[SHEET_PARTS], state.rows[SHEET_PARTS], base[SHEET_PARTS]
    lost = [] if old_parts is parts else [
        (part_id, old["file_name"]) for part_id, old in old_parts.items()
        if (part := parts.get(part_id)) is not old and (part is None or part["drive_file_id"] != old["drive_file_id"])
    ]
    lost += [(part_id, there[part_id]["file_name"]) for part_id in there.keys() - parts.keys()]
    renaming = dict(state.renaming)
    for part_id, name in lost:
        key = file_key(part_id)
        if name and name not in renaming.get(key, ()):
            renaming[key] = [*renaming.get(key, ()), name]
    return replace(state, renaming=renaming) if renaming != state.renaming else state


def with_removed_names(state: CatalogState, there: Mapping[str, Row], removed: Iterable[str]) -> CatalogState:
    """要從 Google 上刪掉的分譜，登記的檔名是別台剛寫的也記著：送的這一次才讀到，寫好之後那一列就沒有了，再放回來的是更早的那一列

    Args:
        state: 現在的
        there: 寫之前 Google 上的每一份分譜
        removed: 要刪掉哪幾份
    """
    return with_names_tried(state, {file_key(part_id): there[part_id]["file_name"] for part_id in removed if there[part_id]["file_name"]})


def with_replaced_names(before: CatalogState, state: CatalogState, was: Rows) -> CatalogState:
    """同一個檔，登記的檔名換成別處寫的了（人選了照 Google 的）：這台電腦在 Drive 上取過、還沒寫進試算表的那一個記著，之後看到 Drive 上叫它時
    才認得出是泠靈取的，照樣跟著改。從 Google 收進來的由 with_known_names 記

    Args:
        before: 之前的內容
        state: 現在的
        was: 之前上次同步時的樣子
    """
    old_parts, parts, there = before.rows[SHEET_PARTS], state.rows[SHEET_PARTS], was[SHEET_PARTS]
    found = {} if old_parts is parts else {
        file_key(part_id): old["file_name"] for part_id, old in old_parts.items()
        if (part := parts.get(part_id)) is not None and part is not old and part["drive_file_id"] == old["drive_file_id"] != ""
        and part["file_name"] != old["file_name"] not in ("", there.get(part_id, {}).get("file_name", ""))
    }
    return with_names_tried(state, found) if found else state


def without_moved_home(before: CatalogState, state: CatalogState) -> CatalogState:
    """版本換成別的資料夾了（人在頁上貼了另一個、原本的不見了）：記著的樂章的子資料夾在原本那個裡面，不再算數"""
    old, now = before.rows[SHEET_EDITIONS], state.rows[SHEET_EDITIONS]
    if old is now:
        return state
    for edition_id, edition in now.items():
        was = old.get(edition_id)
        if not edition[COLUMN] or was is None or was is edition or was[COLUMN] != edition[COLUMN]:
            continue
        if was["drive_folder_id"] not in ("", edition["drive_folder_id"]):
            state = without_movement_folders(state, edition_id, movement_folders(edition))
    return state


def with_taken_folders(before: CatalogState, state: CatalogState) -> CatalogState:
    """跟 Google 上的合好之後，這台原本認成另一個樂章的子資料夾其實是這個樂章的：這台可能照那個樂章改過它的名稱，要看一下

    Args:
        before: 合之前的
        state: 合好的
    """
    old_editions, editions = before.rows[SHEET_EDITIONS], state.rows[SHEET_EDITIONS]
    if old_editions is editions:
        return state
    tried: Dict[NameKey, Set[str]] = {}
    for edition_id, edition in editions.items():
        old = old_editions.get(edition_id)
        if old is None or old is edition or not old[COLUMN] or old[COLUMN] == edition[COLUMN]:
            continue
        owners = {each.folder_id: movement_id for movement_id, each in movement_folders(old).items() if each.folder_id}
        for movement_id, each in movement_folders(edition).items():
            if owners.get(each.folder_id, movement_id) != movement_id:
                key = movement_key(edition_id, movement_id)
                tried[key] = {*state.renaming.get(key, ()), *ours(before, movement_key(edition_id, owners[each.folder_id]))}
    return replace(state, renaming={**state.renaming, **{key: sorted(names) for key, names in tried.items()}}) if tried else state


def _registered(part: Optional[Row]) -> Tuple[str, str]:
    """分譜登記的檔與檔名"""
    return ("", "") if part is None else (part["drive_file_id"], part["file_name"])


def _has_folder(rows: Rows, key: NameKey) -> bool:
    """這個資料夾在的版本已經有 Drive 資料夾"""
    editions = rows[SHEET_EDITIONS]
    if key.kind is Kind.PIECE:
        return any(row["drive_folder_id"] for row in editions.values() if row["piece_id"] == key.row_id)
    return bool(editions.get(key.row_id, {}).get("drive_folder_id"))


def folder_names(names: Mapping[NameKey, str]) -> Dict[NameKey, str]:
    """建一個版本的資料夾時一起取名的：曲目資料夾與每個版本的子資料夾"""
    return {key: name for key, name in names.items() if key.kind in (Kind.PIECE, Kind.EDITION)}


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
    state: CatalogState, task: RenameTask, seen: Mapping[NameKey, Optional[str]], files: Mapping[str, NameKey],
) -> CatalogState:
    """看過、改好了：這幾個對好了

    Args:
        state: 現在的內容
        task: 看的是哪一首、該叫什麼
        seen: 看過的每一個現在叫什麼；已經不在 Drive 上的是 None。人自己取的名稱留著，該叫什麼又變了才再看
        files: 看的是哪個 Drive 檔 → 哪一份（files_of）；這段時間換成登記別的檔的不算
    """
    named, parts, wanted = dict(state.named), dict(state.rows[SHEET_PARTS]), dict(task.names)
    looked_at, again = {key: file_id for file_id, key in files.items()}, set()
    for key, name in seen.items():
        if key.kind is Kind.PLACE:
            if key.row_id in parts and parts[key.row_id]["movement_id"] != wanted[key]:
                again.add(key)  # 搬的時候又換了樂章
            continue
        if key.kind is Kind.SETTLE:
            continue
        named[key] = wanted[key]
        if key.kind is Kind.FILE and name == wanted[key]:
            del named[key]
            if parts.get(key.row_id, {}).get("drive_file_id") == looked_at[key]:
                parts[key.row_id] = {**parts[key.row_id], "file_name": name}
    return replace(
        state, rows={**state.rows, SHEET_PARTS: parts}, named=named,
        renaming={key: tried for key, tried in state.renaming.items() if key not in seen or key in again},
    )


def given_names(before: CatalogState, after: CatalogState) -> Dict[str, str]:
    """這次在 Drive 上取的檔名：傳上去的、看過改好的；以 file_key 認。登記的檔名本來就是那一個的也算：剛從別台收進來，這台才改 Drive 上的"""
    old_parts, parts = before.rows[SHEET_PARTS], after.rows[SHEET_PARTS]
    if old_parts is parts:
        return {}
    looked_at = {key.row_id for key in map(NameKey, before.renaming.keys() - after.renaming.keys()) if key.kind is Kind.FILE}
    return {
        file_key(part_id): part["file_name"] for part_id, part in parts.items()
        if part is not (old := old_parts.get(part_id)) and part["file_name"]
        and (old is None or old["file_name"] != part["file_name"] or part_id in looked_at)
    }


def files_of(state: CatalogState, task: RenameTask) -> Dict[str, NameKey]:
    """要改檔名的分譜登記在哪個 Drive 檔 → 它的鍵"""
    parts, keys = state.rows[SHEET_PARTS], {key for key, _name in task.names}
    return {
        parts[part_id]["drive_file_id"]: file_key(part_id) for part_id in task.part_ids
        if part_id in parts and file_key(part_id) in keys
    }
