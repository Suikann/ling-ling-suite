# -*- coding: utf-8 -*-
"""
把譜寫到人選的資料夾（CatalogCore.exporter）：不蓋掉已經有的檔，寫到一半出事時說得出寫好了哪幾份

要寫哪些、叫什麼、放在哪一層由 core/score_export.py 決定，這裡看資料夾裡現在有什麼、寫檔。譜庫裡的不動。

- 一份寫完整、存到磁碟上了，才換成它的名稱；沒寫完的不會留在資料夾裡，除非寫到一半當掉或隨身碟拔掉：留下的是「~」開頭的 .tmp，
  不能一步換名的磁碟（FileService.put_new）還可能留下一個空的、叫正式名稱的檔
- 人先看到會存成什麼名稱（look）才寫；要寫的時候資料夾裡變了，名稱會不一樣，就先不寫，交出新的。寫的那一刻又有同名的，再往後取一個
- 一份寫不出去接著寫下一份；磁碟滿了、選的資料夾不見了，每一份都一樣，就停下來

在背景執行緒用。

使用範例：
    names = core.exporter.look("/media/usb", scores)                # 每一份實際存成什麼名稱
    report = core.exporter.write("/media/usb", scores, names, should_stop, written.append)
    report.written, report.failed, report.halted
"""
import errno
import os
import sys
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Callable, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Tuple, Union

from core.catalog_take_back import OldScore
from core.disk_words import is_full
from core.score_export import ExportScore, Folders, all_gone, free_names, other_names
from services.file_service import FileService
from services.score_supply import Lacking, NoScore, Supply
from services.watch import Stopped

# Windows 沒有另外設定時，資料夾的路徑最長到這裡，連同檔名是 260；太長時說的是找不到
_WINDOWS_PATH = 248
# 一個檔名、一層資料夾的名稱最長到這裡：Linux 算位元組，一個中文字是三個；Windows 與 macOS 算字
_LONGEST_NAME = 255
_NO_PERMISSION = {errno.EACCES, errno.EPERM, errno.EROFS}
# 名稱太長時系統說的：Linux 直接說太長，Windows 說找不到或名稱不對
_BAD_NAME = {errno.ENAMETOOLONG, errno.ENOENT, errno.EINVAL}
# 拔掉了、網路磁碟斷了：資料夾可能還看得到，就是讀寫不了
_UNPLUGGED = {
    getattr(errno, name) for name in ("EIO", "ENODEV", "ENXIO", "ESTALE", "ENOTCONN", "EHOSTDOWN", "ENETUNREACH") if hasattr(errno, name)
}


class NotWritten(Enum):
    """一份為什麼沒有寫出去；譜拿不到的是 NoScore"""
    FULL = "full"                    # 磁碟滿了
    GONE = "gone"                    # 選的資料夾不見了、連不上：隨身碟拔掉了，或被刪掉
    NO_PERMISSION = "no_permission"  # 不能寫入
    TOO_LONG = "too_long"            # 路徑太長
    LONG_NAME = "long_name"          # 檔名或曲目的資料夾名稱自己就太長，換到哪裡都一樣
    BROKEN = "broken"                # 譜庫裡的那一份壞了、讀不到
    OTHER = "other"                  # 其他，照系統的說法


# 之後的每一份也會碰到的
_FOR_ALL = {NotWritten.FULL, NotWritten.GONE}


class Failure(NamedTuple):
    """一份沒有寫出去：原因，與系統說的"""
    why: Union[NotWritten, NoScore]
    error: Optional[OSError] = None


class Written(NamedTuple):
    """寫好了一份：哪一份，實際叫什麼"""
    score: ExportScore
    name: str


@dataclass
class ExportReport:
    """一次匯出的結果；written 與 failed 都沒有的是還沒寫到的

    Attributes:
        written: 寫好的，實際叫什麼
        failed: 寫不出去的
        halted: 停在這裡、後面的都沒寫的原因；是人停下來的（is_stopped），或寫到最後時為 None
        is_stopped: 人停下來的
    """
    written: Dict[ExportScore, str] = field(default_factory=dict)
    failed: Dict[ExportScore, Failure] = field(default_factory=dict)
    halted: Optional[Failure] = None
    is_stopped: bool = False


class FolderProblem(Exception):
    """選的資料夾看不到裡面有什麼，一份都沒有寫

    Attributes:
        failure: 原因
    """

    def __init__(self, failure: Failure):
        """
        Args:
            failure: 原因
        """
        super().__init__(failure.why.value)
        self.failure = failure


class NamesChanged(Exception):
    """人看過之後資料夾裡變了：會存成的名稱不一樣了，或之前寫好的一份都不在了；一份都沒有寫

    Attributes:
        names: 要寫的現在會存成什麼名稱
        there: 每一層資料夾裡現在有什麼
    """

    def __init__(self, names: Mapping[ExportScore, str], there: Mapping[Folders, Sequence[str]]):
        """
        Args:
            names: 要寫的現在會存成什麼名稱
            there: 每一層資料夾裡現在有什麼
        """
        super().__init__("names changed")
        self.names, self.there = names, there


class Exporter:
    """把譜寫到人選的資料夾"""

    def __init__(
        self, files: FileService, supplied: Callable[[Sequence[OldScore], Callable[[], bool]], Iterator[Tuple[OldScore, Supply]]],
        platform: str = sys.platform,
    ):
        """
        Args:
            files: 檔案服務
            supplied: 一份一份交出譜在這台電腦的哪裡（CatalogCore.supplied）
            platform: 平台代碼；Windows 的路徑有長度上限
        """
        self._files, self._supplied, self._platform = files, supplied, platform

    def look(self, folder: str, scores: Sequence[ExportScore]) -> Dict[ExportScore, str]:
        """現在寫的話，每一份實際存成什麼名稱（core/score_export.py 的 free_names）

        Args:
            folder: 人選的資料夾
            scores: 要寫的，依先後

        Raises:
            FolderProblem: 資料夾不見了，或看不到裡面
        """
        return free_names(scores, self.there(folder, scores))

    def there(self, folder: str, scores: Iterable[ExportScore]) -> Dict[Folders, List[str]]:
        """這幾份要放的每一層資料夾裡現在有什麼；勾選變了，會存成什麼名稱就從這裡重算，不必再看一次磁碟

        Raises:
            FolderProblem: 資料夾不見了，或看不到裡面
        """
        return {folders: self._names_in(folder, folders) for folders in {score.folders for score in scores}}

    def write(
        self, folder: str, scores: Sequence[ExportScore], shown: Mapping[ExportScore, str],
        should_stop: Callable[[], bool] = lambda: False, tell: Callable[[Written], None] = lambda _written: None,
        earlier: Mapping[ExportScore, str] = MappingProxyType({}),
    ) -> ExportReport:
        """寫出這幾份；同一份列兩次的只寫一次

        Args:
            folder: 人選的資料夾
            scores: 要寫的
            shown: 人看到每一份會存成什麼名稱（look）
            should_stop: 人要不要停；寫好的留著
            tell: 寫好一份就呼叫
            earlier: 上一次已經寫在這個資料夾裡的，實際叫什麼；這次接著寫剩下的

        Raises:
            NamesChanged: 會存成的名稱跟人看到的不一樣了，或 earlier 的一份都不在了
            FolderProblem: 資料夾不見了，或看不到裡面
        """
        there = self.there(folder, (*scores, *earlier))
        names = free_names(scores, there)
        if any(names[score] != shown[score] for score in scores) or all_gone(earlier, there):
            raise NamesChanged(names, there)
        report, wanted = ExportReport(), {}
        for score in dict.fromkeys(scores):
            wanted.setdefault(OldScore(score.md5, score.file_id), []).append(score)
        try:
            with closing(self._supplied(list(wanted), should_stop)) as supplies:
                for content, supply in supplies:
                    for score in wanted[content]:
                        if should_stop():
                            raise Stopped
                        self._write_one(folder, score, names[score], supply, report, tell)
                        if report.halted is not None:
                            return report
        except Stopped:
            report.is_stopped = True
        return report

    def _write_one(
        self, folder: str, score: ExportScore, name: str, supply: Supply, report: ExportReport, tell: Callable[[Written], None],
    ) -> None:
        """寫一份，結果記進 report"""
        failure = Failure(supply.why, supply.error) if isinstance(supply, Lacking) else None
        if failure is None:
            directory = os.path.join(folder, *score.folders)
            try:
                if not self._files.directory_exists(folder):
                    raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), folder)
                self._files.create_directory(directory)
                report.written[score] = self._place(supply, directory, score, name)
            except OSError as error:
                failure = self._failure(error, folder, os.path.join(directory, name), supply)
            except _Broken:
                failure = Failure(NotWritten.BROKEN)
        if failure is None:
            tell(Written(score, report.written[score]))
        elif failure.why in _FOR_ALL:
            report.halted = failure
        else:
            report.failed[score] = failure

    def _place(self, source: str, directory: str, score: ExportScore, name: str) -> str:
        """抄一份到暫名，抄完整了才換成 name；那一刻又有同名的就往後取。回傳實際叫什麼

        Raises:
            _Broken: 譜庫裡的那一份跟記著的內容不一樣
            OSError: 讀不到或寫不進去
        """
        unfinished = os.path.join(directory, f"~{uuid.uuid4().hex[:8]}")  # 名稱短：正式的名稱放得下時它也放得下
        temporary = self._files.atomic_residue_path(unfinished)
        try:
            if self._files.copy_counting_md5(source, temporary) != score.md5:
                raise _Broken()
            others = other_names(score, name)
            while True:
                try:
                    self._files.put_new(temporary, os.path.join(directory, name))
                    return name
                except FileExistsError:
                    name = next(others)
        finally:
            self._files.remove_atomic_residue(unfinished)

    def _names_in(self, folder: str, folders: Folders) -> List[str]:
        """選的資料夾底下的一層裡現在有什麼；還沒有那一層時是空的

        Raises:
            FolderProblem: 選的資料夾不見了，或看不到裡面
        """
        directory = os.path.join(folder, *folders)
        try:
            return [os.path.basename(path) for path in self._files.list_entries(directory)]
        except OSError as error:
            if folders and self._files.directory_exists(folder) and not self._files.directory_exists(directory):
                return []
            raise FolderProblem(self._failure(error, folder, directory)) from error

    def _failure(self, error: OSError, folder: str, path: str, source: str = "") -> Failure:
        """系統說的錯誤是哪一種

        Args:
            error: 系統說的
            folder: 人選的資料夾
            path: 要寫到哪裡
            source: 譜庫裡的那一份；沒有在抄時省略
        """
        if source and error.filename == source:
            return Failure(NotWritten.BROKEN, error)
        if is_full(error):
            return Failure(NotWritten.FULL, error)
        if error.errno in _UNPLUGGED or not self._files.directory_exists(folder):
            return Failure(NotWritten.GONE, error)
        if error.errno in _BAD_NAME and self._has_long_name(os.path.relpath(path, folder)):
            return Failure(NotWritten.LONG_NAME, error)
        if error.errno == errno.ENAMETOOLONG or (
            self._platform == "win32" and error.errno == errno.ENOENT and len(os.path.abspath(path)) >= _WINDOWS_PATH
        ):
            return Failure(NotWritten.TOO_LONG, error)
        return Failure(NotWritten.NO_PERMISSION if error.errno in _NO_PERMISSION else NotWritten.OTHER, error)

    def _has_long_name(self, path: str) -> bool:
        """選的資料夾底下的這個路徑，有沒有一層的名稱自己就太長"""
        is_bytes = self._platform.startswith("linux")
        return any(len(os.fsencode(name) if is_bytes else name) > _LONGEST_NAME for name in path.split(os.sep))


class _Broken(Exception):
    """譜庫裡的那一份跟記著的內容不一樣"""
