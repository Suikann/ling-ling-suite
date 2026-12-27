# -*- coding: utf-8 -*-
"""
樂章在 Drive 上的子資料夾：認出是哪一個，沒有就建（core/movement_folders.py）

傳譜（services/catalog_uploads.py）與改名（services/catalog_renames.py）共用，兩邊同時要同一個時也只建一個：要用的 ID 先記在這台電腦，再以它建；
回應沒收到、關掉再開，以同一個 ID 再建一次時 Drive 回已經存在。建好就登記在版本上，跟著寫進試算表。

使用範例：
    tell_apart(turn, service, keeper, ["e1"])                    # 以前的版本沒有記的，照裡面的譜與名稱認一次
    folder_id = placed_folder(turn, service, keeper, library, "e1", "m1")
"""
from dataclasses import replace
from functools import partial
from typing import Callable, Dict, Iterable, List, Mapping, Protocol, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS
from core.catalog_drive_bin import FOLDER
from core.catalog_drive_names import movement_folder
from core.catalog_models import DriveFile
from core.catalog_renames import ours, plain_folder, with_names_tried, with_new_folders
from core.catalog_state import CatalogState
from core.catalog_unsent_scores import with_ids
from core.drive_name_keys import movement_key
from core.movement_folder_steps import with_movement_folder, with_told_apart
from core.movement_folders import DROPPED, MovementFolder, movement_folders, movements_of, told_apart
from core.movement_names import movement_words
from services.catalog_service import CatalogService
from services.google_link import Turn
from services.library_files import LibraryFiles, edition_folders


class UploadKeeper(Protocol):
    """記著譜庫內容的：譜庫核心"""

    @property
    def state(self) -> CatalogState:
        """這台電腦現在的內容"""

    def change(self, change: Callable[[CatalogState], CatalogState], turn: Turn) -> None:
        """把現在的內容換成 change 交出來的，寫下；turn 已經不算數時什麼都不做，寫不進這台電腦時丟出 OSError"""


def tell_apart(turn: Turn, service: CatalogService, keeper: UploadKeeper, edition_ids: Iterable[str]) -> None:
    """這幾個版本裡，還沒記是哪個資料夾的樂章，照裡面的譜與名稱認出來、記下；都記著的不問 Drive

    Raises:
        CatalogError: 讀不到
    """
    state = keeper.state
    homes, unknown = {}, {}
    for edition_id in edition_ids:
        edition = state.rows[SHEET_EDITIONS].get(edition_id)
        names = _unknown(state, edition_id) if edition is not None and edition["drive_folder_id"] else {}
        if names:
            homes[edition_id], unknown[edition_id] = edition["drive_folder_id"], names
    if not homes:
        return
    listed = service.contents_of(homes.values())
    folders = {edition_id: [each for each in listed[home] if each.is_folder] for edition_id, home in homes.items()}
    inside = service.contents_of((each.id for found in folders.values() for each in found), with_trashed=True)
    for edition_id, names in unknown.items():
        recorded = movement_folders(state.rows[SHEET_EDITIONS][edition_id]).values()
        known = {folder_id for each in recorded for folder_id in (each.folder_id, *each.others)}
        found = told_apart(names, known, _owners(state, edition_id), folders[edition_id], inside)
        if found:
            keeper.change(partial(with_told_apart, edition_id=edition_id, found=found), turn)
        called = {each.id: each.name for each in folders[edition_id]}
        given = {  # 沒有取過、照裡面的譜認出來的：也是泠靈取的名稱，之後才改得了
            movement_key(edition_id, movement_id): called[each.folder_id] for movement_id, each in found.items()
            if movement_words(called[each.folder_id]) not in names[movement_id]
        }
        if given:
            keeper.change(partial(with_names_tried, names=given), turn)


def _owners(state: CatalogState, edition_id: str) -> Dict[str, str]:
    """一個版本登記的 Drive 檔，與這台電腦記得刪掉過的 → 在哪個樂章；不知道的是 DROPPED"""
    parts, thrown = state.rows[SHEET_PARTS], (key for key in state.drive_bin if not key.startswith(FOLDER))
    return {
        **dict.fromkeys(thrown, DROPPED),
        **{
            file_id: parts[part_id]["movement_id"] for part_id, file_id in state.uploads.items()
            if file_id and parts.get(part_id, {}).get("edition_id") == edition_id
        },
        **movements_of(state.rows, edition_id),
    }


def _unknown(state: CatalogState, edition_id: str) -> Dict[str, List[str]]:
    """一個版本裡，還沒記是哪個資料夾的樂章 → 泠靈替它取過的名稱"""
    edition = state.rows[SHEET_EDITIONS][edition_id]
    known, found = movement_folders(edition), {}
    live = [row for row in state.rows[SHEET_MOVEMENTS].values() if row["piece_id"] == edition["piece_id"]]
    movements = state.rows[SHEET_MOVEMENTS]
    for movement_id in dict.fromkeys((*(row["id"] for row in live), *known)):
        if movement_id in known and (known[movement_id].folder_id or movement_id in movements):
            continue  # 記著的，與剛成為樂章、還沒有資料夾的
        found[movement_id] = _names(state, edition_id, movement_id)
    return {movement_id: names for movement_id, names in found.items() if names}


def _names(state: CatalogState, edition_id: str, movement_id: str) -> List[str]:
    """泠靈替一個樂章的子資料夾取過的名稱，連同現在該叫的"""
    key, row = movement_key(edition_id, movement_id), state.rows[SHEET_MOVEMENTS].get(movement_id)
    names = (state.named.get(key, ""), *sorted(ours(state, key)), movement_folder(row) if row is not None else "")
    return list(dict.fromkeys(plain_folder(key, name) for name in names if name))


def is_old_folder(state: CatalogState, edition_id: str, movement_id: str, folder: DriveFile) -> bool:
    """放著這個樂章的譜、沒有記的一個資料夾，是不是以前的版本替它建的：在版本的資料夾裡，名稱是泠靈取過的。例如裡面唯一的一份丟掉了，那時
    認不出來，之後那一份又拿回來。是的話以 with_old_folder 記下"""
    home = state.rows[SHEET_EDITIONS].get(edition_id, {}).get("drive_folder_id")
    return bool(movement_id and home) and home in folder.parents \
        and plain_folder(movement_key(edition_id, ""), folder.name) in _names(state, edition_id, movement_id)


def placed_folder(
    turn: Turn, service: CatalogService, keeper: UploadKeeper, library: LibraryFiles, edition_id: str, movement_id: str,
) -> str:
    """一個樂章的子資料夾，放得進去；在垃圾桶裡的拿回來，沒有、拿不回來、被人搬出譜庫的建一個，記下。版本或樂章已經不在、版本還沒有
    放得進去的資料夾時是空字串

    Raises:
        CatalogError: 建不起來
    """
    edition, known = _registered(keeper.state, edition_id, movement_id)
    if known.folder_id and library.revive(service, known.folder_id, edition_folders(keeper.state.rows)) is not None:
        return known.folder_id
    if known.folder_id:
        keeper.change(partial(_without_folder, edition_id=edition_id, movement_id=movement_id, folder_id=known.folder_id), turn)
    key = movement_key(edition_id, movement_id)
    if key not in keeper.state.folders:
        reserved = service.drive_ids(1)[0]
        keeper.change(partial(_with_reserved, edition_id=edition_id, movement_id=movement_id, folder_id=reserved), turn)
    state = keeper.state
    edition, known = _registered(state, edition_id, movement_id)
    row = state.rows[SHEET_MOVEMENTS].get(movement_id)
    if known.folder_id:
        return known.folder_id  # 另一邊剛建好
    if row is None or not edition.get("drive_folder_id") or key not in state.folders:
        return ""
    name = movement_folder(row)
    keeper.change(partial(with_names_tried, names={key: name}), turn)
    folder = library.act(
        service, edition["drive_folder_id"], edition_folders(state.rows),
        lambda home: None if home.trashed else service.create_folder(name, home.id, state.folders[key]),
    )
    if folder is None:
        return ""
    keeper.change(partial(_with_made, edition_id=edition_id, movement_id=movement_id, folder_id=folder.id), turn)
    if folder.name == name:
        keeper.change(partial(with_new_folders, names={key: name}), turn)
    return _registered(keeper.state, edition_id, movement_id)[1].folder_id or folder.id


def _registered(state: CatalogState, edition_id: str, movement_id: str) -> Tuple[Mapping[str, str], MovementFolder]:
    """版本的那一列，與記著的這個樂章的子資料夾；沒有的是空的"""
    edition: Mapping[str, str] = state.rows[SHEET_EDITIONS].get(edition_id, {})
    return edition, movement_folders(edition).get(movement_id, MovementFolder(""))


def _with_reserved(state: CatalogState, edition_id: str, movement_id: str, folder_id: str) -> CatalogState:
    """記下要建時用的 ID；這段時間另一邊建好了的不必"""
    if _registered(state, edition_id, movement_id)[1].folder_id:
        return state
    return with_ids(state, {}, {movement_key(edition_id, movement_id): folder_id})


def _with_made(state: CatalogState, edition_id: str, movement_id: str, folder_id: str) -> CatalogState:
    """建好了：登記在版本上，要好的 ID 不必再記。這段時間收進了別台建的時照它，這一個裡面的之後搬過去"""
    key = movement_key(edition_id, movement_id)
    state = replace(state, folders={name: value for name, value in state.folders.items() if name != key})
    known = _registered(state, edition_id, movement_id)[1]
    now = known._replace(folder_id=folder_id)
    if known.folder_id not in ("", folder_id):
        now = MovementFolder(known.folder_id, True, tuple({*known.others, folder_id}))
    return with_movement_folder(state, edition_id, movement_id, now)


def _without_folder(state: CatalogState, edition_id: str, movement_id: str, folder_id: str) -> CatalogState:
    """拿不回來了：不再記著；已經換成另一個的不動"""
    known = _registered(state, edition_id, movement_id)[1]
    if known.folder_id != folder_id:
        return state
    return with_movement_folder(state, edition_id, movement_id, known._replace(folder_id=""))
