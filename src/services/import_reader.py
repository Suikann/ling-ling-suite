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
    reader.read_together(["/home/me/補的"])             # 全部當成同一首
"""
import os
from dataclasses import dataclass, replace
from typing import List, Sequence, Tuple

from core.constants import ARCHIVE_EXTENSION, PDF_EXTENSION
from core.import_draft import ImportBatch, ImportDraft, ScoreFile
from core.import_folders import FolderBatch, FolderGroup, FoundFile, folder_batches, is_by_system
from core.paths import exact_path_key, name_key
from services.archives import ArchiveProblem, Archives, UnusableArchive
from services.file_service import FileService
from services.pdf_service import probe_pdf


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
    """
    batches: Tuple[FolderBatch, ...]
    skipped: int = 0
    refused: Tuple[RefusedArchive, ...] = ()


@dataclass(frozen=True)
class ReadScores:
    """讀好的：每一批，其他同 FoundScores"""
    batches: Tuple[ImportBatch, ...]
    skipped: int = 0
    refused: Tuple[RefusedArchive, ...] = ()


class ImportReader:
    """讀進使用者選的"""

    def __init__(self, files: FileService, archives: Archives):
        """
        Args:
            files: 檔案服務
            archives: 壓縮檔解到哪裡
        """
        self._files, self._archives = files, archives

    def find(self, paths: Sequence[str]) -> FoundScores:
        """找出有哪些首

        Args:
            paths: 使用者選的檔、資料夾與壓縮檔

        Raises:
            OSError: 有資料夾讀不到，或選的檔已經不在
        """
        found, skipped, refused = self._listed(paths)
        return FoundScores(tuple(folder_batches(found, _above(paths))), skipped, refused)

    def read(self, batch: FolderBatch) -> ImportBatch:
        """打開一批裡的每一份看頁數，猜好每一首"""
        return ImportBatch.guessed(batch.title, [
            (ImportDraft.guessed([_probed(file) for file in group.files], group.title, scores=group.scores), group.movement)
            for group in batch.groups
        ], batch.are_movements)

    def read_all(self, paths: Sequence[str]) -> ReadScores:
        """找出有哪些首，每一首都讀好；例外同 find"""
        found = self.find(paths)
        return ReadScores(tuple(self.read(batch) for batch in found.batches), found.skipped, found.refused)

    def read_together(self, paths: Sequence[str]) -> Tuple[ImportDraft, ReadScores]:
        """全部當成同一首，不管放在幾個資料夾裡；一份 PDF 都沒有時 files 是空的。例外同 find

        Returns:
            猜好的一首；略過的與用不了的
        """
        found, skipped, refused = self._listed(paths)
        whole = FolderGroup(_folder_name(paths, self._files), tuple(
            replace(file, folders=file.folders[1:]) for file in found
        ))
        draft = ImportDraft.guessed([_probed(file) for file in whole.files], whole.title, skipped, whole.scores)
        return draft, ReadScores((), skipped, refused)

    def _listed(self, paths: Sequence[str]) -> Tuple[List[FoundFile], int, Tuple[RefusedArchive, ...]]:
        """每一份 PDF（同一份只列一次，照檔名的先後），略過幾個，用不了的壓縮檔"""
        found, skipped, refused = {}, 0, []
        for path in paths:
            if self._files.directory_exists(path):
                top = os.path.abspath(path)
                inside = [
                    (each, (_name(top), *os.path.relpath(each, top).split(os.sep)[:-1])) for each in self._files.walk_files(top)
                ]
            else:
                self._files.stamp(path)  # 已經不在的在這裡說，不當成不是 PDF
                inside = [(path, ())]
            for each, folders in inside:
                name = os.path.basename(each)
                if is_by_system((*folders[1:], name)):
                    continue
                if name_key(name).endswith(PDF_EXTENSION):
                    found.setdefault(exact_path_key(each), FoundFile(each, folders, each))
                elif name_key(name).endswith(ARCHIVE_EXTENSION):
                    try:
                        unpacked = self._archives.unpack(each)
                    except UnusableArchive as error:
                        refused.append(RefusedArchive(each, error.problem))
                        continue
                    skipped += unpacked.skipped
                    found.update({
                        exact_path_key(file.origin): replace(file, folders=(*folders, *file.folders)) for file in unpacked.files
                    })
                else:
                    skipped += 1
        ordered = sorted(found.values(), key=lambda file: name_key(os.path.splitext(os.path.basename(file.path))[0]))
        return ordered, skipped, tuple(refused)


def probed(path: str) -> ScoreFile:
    """一份 PDF 有幾頁、打不打得開"""
    probe = probe_pdf(path)
    return ScoreFile(path, probe.page_count, probe.defect.problem if probe.defect else None)


def _probed(file: FoundFile) -> ScoreFile:
    """同 probed，連同放在這一首的哪個子資料夾"""
    return replace(probed(file.path), folders=file.folders, origin=file.origin)


def _above(paths: Sequence[str]) -> str:
    """選的東西放在哪個資料夾裡（名稱）"""
    return _name(os.path.dirname(os.path.abspath(paths[0]))) if paths else ""


def _folder_name(paths: Sequence[str], files: FileService) -> str:
    """當成同一首時的資料夾名稱：選的資料夾或壓縮檔，沒有時是第一份檔所在的"""
    whole = next((
        path for path in paths if files.directory_exists(path) or name_key(path).endswith(ARCHIVE_EXTENSION)
    ), None)
    return _above(paths) if whole is None else _name(whole) if files.directory_exists(whole) else os.path.splitext(_name(whole))[0]


def _name(path: str) -> str:
    """路徑最後一層的名稱"""
    return os.path.basename(os.path.abspath(path))
