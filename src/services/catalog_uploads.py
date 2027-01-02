# -*- coding: utf-8 -*-
"""
把這台電腦放的譜傳到 Drive（ADR 0009）：建好資料夾，一次傳幾份，傳好的登記進分譜

每一份先跟 Drive 要好檔案 ID、記在這台電腦，才開始傳：回應沒收到、關掉或當掉之後，以同一個 ID 再傳一次，Drive 會說已經有了，不會多出
一份。登記過的檔換內容是同一個檔的新版本，連結不變；換之前先看 Drive 上是不是還是原本的，別處也換過的不蓋掉。檔或資料夾在垃圾桶裡的先拿
回來，拿不回來的另外傳一個。人自己的檔（services/library_files.py）與別的分譜也登記的檔不換內容，也是另外傳一個，連結會變。

這台電腦上的檔壞了（跟記著的內容不同、讀不到）再傳也沒有用，直接列出來；要的內容從來不在這台電腦上、Google 上也沒有的（別台放的，還沒傳就換掉，
這台又復原）只把內容寫進試算表，由有的那一台傳；其他沒做成的由 services/score_queue.py 再試。要記下什麼
在 core/catalog_unsent_scores.py，經 UploadKeeper 的 change 一次寫下。只有 services/catalog_core.py 使用。

使用範例：
    uploads = ScoreUploads(store, link, core, jobs.now, changed)
    link.join(uploads)
    uploads.want(wanted_uploads(state, base))
"""
from datetime import datetime
from functools import partial
from typing import Callable, Dict, FrozenSet, Hashable, Iterable, List, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_EDITIONS
from core.catalog_drive_bin import own_folders, with_emptied, with_own_change, with_taken_out
from core.catalog_drive_names import piece_names
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import DriveFile
from core.catalog_renames import folder_names, ours, with_names_tried, with_new_folders
from core.catalog_scores import ScorePlace
from core.catalog_state import CatalogState
from core.catalog_status import LackingScore, Why
from core.catalog_strange_files import files_with, is_strange, with_question
from core.catalog_unsent_scores import (
    Putting, ScoreUpload, folder_keys, putting, with_attempt, with_folder, with_ids, with_only_content, with_uploaded, without_file,
    without_folder,
)
from core.drive_name_keys import file_key
from core.locale import phrase
from core.movement_folder_steps import with_old_folder
from services.catalog_folder_service import EditionFolderIds
from services.catalog_service import CatalogService
from services.catalog_trash import fetched_content
from services.google_link import GoogleLink, Turn
from services.jobs import Lane
from services.library_files import LibraryFiles, edition_folders
from services.local_catalog import LocalCatalog
from services.movement_folders import UploadKeeper, is_old_folder, placed_folder, tell_apart
from services.score_queue import Refused, ScoreQueue

_WHY = {
    CatalogErrorKind.NOT_FOUND: Why.NO_FOLDER, CatalogErrorKind.NO_PERMISSION: Why.NO_PERMISSION,
    CatalogErrorKind.NO_SPACE: Why.NO_SPACE,
}
# 換內容時最多看幾次：在垃圾桶裡的拿回來、內容從 Drive 拿好之後都要再看一次
_LOOKS = 5
# 「樂譜」要用的 ID 在 CatalogState.folders 的鍵；版本的是 core/catalog_unsent_scores.py 的 folder_keys
_SCORES = "scores"


class _FolderGone(Exception):
    """要放進去的資料夾被人刪掉了，或在垃圾桶裡"""


class ScoreUploads:
    """一個譜庫的上傳；每個方法都可以在任何執行緒呼叫"""

    def __init__(
        self, store: LocalCatalog, link: GoogleLink, keeper: UploadKeeper, now: Callable[[], datetime], changed: Callable[[], None],
        is_from_here: Callable[[str], bool],
    ):
        """
        Args:
            store: 這個譜庫在這台電腦上的資料夾
            link: 跟 Google 之間的連線；另外呼叫它的 join 加進去
            keeper: 記著要傳什麼、收下結果的
            now: 現在幾點，帶時區
            changed: 狀態變了
            is_from_here: 這份內容（MD5）是在這台電腦上放的，不見了也不是在等別台傳上來
        """
        self._store, self._link, self._keeper, self._clock, self._changed = store, link, keeper, now, changed
        self._is_from_here = is_from_here
        self._lock = link.lock
        self._wanted: Sequence[ScoreUpload] = ()
        self._queue = ScoreQueue(link, phrase("catalog.action.upload"), _WHY, self._ready, self._upload, self._did_one)
        self._is_preparing = False
        self._scores = ""                    # 「樂譜」，這一輪看過了才有
        self._folders: Set[str] = set()      # 這一輪看過、放得進去的資料夾：版本的，與樂章的子資料夾
        self._library = LibraryFiles()
        self._overtaken: Dict[Hashable, Tuple[str, ...]] = {}  # 別處也換過、不蓋掉的，那時認得哪些內容；人選好了就不一樣
        self._leaving: Set[str] = set()      # 登記的檔不能動、正要另外傳一個的分譜
        self._relinked: List[ScorePlace] = []  # 另外傳好了、連結換了的，還沒跟人說

    @property
    def not_sent(self) -> Tuple[LackingScore, ...]:
        """傳不上去的"""
        return tuple(each for each in self._failed() if each.why is not Why.NOT_ARRIVED)

    @property
    def not_arrived(self) -> Tuple[LackingScore, ...]:
        """要登記的內容不在這台電腦，Google 上也沒有：復原成別台放的、那一台還沒傳就被換掉的。等有的那一台傳上來"""
        return tuple(each for each in self._failed() if each.why is Why.NOT_ARRIVED)

    def _failed(self) -> List[LackingScore]:
        """這一輪沒做成、列出來的每一份"""
        with self._lock:
            return [LackingScore(each.place, self._queue.failed[each.key]) for each in self._wanted if each.key in self._queue.failed]

    @property
    def running_files(self) -> Set[str]:
        """正在傳的是哪幾個 Drive 檔"""
        return {each.file_id for each in self._queue.running}

    def take_relinked(self) -> Tuple[ScorePlace, ...]:
        """換了譜、原本登記的檔不能動（人自己的，或別的分譜也在用），所以另外傳了一個的：連結換了，跟人說一聲；拿過就不再給"""
        with self._lock:
            found, self._relinked = tuple(self._relinked), []
        return found

    # --- 開始、接著做（services/google_link.py 的 Member）---

    def begin(self) -> None:
        """新的一輪：傳不上去的再試；拿著 lock 時呼叫"""
        self._queue.begin()
        self._is_preparing, self._scores = False, ""
        self._folders = set()
        self._library = LibraryFiles()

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

    def _did_one(self) -> None:
        """傳完一份，不管成不成：放不進去的資料夾要再準備一次"""
        self.go_on()
        self._changed()

    def want(self, uploads: Sequence[ScoreUpload]) -> None:
        """換成現在還沒傳的全部；內容改了就呼叫，先後要跟改的先後一樣。壞掉的檔換成同一份好的、別處也換過的由人選好了，就可以傳了"""
        with self._lock:
            self._wanted = tuple(uploads)
            failed = self._queue.failed
            for each in self._wanted:
                why = failed.get(each.key)
                is_mended = why in (Why.BROKEN, Why.NOT_ARRIVED) and self._store.read_score(each.md5) is not None
                if is_mended or why is Why.CHANGED and self._overtaken.get(each.key) != each.replaces:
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
        wanted = upload.subfolder_id if upload.movement_id else upload.folder_id
        return wanted if {wanted, upload.folder_id} <= self._folders else ""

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
        """新的要放進去的版本資料夾還在不在：在垃圾桶裡的拿回來，不然放進去的 30 天後跟著清掉；拿不回來的、被人搬出譜庫的不再記著，另外建

        Returns:
            看過之後 todo 的每一份現在的樣子
        """
        folders = {each.folder_id: each.edition_id for each in todo if not each.is_registered and each.folder_id}
        for folder_id, edition_id in folders.items():
            if folder_id in self._folders:
                continue
            if self._revive(turn, service, folder_id) is None:
                self._keeper.change(partial(without_folder, edition_id=edition_id, folder_id=folder_id), turn)
            else:
                self._keep_folder(turn, folder_id)
        return self._now(todo)

    def _keep_folder(self, turn: Turn, folder_id: str) -> None:
        """記下這個資料夾放得進去"""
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
        ids = iter(service.drive_ids(len(files) + len(folders)))
        reserved = {"files": dict(zip(files, ids)), "folders": dict(zip(folders, ids))}
        self._keeper.change(partial(with_ids, **reserved), turn)

    def _make_edition_folder(self, turn: Turn, service: CatalogService, edition_id: str) -> None:
        """建一個版本的資料夾並記下，連同叫什麼；上一次其實建好了時取那一個"""
        state = self._keeper.state
        if state.rows[SHEET_EDITIONS].get(edition_id, {"drive_folder_id": "gone"})["drive_folder_id"]:
            return  # 已經不在譜庫，或別台電腦建好了
        self._scores = self._scores or service.scores_home(state.folders[_SCORES])
        self._library = LibraryFiles(self._scores)  # 「樂譜」可能剛剛才建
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
        """樂章的子資料夾：記著的那一個，沒有就建（services/movement_folders.py）"""
        wanted = [
            each for each in self._now(todo)  # 版本的資料夾剛建好，要看新的
            if not each.is_registered and each.movement_id and each.folder_id and not self._folder_of(each)
        ]
        tell_apart(turn, service, self._keeper, dict.fromkeys(each.edition_id for each in wanted))
        for edition_id, movement_id in dict.fromkeys((each.edition_id, each.movement_id) for each in wanted):
            folder_id = placed_folder(turn, service, self._keeper, self._library, edition_id, movement_id)
            self._note_taken_out(turn)
            if folder_id:
                self._keep_folder(turn, folder_id)
            else:  # 版本的資料夾這時不能放了：再看一次
                self._forget_folders(each.folder_id for each in wanted if each.edition_id == edition_id)

    # --- 傳 ---

    def _upload(self, turn: Turn, upload: ScoreUpload) -> None:
        """傳一份，登記在分譜上"""
        with self._lock:
            folder_id = self._folder_of(upload)
        try:
            file = self._put(turn, upload, folder_id)
        except _FolderGone as error:
            self._forget_folders((upload.folder_id, folder_id))
            raise Refused(Why.NO_FOLDER) from error
        if file is not None:
            self._keeper.change(partial(with_uploaded, upload=upload, file=file), turn)
            with self._lock:
                if turn.is_current and upload.place.part_id in self._leaving:
                    self._leaving.discard(upload.place.part_id)
                    self._relinked.append(upload.place)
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
        """要傳的內容；這台電腦上沒有而那個檔的舊版本裡有的（別台換的，還沒抄下來就又換掉、又改回去），從 Drive 拿回來放好。在不再登記的檔裡
        的也是：人在 Drive 上連換兩次，選了第一次的

        Raises:
            Refused: 這台電腦上的檔讀不到或壞了，或從來不在這台電腦上，Drive 上也沒有
        """
        here = content = self._store.read_score(upload.md5)
        if content is None and upload.is_registered:
            content = service.old_content(upload.file_id, upload.md5)
        if content is None and upload.md5 not in self._store.here:
            files = files_with(self._keeper.state, upload.md5)
            content = next(filter(None, (fetched_content(service, file_id, upload.md5) for file_id in files)), None)
        if here is None and content is not None:
            self._store.put(upload.md5, content)
        if content is None:
            is_own = upload.md5 in self._store.here or self._is_from_here(upload.md5)
            raise Refused(Why.BROKEN if is_own else Why.NOT_ARRIVED)
        return content

    def _content_or_release(self, turn: Turn, service: CatalogService, upload: ScoreUpload) -> bytes:
        """要換上去的內容；哪裡都拿不到時（Why.NOT_ARRIVED）登記的檔不再登記、丟掉：試算表只寫要的是哪個內容，有的那一台看到就會傳上來

        Raises:
            Refused: 同 _content
        """
        try:
            return self._content(service, upload)
        except Refused as error:
            if error.why is Why.NOT_ARRIVED:
                self._keeper.change(lambda now: with_own_change(now, with_only_content(now, upload)), turn)
            raise

    def _replace(self, turn: Turn, service: CatalogService, upload: ScoreUpload) -> Optional[DriveFile]:
        """換掉登記過的檔的內容；怎麼放由 core/catalog_unsent_scores.py 的 putting 決定，人自己的檔不動、另外傳一個"""
        content = self._store.read_score(upload.md5)
        for _attempt in range(_LOOKS):
            way, file = service.in_one_go(partial(self._replace_now, turn, service, upload, content))
            if way is Putting.REPLACE:
                content = self._content_or_release(turn, service, upload)
            elif way is Putting.TAKE_OUT:
                file = self._revive(turn, service, upload.file_id)
                way = Putting.TAKE_OUT if file is not None else Putting.NEW_FILE
            if way not in (Putting.REPLACE, Putting.TAKE_OUT):
                break
        else:
            raise Refused(Why.NO_ANSWER)  # 一直有人在動它
        if way is Putting.CHANGED:
            with self._lock:
                self._overtaken[upload.key] = upload.replaces
            raise Refused(Why.CHANGED)
        if way is Putting.NEW_FILE:
            if file is not None:
                with self._lock:
                    self._leaving.add(upload.place.part_id)
            self._keeper.change(partial(without_file, upload=upload), turn)
            return None
        return file

    def _replace_now(
        self, turn: Turn, service: CatalogService, upload: ScoreUpload, content: Optional[bytes],
    ) -> Tuple[Putting, Optional[DriveFile]]:
        """看登記的檔現在怎樣，該換內容、內容也在手上時馬上換

        Returns:
            （還要做什麼，檔現在的樣子）；換好了是 DONE，還要先拿到內容的是 REPLACE，要先從垃圾桶拿回來的是 TAKE_OUT
        """
        file = self._library.file(service, upload.file_id)
        way = putting(upload, file)
        if way in (Putting.TAKE_OUT, Putting.REPLACE) and not self._library.holds(service, file, self._editions()):
            return Putting.NEW_FILE, file
        if way is not Putting.REPLACE or content is None:
            return way, file
        self._keeper.change(partial(with_attempt, upload=upload), turn)
        return Putting.DONE, service.update_file(file, content, file.name, next(iter(file.parents), ""))

    def _revive(self, turn: Turn, service: CatalogService, file_id: str) -> Optional[DriveFile]:
        """譜庫的一個檔或資料夾，在垃圾桶裡的先拿回來（LibraryFiles.revive），記下"""
        try:
            return self._library.revive(service, file_id, self._editions())
        finally:
            self._note_taken_out(turn)

    def _note_taken_out(self, turn: Turn) -> None:
        """剛從垃圾桶拿回來的記下：別台可能刪掉了那一首、那一份，這台還不知道，之後沒有人要了由這台再丟"""
        files = self._library.taken_out()
        if files:
            self._keeper.change(partial(with_taken_out, files=files, at=self._clock().isoformat(timespec="seconds")), turn)

    def _editions(self) -> FrozenSet[str]:
        """版本登記的資料夾"""
        return edition_folders(self._keeper.state.rows)

    def _add(self, turn: Turn, service: CatalogService, upload: ScoreUpload, folder_id: str) -> Optional[DriveFile]:
        """傳一個新的檔；同一個 ID 上次已經傳了的，放對地方、換成現在的內容（_settle）"""
        try:
            content = self._content(service, upload)
        except Refused:
            file = self._revive(turn, service, upload.file_id) or service.drive_file(upload.file_id)
            if file is None or file.trashed or file.md5 != upload.md5:
                raise
            return file  # 刪掉又放回來的，內容不在這台電腦上，可是檔還在 Drive

        def put(folder: DriveFile) -> Optional[DriveFile]:
            """資料夾還放得進去就傳"""
            return None if folder.trashed else service.upload_file(upload.file_id, upload.name, folder.id, content)
        try:
            file = self._library.act(service, folder_id, self._editions(), put)
            if file is None:
                raise _FolderGone()
            is_placed = not file.trashed and file.parents == (folder_id,) and file.name == upload.name and file.md5 == upload.md5
            return file if is_placed else self._settle(turn, service, upload, folder_id, content)
        except CatalogError as error:
            if error.kind is not CatalogErrorKind.NOT_FOUND:
                raise
            raise _FolderGone() from error

    def _settle(
        self, turn: Turn, service: CatalogService, upload: ScoreUpload, folder_id: str, content: bytes,
    ) -> Optional[DriveFile]:
        """要傳的那個 ID 已經有檔了：放對地方、換成現在的內容。那是刪掉的譜原本登記的、人自己的檔時不動它：內容一樣就登記回去，不一樣的
        回傳 None，之後另外傳一個。裡面是沒看過的內容的（人剛換掉、別台又換過），先問人要哪一份"""
        file = self._revive(turn, service, upload.file_id)
        if file is None:
            file = service.drive_file(upload.file_id)
            if file is not None and not file.trashed and file.md5 == upload.md5:
                return file
            self._keeper.change(partial(without_file, upload=upload), turn)
            return None
        self._tell_old_folder(turn, service, upload, file, folder_id)
        before, strange = file.parents, []

        def settle(now: DriveFile) -> DriveFile:
            """還是認得的內容才動"""
            if now.trashed or now.md5 not in (upload.md5, *upload.replaces):
                strange[:] = [now] if not now.trashed and is_strange(self._keeper.state, now) else []
                raise Refused(Why.NO_ANSWER)
            name, home = self._kept_by_people(upload, now, folder_id)
            if home not in now.parents:
                target = self._library.file(service, home)
                if target is None or target.trashed or not self._library.holds(service, target, self._editions()):
                    raise _FolderGone()
            if now.md5 != upload.md5:
                return service.update_file(now, content, name, home)
            return service.place_file(now, name, home)  # 都已經是了時不送請求
        try:
            placed = self._library.act(service, upload.file_id, self._editions(), settle)
        except Refused:  # 不蓋掉，另外傳一個
            self._keeper.change(partial(self._without_strange, upload=upload, strange=strange), turn)
            raise
        if placed is None:
            raise Refused(Why.NO_ANSWER)  # 剛剛才被人搬走：再看一次
        if placed.parents != before:
            self._keeper.change(partial(with_emptied, folder_ids=before), turn)
        return placed

    @staticmethod
    def _without_strange(state: CatalogState, upload: ScoreUpload, strange: Sequence[DriveFile]) -> CatalogState:
        """不接著用那個檔了；裡面是沒看過的內容的（strange），連同問人要哪一份"""
        left = without_file(state, upload)
        return (with_question(left, strange[0], upload.place.part_id) if strange and left is not state else None) or left

    def _tell_old_folder(self, turn: Turn, service: CatalogService, upload: ScoreUpload, file: DriveFile, folder_id: str) -> None:
        """拿掉又放回來的那個檔，在以前的版本建的、沒有記的子資料夾裡：記下它，才不當成人搬去的地方"""
        state, parent = self._keeper.state, next(iter(file.parents), "")
        if not upload.movement_id or not parent or parent in {folder_id, *own_folders(state)}:
            return
        folder = service.drive_file(parent)
        edition_id, movement_id = upload.edition_id, upload.movement_id
        if folder is not None and is_old_folder(state, edition_id, movement_id, folder):
            self._keeper.change(partial(with_old_folder, edition_id=edition_id, movement_id=movement_id, folder_id=parent), turn)

    def _kept_by_people(self, upload: ScoreUpload, file: DriveFile, folder_id: str) -> Tuple[str, str]:
        """Drive 上已經有的那個檔該叫什麼、放在哪裡。登記過、拿掉又放回來的，人這段時間取的名稱、搬去的地方照人的；從來沒有登記過的，是上次
        沒收到回應的，照現在的

        Args:
            upload: 要傳的
            file: 那個檔
            folder_id: 現在該放在哪個資料夾
        """
        state = self._keeper.state
        names = ours(state, file_key(upload.place.part_id)) - {""}
        if not names:
            return upload.name, folder_id
        is_in_ours = bool({folder_id, *own_folders(state)} & set(file.parents))
        return upload.name if file.name in names else file.name, folder_id if is_in_ours else next(iter(file.parents), folder_id)

    def _forget_folders(self, folder_ids: Iterable[str]) -> None:
        """放不進去的資料夾：不再當成在，下次準備時看它還在不在、拿回來或重建"""
        with self._lock:
            self._folders.difference_update(folder_ids)
