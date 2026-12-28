# -*- coding: utf-8 -*-
"""
檔案服務

提供檔案系統操作：列出、重新命名、建立目錄、原子寫入等。
"""
import ctypes
import errno
import hashlib
import json
import os
import shutil
import sys
import time
from enum import Enum
from typing import Any, BinaryIO, Callable, List, Tuple

from core.constants import (
    ATOMIC_WRITE_RETRIES, ATOMIC_WRITE_RETRY_INTERVAL, ATOMIC_WRITE_TEMP_SUFFIX, PDF_EXTENSION,
)

# 算 MD5、SHA-256 時一次讀多少位元組
_DIGEST_CHUNK_SIZE = 1024 * 1024
# renameat2 的參數：路徑照平常的算（AT_FDCWD），已經有就不換（RENAME_NOREPLACE）
_HERE, _NO_REPLACE = -100, 1


class EntryKind(Enum):
    """目錄裡的一項是什麼"""
    FOLDER = "folder"
    LINKED_FOLDER = "linked_folder"  # 連到別的目錄，可能繞回自己
    FILE = "file"
    OTHER = "other"                  # 連到的已經不在，或讀了可能一直等的（管線、裝置）


def rename_new(source: str, target: str) -> None:
    """改名，那裡已經有東西就不改，看與改是同一步（Linux 的 renameat2；FAT、exFAT 的隨身碟也行）

    Raises:
        FileExistsError: 已經有同名的
        OSError: 改不過去，或這個系統、那個磁碟做不到
    """
    rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None) if sys.platform == "linux" else None
    if rename is None:
        raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS), target)
    if rename(_HERE, os.fsencode(source), _HERE, os.fsencode(target), _NO_REPLACE):
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number), target)


class FileService:
    """檔案系統操作服務"""

    def rename_file(self, old_path: str, new_path: str) -> None:
        """重新命名（搬移）檔案並更新修改日期

        目的地已有另一個檔案時拒絕（POSIX 的 os.rename 會靜默覆蓋，Windows 則拋出，
        這裡讓兩者一致）；同一個檔案只改大小寫不算。
        同一磁碟內直接 rename；跨磁碟時先複製到 `<new_path>.part`，
        成功後再就位、刪除來源。任一步失敗都不會在目的地留下半成品。

        Args:
            old_path: 原始檔案路徑
            new_path: 新檔案路徑

        Raises:
            FileExistsError: 目的地已有另一個檔案
        """
        if self._is_another_file(old_path, new_path):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), new_path)
        try:
            os.rename(old_path, new_path)
        except OSError as e:
            if e.errno != errno.EXDEV:
                raise
            self._move_across_devices(old_path, new_path)
        os.utime(new_path)

    @staticmethod
    def _is_another_file(old_path: str, new_path: str) -> bool:
        """目的地是否已有不同於來源的檔案（來源不存在時交由 os.rename 回報）"""
        if not os.path.lexists(new_path) or not os.path.lexists(old_path):
            return False
        try:
            return not os.path.samefile(old_path, new_path)
        except OSError:
            return True

    @staticmethod
    def _move_across_devices(old_path: str, new_path: str) -> None:
        """以「複製到 .part 再就位」的方式跨磁碟搬移檔案"""
        part_path = new_path + ".part"
        try:
            shutil.copy2(old_path, part_path)
            os.replace(part_path, new_path)
        except BaseException:
            if os.path.exists(part_path):
                os.remove(part_path)
            raise
        os.remove(old_path)

    def read_json(self, path: str) -> Any:
        """讀取 JSON 檔

        Args:
            path: 檔案路徑

        Returns:
            解析後的資料

        Raises:
            OSError: 檔案讀不到
            ValueError: 內容不是合法的 JSON
        """
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def read_text(self, path: str) -> str:
        """讀取文字檔（UTF-8）

        Args:
            path: 檔案路徑

        Returns:
            檔案內容

        Raises:
            OSError: 檔案讀不到
            UnicodeDecodeError: 內容不是 UTF-8
        """
        with open(path, "r", encoding="utf-8") as f:
            return f.read()

    def read_bytes(self, path: str) -> bytes:
        """讀取整個檔案的內容

        Raises:
            OSError: 檔案讀不到
        """
        with open(path, "rb") as f:
            return f.read()

    def md5(self, path: str) -> str:
        """檔案內容的 MD5（十六進位，跟 Drive 的 md5Checksum 同一種寫法），分段讀取

        Raises:
            OSError: 檔案讀不到
        """
        return self._digest(path, hashlib.md5())

    def sha256(self, path: str) -> str:
        """檔案內容的 SHA-256（十六進位小寫），分段讀取

        Raises:
            OSError: 檔案讀不到
        """
        return self._digest(path, hashlib.sha256())

    @staticmethod
    def _digest(path: str, digest) -> str:
        """分段讀完檔案餵給 digest（hashlib 的雜湊物件），回傳十六進位的結果"""
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(_DIGEST_CHUNK_SIZE), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def copy_counting_md5(self, source: str, target: str) -> str:
        """把一份檔的內容抄到 target，同時算出它的 MD5；來源只讀一次，之後不再碰

        target 是還沒就位的暫存檔，寫完 fsync，再以 put_in_place 就位。父目錄不存在時先建立。

        Args:
            source: 要抄的檔；只讀
            target: 抄到哪裡，已有檔案時覆蓋

        Returns:
            內容的 MD5（寫法同 md5）

        Raises:
            OSError: 來源讀不到，或 target 寫不進去；target 可能留著寫到一半的
        """
        self.create_directory(os.path.dirname(target))
        digest = hashlib.md5()
        with open(source, "rb") as original, open(target, "wb") as copy:
            for chunk in iter(lambda: original.read(_DIGEST_CHUNK_SIZE), b""):
                digest.update(chunk)
                copy.write(chunk)
            copy.flush()
            os.fsync(copy.fileno())
        return digest.hexdigest()

    def put_in_place(self, temporary: str, target: str) -> None:
        """把寫好的暫存檔換到正式的位置，中途當掉時只會是還沒換或換好了；父目錄不存在時先建立

        Args:
            temporary: 寫好的暫存檔，要在同一個磁碟
            target: 正式的位置，已有檔案時蓋掉

        Raises:
            OSError: 換不過去；暫存檔留在原處
        """
        self.create_directory(os.path.dirname(target))
        self._replace_with_retry(temporary, target)

    def put_new(self, temporary: str, target: str) -> None:
        """把寫好的暫存檔換到正式的位置，但不蓋掉別人的：那裡已經有東西就不換。看有沒有與放上去是同一步，中間不會被別人搶先

        不分大小寫的磁碟上只差大小寫的也算已經有。沒有硬連結、換名時也不能說「已經有就不換」的磁碟（舊的系統、有的網路磁碟）上，中間當掉
        會留下一個空的、叫正式名稱的檔。

        Args:
            temporary: 寫好的暫存檔，要跟 target 在同一個資料夾
            target: 正式的位置

        Raises:
            FileExistsError: 已經有同名的；暫存檔留在原處，下面也是
            OSError: 換不過去
        """
        if os.name == "nt":
            self._retry_locked(lambda: os.rename(temporary, target))  # Windows 的不蓋掉已經有的
            return
        for step in (os.link, rename_new):  # 隨身碟的 FAT、有的網路磁碟沒有硬連結；os.rename 會直接蓋掉，不能用
            try:
                step(temporary, target)
            except FileExistsError:
                raise
            except OSError:
                continue
            self._remove_quietly(temporary)
            return
        os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY))  # 都不行：先佔住那個名稱再換上去
        try:
            os.replace(temporary, target)
        except OSError:
            self._remove_quietly(target)
            raise

    def write_json_atomic(self, path: str, data: Any) -> None:
        """將資料序列化為 JSON 並原子寫入

        Args:
            path: 目標檔案路徑
            data: 可序列化為 JSON 的資料
        """
        self.write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2))

    def write_text_atomic(self, path: str, text: str) -> None:
        """將文字原子寫入：磁碟上只會是完整的舊版或完整的新版

        父目錄不存在時先建立；先寫到同資料夾的暫名並 fsync，再以 os.replace() 就位。
        任一步失敗時清掉暫名（清不掉也不蓋過原始例外）、不動原檔。

        Args:
            path: 目標檔案路徑
            text: 要寫入的文字（UTF-8）
        """
        parent = os.path.dirname(path)
        if parent:
            self.create_directory(parent)
        temp_path = self.atomic_residue_path(path)
        try:
            with open(temp_path, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            self._replace_with_retry(temp_path, path)
        except BaseException:
            self._remove_quietly(temp_path)
            raise

    def write_bytes(self, path: str, content: bytes) -> None:
        """把位元組寫進檔案並 fsync；父目錄不存在時先建立，已有檔案時覆蓋。只用於程式自己的暫存檔

        Args:
            path: 檔案路徑
            content: 內容

        Raises:
            OSError: 寫不進去
        """
        parent = os.path.dirname(path)
        if parent:
            self.create_directory(parent)
        with open(path, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())

    def open_to_read(self, path: str) -> BinaryIO:
        """打開一份檔來讀，以 with 用完就關；給要跳著讀的（壓縮檔）

        Raises:
            OSError: 讀不到
        """
        return open(path, "rb")

    def write_stream(self, path: str, source: BinaryIO) -> None:
        """把 source 剩下的全部寫進檔案；父目錄不存在時先建立，已有檔案時覆蓋。只用於程式自己的暫存檔

        先寫成暫名，寫完才換上：寫到一半的不會留著，看到檔在就是完整的。

        Args:
            path: 檔案路徑
            source: 讀得到內容的

        Raises:
            OSError: 寫不進去；source 讀到一半丟出的例外照樣丟出
        """
        self.create_directory(os.path.dirname(path))
        temporary = f"{path}{ATOMIC_WRITE_TEMP_SUFFIX}"
        try:
            with open(temporary, "wb") as target:
                shutil.copyfileobj(source, target, _DIGEST_CHUNK_SIZE)
            self._replace_with_retry(temporary, path)
        except BaseException:
            self._remove_quietly(temporary)
            raise

    def append_text(self, path: str, text: str) -> None:
        """在文字檔結尾附加文字；檔案或父目錄不存在時先建立

        Args:
            path: 目標檔案路徑
            text: 要附加的文字（UTF-8，\n 寫成這個平台的換行）

        Raises:
            OSError: 寫不進去
        """
        parent = os.path.dirname(path)
        if parent:
            self.create_directory(parent)
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)

    def remove_atomic_residue(self, path: str) -> None:
        """清除原子寫入在目標旁留下的暫名（寫到一半當機的殘留）

        殘留不存在時什麼都不做；目標檔本身不動。

        Args:
            path: 原子寫入的目標檔案路徑
        """
        self._remove_quietly(self.atomic_residue_path(path))

    @staticmethod
    def atomic_residue_path(path: str) -> str:
        """原子寫入 path 時先寫的暫名；寫到一半當機時留在目標旁的就是它"""
        return path + ATOMIC_WRITE_TEMP_SUFFIX

    @staticmethod
    def _remove_quietly(path: str) -> None:
        """移除檔案；不存在或移除失敗都不拋出"""
        try:
            os.remove(path)
        except OSError:
            pass

    @classmethod
    def _replace_with_retry(cls, src: str, dst: str) -> None:
        """以 os.replace() 就位；遇 PermissionError（短暫鎖定）時重試數次再拋出"""
        cls._retry_locked(lambda: os.replace(src, dst))

    @staticmethod
    def _retry_locked(step: Callable[[], None]) -> None:
        """做一步；檔案剛好被別的程式鎖著（防毒軟體、檔案總管）時重試數次再拋出 PermissionError"""
        for attempt in range(ATOMIC_WRITE_RETRIES + 1):
            try:
                step()
                return
            except PermissionError:
                if attempt == ATOMIC_WRITE_RETRIES:
                    raise
                time.sleep(ATOMIC_WRITE_RETRY_INTERVAL)

    def create_directory(self, path: str) -> None:
        """建立目錄（含父目錄）

        Args:
            path: 目錄路徑
        """
        os.makedirs(path, exist_ok=True)

    def directory_exists(self, path: str) -> bool:
        """檢查目錄是否存在"""
        return os.path.isdir(path)

    def file_exists(self, path: str) -> bool:
        """檢查檔案是否存在

        Args:
            path: 檔案路徑

        Returns:
            是否存在
        """
        return os.path.isfile(path)

    def file_size(self, path: str) -> int:
        """檔案大小（位元組）

        Raises:
            OSError: 讀不到檔案資訊（例如檔案不存在）
        """
        return os.path.getsize(path)

    def stamp(self, path: str) -> Tuple[int, int]:
        """檔案的大小（位元組）與修改時間（奈秒）；內容沒改過時兩者都不變，拿來判斷要不要重算 MD5

        Raises:
            OSError: 讀不到檔案資訊（例如檔案不存在）
        """
        info = os.stat(path)
        return info.st_size, info.st_mtime_ns

    def file_exists_exact(self, path: str) -> bool:
        """檢查檔案是否存在且檔名大小寫完全相同

        不分大小寫的檔案系統上 isfile 分不出只改大小寫的檔案，這裡改比對目錄列表的實際名稱。

        Args:
            path: 檔案路徑

        Returns:
            是否存在且名稱完全相同
        """
        directory, name = os.path.split(path)
        try:
            with os.scandir(directory or ".") as entries:
                return any(entry.name == name and entry.is_file() for entry in entries)
        except OSError:
            return False

    def list_pdf_files(self, directory: str) -> List[str]:
        """列出目錄內的 PDF 檔案

        Args:
            directory: 目錄路徑

        Returns:
            PDF 檔案的完整路徑清單，按檔名排序
        """
        return self.list_files(directory, PDF_EXTENSION)

    def list_files(self, directory: str, extension: str) -> List[str]:
        """列出目錄內副檔名相符（不分大小寫）的檔案

        Args:
            directory: 目錄路徑
            extension: 副檔名（含點）

        Returns:
            檔案的完整路徑清單，按檔名排序
        """
        files = []
        for entry in os.scandir(directory):
            if entry.is_file() and entry.name.lower().endswith(extension.lower()):
                files.append(entry.path)
        files.sort(key=lambda p: os.path.basename(p).lower())
        return files

    def list_entries(self, directory: str) -> List[str]:
        """列出目錄內的所有項目（檔案與子目錄，不遞迴）

        Args:
            directory: 目錄路徑

        Returns:
            項目的完整路徑清單，按名稱排序
        """
        with os.scandir(directory) as entries:
            return sorted((entry.path for entry in entries), key=lambda p: os.path.basename(p).lower())

    def walk_files(self, directory: str) -> List[str]:
        """列出目錄底下全部的檔案，連同每一層子目錄裡的（不跟著連結走）

        Args:
            directory: 目錄路徑

        Returns:
            檔案的完整路徑清單

        Raises:
            OSError: 有一層讀不到
        """
        def give_up(error: OSError):
            """有一層讀不到時不默默略過"""
            raise error
        return [os.path.join(folder, name) for folder, _inside, names in os.walk(directory, onerror=give_up) for name in names]

    def list_level(self, directory: str) -> List[Tuple[str, EntryKind]]:
        """一個目錄裡直接有什麼：（完整路徑，是什麼），照名稱；不往下一層找

        Args:
            directory: 目錄路徑

        Raises:
            OSError: 讀不到
        """
        def kind_of(entry: os.DirEntry) -> EntryKind:
            """一項是什麼；指到目錄的連結（連同 Windows 的 junction）另外算，才不會繞圈"""
            try:
                if entry.is_dir():
                    is_link = entry.is_symlink() or getattr(entry, "is_junction", lambda: False)()
                    return EntryKind.LINKED_FOLDER if is_link else EntryKind.FOLDER
                return EntryKind.FILE if entry.is_file() else EntryKind.OTHER
            except OSError:
                return EntryKind.OTHER
        with os.scandir(directory) as entries:
            return sorted((entry.path, kind_of(entry)) for entry in entries)

    def has_subdirectories(self, directory: str) -> bool:
        """檢查目錄是否包含子目錄

        Args:
            directory: 目錄路徑

        Returns:
            是否包含子目錄
        """
        for entry in os.scandir(directory):
            if entry.is_dir():
                return True
        return False

    def list_subdirectories(self, directory: str) -> List[str]:
        """列出目錄內的子目錄

        Args:
            directory: 目錄路徑

        Returns:
            子目錄的完整路徑清單，按名稱排序
        """
        dirs = []
        for entry in os.scandir(directory):
            if entry.is_dir():
                dirs.append(entry.path)
        dirs.sort(key=lambda p: os.path.basename(p).lower())
        return dirs

    def delete_file(self, path: str) -> None:
        """將檔案移至資源回收桶"""
        self._move_to_trash(path)

    def remove_file(self, path: str) -> None:
        """直接刪除檔案，不進資源回收桶；只用於程式自己產生的檔案（紀錄、備份、寫到一半的輸出）

        Args:
            path: 檔案路徑

        Raises:
            OSError: 刪不掉（檔案不存在時為 FileNotFoundError）
        """
        os.remove(path)

    def delete_permanently(self, path: str) -> None:
        """永久刪除使用者的檔案，不進資源回收桶；只有清除本機檔案（確認譜庫裡有內容相同的一份之後）使用

        其他刪除使用者檔案的操作一律走資源回收桶（delete_file）。

        Args:
            path: 檔案路徑

        Raises:
            OSError: 刪不掉（檔案不存在時為 FileNotFoundError）
        """
        os.remove(path)

    def copy_file(self, source: str, target: str) -> None:
        """複製檔案（連同修改日期等中繼資料）；目的地已有檔案時覆蓋

        Args:
            source: 來源檔案
            target: 目的地
        """
        shutil.copy2(source, target)

    def discard_directory(self, path: str) -> None:
        """直接刪除目錄與其中的所有內容，不進資源回收桶；盡力而為、不拋出。只用於程式自己建立的暫用目錄

        Args:
            path: 目錄路徑
        """
        shutil.rmtree(path, ignore_errors=True)

    def delete_directory(self, path: str) -> None:
        """將整個目錄移至資源回收桶"""
        self._move_to_trash(path)

    @staticmethod
    def _move_to_trash(path: str) -> None:
        from send2trash import send2trash
        send2trash(path)

    def remove_empty_directory(self, path: str) -> None:
        """移除空目錄（若為空）

        Args:
            path: 目錄路徑
        """
        try:
            os.rmdir(path)
        except OSError:
            pass
