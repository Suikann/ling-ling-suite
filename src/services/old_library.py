# -*- coding: utf-8 -*-
"""
搬舊的譜庫進來時讀一整個資料夾：讀到一首交出一首

只讀：看有哪些 PDF、打開看頁數、算內容的 MD5，不搬也不改。哪幾個是同一首、檔名怎麼猜，跟匯入一首是同一套（core/import_folders.py、
core/import_draft.py）；怎麼分段在 core/old_library.py。

舊的資料夾什麼樣子都有：讀不到的一層、壞掉的壓縮檔記下來（Unread）接著讀別的；連到別的資料夾的不跟著進去，才不會繞圈。整個資料夾
不見了（隨身碟拔掉、網路磁碟斷線）就停，讀好的都還在。

使用範例：
    reading = OldReading(FileService(), archives, "/media/usb/舊譜庫", view.book)
    reading.read(watch, tell)              # 在背景做；tell 依序收到 Found、一個一個 OldPiece 與 Unread
    reading.close()                        # 不用了：解開的壓縮檔可以刪了
"""
import os
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Callable, Dict, List, Sequence, Tuple, Union

from core.constants import ARCHIVE_EXTENSION, OTHER_ARCHIVE_EXTENSIONS, PDF_EXTENSION, CompressionProblem
from core.disk_words import is_full
from core.import_draft import ImportBatch, ScoreFile
from core.import_folders import FoundFile, folder_batches, is_by_system
from core.instrument_book import InstrumentBook
from core.old_library import OldPiece
from core.old_plans import Plan, planned
from core.paths import exact_path_key, name_key
from services.archives import ArchiveProblem, Archives, UnusableArchive
from services.file_service import EntryKind, FileService
from services.import_reader import probed
from services.watch import Watch

# 往下最多找幾層：真的譜庫不會這麼深，繞圈的一定停得下來
_MOST_LEVELS = 40


class UnreadKind(Enum):
    """一處為什麼沒有讀"""
    NO_PERMISSION = "no_permission"
    FAILED = "failed"        # 讀到一半出錯，或不見了
    LINK = "link"            # 連到別的資料夾，沒有跟著進去
    TOO_DEEP = "too_deep"
    ENCRYPTED = "encrypted"  # 這三種是壓縮檔
    BROKEN = "broken"
    TOO_BIG = "too_big"
    NESTED = "nested"        # 壓縮檔裡的壓縮檔
    OTHER_ARCHIVE = "other_archive"  # 不是 zip 的壓縮檔


@dataclass(frozen=True)
class Unread:
    """沒有讀的一處：資料夾、壓縮檔，或讀不到的一份檔

    Attributes:
        place: 從選的資料夾往下一層層的名稱，最後是它自己
        kind: 為什麼
    """
    place: Tuple[str, ...]
    kind: UnreadKind


@dataclass(frozen=True)
class Found:
    """找到有哪幾首，還沒打開來看

    Attributes:
        plans: 每一首，照讀的先後
        skipped: 不是 PDF 的有幾個；系統自己放的不算
    """
    plans: Tuple[Plan, ...]
    skipped: int


class FolderGone(Exception):
    """讀到一半，整個資料夾不見了"""


class OldReading:
    """讀一個舊的資料夾"""

    def __init__(self, files: FileService, archives: Archives, folder: str, book: InstrumentBook):
        """
        Args:
            files: 檔案服務
            archives: 壓縮檔解到哪裡
            folder: 舊的譜庫放在哪個資料夾
            book: 譜庫的樂器對照：檔名、資料夾寫的是哪種樂器照它認
        """
        self._book = book
        self._files, self._archives, self._folder = files, archives, os.path.abspath(folder)
        self._held = archives.hold()

    @property
    def name(self) -> str:
        """資料夾叫什麼；整個磁碟時是它的代號"""
        return os.path.basename(self._folder) or self._folder

    def close(self) -> None:
        """不用了：解開的壓縮檔不再留著，下次清（CatalogCore.keep_unpacked）的時候刪掉"""
        self._archives.let_go(self._held)

    def read(self, watch: Watch, tell: Callable[[Union[Found, OldPiece, Unread]], Any]) -> None:
        """讀完整個資料夾

        Args:
            watch: 讀到第幾首、共幾首；找有哪幾首的時候兩個都是 0。人要不要停
            tell: 找到、讀好一樣就呼叫一次；在做事的執行緒

        Raises:
            FolderGone: 整個資料夾不見了；之前讀好的都交出去了
            Stopped: 人說要停；同上
            OSError: 這台電腦放不下解開的壓縮檔；同上
        """
        plans, skipped = self._find(watch, tell)
        tell(Found(tuple(plans), skipped))
        for place, plan in enumerate(plans, start=1):
            watch.tell(place, len(plans))
            tell(OldPiece(plan, ImportBatch.read(plan.batch, lambda file: self._looked_at(file, watch, place, len(plans)), self._book)))

    def _looked_at(self, file: FoundFile, watch: Watch, place: int, total: int) -> ScoreFile:
        """一份有幾頁、打不打得開、內容是什麼；讀不到的當成打不開

        Args:
            file: 哪一份
            watch: 人要不要停；一首有很多份時不必等它讀完
            place: 讀到第幾首
            total: 共幾首
        """
        watch.tell(place, total)
        try:
            self._archives.unpack_these([file.path])
            content = self._files.md5(file.path)
            found = replace(probed(file.path), folders=file.folders, origin=file.origin)
        except OSError as error:
            self._check_there()
            if is_full(error):
                raise  # 壓縮檔解不開不是它的錯，不說成打不開
            return ScoreFile(file.path, 0, CompressionProblem.UNREADABLE, file.folders, file.origin)  # 讀不全的不能放
        finally:
            self._archives.put_away([file.path])
        return replace(found, content=content) if found.defect is None else found

    def _check_there(self) -> None:
        """讀不到一處的時候：整個資料夾都不在了就不必一個一個試

        Raises:
            FolderGone: 不在了
        """
        if not self._files.directory_exists(self._folder):
            raise FolderGone(self._folder)

    def _find(self, watch: Watch, tell: Callable[[Unread], Any]) -> Tuple[List[Plan], int]:
        """有哪幾首，不是 PDF 的有幾個；讀不到的一處接著找別處。參數與例外同 read"""
        waiting, found, skipped = [(self._folder, (self.name,))], {}, 0
        while waiting:
            watch.tell()
            folder, levels = waiting.pop()
            try:
                inside = self._files.list_level(folder)
            except OSError as error:
                self._check_there()
                tell(Unread(levels, UnreadKind.NO_PERMISSION if isinstance(error, PermissionError) else UnreadKind.FAILED))
                continue
            for path, kind in inside:
                name = os.path.basename(path)
                place, key = (*levels, name), name_key(name)
                if is_by_system((name,)):
                    continue
                if kind is EntryKind.FOLDER and len(place) <= _MOST_LEVELS:
                    waiting.append((path, place))
                elif kind in (EntryKind.FOLDER, EntryKind.LINKED_FOLDER):
                    tell(Unread(place, UnreadKind.LINK if kind is EntryKind.LINKED_FOLDER else UnreadKind.TOO_DEEP))
                elif key.endswith((PDF_EXTENSION, ARCHIVE_EXTENSION)) and kind is EntryKind.OTHER:
                    tell(Unread(place, UnreadKind.FAILED))
                elif key.endswith(PDF_EXTENSION):
                    found[exact_path_key(path)] = FoundFile(path, levels, path)
                elif key.endswith(ARCHIVE_EXTENSION):
                    skipped += self._look_in(path, levels, found, tell)
                elif key.endswith(OTHER_ARCHIVE_EXTENSIONS):
                    tell(Unread(place, UnreadKind.OTHER_ARCHIVE))
                else:
                    skipped += 1
        files = sorted(found.values(), key=lambda file: name_key(os.path.splitext(os.path.basename(file.path))[0]))
        batches = folder_batches(files, os.path.basename(os.path.dirname(self._folder)), self._book.knows)
        return planned(batches, self._book), skipped

    def _look_in(self, path: str, levels: Tuple[str, ...], found: Dict[str, FoundFile], tell: Callable[[Unread], Any]) -> int:
        """看一份壓縮檔裡有哪些，等於一個資料夾；回傳裡面不是 PDF 的有幾個

        Args:
            path: 壓縮檔
            levels: 它放在哪一層層資料夾裡
            found: 找到的放進這裡
            tell: 用不了的說一聲；裡面沒有 PDF 的不必說
        """
        place = (*levels, os.path.basename(path))
        try:
            opened = self._archives.look(path, self._held)
        except UnusableArchive as error:
            if error.problem is not ArchiveProblem.EMPTY:
                tell(Unread(place, UnreadKind(error.problem.value)))
            self._tell_nested(place, error.nested, tell)
            return 0
        except OSError as error:
            self._check_there()
            tell(Unread(place, UnreadKind.NO_PERMISSION if isinstance(error, PermissionError) else UnreadKind.FAILED))
            return 0
        found.update({exact_path_key(file.origin): replace(file, folders=(*levels, *file.folders)) for file in opened.files})
        self._tell_nested(place, opened.nested, tell)
        return opened.skipped - len(opened.nested)

    @staticmethod
    def _tell_nested(place: Tuple[str, ...], nested: Sequence[Tuple[str, ...]], tell: Callable[[Unread], Any]) -> None:
        """壓縮檔裡還有壓縮檔的，一份一份說；參數同 _look_in"""
        for inside in nested:
            tell(Unread((*place, *inside), UnreadKind.NESTED))
