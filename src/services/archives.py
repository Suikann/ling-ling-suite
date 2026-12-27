# -*- coding: utf-8 -*-
"""
把壓縮檔裡的 PDF 解到這台電腦的暫存資料夾，匯入時等於資料夾

只收 zip。裡面寫的路徑只拿來看放在哪個資料夾，不當成要寫到哪裡：每一份各放進自己編號的資料夾，所以寫不到別的地方，同名的也不會
互相蓋掉。使用者的壓縮檔只讀。連結與不是 PDF 的不解開，只算數量。

檔名沒有標編碼時（Windows 舊的工具壓的），整份一起看是 UTF-8、Big5 還是 GB18030。

使用範例：
    archives = Archives(FileService(), "/home/me/.local/share/…/unpacked")
    unpacked = archives.unpack("/home/me/四季.zip")
    [(file.path, file.folders) for file in unpacked.files]    # [("…/unpacked/3f2a…/1/梆笛.pdf", ("四季", "春"))]
    archives.keep_only([])                                    # 都匯入了
"""
import os
import re
import stat
import struct
import uuid
import zipfile
import zlib
from dataclasses import dataclass
from enum import Enum
from typing import Collection, List, Sequence, Tuple

from core.constants import ARCHIVE_MOST_BYTES, ARCHIVE_MOST_FILES, PDF_EXTENSION, RELATIVE_DIR_NAMES, UNPACKED_FOLDER
from core.filename import sanitize_filename
from core.import_folders import FoundFile, is_by_system
from core.paths import is_inside, name_key
from services.file_service import FileService

# 檔名沒有標編碼時是 UTF-8 以外的哪一種：編碼 → 常用字的第一個位元組、第二個位元組最小是多少。cp950 是 Big5
_COMMON_WORDS = {"cp950": (range(0xA4, 0xC7), 0x40), "gb18030": (range(0xB0, 0xD8), 0xA1)}
# zip 裡標著檔名是 UTF-8、內容有密碼的旗標
_NAME_IS_UTF8, _IS_ENCRYPTED = 0x800, 0x1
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
    """

    def __init__(self, path: str, problem: ArchiveProblem):
        """
        Args:
            path: 使用者的壓縮檔
            problem: 為什麼
        """
        super().__init__(path)
        self.problem = problem


@dataclass(frozen=True)
class Unpacked:
    """解開的一份壓縮檔

    Attributes:
        files: 每一份 PDF；讀不出來的（壞掉）也在，內容是空的
        skipped: 略過幾個不是 PDF 的；系統自己放的不算
    """
    files: Tuple[FoundFile, ...]
    skipped: int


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

    def unpack(self, path: str) -> Unpacked:
        """解開一份壓縮檔裡的 PDF

        Args:
            path: 使用者的壓縮檔；只讀

        Returns:
            每一份 PDF，放在哪個資料夾裡從壓縮檔的名稱算起

        Raises:
            UnusableArchive: 有密碼、壞掉、裡面沒有 PDF，或太大
            OSError: 讀不到，或這台電腦寫不下
        """
        target = os.path.join(self._folder, uuid.uuid4().hex)
        try:
            with self._files.open_to_read(path) as source, zipfile.ZipFile(source) as archive:
                return self._unpack(archive, path, target)
        except (zipfile.BadZipFile, NotImplementedError, EOFError, ValueError, struct.error) as error:
            self._files.discard_directory(target)
            raise UnusableArchive(path, ArchiveProblem.BROKEN) from error
        except BaseException:
            self._files.discard_directory(target)
            raise

    def keep_only(self, paths: Collection[str]) -> None:
        """刪掉沒有人用的：裡面沒有一份在 paths 裡的

        Args:
            paths: 還沒匯入、還用得到的檔
        """
        if not self._files.directory_exists(self._folder):
            return
        for folder in self._files.list_entries(self._folder):
            if not any(is_inside(path, folder) for path in paths):
                self._files.discard_directory(folder)

    def _unpack(self, archive: zipfile.ZipFile, path: str, target: str) -> Unpacked:
        """unpack 的內裡：看完每一份的名稱與大小，才開始解"""
        entries = [
            (entry, inside) for entry, inside in zip(archive.infolist(), _names(archive.infolist()))
            if not entry.is_dir() and inside and not is_by_system(inside)
        ]
        scores = [(entry, inside) for entry, inside in entries if name_key(inside[-1]).endswith(PDF_EXTENSION) and not _is_link(entry)]
        if not scores:
            raise UnusableArchive(path, ArchiveProblem.EMPTY)
        if any(entry.flag_bits & _IS_ENCRYPTED for entry, _inside in scores):
            raise UnusableArchive(path, ArchiveProblem.ENCRYPTED)
        if len(scores) > self._most_files or sum(entry.file_size for entry, _inside in scores) > self._most_bytes:
            raise UnusableArchive(path, ArchiveProblem.TOO_BIG)
        name = os.path.splitext(os.path.basename(path))[0]
        found, broken = [], 0
        for number, (entry, inside) in enumerate(scores, start=1):
            place = os.path.join(target, str(number), _file_name(inside[-1]))
            try:
                with archive.open(entry) as content:
                    self._files.write_stream(place, content)
            except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError):
                broken += 1
                self._files.write_bytes(place, b"")  # 照樣列出來，寫打不開，不無聲少一份
            # 同名的兩份來源也要分得出來
            found.append(FoundFile(place, (name, *inside[:-1]), os.path.join(path, *inside[:-1], f"{number}", inside[-1])))
        if broken == len(scores):
            raise UnusableArchive(path, ArchiveProblem.BROKEN)
        return Unpacked(tuple(found), len(entries) - len(scores))


def _names(entries: Sequence[zipfile.ZipInfo]) -> List[Tuple[str, ...]]:
    """每一份在壓縮檔裡的（資料夾…，檔名）；磁碟代號、上一層這種不是名稱的拿掉"""
    unmarked = [_raw(entry) for entry in entries if not entry.flag_bits & _NAME_IS_UTF8]
    encoding = _encoding_of(unmarked)
    found = []
    for entry in entries:
        # filename 在 Windows 上會把 Big5 的第二個位元組當成斜線，要從原本的名稱讀
        name = entry.orig_filename if entry.flag_bits & _NAME_IS_UTF8 else _raw(entry).decode(encoding)
        levels = [level.strip() for level in _CONTROLS.sub("", name).replace("\\", "/").split("/")]
        found.append(tuple(
            level for place, level in enumerate(levels)
            if level and level not in RELATIVE_DIR_NAMES and not (place == 0 and re.fullmatch("[A-Za-z]:", level))
        ))
    return found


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
