# -*- coding: utf-8 -*-
"""
把這台電腦放的譜傳到 Drive（ADR 0009）：建好資料夾，一次傳幾份，傳好的登記進分譜

每一份先跟 Drive 要好檔案 ID、記在這台電腦，才開始傳：回應沒收到、關掉或當掉之後，以同一個 ID 再傳一次，Drive 會說已經有了，不會多出
一份。登記過的檔換內容是同一個檔的新版本，連結不變；換之前先看 Drive 上是不是還是原本的，別處也換過的不蓋掉。檔或資料夾在垃圾桶裡的先拿
回來，拿不回來的另外傳一個。

這台電腦上的檔壞了（跟記著的內容不同、讀不到）再傳也沒有用，直接列出來；Google 沒有照平常回應的再試幾次。只有
services/catalog_core.py 使用。

使用範例：
    uploads = ScoreUploads(store, link, core, lambda: mirror.is_read, changed)
    link.join(uploads)
    uploads.want(wanted_uploads(state, base))
"""
from typing import Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Set, Tuple

from core.catalog_constants import SHEET_EDITIONS
from core.catalog_errors import CatalogError, CatalogErrorKind, as_catalog_error
from core.catalog_files import Putting, ScoreUpload, folder_keys, putting
from core.catalog_models import DriveFile
from core.catalog_state import CatalogState
from core.catalog_status import LackingScore, Why
from core.locale import phrase
from services.catalog_folder_service import EditionFolderIds
from services.catalog_service import CatalogService
from services.google_link import GoogleLink
from services.jobs import Lane
from services.local_catalog import LocalCatalog

# 一份譜 Google 沒有照平常回應時，一共試幾次
_ATTEMPTS = 3
_WHY = {
    CatalogErrorKind.NOT_FOUND: Why.NO_FOLDER, CatalogErrorKind.NO_PERMISSION: Why.NO_PERMISSION,
    CatalogErrorKind.NO_SPACE: Why.NO_SPACE,
}
# 「樂譜」要用的 ID 在 CatalogState.folders 的鍵；版本的是 core/catalog_files.py 的 folder_keys
_SCORES = "scores"


class UploadKeeper(Protocol):
    """記著要傳什麼、收下結果的：譜庫核心。寫不進這台電腦時丟出 OSError；is_current 說這一輪還算不算數，不算數的不寫"""

    @property
    def state(self) -> CatalogState:
        """這台電腦現在的內容"""

    def reserve(self, files: Mapping[str, str], folders: Mapping[str, str], is_current: Callable[[], bool]) -> None:
        """記下跟 Drive 要好的 ID：分譜 → 檔，與要建的資料夾 → ID"""

    def folder_made(self, edition_id: str, folder_id: str, is_current: Callable[[], bool]) -> None:
        """版本的資料夾建好了"""

    def folder_gone(self, edition_id: str, folder_id: str, is_current: Callable[[], bool]) -> None:
        """版本登記的資料夾被人刪掉了，不再記著它"""

    def let_go(self, upload: ScoreUpload, is_current: Callable[[], bool]) -> None:
        """登記的檔不能用了：拿掉登記，之後當成新的另外傳一個"""

    def putting(self, upload: ScoreUpload, is_current: Callable[[], bool]) -> None:
        """要換掉登記過的檔的內容了：先記下，回應沒收到、又換了一次時才認得出 Drive 上的是自己放的"""

    def uploaded(self, upload: ScoreUpload, file: DriveFile, is_current: Callable[[], bool]) -> None:
        """一份的內容到了 Drive"""


class _NotSent(Exception):
    """這一份傳不了的原因，不是 Google 說的"""

    def __init__(self, why: Why):
        super().__init__(why.value)
        self.why = why


class _FolderGone(Exception):
    """要放進去的資料夾被人刪掉了，或在垃圾桶裡"""


class ScoreUploads:
    """一個譜庫的上傳；每個方法都可以在任何執行緒呼叫"""

    def __init__(
        self, store: LocalCatalog, link: GoogleLink, keeper: UploadKeeper, is_read: Callable[[], bool], changed: Callable[[], None],
    ):
        """
        Args:
            store: 這個譜庫在這台電腦上的資料夾
            link: 跟 Google 之間的連線；另外呼叫它的 join 加進去
            keeper: 記著要傳什麼、收下結果的
            is_read: 譜庫目錄這一輪讀過了沒有；讀過才知道哪幾份已經傳了
            changed: 狀態變了
        """
        self._store, self._link, self._keeper, self._is_read, self._changed = store, link, keeper, is_read, changed
        self._lock = link.lock
        self._wanted: Sequence[ScoreUpload] = ()
        self._failed: Dict[Tuple[str, str], Why] = {}
        self._attempts: Dict[Tuple[str, str], int] = {}
        self._running: Set[str] = set()                        # 這一輪正在傳的分譜
        self._workers, self._is_preparing = 0, False
        self._scores = ""                                      # 「樂譜」，這一輪看過了才有
        self._folders: Set[str] = set()                        # 這一輪看過、放得進去的版本資料夾
        self._subfolders: Dict[Tuple[str, str], str] = {}      # （版本的資料夾，樂章的子資料夾叫什麼）→ ID
        self._subfolder_ids: Dict[Tuple[str, str], str] = {}   # 同上，要建時用的 ID

    @property
    def not_sent(self) -> Tuple[LackingScore, ...]:
        """傳不上去的"""
        with self._lock:
            return tuple(
                LackingScore(each.place, self._failed[each.key]) for each in self._wanted if each.key in self._failed
            )

    # --- 開始、接著做（services/google_link.py 的 Member）---

    def begin(self) -> None:
        """新的一輪：傳不上去的再試；拿著 lock 時呼叫"""
        self._failed.clear()
        self._attempts.clear()
        self._running, self._workers, self._is_preparing, self._scores = set(), 0, False, ""
        self._folders, self._subfolders = set(), {}

    def resume(self) -> None:
        """停下來的可以再試了；沒傳的還在 _wanted 裡，不必做什麼"""

    def go_on(self) -> None:
        """還有沒傳的而且做得了，就排進背景工作：缺 ID 或資料夾的先準備，準備好的一次傳幾份"""
        with self._lock:
            if not (self._link.can_work and self._is_read()):
                return
            waiting = self._waiting()
            ready = sum(self._is_ready(each) for each in waiting)
            if ready < len(waiting) and not self._is_preparing:
                self._is_preparing = True
                self._link.run(Lane.SCORES, self._prepare)
            more = max(min(Lane.SCORES.width - self._workers, ready), 0)
            self._workers += more
            for _worker in range(more):
                self._link.run(Lane.SCORES, self._upload_next)

    def want(self, uploads: Sequence[ScoreUpload]) -> None:
        """換成現在還沒傳的全部；內容改了就呼叫，先後要跟改的先後一樣。壞掉的檔換成同一份好的，就可以傳了"""
        with self._lock:
            self._wanted = tuple(uploads)
            for (part_id, md5), why in list(self._failed.items()):
                if why is Why.BROKEN and self._store.read_score(md5) is not None:
                    del self._failed[(part_id, md5)]
        self.go_on()

    def _waiting(self) -> List[ScoreUpload]:
        """還沒傳、沒有在傳，也不是傳不上去的"""
        return [each for each in self._wanted if each.key not in self._failed and each.place.part_id not in self._running]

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

    def _prepare(self, turn: int) -> None:
        """替還不能傳的要好 ID、建好資料夾；做到一半沒做成的，下次從沒做的接著"""
        with self._lock:
            todo = [each for each in self._waiting() if not self._is_ready(each)]
        try:
            with self._link.service(turn) as service:
                todo = self._check_folders(turn, service, todo)
                self._reserve(turn, service, todo)
                for edition_id in dict.fromkeys(each.edition_id for each in todo if not each.is_registered and not each.folder_id):
                    self._make_edition_folder(turn, service, edition_id)
                self._make_subfolders(turn, service, todo)
            with self._lock:
                left = {each.key for each in self._waiting() if not self._is_ready(each)}
            for each in todo:
                if each.key in left:  # 沒有出錯卻還不能傳的，試夠了要列出來，不能一直準備下去
                    self._give_up(turn, each, Why.NO_ANSWER)
        except Exception as error:
            self._link.note(turn, error, phrase("catalog.action.upload"), todo[0].place if todo else None)
            if not self._link.halts(turn, error):
                for each in todo:
                    self._give_up(turn, each, _why(error))
        with self._lock:
            if self._link.is_current(turn):
                self._is_preparing = False
        self.go_on()
        self._changed()

    def _check_folders(self, turn: int, service: CatalogService, todo: Sequence[ScoreUpload]) -> List[ScoreUpload]:
        """新的要放進去的版本資料夾還在不在：在垃圾桶裡的拿回來，不然放進去的 30 天後跟著清掉；拿不回來的不再記著，另外建

        Returns:
            看過之後 todo 的每一份現在的樣子
        """
        folders = {each.folder_id: each.edition_id for each in todo if not each.is_registered and each.folder_id}
        for folder_id, edition_id in folders.items():
            if folder_id in self._folders:
                continue
            if service.revive(folder_id) is None:
                self._keeper.folder_gone(edition_id, folder_id, lambda: self._link.is_current(turn))
            else:
                self._keep_folder(turn, folder_id)
        return self._now(todo)

    def _keep_folder(self, turn: int, folder_id: str) -> None:
        """記下這個版本資料夾放得進去"""
        with self._lock:
            if self._link.is_current(turn):
                self._folders.add(folder_id)

    def _now(self, uploads: Sequence[ScoreUpload]) -> List[ScoreUpload]:
        """這幾份現在的樣子；已經不必傳的不在裡面"""
        keys = {each.key for each in uploads}
        with self._lock:
            return [each for each in self._wanted if each.key in keys]

    def _reserve(self, turn: int, service: CatalogService, todo: Sequence[ScoreUpload]) -> None:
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
        reserved = dict(zip(files, ids)), dict(zip(folders, ids))
        if any(reserved):
            self._keeper.reserve(*reserved, lambda: self._link.is_current(turn))

    def _make_edition_folder(self, turn: int, service: CatalogService, edition_id: str) -> None:
        """建一個版本的資料夾並記下；上一次其實建好了時取那一個"""
        state = self._keeper.state
        if state.rows[SHEET_EDITIONS].get(edition_id, {"drive_folder_id": "gone"})["drive_folder_id"]:
            return  # 已經不在譜庫，或別台電腦建好了
        self._scores = self._scores or service.scores_home(state.folders[_SCORES])
        own, piece = (state.folders[key] for key in folder_keys(edition_id))
        folder_id = service.place_edition(
            self._scores, edition_id, state.tables(), state.locale, EditionFolderIds(piece=piece, edition=own),
        )
        self._keep_folder(turn, folder_id)
        self._keeper.folder_made(edition_id, folder_id, lambda: self._link.is_current(turn))

    def _make_subfolders(self, turn: int, service: CatalogService, todo: Sequence[ScoreUpload]) -> None:
        """樂章的子資料夾：已經有同名的就用它"""
        for each in self._now(todo):  # 版本的資料夾剛建好，要看新的
            if each.is_registered or not (each.movement_folder and each.folder_id):
                continue
            spot = (each.folder_id, each.movement_folder)
            if spot not in self._subfolders:
                found = service.place_subfolder(*spot, self._subfolder_ids[(each.edition_id, each.movement_folder)])
                with self._lock:
                    self._subfolders[spot] = found

    # --- 傳 ---

    def _next(self) -> Optional[ScoreUpload]:
        """接下來傳哪一份：試過沒成的排在最後；沒有了或做不了時為 None"""
        if not self._link.can_work:
            return None
        ready = [each for each in self._waiting() if self._is_ready(each)]
        return min(ready, key=lambda each: self._attempts.get(each.key, 0), default=None)

    def _upload_next(self, turn: int) -> None:
        """傳一份，傳完再排下一份"""
        with self._lock:
            if not self._link.is_current(turn):
                return
            upload, running = self._next(), self._running
            if upload is None:
                self._workers -= 1
                return
            running.add(upload.place.part_id)
            folder_id = self._folder_of(upload)
        try:
            file = self._put(turn, upload, folder_id)
            if file is not None:
                self._keeper.uploaded(upload, file, lambda: self._link.is_current(turn))
            self._link.worked(turn)
        except _NotSent as error:
            self._give_up(turn, upload, error.why)
        except _FolderGone:
            self._forget_folder(upload, folder_id)
            self._give_up(turn, upload, Why.NO_FOLDER)
        except Exception as error:
            self._link.note(turn, error, phrase("catalog.action.upload"), upload.place)
            if not self._link.halts(turn, error):
                self._give_up(turn, upload, _why(error))
        with self._lock:
            running.discard(upload.place.part_id)
            if self._link.is_current(turn):
                self._workers -= 1
        self.go_on()
        self._changed()

    def _put(self, turn: int, upload: ScoreUpload, folder_id: str) -> Optional[DriveFile]:
        """把內容放到 Drive；上一次其實傳好了的不重傳

        Returns:
            Drive 上的檔；登記的那個不能用了、之後要另外傳一個時為 None

        Raises:
            _NotSent: 這台電腦上的檔壞了，或別處也換過這份譜
            _FolderGone: 要放進去的資料夾不在了，或在垃圾桶裡
        """
        with self._link.service(turn) as service:
            file = self._replace(turn, service, upload) if upload.is_registered else self._add(service, upload, folder_id)
        if file is not None and file.md5 != upload.md5:
            raise _NotSent(Why.NO_ANSWER)
        return file

    def _content(self, upload: ScoreUpload) -> bytes:
        """要傳的內容

        Raises:
            _NotSent: 這台電腦上的檔不見了、讀不到或壞了
        """
        content = self._store.read_score(upload.md5)
        if content is None:
            raise _NotSent(Why.BROKEN)
        return content

    def _replace(self, turn: int, service: CatalogService, upload: ScoreUpload) -> Optional[DriveFile]:
        """換掉登記過的檔的內容；怎麼放由 core/catalog_files.py 的 putting 決定"""
        file = service.drive_file(upload.file_id)
        way = putting(upload, file)
        if way is Putting.TAKE_OUT:
            file = service.revive(upload.file_id)
            way = putting(upload, file)
        if way is Putting.CHANGED:
            raise _NotSent(Why.CHANGED)
        if way is Putting.NEW_FILE:
            self._keeper.let_go(upload, lambda: self._link.is_current(turn))
            return None
        if way is Putting.DONE:
            return file
        content = self._content(upload)
        self._keeper.putting(upload, lambda: self._link.is_current(turn))
        return service.update_file(file, content, file.name, next(iter(file.parents), ""))

    def _add(self, service: CatalogService, upload: ScoreUpload, folder_id: str) -> DriveFile:
        """傳一個新的檔；同一個 ID 上次已經傳了的，放對地方、換成現在的內容"""
        content = self._content(upload)
        try:
            file = service.upload_file(upload.file_id, upload.name, folder_id, content)
            if file.md5 != upload.md5 or folder_id not in file.parents:
                file = service.update_file(file, content, upload.name, folder_id)
        except CatalogError as error:
            if error.kind is not CatalogErrorKind.NOT_FOUND:
                raise
            raise _FolderGone() from error
        if file.trashed:
            raise _FolderGone()
        return file

    def _forget_folder(self, upload: ScoreUpload, folder_id: str) -> None:
        """放不進去的資料夾：不再當成在，下次準備時看它還在不在、拿回來或重建"""
        with self._lock:
            self._folders.discard(upload.folder_id)
            self._subfolders = {spot: found for spot, found in self._subfolders.items() if found != folder_id}
            self._subfolder_ids.pop((upload.edition_id, upload.movement_folder), None)

    def _give_up(self, turn: int, upload: ScoreUpload, why: Why) -> None:
        """這一份沒傳成：Google 沒有照平常回應的、資料夾要重建的排到最後再試，試夠了或再試也沒用的列出來"""
        with self._lock:
            if not self._link.is_current(turn):
                return
            self._attempts[upload.key] = self._attempts.get(upload.key, 0) + 1
            if why not in (Why.NO_ANSWER, Why.NO_FOLDER) or self._attempts[upload.key] >= _ATTEMPTS:
                self._failed[upload.key] = why


def _why(error: Exception) -> Why:
    """Google 說的原因"""
    return _WHY.get(as_catalog_error(error).kind, Why.NO_ANSWER)
