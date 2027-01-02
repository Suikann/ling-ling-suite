# -*- coding: utf-8 -*-
"""
從譜庫刪掉的譜在 Google 雲端硬碟進垃圾桶，拿回來的從垃圾桶拿回來

要丟哪些、要拿回來哪些由 core/catalog_drive_bin.py 說，這裡一個一個做。別的瀏覽器、別台電腦也會動垃圾桶，所以動之前先看它現在
怎樣：要丟的已經不在了就算丟好，裡面換成泠靈沒看過的內容了就不丟、問人（core/catalog_strange_files.py）；要拿回來的已經清掉時，這台電腦有內容就另外傳一個，沒有的那個聲部就是缺譜。

版本的資料夾等裡面的譜都丟了、是空的才丟；人自己放了別的東西就留著。樂章的子資料夾與曲目資料夾裡面的都丟了，也一起丟。人自己的檔與資料夾（services/library_files.py）不丟，也不從垃圾桶拿出來。只由譜庫核心使用，跟傳譜同一條線（Lane.SCORES）。

使用範例：
    trash = DriveTrash(store, link, keeper, jobs.now, busy, changed)
    link.join(trash)
    trash.want(bin_tasks(state, base))
"""
from dataclasses import replace
from datetime import datetime
from functools import partial
from typing import Callable, FrozenSet, List, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_PARTS
from core.catalog_drive_bin import (
    BinTask, folders_in_use, just_removed_folders, with_lost_file, with_seen, with_strange_kept, with_taken_out, with_thrown_away,
)
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import DriveFile
from core.catalog_state import CatalogState
from core.catalog_status import LackingScore, Why
from core.catalog_strange_files import is_strange
from core.file_owners import by_file
from core.locale import phrase
from services.catalog_service import CatalogService, whole_content
from services.empty_folders import is_empty, is_made_here
from services.google_link import GoogleLink, Turn
from services.library_files import LibraryFiles, edition_folders
from services.local_catalog import LocalCatalog
from services.movement_folders import UploadKeeper
from services.score_queue import ScoreQueue

_WHY = {CatalogErrorKind.NO_PERMISSION: Why.NO_PERMISSION}


class _Look:
    """排進去做的一件：同一個檔該丟與該拿回來算兩件"""

    def __init__(self, task: BinTask):
        """
        Args:
            task: 要看的檔或資料夾
        """
        self.task, self.place, self.key = task, task.place, (task.key, task.is_wanted)


class DriveTrash:
    """一個譜庫的垃圾桶；每個方法都可以在任何執行緒呼叫"""

    def __init__(
        self, store: LocalCatalog, link: GoogleLink, keeper: UploadKeeper, now: Callable[[], datetime],
        busy: Callable[[], Set[str]], changed: Callable[[], None],
    ):
        """
        Args:
            store: 這個譜庫在這台電腦上的資料夾
            link: 跟 Google 之間的連線；另外呼叫它的 join 加進去
            keeper: 記著要丟什麼、收下結果的
            now: 現在幾點，帶時區
            busy: 正在傳的是哪幾個 Drive 檔：傳完才能丟；拿著 link 的 lock 時呼叫
            changed: 狀態變了
        """
        self._store, self._link, self._keeper, self._now, self._busy = store, link, keeper, now, busy
        self._lock = link.lock
        self._wanted: Sequence[_Look] = ()
        self._library = LibraryFiles()
        self._queue = ScoreQueue(link, phrase("catalog.action.trash"), _WHY, self._ready, self._do, changed)

    @property
    def not_back(self) -> Tuple[LackingScore, ...]:
        """拿不回來的譜；再試一次就會再看"""
        with self._lock:
            return tuple(
                LackingScore(each.place, self._queue.failed[each.key])
                for each in self._wanted if each.place is not None and each.key in self._queue.failed
            )

    @property
    def is_throwing(self) -> bool:
        """還有試算表已經不登記、放著就會丟的；試過幾次都沒丟成的不算"""
        with self._lock:
            return any(not each.task.is_wanted and each.key not in self._queue.failed for each in self._wanted)

    # --- 開始、接著做（services/google_link.py 的 Member）---

    def begin(self) -> None:
        """新的一輪：沒做成的再試；拿著 lock 時呼叫"""
        self._queue.begin()
        self._library = LibraryFiles()

    def resume(self) -> None:
        """停下來的可以再試了；沒做的還在 _wanted 裡，不必做什麼"""

    def go_on(self) -> None:
        """還有沒做的而且做得了，就排進背景工作"""
        self._queue.go_on()

    def want(self, tasks: Sequence[BinTask]) -> None:
        """換成現在要丟、要拿回來的全部；內容改了就呼叫，先後要跟改的先後一樣"""
        with self._lock:
            self._wanted = tuple(map(_Look, tasks))
        self.go_on()

    def _ready(self) -> List[_Look]:
        """做得了的：目錄這一輪讀過了，也沒有正在傳那個檔、正在看它的"""
        if not self._link.can_send or not self._wanted:
            return []
        busy = self._busy() | {each.task.key for each in self._queue.running}
        return [each for each in self._wanted if each.task.key not in busy]

    # --- 做一個 ---

    def _do(self, turn: Turn, look: _Look) -> None:
        """丟掉或拿回來，記下做到哪裡"""
        with turn.service() as service:
            change = self._bring_back(service, look.task) if look.task.is_wanted else self._throw_away(service, look.task)
        self._keeper.change(change, turn)
        files = self._library.taken_out()
        if files:
            at = self._now().isoformat(timespec="seconds")
            self._keeper.change(partial(with_taken_out, files=files, at=at), turn)
        turn.worked()

    def _throw_away(self, service: CatalogService, task: BinTask) -> Callable:
        """丟進垃圾桶；已經不在的、人自己的、不是這個帳號的都算丟好，不會一直試。裡面是沒看過的內容的不丟"""
        done = partial(with_thrown_away, task=task, at=self._now().isoformat(timespec="seconds"))

        def throw(file: DriveFile) -> DriveFile:
            """還沒丟的丟掉；資料夾裡還有東西的、譜被人換過的留著"""
            state = self._keeper.state
            if not file.trashed and (is_empty(service, state, file.id) if task.is_folder else not is_strange(state, file)):
                service.trash_file(file.id)
                return replace(file, trashed=True)
            return file
        try:
            file = self._library.act(service, task.file_id, self._editions(self._keeper.state), throw)
            if file is not None and file.trashed:
                self._throw_away_empty(service, next(iter(file.parents), ""))
            elif file is not None and not task.is_folder:
                folder = self._library.place(service, file, self._editions(self._keeper.state))
                return partial(with_strange_kept, task=task, file=file, folder=folder)
        except CatalogError as error:
            if error.kind not in (CatalogErrorKind.NOT_FOUND, CatalogErrorKind.NO_PERMISSION):
                raise
        return done

    def _throw_away_empty(self, service: CatalogService, folder_id: str) -> None:
        """裡面的都丟了，泠靈建的那一層也丟：曲目資料夾，與看的時候還不是空的樂章的子資料夾、版本的資料夾（裡面最後一份由別台丟的，由那一台
        丟）。還在用的不丟，人取名的、人放了東西的留著"""
        state = self._keeper.state
        if not folder_id or folder_id in (service.root_folder_id, self._library.scores(service)) or folder_id in folders_in_use(state):
            return

        def throw(folder: DriveFile) -> None:
            """是泠靈建的、空的就丟掉"""
            if not folder.trashed and is_made_here(state, folder) and is_empty(service, state, folder.id):
                service.trash_file(folder.id)
        self._library.act(service, folder_id, self._editions(state), throw)

    def _bring_back(self, service: CatalogService, task: BinTask) -> Callable:
        """在垃圾桶裡的拿回來；拿不回來的另外傳一個，內容不在這台電腦上時先試著抄下來"""
        file = service.visible_file(task.file_id)
        if file is not None and file.trashed:
            file = self._library.revive(service, task.file_id, self._editions(self._keeper.state))
        if file is not None:
            listed = service.contents_of([file.id])[file.id] if task.is_folder else ()
            return partial(with_seen, task=task, inside=[each.id for each in listed if each.is_folder])
        parts = self._keeper.state.rows[SHEET_PARTS]
        md5 = next((parts[part_id]["md5"] for part_id in by_file(parts).get(task.key, ())), "")
        return partial(with_lost_file, task=task, is_here=bool(md5) and self._has(service, task.file_id, md5))

    @staticmethod
    def _editions(state: CatalogState) -> FrozenSet[str]:
        """每個版本的資料夾，連同剛從譜庫刪掉的"""
        return edition_folders(state.rows) | just_removed_folders(state)

    def _has(self, service: CatalogService, file_id: str, md5: str) -> bool:
        """這台電腦上有這份內容，或現在抄得下來"""
        if self._store.score_path(md5):
            return True
        content = fetched_content(service, file_id, md5)
        if content is not None:
            self._store.put(md5, content)
        return content is not None


def fetched_content(service: CatalogService, file_id: str, md5: str) -> Optional[bytes]:
    """向 Drive 要一份譜，換掉、刪掉了的也行：檔現在的內容（在垃圾桶裡也抄得到）就是它，或在它的舊版本裡；都沒有、看不到時為 None

    Raises:
        CatalogError: 連不上這類的原因；抄到的內容不對時為其他，檔還在 Drive 上，再要一次就好
    """
    try:
        file = service.drive_file(file_id) if file_id else None
        if file is None:
            return None
        if file.md5 != md5:
            return service.old_content(file_id, md5)
        return whole_content(service.download_file(DriveFile(file_id, "")), md5, file_id)
    except CatalogError as error:
        if error.kind in (CatalogErrorKind.NOT_FOUND, CatalogErrorKind.NO_PERMISSION):
            return None
        raise
