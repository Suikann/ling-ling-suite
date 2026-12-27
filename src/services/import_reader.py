# -*- coding: utf-8 -*-
"""
讀進使用者選的檔、資料夾與壓縮檔，猜出要匯入的每一首

只讀：看有哪些 PDF、各有幾頁、打不打得開，不搬也不改；壓縮檔解到這台電腦的暫存資料夾（services/archives.py）。
哪幾個是同一首在 core/import_folders.py，檔名怎麼猜在 core/import_guess.py。

先 find 再一首一首 read：找有哪些首很快，問頁數才花時間，搬一整個舊譜庫時可以讀到一首列一首。

使用範例：
    reader = ImportReader(FileService(), archives)
    found = reader.find(["/home/me/四季.zip", "/home/me/望春風"])
    batches = [reader.read(batch) for batch in found.batches]
    found.skipped, found.refused                        # 略過幾個不是 PDF 的；用不了的壓縮檔
"""
import os
from collections import Counter
from dataclasses import dataclass, replace
from itertools import count
from typing import Callable, Dict, List, Sequence, Tuple

from core.constants import ARCHIVE_EXTENSION, PDF_EXTENSION
from core.import_draft import ImportBatch, ImportDraft, ScoreFile
from core.import_folders import FolderBatch, FoundFile, folder_batches, is_by_system
from core.paths import exact_path_key, name_key
from services.archives import ArchiveProblem, Archives, UnusableArchive
from services.file_service import FileService
from services.pdf_service import probe_pdf
from services.watch import Watch


@dataclass(frozen=True)
class RefusedArchive:
    """用不了的一份壓縮檔：在哪裡，為什麼"""
    path: str
    problem: ArchiveProblem

    @property
    def name(self) -> str:
        """檔名"""
        return os.path.basename(self.path)


@dataclass(frozen=True)
class FoundScores:
    """找到哪些首，還沒打開來看

    Attributes:
        batches: 一起放的一批一批
        skipped: 略過幾個不是 PDF 的；系統自己放的不算
        refused: 用不了的壓縮檔；其他的照樣讀
        is_loose: 只有幾份散的檔，不是資料夾也不是壓縮檔
    """
    batches: Tuple[FolderBatch, ...]
    skipped: int = 0
    refused: Tuple[RefusedArchive, ...] = ()
    is_loose: bool = False


@dataclass(frozen=True)
class ReadScores:
    """讀好的：每一批，其他同 FoundScores"""
    batches: Tuple[ImportBatch, ...]
    skipped: int = 0
    refused: Tuple[RefusedArchive, ...] = ()
    is_loose: bool = False


class ImportReader:
    """讀進使用者選的"""

    def __init__(self, files: FileService, archives: Archives):
        """
        Args:
            files: 檔案服務
            archives: 壓縮檔解到哪裡
        """
        self._files, self._archives = files, archives

    def find(self, paths: Sequence[str], watch: Watch = Watch()) -> FoundScores:
        """找出有哪些首

        Args:
            paths: 使用者選的檔、資料夾與壓縮檔
            watch: 人要不要停

        Raises:
            OSError: 有資料夾讀不到，或選的檔已經不在
            Stopped: 人說要停
        """
        with self._archives.reading() as unpacked:
            return self._found(paths, unpacked, watch)

    def read(self, batch: FolderBatch, tell: Callable[[], None] = lambda: None) -> ImportBatch:
        """打開一批裡的每一份看頁數，猜好每一首

        Args:
            batch: 哪一批
            tell: 每打開一份之前呼叫
        """
        def looked_at(file: FoundFile) -> ScoreFile:
            """一份有幾頁、打不打得開，連同放在這一首的哪個子資料夾"""
            tell()
            return replace(probed(file.path), folders=file.folders, origin=file.origin)
        return ImportBatch.guessed(batch.title, [
            (ImportDraft.guessed([looked_at(file) for file in group.files], group.title, group.scores), group.movement)
            for group in batch.groups
        ], batch.are_movements)

    def read_all(self, paths: Sequence[str], watch: Watch = Watch()) -> ReadScores:
        """找出有哪些首，每一首都讀好；參數與例外同 find"""
        with self._archives.reading() as unpacked:
            found = self._found(paths, unpacked, watch)
            total = sum(len(group.files) for batch in found.batches for group in batch.groups)
            place = count(1)
            batches = tuple(self.read(batch, lambda: watch.tell(next(place), total)) for batch in found.batches)
        return ReadScores(batches, found.skipped, found.refused, found.is_loose)

    def _found(self, paths: Sequence[str], unpacked: List[str], watch: Watch) -> FoundScores:
        """find 的內裡；unpacked 記下解開了哪些"""
        found: Dict[str, Tuple[int, FoundFile]] = {}  # 是不是同一份的鍵 → （在第幾堆，哪一份）
        skipped, refused, same_names = 0, [], Counter()
        for path in dict.fromkeys(paths):
            is_whole = self._files.directory_exists(path) or name_key(path).endswith(ARCHIVE_EXTENSION)
            name = name_key(_name(path) if self._files.directory_exists(path) else os.path.splitext(_name(path))[0])
            pile = same_names[name] if is_whole else 0  # 從兩個地方各放一個「四季」不是同一首，分在兩堆
            same_names[name] += is_whole
            if self._files.directory_exists(path):
                top = os.path.abspath(path)
                inside = [
                    (each, (_name(top), *os.path.relpath(each, top).split(os.sep)[:-1])) for each in self._files.walk_files(top)
                ]
            else:
                self._files.stamp(path)  # 已經不在的在這裡說，不當成不是 PDF
                inside = [(path, ())]
            for each, folders in inside:
                watch.tell()
                name = os.path.basename(each)
                if is_by_system((*folders[1:], name)):
                    continue
                if name_key(name).endswith(PDF_EXTENSION):
                    found.setdefault(exact_path_key(each), (pile, FoundFile(each, folders, each)))
                elif name_key(name).endswith(ARCHIVE_EXTENSION):
                    try:
                        opened = self._archives.unpack(each, unpacked, watch)
                    except UnusableArchive as error:
                        refused.append(RefusedArchive(each, error.problem))
                        continue
                    skipped += opened.skipped
                    found.update({
                        exact_path_key(file.origin): (pile, replace(file, folders=(*folders, *file.folders))) for file in opened.files
                    })
                else:
                    skipped += 1
        piles: Dict[int, List[FoundFile]] = {}
        for pile, file in sorted(found.values(), key=lambda each: name_key(os.path.splitext(os.path.basename(each[1].path))[0])):
            piles.setdefault(pile, []).append(file)
        batches = tuple(batch for pile in sorted(piles) for batch in folder_batches(piles[pile], _above(paths)))
        return FoundScores(batches, skipped, tuple(refused), not any(file.folders for _pile, file in found.values()))


def probed(path: str) -> ScoreFile:
    """一份 PDF 有幾頁、打不打得開"""
    probe = probe_pdf(path)
    return ScoreFile(path, probe.page_count, probe.defect.problem if probe.defect else None)


def _above(paths: Sequence[str]) -> str:
    """選的東西放在哪個資料夾裡（名稱）"""
    return _name(os.path.dirname(os.path.abspath(paths[0]))) if paths else ""


def _name(path: str) -> str:
    """路徑最後一層的名稱"""
    return os.path.basename(os.path.abspath(path))
