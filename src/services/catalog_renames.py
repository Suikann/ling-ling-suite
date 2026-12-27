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
from functools import partial
from typing import Callable, Dict, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_PARTS
from core.catalog_drive_names import movement_key, place_key
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import DriveFile
from core.catalog_renames import (
    RenameTask, files_of, ours, plain_folder, with_looked, with_names_tried, with_new_folders,
)
from core.catalog_state import CatalogState
from core.catalog_status import LackingScore, Why
from core.locale import phrase
from services.catalog_service import CatalogService
from services.catalog_uploads import UploadKeeper
from services.google_link import GoogleLink, Turn
from services.score_queue import ScoreQueue


class _Named(NamedTuple):
    """Drive 上的一個檔或資料夾，與它現在叫什麼"""
    id: str
    name: str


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

    @property
    def not_renamed(self) -> Tuple[LackingScore, ...]:
        """試過還是改不了的，一首一個；再試一次就會再改"""
        with self._lock:
            return tuple(LackingScore(each.place, Why.NOT_RENAMED) for each in self._wanted if each.key in self._queue.failed)

    # --- 開始、接著做（services/google_link.py 的 Member）---

    def begin(self) -> None:
        """新的一輪：改不了的再試；拿著 lock 時呼叫"""
        self._queue.begin()
        self._scores = None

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

    def _ready(self) -> List[RenameTask]:
        """做得了的：目錄這一輪讀過了，那一首沒有正在傳的檔，也沒有正在改"""
        if not self._link.can_send or not self._wanted:
            return []
        files, parts = self._busy(), self._keeper.state.rows[SHEET_PARTS]
        pieces = {each.piece_id for each in self._queue.running}
        return [
            each for each in self._wanted if each.piece_id not in pieces
            and not any(parts.get(part_id, {}).get("drive_file_id") in files for part_id in each.part_ids)
        ]

    # --- 改一首 ---

    def _do(self, turn: Turn, task: RenameTask) -> None:
        """看一首的資料夾與檔現在叫什麼，泠靈取的改成現在該叫的；做到哪裡記到哪裡"""
        state, wanted = self._keeper.state, dict(task.names)
        files = files_of(state, task)
        with turn.service() as service:
            found = self._found(service, state, task, files)
            todo = {
                key: each for key, each in found.items()
                if each is not None and each.name != wanted[key] and plain_folder(key, each.name) in ours(state, key)
            }
            seen: Dict[str, Optional[str]] = {key: each and each.name for key, each in found.items() if key not in todo}
            if todo:
                self._keeper.change(partial(with_names_tried, names={key: wanted[key] for key in todo}), turn)
            try:
                for key, each in todo.items():
                    seen[key] = wanted[key] if self._renamed(service, each.id, wanted[key]) else None
                for edition_id, moves in _by_edition(state, task.moves).items():
                    self._move(turn, service, state, edition_id, moves)
                    seen.update((place_key(part_id), None) for part_id in moves)
            finally:
                self._keeper.change(partial(with_looked, wanted=wanted, seen=seen, files=files), turn)
        turn.worked()

    @staticmethod
    def _renamed(service: CatalogService, file_id: str, name: str) -> bool:
        """改名；剛剛才被人刪掉的不改"""
        try:
            service.rename_file(file_id, name)
        except CatalogError as error:
            if error.kind is not CatalogErrorKind.NOT_FOUND:
                raise
            return False
        return True

    def _found(
        self, service: CatalogService, state: CatalogState, task: RenameTask, files: Mapping[str, str],
    ) -> Dict[str, Optional[_Named]]:
        """每一個在 Drive 上現在叫什麼；不在了、在垃圾桶裡、找不到的是 None"""
        editions = {
            row["id"]: row["drive_folder_id"] for row in state.rows[SHEET_EDITIONS].values() if row["piece_id"] == task.piece_id
        }
        found: Dict[str, Optional[_Named]] = {}
        folders = [
            (key, kind, row_id) for key, (kind, row_id) in ((key, key.split("/", 1)) for key, _name in task.names)
            if kind in ("piece", "edition", "movement")
        ]
        in_movements = [(key, *row_id.split("/", 1)) for key, kind, row_id in folders if kind == "movement"]
        parts = state.rows[SHEET_PARTS]
        inside = service.contents_of(dict.fromkeys(editions[edition_id] for edition_id in (
            *(edition_id for _key, edition_id, _movement_id in in_movements),
            *(parts[key.split("/", 1)[1]]["edition_id"] for key in files.values()),
        ) if editions.get(edition_id)))
        for key, edition_id, _movement_id in in_movements:
            found[key] = self._movement(key, dict(task.names)[key], ours(state, key), inside.get(editions.get(edition_id, ""), ()))
        found.update(self._scores_in(service, files, [each for listed in inside.values() for each in listed]))
        for key, kind, row_id in folders:
            if kind == "edition":
                found[key] = _alive(service.drive_file(editions[row_id]) if editions.get(row_id) else None)
            elif kind == "piece":
                found[key] = _alive(self._piece_folder(service, state, [folder_id for folder_id in editions.values() if folder_id]))
        return found

    def _move(
        self, turn: Turn, service: CatalogService, state: CatalogState, edition_id: str, moves: Mapping[str, str],
    ) -> None:
        """一個版本裡換了樂章的譜搬到對的子資料夾；人放到別處的不動，搬空了的樂章子資料夾丟掉

        Args:
            turn: 哪一輪
            service: 接好的服務
            state: 這台電腦的譜庫
            edition_id: 哪個版本
            moves: 分譜 → 子資料夾叫什麼；整首的是空字串
        """
        home = state.rows[SHEET_EDITIONS].get(edition_id, {}).get("drive_folder_id", "")
        inside = service.contents_of([home] if home else []).get(home, [])
        folders = {each.id: each for each in inside if each.is_folder}
        listed = {each.id: each for found in (*service.contents_of(folders).values(), inside) for each in found}
        parts, left = state.rows[SHEET_PARTS], set()
        for part_id, name in moves.items():
            file = listed.get(parts[part_id]["drive_file_id"])
            if file is None:
                continue
            key = movement_key(edition_id, parts[part_id]["movement_id"])
            target = self._subfolder(turn, service, state, home, key, name) if name else home
            service.place_file(file, file.name, target)
            left.update(parent for parent in file.parents if parent in folders and parent != target)
        for folder_id in left:
            if not service.has_contents(folder_id):
                service.trash_file(folder_id)

    def _subfolder(self, turn: Turn, service: CatalogService, state: CatalogState, home: str, key: str, name: str) -> str:
        """樂章的子資料夾；還沒有時建立，記下叫什麼"""
        self._keeper.change(partial(with_names_tried, names={key: name}), turn)
        folder = service.place_subfolder(home, name, "", lambda called: plain_folder(key, called) in ours(state, key))
        if folder.name == name:
            self._keeper.change(partial(with_new_folders, names={key: name}), turn)
        return folder.id

    @staticmethod
    def _movement(key: str, wanted: str, names: Set[str], inside: Sequence[DriveFile]) -> Optional[_Named]:
        """版本資料夾裡，哪一個是這個樂章的：已經叫現在該叫的，或泠靈以前取的"""
        folders = [each for each in inside if each.is_folder]
        for listed in ([wanted], names):
            for each in folders:
                if each.name in listed or plain_folder(key, each.name) in listed:
                    return _Named(each.id, each.name)
        return None

    @staticmethod
    def _scores_in(service: CatalogService, files: Mapping[str, str], inside: Sequence[DriveFile]) -> Dict[str, Optional[_Named]]:
        """每一份譜現在叫什麼：先看版本資料夾，再看裡面的子資料夾，都不在的（人搬到別處的）一份一份問"""
        listed = {each.id: each for each in inside}
        if files.keys() - listed.keys():
            deeper = service.contents_of([each.id for each in inside if each.is_folder])
            listed.update((each.id, each) for found in deeper.values() for each in found)
        return {
            key: _alive(listed[file_id] if file_id in listed else service.drive_file(file_id)) for file_id, key in files.items()
        }

    def _piece_folder(self, service: CatalogService, state: CatalogState, editions: Sequence[str]) -> Optional[DriveFile]:
        """曲目資料夾：版本的資料夾所在的那一個；只有一個版本時就是版本的資料夾"""
        taken = {row["drive_folder_id"] for row in state.rows[SHEET_EDITIONS].values()} - {""}
        if self._scores is None:
            self._scores = service.known_scores_folder()
        return service.piece_folder(editions, self._scores, taken)


def _by_edition(state: CatalogState, moves: Mapping[str, str]) -> Dict[str, Dict[str, str]]:
    """要搬的分譜依版本分開；已經不在的不算"""
    found: Dict[str, Dict[str, str]] = {}
    for part_id, name in moves.items():
        part = state.rows[SHEET_PARTS].get(part_id)
        if part is not None:
            found.setdefault(part["edition_id"], {})[part_id] = name
    return found


def _alive(file: Optional[DriveFile]) -> Optional[_Named]:
    """現在叫什麼；不在了、在垃圾桶裡的是 None"""
    return None if file is None or file.trashed else _Named(file.id, file.name)
