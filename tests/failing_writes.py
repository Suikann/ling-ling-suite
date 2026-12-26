# -*- coding: utf-8 -*-
"""
寫不進去、或寫到一半當掉的檔案服務

FailingWrites 模擬檔案被鎖住或位置唯讀：原子寫入或附加到指定檔案時失敗，其餘照常。
CrashingWrites 模擬寫到一半當掉（停電、強制結束）：第幾步停下，暫名與寫到一半的檔都留在磁碟上。
注入給要測寫入失敗的服務，不必替換全域常數或私有成員。

使用範例：
    from failing_writes import FailingWrites
    file_service = FailingWrites(preferences_path)
    preferences = PreferencesService(preferences_path, file_service)

    with self.assertRaises(Crash):
        CatalogCore(folder, CrashingWrites(3), LOCALE_ZH_TW).import_piece(chosen)
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from core.paths import path_key
from services.file_service import FileService


class FailingWrites(FileService):
    """原子寫入或附加到指定檔案時拋出 OSError 的檔案服務"""

    def __init__(self, *blocked: str):
        super().__init__()
        self._blocked = {path_key(p) for p in blocked}

    def block(self, path: str) -> None:
        """之後寫入 path 一律失敗"""
        self._blocked.add(path_key(path))

    def write_text_atomic(self, path, text) -> None:
        """寫入被擋下的檔案時拋出 OSError，其餘照常原子寫入"""
        if path_key(path) in self._blocked:
            raise OSError(f"read-only: {path}")
        super().write_text_atomic(path, text)

    def write_json_atomic(self, path, data) -> None:
        """寫入被擋下的檔案時拋出 OSError，其餘照常原子寫入"""
        if path_key(path) in self._blocked:
            raise OSError(f"read-only: {path}")
        super().write_json_atomic(path, data)

    def append_text(self, path, text) -> None:
        """附加到被擋下的檔案時拋出 OSError，其餘照常附加"""
        if path_key(path) in self._blocked:
            raise OSError(f"read-only: {path}")
        super().append_text(path, text)


class Crash(BaseException):
    """程式在這裡當掉；不是 Exception，一般的錯誤處理攔不住"""


class CrashingWrites(FileService):
    """寫到第幾步就當掉的檔案服務

    一份檔抄到一半、抄完、換到正式的位置，與內容的暫名寫好、換上去，各算一步。當掉之後什麼都不再寫、不再刪，
    留在磁碟上的就是當下的樣子。
    """

    def __init__(self, crash_at: int):
        """
        Args:
            crash_at: 做到第幾步時當掉，從 1 起算
        """
        super().__init__()
        self._left = crash_at
        self.crashed = False

    def _step(self) -> None:
        """又做了一步；輪到時當掉"""
        self._left -= 1
        if self._left == 0:
            self.crashed = True
        if self.crashed:
            raise Crash()

    def copy_counting_md5(self, source, target) -> str:
        """抄到一半與抄完各算一步"""
        half = self.read_bytes(source)
        self.write_bytes(target, half[:len(half) // 2])
        self._step()
        md5 = super().copy_counting_md5(source, target)
        self._step()
        return md5

    def _replace_with_retry(self, src, dst) -> None:
        """換上去之前與之後各算一步"""
        self._step()
        super()._replace_with_retry(src, dst)
        self._step()

    def _remove_quietly(self, path) -> None:
        """當掉之後不會再收拾"""
        if not self.crashed:
            super()._remove_quietly(path)

    def remove_file(self, path) -> None:
        """當掉之後不會再收拾"""
        if not self.crashed:
            super().remove_file(path)
