# -*- coding: utf-8 -*-
"""
把壓縮檔裡的 PDF 解到這台電腦的暫存資料夾，匯入時等於資料夾

只收 zip。裡面寫的路徑只拿來看放在哪個資料夾，不當成要寫到哪裡：每一份各放進自己編號的資料夾，所以寫不到別的地方，同名的也不會
互相蓋掉。使用者的壓縮檔只讀。連結與不是 PDF 的不解開，只算數量。

檔名標了 UTF-8，或另外寫著 Unicode 檔名的（Info-ZIP 的 0x7075 欄）照它；都沒有的（Windows 舊的工具壓的）整份一起看是 UTF-8、Big5
還是 GB18030。

還有人在讀的時候（reading）解開的不會被 keep_only 刪掉：取消別首時，正在解開的那一份還沒有人說用得到。搬一整個舊的譜庫時從頭到尾都拿著
（hold、let_go），而且先只看名稱（look）、讀到那一份才解開（unpack_these），看完就刪（put_away），匯入時再解一次：不必等每一份壓縮檔都解開才
看得到第一首，也不必有兩倍的空間。

使用範例：
    archives = Archives(FileService(), "/home/me/.local/share/…/unpacked")
    unpacked = archives.unpack("/home/me/四季.zip")
    [(file.path, file.folders) for file in unpacked.files]    # [("…/unpacked/3f2a…/1/梆笛.pdf", ("四季", "春"))]
    archives.keep_only([])                                    # 都匯入了
"""
import lzma
import os
import re
import stat
import struct
import uuid
import zipfile
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Collection, Dict, Iterator, List, Optional, Sequence, Tuple

from core.constants import (
    ARCHIVE_EXTENSION, ARCHIVE_MOST_BYTES, ARCHIVE_MOST_FILES, OTHER_ARCHIVE_EXTENSIONS, PDF_EXTENSION, RELATIVE_DIR_NAMES, UNPACKED_FOLDER,
)
from core.filename import sanitize_filename
from core.import_folders import FoundFile, is_by_system
from core.paths import is_inside, name_key
from services.file_service import FileService
from services.watch import Watch

# 檔名沒有標編碼時是 UTF-8 以外的哪一種：編碼 → 常用字的第一個位元組、第二個位元組最小是多少。cp950 是 Big5
_COMMON_WORDS = {"cp950": (range(0xA4, 0xC7), 0x40), "gb18030": (range(0xB0, 0xD8), 0xA1)}
# zip 裡標著檔名是 UTF-8、內容有密碼的旗標
_NAME_IS_UTF8, _IS_ENCRYPTED = 0x800, 0x1
# 另外寫著 Unicode 檔名的那一欄：編號，與開頭的版本、原本檔名的 CRC-32
_UNICODE_PATH, _PATH_HEAD = 0x7075, struct.Struct("<BL")
# 內容壞掉時解壓縮的那些模組丟出的；bz2 丟的是 OSError，另外看（_Content）
_DAMAGED = (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError, NotImplementedError, ValueError, struct.error, RuntimeError)
_CONTROLS = re.compile(r"[\x00-\x1f\x7f]")
# 檔名最多幾個位元組：每種檔案系統都放得下
_LONGEST_NAME = 240


def unpacked_folder(catalogs: str) -> str:
    """解開的放在哪裡：放譜庫的那個資料夾（LOCAL_CATALOGS_DIR）旁邊，換了譜庫還沒匯入的也還在"""
    return os.path.join(os.path.dirname(catalogs), UNPACKED_FOLDER)


class ArchiveProblem(Enum):
    """壓縮檔為什麼用不了"""
    ENCRYPTED = "encrypted"
    BROKEN = "broken"
    EMPTY = "empty"      # 裡面沒有 PDF
    TOO_BIG = "too_big"  # 解開後太大，或太多份


class UnusableArchive(Exception):
    """這份壓縮檔用不了

    Attributes:
        problem: 為什麼
        nested: 同 Unpacked；裡面沒有 PDF 時才有
    """

    def __init__(self, path: str, problem: ArchiveProblem, nested: Sequence[Tuple[str, ...]] = ()):
        """
        Args:
            path: 使用者的壓縮檔
            problem: 為什麼
            nested: 同 Unpacked
        """
        super().__init__(path)
        self.problem, self.nested = problem, tuple(nested)


@dataclass(frozen=True)
class Unpacked:
    """解開的一份壓縮檔

    Attributes:
        files: 每一份 PDF；讀不出來的（壞掉）也在，內容是空的
        skipped: 略過幾個不是 PDF 的；系統自己放的不算
        nested: 裡面還有哪些壓縮檔，沒有打開：在壓縮檔裡的（資料夾…，檔名）
    """
    files: Tuple[FoundFile, ...]
    skipped: int
    nested: Tuple[Tuple[str, ...], ...] = ()


class NotUnpacked(OSError):
    """這一份解不開：壞掉，或壓縮檔換過、已經不是看名稱的時候那一份"""


class _Damaged(Exception):
    """這一份的內容壞了，解不開"""


class _Content:
    """壓縮檔裡一份的內容；壞掉時一律丟出 _Damaged，跟讀不到、寫不下（OSError）分得開"""

    def __init__(self, archive: zipfile.ZipFile, entry: zipfile.ZipInfo):
        """
        Args:
            archive: 壓縮檔
            entry: 哪一份
        """
        self._content = self._checked(lambda: archive.open(entry))

    def read(self, size: int = -1) -> bytes:
        """讀一段"""
        return self._checked(lambda: self._content.read(size))

    @staticmethod
    def _checked(read):
        """做一次，壞掉的換成 _Damaged"""
        try:
            return read()
        except _DAMAGED as error:
            raise _Damaged from error
        except OSError as error:
            if error.errno is None:  # bz2 的「Invalid data stream」；系統給的都有錯誤碼
                raise _Damaged from error
            raise


class Archives:
    """解開的都放在一個資料夾裡，一份壓縮檔一個子資料夾"""

    def __init__(
        self, files: FileService, folder: str, most_bytes: int = ARCHIVE_MOST_BYTES, most_files: int = ARCHIVE_MOST_FILES,
    ):
        """
        Args:
            files: 檔案服務
            folder: 解到哪個資料夾裡；用到時才建
            most_bytes: 裡面的 PDF 加起來最多多大
            most_files: 最多幾份 PDF
        """
        self._files, self._folder, self._most_bytes, self._most_files = files, folder, most_bytes, most_files
        self._being_read: Tuple[List[str], ...] = ()  # 正在讀的每一次，各解開了哪些資料夾
        # 只看了名稱的：會解到哪裡 → 在哪份壓縮檔的第幾個，與內容的 CRC-32（壓縮檔之後換過的認得出來）
        self._waiting: Dict[str, Tuple[str, int, int]] = {}

    @contextmanager
    def reading(self) -> Iterator[List[str]]:
        """讀的這一段時間：解開的 keep_only 不動；沒有讀完就丟出例外的，解開的都刪掉

        Yields:
            交給 unpack 記下解開了哪些
        """
        folders = self.hold()
        try:
            yield folders
        except BaseException:
            for folder in folders:
                self._files.discard_directory(folder)
            raise
        finally:
            self.let_go(folders)

    def hold(self) -> List[str]:
        """開始讀：交給 look、unpack 記下解到哪些資料夾，let_go 之前 keep_only 都不動它們"""
        folders: List[str] = []
        self._being_read = (*self._being_read, folders)
        return folders

    def let_go(self, folders: List[str]) -> None:
        """不讀了；解開的留著，沒有人用的下次 keep_only 時刪掉

        Args:
            folders: hold 給的
        """
        self._being_read = tuple(each for each in self._being_read if each is not folders)

    def unpack(self, path: str, folders: Optional[List[str]] = None, watch: Watch = Watch()) -> Unpacked:
        """解開一份壓縮檔裡的 PDF

        Args:
            path: 使用者的壓縮檔；只讀
            folders: 記下解到哪個資料夾（reading 給的）
            watch: 解開到第幾份，人要不要停

        Returns:
            每一份 PDF，放在哪個資料夾裡從壓縮檔的名稱算起

        Raises:
            UnusableArchive: 有密碼、壞掉、裡面沒有 PDF，或太大
            OSError: 讀不到，或這台電腦寫不下
            Stopped: 人說要停
        """
        target = self._new_target(folders)
        try:
            with self._opened(path) as archive:
                return self._unpack(archive, path, target, watch)
        except BaseException:
            self._files.discard_directory(target)
            raise

    def look(self, path: str, folders: List[str]) -> Unpacked:
        """看一份壓縮檔裡有哪些 PDF，還不解開；每一份的 path 是之後會解到哪裡（unpack_these）

        Args:
            path: 使用者的壓縮檔；只讀
            folders: 記下會解到哪個資料夾（hold 給的）

        Raises:
            UnusableArchive, OSError: 同 unpack；內容壞掉的要解開才知道
        """
        with self._opened(path) as archive:
            scores, skipped, nested = self._scores_in(archive, path)
            target = self._new_target(folders)
            places = {id(entry): number for number, entry in enumerate(archive.infolist())}
            found = []
            for number, (entry, inside) in enumerate(scores, start=1):
                file = _found_at(path, target, number, inside)
                self._waiting[file.path] = path, places[id(entry)], entry.CRC
                found.append(file)
        return Unpacked(tuple(found), skipped, nested)

    def unpack_these(self, paths: Collection[str]) -> None:
        """把 look 看過的這幾份解開；已經解開的、不是壓縮檔裡的不動

        Args:
            paths: 會解到哪裡（look 給的 path）

        Raises:
            NotUnpacked: 有一份解不開
            OSError: 讀不到壓縮檔，或這台電腦寫不下；不會留著解到一半的
        """
        wanted: Dict[str, List[str]] = {}
        for path in paths:
            if path in self._waiting and not self._files.file_exists(path):
                wanted.setdefault(self._waiting[path][0], []).append(path)
        for source, places in wanted.items():
            try:
                with self._opened(source) as archive:
                    entries = archive.infolist()
                    for place in places:
                        _source, number, checksum = self._waiting[place]
                        if number >= len(entries) or entries[number].CRC != checksum:
                            raise NotUnpacked(source)
                        self._files.write_stream(place, _Content(archive, entries[number]))
            except (_Damaged, UnusableArchive) as error:
                raise NotUnpacked(source) from error

    def put_away(self, paths: Collection[str]) -> None:
        """看完、抄完了：unpack_these 解開的刪掉，要用時再解一次。unpack 解開的留著

        Args:
            paths: 會解到哪裡
        """
        for path in paths:
            if path in self._waiting:
                self._files.discard_directory(os.path.dirname(path))

    def _new_target(self, folders: Optional[List[str]]) -> str:
        """這一份壓縮檔解到哪個資料夾；還沒建"""
        target = os.path.join(self._folder, uuid.uuid4().hex)
        if folders is not None:
            folders.append(target)
        return target

    @contextmanager
    def _opened(self, path: str) -> Iterator[zipfile.ZipFile]:
        """打開一份壓縮檔

        Raises:
            UnusableArchive: 壞掉
        """
        try:
            with self._files.open_to_read(path) as source, zipfile.ZipFile(source) as archive:
                yield archive
        except _DAMAGED as error:
            raise UnusableArchive(path, ArchiveProblem.BROKEN) from error

    def _put(self, archive: zipfile.ZipFile, entry: zipfile.ZipInfo, place: str) -> bool:
        """解開一份；內容壞掉的放一份空的，照樣列出來、寫打不開，不無聲少一份

        Returns:
            內容是好的
        """
        try:
            self._files.write_stream(place, _Content(archive, entry))
        except _Damaged:
            self._files.write_bytes(place, b"")
            return False
        return True

    def keep_only(self, paths: Collection[str]) -> None:
        """刪掉沒有人用的：裡面沒有一份在 paths 裡，也不是正在讀的

        Args:
            paths: 還沒匯入、還用得到的檔
        """
        if not self._files.directory_exists(self._folder):
            return
        there = self._files.list_entries(self._folder)  # 先列再看哪些正在讀：之後才開始解的不在裡面
        being_read = {os.path.basename(folder) for folders in self._being_read for folder in folders}
        for folder in there:
            if os.path.basename(folder) not in being_read and not any(is_inside(path, folder) for path in paths):
                self._files.discard_directory(folder)

    def _scores_in(
        self, archive: zipfile.ZipFile, path: str,
    ) -> Tuple[List[Tuple[zipfile.ZipInfo, Tuple[str, ...]]], int, Tuple[Tuple[str, ...], ...]]:
        """裡面的每一份 PDF 與它的（資料夾…，檔名），略過幾個不是 PDF 的，與裡面的壓縮檔；只看名稱與大小

        Raises:
            UnusableArchive: 有密碼、裡面沒有 PDF，或太大
        """
        entries = [
            (entry, inside) for entry, inside in zip(archive.infolist(), _names(archive.infolist()))
            if not entry.is_dir() and inside and not is_by_system(inside)
        ]
        scores = [(entry, inside) for entry, inside in entries if name_key(inside[-1]).endswith(PDF_EXTENSION) and not _is_link(entry)]
        nested = tuple(inside for _entry, inside in entries if name_key(inside[-1]).endswith((ARCHIVE_EXTENSION, *OTHER_ARCHIVE_EXTENSIONS)))
        if not scores:
            raise UnusableArchive(path, ArchiveProblem.EMPTY, nested)
        if any(entry.flag_bits & _IS_ENCRYPTED for entry, _inside in scores):
            raise UnusableArchive(path, ArchiveProblem.ENCRYPTED)
        if len(scores) > self._most_files or sum(entry.file_size for entry, _inside in scores) > self._most_bytes:
            raise UnusableArchive(path, ArchiveProblem.TOO_BIG)
        return scores, len(entries) - len(scores), nested

    def _unpack(self, archive: zipfile.ZipFile, path: str, target: str, watch: Watch) -> Unpacked:
        """unpack 的內裡：看完每一份的名稱與大小，才開始解"""
        scores, skipped, nested = self._scores_in(archive, path)
        found, is_any_good = [], False
        for number, (entry, inside) in enumerate(scores, start=1):
            watch.tell(number, len(scores), is_unpacking=True)
            found.append(_found_at(path, target, number, inside))
            is_any_good |= self._put(archive, entry, found[-1].path)
        if not is_any_good:
            raise UnusableArchive(path, ArchiveProblem.BROKEN)
        return Unpacked(tuple(found), skipped, nested)


def _found_at(path: str, target: str, number: int, inside: Tuple[str, ...]) -> FoundFile:
    """壓縮檔裡的一份解到哪裡、放在哪個資料夾裡

    Args:
        path: 壓縮檔
        target: 解到哪個資料夾
        number: 第幾份；同名的兩份才分得出來
        inside: 在壓縮檔裡的（資料夾…，檔名）
    """
    name = os.path.splitext(os.path.basename(path))[0]
    return FoundFile(
        os.path.join(target, str(number), _file_name(inside[-1])), (name, *inside[:-1]),
        os.path.join(path, *inside[:-1], f"{number}", inside[-1]),
    )


def _names(entries: Sequence[zipfile.ZipInfo]) -> List[Tuple[str, ...]]:
    """每一份在壓縮檔裡的（資料夾…，檔名）；磁碟代號、上一層這種不是名稱的拿掉"""
    # filename 在 Windows 上會把 Big5 的第二個位元組當成斜線，要從原本的名稱讀
    marked = [entry.orig_filename if entry.flag_bits & _NAME_IS_UTF8 else _unicode_path(entry) for entry in entries]
    encoding = _encoding_of([_raw(entry) for entry, name in zip(entries, marked) if name is None])
    found = []
    for entry, known in zip(entries, marked):
        name = _raw(entry).decode(encoding) if known is None else known
        levels = [level.strip() for level in _CONTROLS.sub("", name).replace("\\", "/").split("/")]
        found.append(tuple(
            level for place, level in enumerate(levels)
            if level and level not in RELATIVE_DIR_NAMES and not (place == 0 and re.fullmatch("[A-Za-z]:", level))
        ))
    return found


def _unicode_path(entry: zipfile.ZipInfo) -> Optional[str]:
    """另外寫著的 Unicode 檔名；沒有、壞掉，或之後改過名（CRC 對不上）時為 None"""
    extra = entry.extra
    while len(extra) >= 4:
        kind, size = struct.unpack_from("<HH", extra)
        value, extra = extra[4:4 + size], extra[4 + size:]
        if kind == _UNICODE_PATH and len(value) > _PATH_HEAD.size:
            version, checksum = _PATH_HEAD.unpack_from(value)
            if version == 1 and checksum == zlib.crc32(_raw(entry)):
                try:
                    return value[_PATH_HEAD.size:].decode("utf-8")
                except UnicodeDecodeError:
                    return None
    return None


def _raw(entry: zipfile.ZipInfo) -> bytes:
    """檔名原本的位元組：沒有標編碼的，zipfile 都照 cp437 讀"""
    return entry.orig_filename.encode("cp437")


def _encoding_of(names: Sequence[bytes]) -> str:
    """沒有標編碼的檔名是什麼編碼：每一個都讀得通 UTF-8 就是它，其他的看讀成哪一種時常用字最多；都讀不通時照 zip 原本的規定"""
    if _reads(names, "utf-8"):
        return "utf-8"
    readable = [encoding for encoding in _COMMON_WORDS if _reads(names, encoding)]
    return max(readable, key=lambda encoding: _common_share(names, encoding), default="cp437")


def _common_share(names: Sequence[bytes], encoding: str) -> float:
    """照這個編碼讀，中文字裡有多少是常用字：Big5 的位元組當成簡體讀也常常讀得通，但都是罕用字"""
    leads, least = _COMMON_WORDS[encoding]
    words = [word.encode(encoding) for name in names for word in name.decode(encoding) if not word.isascii()]
    return sum(len(word) == 2 and word[0] in leads and word[1] >= least for word in words) / max(len(words), 1)


def _reads(names: Sequence[bytes], encoding: str) -> bool:
    """每一個都照這個編碼讀得通"""
    try:
        for name in names:
            name.decode(encoding)
    except UnicodeDecodeError:
        return False
    return True


def _file_name(name: str) -> str:
    """解到這台電腦上的檔名：換掉不能用的字，太長的截短"""
    stem = os.path.splitext(sanitize_filename(name))[0].rstrip(". ") or "_"
    while len((stem + PDF_EXTENSION).encode("utf-8")) > _LONGEST_NAME:
        stem = stem[:-1]
    return stem + PDF_EXTENSION


def _is_link(entry: zipfile.ZipInfo) -> bool:
    """是符號連結：內容是別的地方的路徑，不是譜"""
    return stat.S_ISLNK(entry.external_attr >> 16)
