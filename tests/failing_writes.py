# -*- coding: utf-8 -*-
"""
寫不進去、或寫到一半當掉的檔案服務

FailingWrites 模擬檔案被鎖住或位置唯讀：原子寫入或附加到指定檔案時失敗，其餘照常。
CrashingWrites 模擬寫到一半當掉（停電、強制結束）：第幾步停下，暫名與寫到一半的檔都留在磁碟上。
SlowCopies 模擬抄檔很久：停在那裡，直到放行，或程式在這時結束。
FullDisk 模擬磁碟滿了：一個資料夾放到這麼大就再也寫不進去，刪掉一些才寫得進去。
Meanwhile 模擬寫檔的時候別的程式也在動：第幾份抄好、還沒換上去時做一件事，或丟出系統會丟的錯誤。
注入給要測寫入失敗的服務，不必替換全域常數或私有成員。

使用範例：
    from failing_writes import FailingWrites
    file_service = FailingWrites(preferences_path)
    preferences = PreferencesService(preferences_path, file_service)

    with self.assertRaises(Crash):
        CatalogCore(folder, CrashingWrites(3), LOCALE_ZH_TW).import_piece(chosen)
"""
import errno
import os
import sys
import threading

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

    def unblock(self) -> None:
        """都寫得進去了"""
        self._blocked.clear()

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


class FullDisk(FileService):
    """只放得下這麼多的檔案服務"""

    def __init__(self, folder: str, capacity: int):
        """
        Args:
            folder: 算哪個資料夾裡的
            capacity: 最多放得下多少位元組
        """
        super().__init__()
        self._folder, self.capacity = folder, capacity  # 測試之後可以改大：人清出空間了

    def _check_room(self, size: int) -> None:
        """再放 size 位元組就滿了時拋出 OSError"""
        kept = [os.path.join(folder, name) for folder, _inside, names in os.walk(self._folder) for name in names]
        used = sum(os.path.getsize(path) for path in kept)
        if used + size > self.capacity:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    def copy_counting_md5(self, source, target) -> str:
        """放得下才抄"""
        self._check_room(self.file_size(source))
        return super().copy_counting_md5(source, target)

    def write_text_atomic(self, path, text) -> None:
        """放得下才寫；換上去之前新舊兩份都在"""
        self._check_room(len(text.encode()))
        super().write_text_atomic(path, text)

    def write_bytes(self, path, content) -> None:
        """從 Google 抄下來的，放不下時失敗"""
        self._check_room(len(content))
        super().write_bytes(path, content)


class Meanwhile(FileService):
    """抄檔時中間插進一件事的檔案服務"""

    def __init__(self, **happenings):
        """
        Args:
            happenings: copy_2 是第二次抄檔、every 是每一次：抄好、還沒換上去時以暫存檔的路徑呼叫；給例外時是那一份寫不進去
        """
        super().__init__()
        self.happenings = happenings
        self.copied = 0

    def copy_counting_md5(self, source, target) -> str:
        """照常抄，再做那件事"""
        self.copied += 1
        happening = self.happenings.get(f"copy_{self.copied}") or self.happenings.get("every")
        if isinstance(happening, OSError):
            raise happening
        md5 = super().copy_counting_md5(source, target)
        if happening is not None:
            happening(target)
        return md5


class SlowCopies(FileService):
    """抄檔時停住的檔案服務，用來在匯入到一半時做別的事"""

    def __init__(self):
        """一開始就會停住"""
        super().__init__()
        self._go_on, self._dead = threading.Event(), False
        self.waiting, self.ended = threading.Event(), threading.Event()

    def copy_counting_md5(self, source, target) -> str:
        """停住，等放行"""
        self.waiting.set()
        self._go_on.wait(30)
        if self._dead:
            self.ended.set()
            raise SystemExit()  # 執行緒就停在這裡，後面的收拾都不會做
        return super().copy_counting_md5(source, target)

    def release(self) -> None:
        """放行，照常做完"""
        self._go_on.set()

    def end_process(self) -> None:
        """程式結束了：抄到一半的不再往下做"""
        self._dead = True
        self._go_on.set()
        self.ended.wait(30)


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
