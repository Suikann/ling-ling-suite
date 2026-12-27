# -*- coding: utf-8 -*-
"""
把這台電腦放的譜傳到 Drive（ADR 0009）：建好資料夾，一次傳幾份，傳好的登記進分譜

每一份先跟 Drive 要好檔案 ID、記在這台電腦，才開始傳：回應沒收到、關掉或當掉之後，以同一個 ID 再傳一次，Drive 會說已經有了，不會多出
一份。登記過的檔換內容是同一個檔的新版本，連結不變；換之前先看 Drive 上是不是還是原本的，別處也換過的不蓋掉。檔或資料夾在垃圾桶裡的先拿
回來，拿不回來的另外傳一個。

這台電腦上的檔壞了（跟記著的內容不同、讀不到）再傳也沒有用，直接列出來；其他沒做成的由 services/score_queue.py 再試。要記下什麼
在 core/catalog_unsent_scores.py，經 UploadKeeper 的 change 一次寫下。只有 services/catalog_core.py 使用。

使用範例：
    uploads = ScoreUploads(store, link, core, changed)
    link.join(uploads)
    uploads.want(wanted_uploads(state, base))
"""
from functools import partial
from typing import Callable, Dict, List, Optional, Protocol, Sequence, Set, Tuple

from core.catalog_constants import SHEET_EDITIONS
from core.catalog_drive_names import movement_key, piece_names
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import DriveFile
from core.catalog_renames import folder_names, ours, plain_folder, with_names_tried, with_new_folders
from core.catalog_state import CatalogState
from core.catalog_status import LackingScore, Why
from core.catalog_unsent_scores import (
    Putting, ScoreUpload, folder_keys, putting, with_attempt, with_folder, with_ids, with_uploaded, without_file, without_folder,
)
from core.locale import phrase
from services.catalog_folder_service import EditionFolderIds
from services.catalog_service import CatalogService
from services.google_link import GoogleLink, Turn
from services.jobs import Lane
from services.local_catalog import LocalCatalog
from services.score_queue import Refused, ScoreQueue

_WHY = {
    CatalogErrorKind.NOT_FOUND: Why.NO_FOLDER, CatalogErrorKind.NO_PERMISSION: Why.NO_PERMISSION,
    CatalogErrorKind.NO_SPACE: Why.NO_SPACE,
}
# 「樂譜」要用的 ID 在 CatalogState.folders 的鍵；版本的是 core/catalog_unsent_scores.py 的 folder_keys
_SCORES = "scores"


class UploadKeeper(Protocol):
    """記著要傳什麼的：譜庫核心"""

    @property
    def state(self) -> CatalogState:
        """這台電腦現在的內容"""

    def change(self, change: Callable[[CatalogState], CatalogState], turn: Turn) -> None:
        """把現在的內容換成 change 交出來的，寫下；turn 已經不算數時什麼都不做，寫不進這台電腦時丟出 OSError"""


class _FolderGone(Exception):
    """要放進去的資料夾被人刪掉了，或在垃圾桶裡"""


class ScoreUploads:
    """一個譜庫的上傳；每個方法都可以在任何執行緒呼叫"""

    def __init__(
        self, store: LocalCatalog, link: GoogleLink, keeper: UploadKeeper, changed: Callable[[], None],
    ):
        """
        Args:
            store: 這個譜庫在這台電腦上的資料夾
            link: 跟 Google 之間的連線；另外呼叫它的 join 加進去
            keeper: 記著要傳什麼、收下結果的
            changed: 狀態變了
        """
        self._store, self._link, self._keeper, self._changed = store, link, keeper, changed
        self._lock = link.lock
        self._wanted: Sequence[ScoreUpload] = ()
        self._queue = ScoreQueue(link, phrase("catalog.action.upload"), _WHY, self._ready, self._upload, changed)
        self._is_preparing = False
        self._scores = ""                                      # 「樂譜」，這一輪看過了才有
        self._folders: Set[str] = set()                        # 這一輪看過、放得進去的版本資料夾
        self._subfolders: Dict[Tuple[str, str], str] = {}      # （版本的資料夾，樂章的子資料夾叫什麼）→ ID
        self._subfolder_ids: Dict[Tuple[str, str], str] = {}   # 同上，要建時用的 ID

    @property
    def not_sent(self) -> Tuple[LackingScore, ...]:
        """傳不上去的"""
        with self._lock:
            return tuple(
                LackingScore(each.place, self._queue.failed[each.key]) for each in self._wanted if each.key in self._queue.failed
            )

    @property
    def running_files(self) -> Set[str]:
        """正在傳的是哪幾個 Drive 檔"""
        return {each.file_id for each in self._queue.running}

    # --- 開始、接著做（services/google_link.py 的 Member）---

    def begin(self) -> None:
        """新的一輪：傳不上去的再試；拿著 lock 時呼叫"""
        self._queue.begin()
        self._is_preparing, self._scores = False, ""
        self._folders, self._subfolders = set(), {}

    def resume(self) -> None:
        """停下來的可以再試了；沒傳的還在 _wanted 裡，不必做什麼"""

    def go_on(self) -> None:
        """還有沒傳的而且做得了，就排進背景工作：缺 ID 或資料夾的先準備，準備好的一次傳幾份"""
        with self._lock:
            waiting = self._waiting()
            if not self._is_preparing and any(not self._is_ready(each) for each in waiting):
                self._is_preparing = True
                self._link.run(Lane.SCORES, self._prepare)
        self._queue.go_on()

    def want(self, uploads: Sequence[ScoreUpload]) -> None:
        """換成現在還沒傳的全部；內容改了就呼叫，先後要跟改的先後一樣。壞掉的檔換成同一份好的，就可以傳了"""
        with self._lock:
            self._wanted = tuple(uploads)
            failed = self._queue.failed
            for each in self._wanted:
                if failed.get(each.key) is Why.BROKEN and self._store.read_score(each.md5) is not None:
                    del failed[each.key]
        self.go_on()

    def _waiting(self) -> List[ScoreUpload]:
        """還沒傳、不是傳不上去的，現在也送得了的；同一列還在傳前一個內容的等它傳完。拿著 lock 時呼叫"""
        if not self._link.can_send:
            return []
        busy = {each.place.part_id for each in self._queue.running}
        return [each for each in self._queue.left(self._wanted) if each.place.part_id not in busy]

    def _ready(self) -> List[ScoreUpload]:
        """其中可以傳了的"""
        return [each for each in self._waiting() if self._is_ready(each)]

    def _is_ready(self, upload: ScoreUpload) -> bool:
        """可以傳了：要好 ID，資料夾也在"""
        return bool(upload.file_id) and (upload.is_registered or bool(self._folder_of(upload)))

    def _folder_of(self, upload: ScoreUpload) -> str:
        """要放進哪個資料夾；還沒建好、還沒看過在不在時是空字串"""
        if upload.folder_id not in self._folders:
            return ""
        if not upload.movement_folder:
            return upload.folder_id
        return self._subfolders.get((upload.folder_id, upload.movement_folder), "")

    # --- 準備：ID 與資料夾 ---

    def _prepare(self, turn: Turn) -> None:
        """替還不能傳的要好 ID、建好資料夾；做到一半沒做成的，下次從沒做的接著"""
        with self._lock:
            todo = [each for each in self._waiting() if not self._is_ready(each)]
        try:
            with turn.service() as service:
                todo = self._check_folders(turn, service, todo)
                self._reserve(turn, service, todo)
                for edition_id in dict.fromkeys(each.edition_id for each in todo if not each.is_registered and not each.folder_id):
                    self._make_edition_folder(turn, service, edition_id)
                self._make_subfolders(turn, service, todo)
            with self._lock:
                left = {each.key for each in self._waiting() if not self._is_ready(each)}
            for each in todo:
                if each.key in left:  # 沒有出錯卻還不能傳的，試夠了要列出來，不能一直準備下去
                    self._queue.give_up(turn, each.key, Why.NO_ANSWER)
        except Exception as error:
            self._queue.note(turn, error, todo)
        with self._lock:
            if turn.is_current:
                self._is_preparing = False
        self.go_on()
        self._changed()

    def _check_folders(self, turn: Turn, service: CatalogService, todo: Sequence[ScoreUpload]) -> List[ScoreUpload]:
        """新的要放進去的版本資料夾還在不在：在垃圾桶裡的拿回來，不然放進去的 30 天後跟著清掉；拿不回來的不再記著，另外建

        Returns:
            看過之後 todo 的每一份現在的樣子
        """
        folders = {each.folder_id: each.edition_id for each in todo if not each.is_registered and each.folder_id}
        for folder_id, edition_id in folders.items():
            if folder_id in self._folders:
                continue
            if service.revive(folder_id) is None:
                self._keeper.change(partial(without_folder, edition_id=edition_id, folder_id=folder_id), turn)
            else:
                self._keep_folder(turn, folder_id)
        return self._now(todo)

    def _keep_folder(self, turn: Turn, folder_id: str) -> None:
        """記下這個版本資料夾放得進去"""
        with self._lock:
            if turn.is_current:
                self._folders.add(folder_id)

    def _now(self, uploads: Sequence[ScoreUpload]) -> List[ScoreUpload]:
        """這幾份現在的樣子；已經不必傳的不在裡面"""
        keys = {each.key for each in uploads}
        with self._lock:
            return [each for each in self._wanted if each.key in keys]

    def _reserve(self, turn: Turn, service: CatalogService, todo: Sequence[ScoreUpload]) -> None:
        """一次跟 Drive 要好這幾份與它們的資料夾要用的 ID，記在這台電腦"""
        state = self._keeper.state
        files = [each.place.part_id for each in todo if not each.file_id]
        without_folder = [each.edition_id for each in todo if not each.is_registered and not each.folder_id]
        folders = [
            key for key in dict.fromkeys((
                *((_SCORES,) if without_folder else ()),
                *(key for edition_id in without_folder for key in folder_keys(edition_id)),
            )) if key not in state.folders
        ]
        subfolders = [
            each for each in dict.fromkeys((each.edition_id, each.movement_folder) for each in todo if each.movement_folder)
            if each not in self._subfolder_ids
        ]
        ids = iter(service.drive_ids(len(files) + len(folders) + len(subfolders)))
        self._subfolder_ids.update(zip(subfolders, ids))
        reserved = {"files": dict(zip(files, ids)), "folders": dict(zip(folders, ids))}
        self._keeper.change(partial(with_ids, **reserved), turn)

    def _make_edition_folder(self, turn: Turn, service: CatalogService, edition_id: str) -> None:
        """建一個版本的資料夾並記下，連同叫什麼；上一次其實建好了時取那一個"""
        state = self._keeper.state
        if state.rows[SHEET_EDITIONS].get(edition_id, {"drive_folder_id": "gone"})["drive_folder_id"]:
            return  # 已經不在譜庫，或別台電腦建好了
        self._scores = self._scores or service.scores_home(state.folders[_SCORES])
        own, piece = (state.folders[key] for key in folder_keys(edition_id))
        names = folder_names(piece_names(state.rows, state.locale, state.rows[SHEET_EDITIONS][edition_id]["piece_id"]))
        self._keeper.change(partial(with_names_tried, names=names), turn)
        folder_id = service.place_edition(
            self._scores, edition_id, state.tables(), state.locale, EditionFolderIds(piece=piece, edition=own),
        )
        self._keep_folder(turn, folder_id)
        self._keeper.change(
            lambda now: with_new_folders(with_folder(now, edition_id=edition_id, folder_id=folder_id), names), turn,
        )

    def _make_subfolders(self, turn: Turn, service: CatalogService, todo: Sequence[ScoreUpload]) -> None:
        """樂章的子資料夾：已經有同名的，或還叫以前的名稱的就用它"""
        wanted = {
            (each.folder_id, each.movement_folder): each for each in self._now(todo)  # 版本的資料夾剛建好，要看新的
            if not each.is_registered and each.movement_folder and each.folder_id
        }
        missing = {spot: each for spot, each in wanted.items() if spot not in self._subfolders}
        if not missing:
            return
        keys = {spot: movement_key(each.edition_id, each.place.movement_id) for spot, each in missing.items()}
        self._keeper.change(partial(with_names_tried, names={key: spot[1] for spot, key in keys.items()}), turn)
        state, made = self._keeper.state, {}
        for spot, each in missing.items():
            key = keys[spot]
            folder = service.place_subfolder(
                *spot, self._subfolder_ids[(each.edition_id, each.movement_folder)],
                lambda name, key=key: plain_folder(key, name) in ours(state, key),
            )
            with self._lock:
                self._subfolders[spot] = folder.id
            if folder.name == spot[1]:
                made[key] = folder.name
        self._keeper.change(partial(with_new_folders, names=made), turn)

    # --- 傳 ---

    def _upload(self, turn: Turn, upload: ScoreUpload) -> None:
        """傳一份，登記在分譜上"""
        with self._lock:
            folder_id = self._folder_of(upload)
        try:
            file = self._put(turn, upload, folder_id)
        except _FolderGone as error:
            self._forget_folder(upload, folder_id)
            raise Refused(Why.NO_FOLDER) from error
        if file is not None:
            self._keeper.change(partial(with_uploaded, upload=upload, file=file), turn)
        turn.worked()

    def _put(self, turn: Turn, upload: ScoreUpload, folder_id: str) -> Optional[DriveFile]:
        """把內容放到 Drive；上一次其實傳好了的不重傳

        Returns:
            Drive 上的檔；登記的那個不能用了、之後要另外傳一個時為 None

        Raises:
            Refused: 這台電腦上的檔壞了，或別處也換過這份譜
            _FolderGone: 要放進去的資料夾不在了，或在垃圾桶裡
        """
        with turn.service() as service:
            file = self._replace(turn, service, upload) if upload.is_registered else self._add(turn, service, upload, folder_id)
        if file is not None and file.md5 != upload.md5:
            raise Refused(Why.NO_ANSWER)
        return file

    def _content(self, service: CatalogService, upload: ScoreUpload) -> bytes:
        """要傳的內容；這台電腦上沒有而那個檔的舊版本裡有的（別台換的，還沒抄下來就又換掉、又改回去），從 Drive 拿回來放好

        Raises:
            Refused: 這台電腦上的檔不見了、讀不到或壞了，Drive 上也沒有
        """
        content = self._store.read_score(upload.md5)
        if content is None and upload.is_registered:
            content = service.old_content(upload.file_id, upload.md5)
            if content is not None:
                self._store.put(upload.md5, content)
        if content is None:
            raise Refused(Why.BROKEN)
        return content

    def _replace(self, turn: Turn, service: CatalogService, upload: ScoreUpload) -> Optional[DriveFile]:
        """換掉登記過的檔的內容；怎麼放由 core/catalog_unsent_scores.py 的 putting 決定"""
        file = service.drive_file(upload.file_id)
        way = putting(upload, file)
        if way is Putting.TAKE_OUT:
            file = service.revive(upload.file_id)
            way = putting(upload, file)
        if way is Putting.CHANGED:
            raise Refused(Why.CHANGED)
        if way is Putting.NEW_FILE:
            self._keeper.change(partial(without_file, upload=upload), turn)
            return None
        if way is Putting.DONE:
            return file
        content = self._content(service, upload)
        self._keeper.change(partial(with_attempt, upload=upload), turn)
        return service.update_file(file, content, file.name, next(iter(file.parents), ""))

    def _add(self, turn: Turn, service: CatalogService, upload: ScoreUpload, folder_id: str) -> DriveFile:
        """傳一個新的檔；同一個 ID 上次已經傳了的，放對地方、換成現在的內容"""
        try:
            content = self._content(service, upload)
        except Refused:
            file = service.revive(upload.file_id)  # 刪掉又放回來的，內容不在這台電腦上，可是檔還在 Drive
            if file is None or file.md5 != upload.md5:
                raise
            return file
        try:
            file = service.upload_file(upload.file_id, upload.name, folder_id, content)
            if file.trashed:  # 它或資料夾被丟掉了，拿得回來就好；不行就換一個檔、重看資料夾
                file = service.revive(upload.file_id)
            if file is None:
                self._keeper.change(partial(without_file, upload=upload), turn)
                raise _FolderGone()
            if file.md5 not in (upload.md5, *upload.replaces):
                self._keeper.change(partial(without_file, upload=upload), turn)
                raise Refused(Why.NO_ANSWER)  # 放回來的那一列原本的檔，別台又換過了：不蓋掉，另外傳一個
            if file.md5 != upload.md5 or folder_id not in file.parents:
                file = service.update_file(file, content, upload.name, folder_id)
        except CatalogError as error:
            if error.kind is not CatalogErrorKind.NOT_FOUND:
                raise
            raise _FolderGone() from error
        return file

    def _forget_folder(self, upload: ScoreUpload, folder_id: str) -> None:
        """放不進去的資料夾：不再當成在，下次準備時看它還在不在、拿回來或重建"""
        with self._lock:
            self._folders.discard(upload.folder_id)
            self._subfolders = {spot: found for spot, found in self._subfolders.items() if found != folder_id}
            self._subfolder_ids.pop((upload.edition_id, upload.movement_folder), None)
