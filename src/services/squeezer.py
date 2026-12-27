# -*- coding: utf-8 -*-
"""
在另一個行程壓縮一份譜，新視窗用

壓縮與檢查都是 services/compression_service.py 做的，這裡只換個地方跑：它整份做完才放開 PyMuPDF 的鎖，畫圖時也不放開 Python 的
全域鎖，放在主視窗的行程裡，壓一份大的總譜那幾十秒，畫面會一直頓。另一個行程也隨時停得下來，不必等到頁與頁之間。

一次壓一份，後面的排隊。壓好的檔留在暫存資料夾裡自己的那一格，決定用不用之後呼叫 discard。

使用範例：
    squeezer = Squeezer()
    squeeze = squeezer.start(core.score_path(md5), told)   # told 收到 CompressionProgress，最後是 CompressionResult
    squeeze.cancel()
    squeezer.close()
"""
import multiprocessing
import os
import threading
import uuid
from multiprocessing.connection import Connection, wait
from typing import Any, Callable, List, Optional, Union

from core.constants import COMPRESS_SIZE_LIMIT, TEMP_DIR, CompressionProblem, CompressionStatus
from services.compression_service import CompressionProgress, CompressionResult, CompressionService
from services.file_service import FileService

# 告訴畫面做到哪裡，最後是結果；在背後的執行緒呼叫
Told = Callable[[Union[CompressionProgress, CompressionResult]], Any]


class Squeeze:
    """一份正在壓縮、排隊或壓好了的；由 Squeezer.start 建"""

    def __init__(self, source: str, folder: str, size_limit: int, files: FileService, told: Told, turn: threading.Lock):
        """
        Args:
            source: 要壓縮的檔，不改動
            folder: 暫存資料夾裡自己的那一格
            size_limit: 大小上限（位元組）
            files: 檔案服務
            told: 告訴畫面做到哪裡
            turn: 輪到自己時拿著，一次一份
        """
        self._source, self._folder, self._size_limit = source, folder, size_limit
        self._files, self._told, self._turn = files, told, turn
        self._lock = threading.Lock()  # 停下來與開行程、通知不同時做
        self._is_cancelled = self._is_over = False
        self._process: Optional[multiprocessing.Process] = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        """不壓了，壓好的也丟掉；馬上回來，之後不再通知。呼叫幾次都可以"""
        with self._lock:
            self._is_cancelled = True
            is_over = self._is_over
            if self._process is not None:
                self._process.terminate()
        if is_over:
            self.discard()

    def discard(self) -> None:
        """丟掉壓好的檔：抄進譜庫了，或決定不用"""
        self._files.discard_directory(self._folder)

    def join(self) -> None:
        """等背後收拾完"""
        self._thread.join()

    # --- 背後的執行緒 ---

    def _run(self) -> None:
        """輪到自己才壓；停下來的丟掉壓到一半的"""
        with self._turn:
            result = None if self._is_cancelled else self._squeezed()
        if result is not None:
            self._tell(result)
        with self._lock:
            self._is_over, is_cancelled = True, self._is_cancelled
        if is_cancelled:
            self.discard()

    def _tell(self, news: Union[CompressionProgress, CompressionResult]) -> None:
        """告訴畫面；停下來之後不再說"""
        with self._lock:
            if not self._is_cancelled:
                self._told(news)

    def _squeezed(self) -> CompressionResult:
        """在另一個行程壓，一邊告訴畫面做到哪裡；行程開不起來、中途沒了也是沒壓成"""
        context = multiprocessing.get_context("spawn")  # 同畫譜的行程：每個平台都從頭跑起
        ours, theirs = context.Pipe(duplex=False)
        process = context.Process(target=_squeeze, args=(theirs, self._source, self._folder, self._size_limit), daemon=True)
        try:
            with self._lock:
                if self._is_cancelled:
                    return self._failed()
                process.start()
                self._process = process
            theirs.close()  # 只剩行程那一頭拿著，它結束時這裡才讀得出來
            while True:
                if ours not in wait([ours, process.sentinel]) and not ours.poll():
                    return self._failed()
                news = ours.recv()
                if isinstance(news, CompressionResult):
                    return news
                self._tell(news)
        except (OSError, EOFError) as error:
            return self._failed(str(error))
        finally:
            with self._lock:
                started, self._process = self._process, None
            if started is not None:
                started.join()  # 收拾完才結束；Windows 上它還拿著的檔刪不掉
            ours.close()

    def _failed(self, detail: str = "") -> CompressionResult:
        """沒壓成"""
        return CompressionResult(
            self._source, CompressionStatus.FAILED, 0, problem=CompressionProblem.WRITE_FAILED, detail=detail,
        )


class Squeezer:
    """一次壓一份"""

    def __init__(self, files: Optional[FileService] = None, temp_dir: str = TEMP_DIR, size_limit: int = COMPRESS_SIZE_LIMIT):
        """
        Args:
            files: 檔案服務；省略時用平常的
            temp_dir: 暫存資料夾
            size_limit: 大小上限（位元組）；華夏收得下多大
        """
        self._files, self._temp_dir, self.size_limit = files or FileService(), temp_dir, size_limit
        self._turn = threading.Lock()
        self._all: List[Squeeze] = []

    def start(self, source: str, told: Told) -> Squeeze:
        """壓一份；前面還有時排隊

        Args:
            source: 要壓縮的檔，不改動
            told: 告訴畫面做到哪裡（CompressionProgress），最後是結果（CompressionResult）；在背後的執行緒呼叫
        """
        squeeze = Squeeze(source, os.path.join(self._temp_dir, uuid.uuid4().hex), self.size_limit, self._files, told, self._turn)
        self._all.append(squeeze)
        return squeeze

    def close(self) -> None:
        """都不壓了，壓好還沒決定的也丟掉；收拾完才回來"""
        for squeeze in self._all:
            squeeze.cancel()
        for squeeze in self._all:
            squeeze.join()
        self._all.clear()


def _squeeze(pipe: Connection, source: str, folder: str, size_limit: int) -> None:
    """在另一個行程裡壓一份

    Args:
        pipe: 告訴主視窗的那一頭
        source: 要壓縮的檔
        folder: 壓好的放在哪個資料夾底下
        size_limit: 大小上限（位元組）
    """
    try:
        result = CompressionService(FileService(), folder, size_limit).compress(source, on_progress=pipe.send)
    except Exception as error:
        result = CompressionResult(source, CompressionStatus.FAILED, 0, problem=CompressionProblem.WRITE_FAILED, detail=str(error))
    pipe.send(result)
