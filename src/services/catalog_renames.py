# -*- coding: utf-8 -*-
"""
Drive 上的資料夾與檔名跟著譜庫改（ADR 0006）

哪幾首、要叫什麼由 core/catalog_renames.py 說，這裡一首一首做：先看 Drive 上現在叫什麼，泠靈取的名稱才改，人取的留著；整首改成一個
樂章時檔也搬進那個樂章的子資料夾。ID 不變，連結不斷。一首看幾個請求、改幾個名稱就再幾個請求；改到一半停下來的，下次再看一次、改剩下的。只由譜庫核心使用，跟傳譜
同一條線（Lane.SCORES）。

使用範例：
    renames = DriveRenames(link, keeper, busy, changed)
    link.join(renames)
    renames.want(rename_tasks(state, base, names))
"""
from dataclasses import replace
from functools import partial
from typing import Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS
from core.catalog_drive_bin import FOLDER, with_emptied
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import DriveFile
from core.catalog_renames import (
    RenameTask, files_of, is_where_it_was, ours, plain_folder, refused_place, renamed_inside, with_looked, with_names_tried,
)
from core.catalog_state import CatalogState
from core.catalog_status import LackingScore, Why
from core.catalog_unsent_scores import without_folder
from core.drive_name_keys import Kind, NameKey, place_key, settle_key
from core.locale import phrase
from core.movement_folder_steps import with_old_folder, with_settled
from core.movement_folders import movement_folders, movements_of
from services.catalog_service import CatalogService
from services.edition_folders import placed_edition_folder
from services.empty_folders import is_empty
from services.google_link import GoogleLink, Turn
from services.library_files import LibraryFiles, edition_folders
from services.movement_folders import UploadKeeper, is_old_folder, placed_folder, tell_apart
from services.score_queue import ScoreQueue


class DriveRenames:
    """一個譜庫在 Drive 上的名稱；每個方法都可以在任何執行緒呼叫"""

    def __init__(self, link: GoogleLink, keeper: UploadKeeper, busy: Callable[[], Set[str]], changed: Callable[[], None]):
        """
        Args:
            link: 跟 Google 之間的連線；另外呼叫它的 join 加進去
            keeper: 記著該叫什麼、收下結果的
            busy: 正在傳的是哪幾個 Drive 檔：傳完才改名；拿著 link 的 lock 時呼叫
            changed: 狀態變了
        """
        self._link, self._keeper, self._busy = link, keeper, busy
        self._lock = link.lock
        self._wanted: Sequence[RenameTask] = ()
        self._queue = ScoreQueue(link, phrase("catalog.action.rename"), {}, self._ready, self._do, changed)
        self._scores: Optional[str] = None  # 「樂譜」；這一輪還沒看過時為 None
        self._library = LibraryFiles()
        self._put_off: Dict[Tuple[NameKey, str], bool] = {}  # 這一輪不再試的（哪一個，該叫什麼）→ 是不是不讓改；其他是在垃圾桶裡的

    @property
    def not_renamed(self) -> Tuple[LackingScore, ...]:
        """改不了的：Drive 不讓改的一份一個，試過還是不成的一首一個；再試一次就會再改"""
        with self._lock:
            state = self._keeper.state
            places = dict.fromkeys(
                place for each in self._wanted for name in each.names
                if self._put_off.get(name) and (place := refused_place(state, name[0])) is not None
            )
            places.update(dict.fromkeys(each.place for each in self._left() if each.key in self._queue.failed))
            return tuple(LackingScore(place, Why.NOT_RENAMED) for place in places)

    @property
    def waiting(self) -> Set[str]:
        """還會改的是哪幾首；改不了的、要等從垃圾桶拿回來的不算"""
        with self._lock:
            return {each.piece_id for each in self._left() if each.key not in self._queue.failed}

    # --- 開始、接著做（services/google_link.py 的 Member）---

    def begin(self) -> None:
        """新的一輪：改不了的再試；拿著 lock 時呼叫"""
        self._queue.begin()
        self._scores = None
        self._library = LibraryFiles()
        self._put_off.clear()

    def resume(self) -> None:
        """停下來的可以再試了；沒改的還在 _wanted 裡，不必做什麼"""

    def go_on(self) -> None:
        """還有沒改的而且做得了，就排進背景工作"""
        self._queue.go_on()

    def want(self, tasks: Sequence[RenameTask]) -> None:
        """換成現在要改的全部；內容改了就呼叫，先後要跟改的先後一樣"""
        with self._lock:
            self._wanted = tuple(tasks)
        self.go_on()

    def look_again(self) -> None:
        """在垃圾桶裡的可能拿回來了：再看一次"""
        with self._lock:
            self._put_off = {name: is_refused for name, is_refused in self._put_off.items() if is_refused}
        self.go_on()

    def _left(self) -> List[RenameTask]:
        """要改的每一首，去掉這一輪不再試的；拿著 lock 時呼叫"""
        found = [each.without(self._put_off) for each in self._wanted] if self._put_off else self._wanted
        return [each for each in found if each.names]

    def _ready(self) -> List[RenameTask]:
        """做得了的：目錄這一輪讀過了，那一首沒有正在傳的檔，也沒有正在改"""
        if not self._link.can_send or not self._wanted:
            return []
        files, parts = self._busy(), self._keeper.state.rows[SHEET_PARTS]
        pieces = {each.piece_id for each in self._queue.running}
        return [
            each for each in self._left() if each.piece_id not in pieces
            and not any(parts.get(part_id, {}).get("drive_file_id") in files for part_id in each.part_ids)
        ]

    # --- 改一首 ---

    def _do(self, turn: Turn, task: RenameTask) -> None:
        """看一首的資料夾與檔現在叫什麼，泠靈取的改成現在該叫的，換了樂章的搬過去；做到哪裡記到哪裡"""
        wanted = dict(task.names)
        with turn.service() as service:
            tell_apart(turn, service, self._keeper, _with_movements(self._keeper.state, task))
            state = self._keeper.state
            files = files_of(state, task)
            found, beside = self._found(service, state, task, files)
            beside = [(key, each) for key, each in beside if each.name != wanted[key] and each.name in ours(state, key)]
            if beside:  # 先改：都改好了，下面那一個才算對好了
                self._keeper.change(partial(with_names_tried, names={key: wanted[key] for key, _each in beside}), turn)
            for key, each in beside:
                self._rename(turn, service, key, each, wanted[key], {})
            seen: Dict[NameKey, Optional[str]] = {}
            todo = {}
            for key, each in found.items():
                if each is not None and each.trashed:
                    self._put(off=(key, wanted[key]), is_refused=False, turn=turn)
                elif each is not None and each.name != wanted[key] and plain_folder(key, each.name) in ours(state, key):
                    todo[key] = each
                else:
                    seen[key] = each and each.name
            if todo:
                self._keeper.change(partial(with_names_tried, names={key: wanted[key] for key in todo}), turn)
            try:
                for key, each in todo.items():
                    self._rename(turn, service, key, each, wanted[key], seen)
                for edition_id in _to_settle(state, task):
                    self._settle(turn, service, state, task, edition_id, seen)
            finally:
                self._keeper.change(partial(with_looked, task=task, seen=seen, files=files, before=state), turn)
        turn.worked()

    def _put(self, off: Tuple[NameKey, str], is_refused: bool, turn: Turn) -> None:
        """這一輪不再試這一個"""
        with self._lock:
            if turn.is_current:
                self._put_off[off] = is_refused

    def _rename(
        self, turn: Turn, service: CatalogService, key: NameKey, file: DriveFile, name: str, seen: Dict[NameKey, Optional[str]],
    ) -> None:
        """改一個的名稱，記進 seen；人自己的、剛剛才被人改了名稱或刪掉的不改，Drive 不讓改的留著說出來，其他的照改"""
        def rename() -> Optional[DriveFile]:
            """還是剛剛看到的那個名稱就改，回傳改好的樣子"""
            now = self._library.file(service, file.id)
            if now is None or now.trashed or now.name != file.name or not self._library.holds(service, now, self._editions()):
                return now
            service.rename_file(now.id, name)
            return replace(now, name=name)
        try:
            found = service.in_one_go(rename)
        except CatalogError as error:
            if error.kind is CatalogErrorKind.NO_PERMISSION:
                self._put(off=(key, name), is_refused=True, turn=turn)
            elif error.kind is CatalogErrorKind.NOT_FOUND:
                seen[key] = None
            else:
                raise
        else:
            if found is not None and found.trashed:
                self._put(off=(key, name), is_refused=False, turn=turn)
            else:
                seen[key] = found and found.name

    def _editions(self) -> FrozenSet[str]:
        """版本登記的資料夾"""
        return edition_folders(self._keeper.state.rows)

    def _found(
        self, service: CatalogService, state: CatalogState, task: RenameTask, files: Mapping[str, NameKey],
    ) -> Tuple[Dict[NameKey, Optional[DriveFile]], List[Tuple[NameKey, DriveFile]]]:
        """每一個現在在 Drive 上的樣子，在垃圾桶裡的也是，不在了、還沒有的是 None；與一起叫同一個名稱的其他曲目資料夾"""
        rows = state.rows[SHEET_EDITIONS]
        homes = {row["id"]: row["drive_folder_id"] for row in rows.values() if row["piece_id"] == task.piece_id}
        named = [key for key, _name in task.names if key.kind in (Kind.PIECE, Kind.EDITION, Kind.MOVEMENT)]
        parts = state.rows[SHEET_PARTS]
        inside = service.contents_of(dict.fromkeys(homes[edition_id] for edition_id in (
            *(key.row_id for key in named if key.kind is Kind.MOVEMENT), *(parts[key.row_id]["edition_id"] for key in files.values()),
        ) if homes.get(edition_id)))
        listed = {each.id: each for found in inside.values() for each in found}
        found, beside = self._scores_in(service, files, listed), []
        for key in named:
            if key.kind is Kind.PIECE:
                folders = self._piece_folders(service, state, [folder_id for folder_id in homes.values() if folder_id])
                found[key] = folders[0] if folders else None
                beside += [(key, each) for each in folders[1:]]
                continue
            folder_id = homes.get(key.row_id, "")
            if key.kind is Kind.MOVEMENT:
                known = movement_folders(rows[key.row_id]).get(key.movement_id) if key.row_id in rows else None
                folder_id = known.folder_id if known is not None else ""
            found[key] = listed.get(folder_id) or (service.drive_file(folder_id) if folder_id else None)
        return found, beside

    def _settle(
        self, turn: Turn, service: CatalogService, state: CatalogState, task: RenameTask, edition_id: str,
        seen: Dict[NameKey, Optional[str]],
    ) -> None:
        """一個版本裡，換了樂章的、從別首移過來的譜搬到對的資料夾；樂章已經不在了、搬空的子資料夾丟掉。都做好了才不再記著

        只從版本的資料夾、泠靈自己的子資料夾、這台建了卻沒有算數的那一個，與移過來之前那首的資料夾搬出來：人放到別處的檔、人建的資料夾不動。版本的資料夾是人自己的（不在譜庫裡）時都不搬。版本的資料夾在垃圾桶裡時先不做；有一份在垃圾桶裡、
        Drive 不讓搬時，其他的照搬，記號留著，拿回來了、再試一次時接著做。

        Args:
            turn: 哪一輪
            service: 接好的服務
            state: 開始做的時候的內容
            task: 是哪一首的什麼
            edition_id: 哪個版本
            seen: 搬好的記進去
        """
        came = _moved_here(state, task, edition_id)
        if came:
            state = self._with_home(turn, service, state, edition_id)
        edition = state.rows[SHEET_EDITIONS][edition_id]
        home, folders = edition["drive_folder_id"], movement_folders(edition)
        unsettled, places = task.unsettled.get(edition_id, []), movements_of(state.rows, edition_id)
        parts = state.rows[SHEET_PARTS]
        moved_parts = {part_id: parts[part_id] for part_id in task.moves if parts.get(part_id, {}).get("edition_id") == edition_id}
        known = {each.folder_id for each in folders.values()} - {""}
        others = {folder_id for each in folders.values() for folder_id in each.others} - known
        left = others | {key[len(FOLDER):] for key in state.drive_bin if key.startswith(FOLDER)} - known
        inside = service.contents_of([home] if home else []).get(home, [])
        mine = [
            *((settle_key(edition_id, movement_id), "") for movement_id in unsettled),
            *((place_key(part_id), movement_id) for part_id, movement_id in task.moves.items() if part_id in moved_parts),
        ]
        if not inside and home and _is_trashed(service.drive_file(home)):
            for name in mine:
                self._put(off=name, is_refused=False, turn=turn)
            return
        inside_own = service.contents_of(each.id for each in inside if each.is_folder and each.id in known | left)
        gone = {folders[each].folder_id for each in unsettled if each in folders and each not in state.rows[SHEET_MOVEMENTS]}
        old = (gone | left) & inside_own.keys()
        edition_folder = self._library.file(service, home) if home else None
        is_home_ours = edition_folder is not None and self._library.holds(service, edition_folder, self._editions())
        if not is_home_ours:
            inside, inside_own, old, left = [], {}, set(), set()
        moved = {moved_parts[part_id]["drive_file_id"] for part_id in moved_parts}
        targets, is_refused = {"": home}, False

        def put_right(file: DriveFile, folder_id: str) -> None:
            """一份搬到自己的樂章的子資料夾；已經在那裡、樂章不在了的不動"""
            nonlocal is_refused
            movement_id = places[file.id]
            if movement_id not in targets:
                targets[movement_id] = placed_folder(turn, service, self._keeper, self._library, edition_id, movement_id)
            if targets[movement_id] and targets[movement_id] != folder_id:
                is_refused |= not self._moved(service, file, folder_id, targets[movement_id])
        wanted = {file_id for file_id, movement_id in places.items() if file_id in moved or movement_id in unsettled}
        for folder_id, listed in ((home, inside), *inside_own.items()):
            for file in listed:
                if file.id in places and (file.id in moved or places[file.id] in unsettled or folder_id in old):
                    put_right(file, folder_id)
        elsewhere = wanted - {file.id for listed in (inside, *inside_own.values()) for file in listed}
        found = [file for file_id in sorted(elsewhere) if (file := service.drive_file(file_id)) is not None]
        emptied = set()
        for file in found:
            for parent in file.parents if not file.trashed else ():
                # 兩台各替這個版本建了資料夾，這台建的那個沒有算數；或從別首移過來的，還在那首的資料夾裡
                if parent in left or is_home_ours and self._came_from(service, state, came.get(file.id, ""), parent):
                    put_right(file, parent)
                    emptied.add(parent)
        if emptied:  # 空了由 Drive 的垃圾桶那一邊丟，連同裝它的那一層；那首、那個樂章可能刪掉了
            self._keeper.change(partial(with_emptied, folder_ids=emptied), turn)
        if is_refused or any(map(_is_trashed, found)):
            for name in mine:
                self._put(off=name, is_refused=is_refused, turn=turn)
            return
        by_id = {each.id: each for each in inside if each.is_folder}
        kept_before = {
            (places[file.id], parent) for file in found for parent in file.parents
            if parent in by_id and is_old_folder(state, edition_id, places[file.id], by_id[parent])
        }
        if kept_before:  # 記下之後，下一次連裡面的一起搬
            for movement_id, folder_id in sorted(kept_before):
                self._keeper.change(partial(with_old_folder, edition_id=edition_id, movement_id=movement_id, folder_id=folder_id), turn)
            return
        in_use = {folder_id for folder_id in old if not self._is_thrown_away(service, folder_id)}
        kept = [each for each in unsettled if each in folders and {folders[each].folder_id, *folders[each].others} & in_use]
        for movement_id in kept:  # 裡面還有東西：人放的，或別台還沒收好的；繼續記著，下次打開再看
            self._put(off=(settle_key(edition_id, movement_id), ""), is_refused=False, turn=turn)
        done = [each for each in unsettled if each not in kept]
        seen.update((key, "") for key, _name in mine if key.kind is Kind.PLACE or key.movement_id in done)
        self._keeper.change(partial(with_settled, edition_id=edition_id, movement_ids=done, places=places), turn)

    def _with_home(self, turn: Turn, service: CatalogService, state: CatalogState, edition_id: str) -> CatalogState:
        """有譜從別首移過來了，這個版本要有放得進去的資料夾：在垃圾桶裡的拿回來，還沒有、拿不回來、被人搬出譜庫的另外建一個

        Returns:
            現在的內容；版本剛剛不在了時是 state
        """
        folder_id = self._keeper.state.rows[SHEET_EDITIONS].get(edition_id, {}).get("drive_folder_id", "")
        if folder_id and self._library.revive(service, folder_id, self._editions()) is None:
            self._keeper.change(partial(without_folder, edition_id=edition_id, folder_id=folder_id), turn)
            folder_id = ""
        if not folder_id and placed_edition_folder(turn, service, self._keeper, edition_id):
            self._library = LibraryFiles()  # 「樂譜」可能剛剛才建
        now = self._keeper.state
        return now if edition_id in now.rows[SHEET_EDITIONS] else state

    @staticmethod
    def _came_from(service: CatalogService, state: CatalogState, part_id: str, folder_id: str) -> bool:
        """從別首移過來的一份，現在還在那首的這個資料夾裡；不是移過來的 part_id 是空字串"""
        folder = service.drive_file(folder_id) if part_id else None
        if folder is None or is_where_it_was(state, part_id, folder):
            return folder is not None
        home = renamed_inside(state, part_id, folder)
        beside = service.contents_of([home], with_trashed=True)[home] if home else ()
        return bool(home) and not any(each.is_folder and is_where_it_was(state, part_id, each) for each in beside)

    def _moved(self, service: CatalogService, file: DriveFile, before: str, folder_id: str) -> bool:
        """從 before 搬進一個資料夾；Drive 不讓搬時為 False。剛剛才被人刪掉、搬到別處的不必搬"""
        def move(now: DriveFile) -> None:
            """還在原本的地方，要搬去的也還放得進去才搬"""
            if before not in now.parents or now.trashed:
                return
            target = self._library.file(service, folder_id)
            if target is None or target.trashed or not self._library.holds(service, target, self._editions()):
                raise CatalogError(CatalogErrorKind.OTHER, "the movement folder was moved away")  # 這一首再看一次，另外建一個
            service.place_file(now, now.name, folder_id)
        try:
            self._library.act(service, file.id, self._editions(), move)
        except CatalogError as error:
            if error.kind not in (CatalogErrorKind.NO_PERMISSION, CatalogErrorKind.NOT_FOUND):
                raise
            return error.kind is CatalogErrorKind.NOT_FOUND
        return True

    def _is_thrown_away(self, service: CatalogService, folder_id: str) -> bool:
        """沒有人用了的子資料夾：空的丟掉，裡面還有東西就留著，人建的空資料夾也算；回傳是不是不在了，被人搬走的也算"""
        def throw(folder: DriveFile) -> bool:
            """空的就丟"""
            if not folder.trashed and not is_empty(service, self._keeper.state, folder.id):
                return False
            if not folder.trashed:
                service.trash_file(folder.id)
            return True
        return self._library.act(service, folder_id, self._editions(), throw) is not False

    @staticmethod
    def _scores_in(
        service: CatalogService, files: Mapping[str, NameKey], listed: Mapping[str, DriveFile],
    ) -> Dict[NameKey, Optional[DriveFile]]:
        """每一份譜現在的樣子：先看版本資料夾裡的，再看裡面的子資料夾，都不在的（人搬到別處的）一份一份問"""
        listed = dict(listed)
        if files.keys() - listed.keys():
            deeper = service.contents_of([each.id for each in listed.values() if each.is_folder])
            listed.update((each.id, each) for found in deeper.values() for each in found)
        return {key: listed[file_id] if file_id in listed else service.drive_file(file_id) for file_id, key in files.items()}

    def _piece_folders(self, service: CatalogService, state: CatalogState, editions: Sequence[str]) -> List[DriveFile]:
        """曲目資料夾：版本的資料夾所在的那一個；只有一個版本時就是版本的資料夾，沒有收在一起時是每一個（CatalogService.piece_folders）"""
        taken = {row["drive_folder_id"] for row in state.rows[SHEET_EDITIONS].values()} - {""}
        if self._scores is None:
            self._scores = service.known_scores_folder()
        return service.piece_folders(editions, self._scores, taken)


def _is_trashed(file: Optional[DriveFile]) -> bool:
    """在垃圾桶裡，之後可能拿回來"""
    return file is not None and file.trashed


def _moved_here(state: CatalogState, task: RenameTask, edition_id: str) -> Dict[str, str]:
    """從別首移到這個版本的（core/catalog_renames.py 的 with_unsure_places）：檔 → 分譜的編號"""
    parts = state.rows[SHEET_PARTS]
    return {
        parts[part_id]["drive_file_id"]: part_id for part_id in task.moves
        if parts.get(part_id, {}).get("edition_id") == edition_id and state.renaming.get(place_key(part_id))
    }


def _with_movements(state: CatalogState, task: RenameTask) -> Iterable[str]:
    """要看樂章的子資料夾的是哪幾個版本"""
    named = (key.row_id for key, _name in task.names if key.kind is Kind.MOVEMENT)
    return dict.fromkeys((*named, *_to_settle(state, task)))


def _to_settle(state: CatalogState, task: RenameTask) -> List[str]:
    """有譜要搬、有子資料夾要看一下的是哪幾個版本；已經不在的不算"""
    parts = state.rows[SHEET_PARTS]
    found = dict.fromkeys((*(parts[part_id]["edition_id"] for part_id in task.moves if part_id in parts), *task.unsettled))
    return [edition_id for edition_id in found if edition_id in state.rows[SHEET_EDITIONS]]
