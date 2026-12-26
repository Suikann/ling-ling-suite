# -*- coding: utf-8 -*-
"""
讀進使用者選的檔與資料夾，猜出要匯入的一首

只讀：看有哪些 PDF、各有幾頁、打不打得開，不搬也不改。猜的規則在 core/import_guess.py。

使用範例：
    draft = read_scores(FileService(), ["/home/me/望春風"])
    draft.title, len(draft.files), draft.skipped
"""
import os
from typing import List, Sequence

from core.constants import PDF_EXTENSION
from core.import_draft import ImportDraft, ScoreFile
from core.paths import exact_path_key, name_key
from services.file_service import FileService
from services.pdf_service import probe_pdf

# 系統自己放在資料夾裡的檔，不是使用者的，不算略過
_BY_SYSTEM = ("thumbs.db", "desktop.ini")


def read_scores(files: FileService, paths: Sequence[str]) -> ImportDraft:
    """讀進一首：資料夾連同每一層子資料夾裡的 PDF，與散的 PDF，都是同一首的

    Args:
        files: 檔案服務
        paths: 使用者選的檔與資料夾

    Returns:
        猜好的一首；一份 PDF 都沒有時 files 是空的

    Raises:
        OSError: 有資料夾讀不到，或選的檔已經不在
    """
    found: List[str] = []
    for path in paths:
        if files.directory_exists(path):
            found += files.walk_files(path)
        else:
            files.stamp(path)  # 已經不在的在這裡說，不當成不是 PDF
            found.append(path)
    found = [path for path in found if not _is_by_system(os.path.basename(path))]
    scores = {exact_path_key(path): path for path in found if name_key(path).endswith(PDF_EXTENSION)}
    ordered = sorted(scores.values(), key=lambda path: name_key(os.path.splitext(os.path.basename(path))[0]))
    return ImportDraft.guessed(
        [_probed(path) for path in ordered], _folder_name(paths, files),
        sum(not name_key(path).endswith(PDF_EXTENSION) for path in found),
    )


def _probed(path: str) -> ScoreFile:
    """一份 PDF 有幾頁、打不打得開"""
    probe = probe_pdf(path)
    return ScoreFile(path, probe.page_count, probe.defect.problem if probe.defect else None)


def _folder_name(paths: Sequence[str], files: FileService) -> str:
    """這些檔在哪個資料夾：選的資料夾，沒有選資料夾時是第一份檔所在的"""
    folder = next((path for path in paths if files.directory_exists(path)), os.path.dirname(paths[0]) if paths else "")
    return os.path.basename(os.path.abspath(folder))


def _is_by_system(name: str) -> bool:
    """系統自己放的：隱藏檔（.DS_Store、._望春風.pdf）、縮圖快取"""
    return name.startswith(".") or name_key(name) in _BY_SYSTEM
