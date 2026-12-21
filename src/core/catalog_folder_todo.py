# -*- coding: utf-8 -*-
"""
收進之後還要做的 Drive 資料夾：名稱要跟著改的（FolderRename）與新版本還沒建立的（NewFolder）

Drive 不在試算表的請求裡，所以收進時在同一個請求把它們記在頁面紀錄工作表（「頁」欄是 RENAMES_PAGE、FOLDERS_PAGE），
做好才刪掉那筆：回應沒收到、失敗或泠靈中途關掉時，下次接著做。要建立的連同預先要到的 Drive ID 一起記，重做時建不出第二個。
照著做的是 services/catalog_folder_service.py。

使用範例：
    from core.catalog_folder_todo import pending_folders, pending_renames, record_renames
    record_renames(edits, [FolderRename("p1", "p1", ("花好月圓（黃貽鈞）",))])
    todo = pending_renames(rows)           # 頁面紀錄工作表的列裡還沒做的
"""
import json
from dataclasses import dataclass, replace
from typing import Callable, Iterable, List, Sequence, Tuple

from core.catalog_constants import SHEET_PAGE_RECORD
from core.catalog_edits import SheetEdits

# 頁面紀錄工作表的「頁」欄裡，記著還沒跟著改名的資料夾的列（不是頁的名稱）
RENAMES_PAGE = "資料夾改名"
# 同上，記著新版本還沒建立的資料夾的列
FOLDERS_PAGE = "建立資料夾"


@dataclass(frozen=True)
class FolderRename:
    """名稱要跟著改的資料夾：改名前先記下，改好才刪掉

    Attributes:
        target_id: 曲目或版本的編號
        piece_id: 屬於哪首曲目；跟 target_id 相同時改的是曲目資料夾，否則是版本資料夾
        names: 照收進之前的資料取的名稱；資料夾還叫其中一個時才改成現在的資料取的名稱（人取的名稱不動）
    """
    target_id: str
    piece_id: str
    names: Tuple[str, ...]

    def content(self) -> str:
        """寫進頁面紀錄內容欄的 JSON"""
        return json.dumps(list(self.names), ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class NewFolder:
    """新版本還沒建立的資料夾；ID 都是預先向 Drive 要到的，重做時取已經建好的那個

    Attributes:
        edition_id: 版本的編號
        piece_id: 屬於哪首曲目
        folder_id: 版本資料夾要用的 ID
        piece_folder_id: 要建曲目資料夾時用的 ID（曲目有兩個以上版本）
        scores_id: 還沒有「樂譜」時建立它用的 ID
    """
    edition_id: str
    piece_id: str
    folder_id: str = ""
    piece_folder_id: str = ""
    scores_id: str = ""

    def content(self) -> str:
        """寫進頁面紀錄內容欄的 JSON"""
        return json.dumps([self.folder_id, self.piece_folder_id, self.scores_id])


def pending_renames(rows: Iterable[Sequence[str]]) -> List[FolderRename]:
    """頁面紀錄工作表的列（編號、頁、曲目編號、內容）裡，還沒跟著改名的資料夾；內容看不懂的不要"""
    found = []
    for row in rows:
        if len(row) < 4 or row[1] != RENAMES_PAGE:
            continue
        try:
            names = tuple(str(name) for name in json.loads(row[3]))
        except (ValueError, TypeError):
            names = ()
        found.append(FolderRename(row[0], row[2], names))
    return found


def record_renames(edits: SheetEdits, renames: Sequence[FolderRename]) -> None:
    """把要跟著改名的資料夾記進頁面紀錄工作表；上次還沒改好的同一個資料夾，兩次的舊名稱都留著"""
    rows = edits.tables.get(SHEET_PAGE_RECORD, [])
    numbers = {row[0]: number for number, row in enumerate(rows, start=1) if len(row) > 1 and row[1] == RENAMES_PAGE}
    earlier = {rename.target_id: rename.names for rename in pending_renames(rows)}
    for rename in renames:
        merged = replace(rename, names=tuple(dict.fromkeys(earlier.get(rename.target_id, ()) + rename.names)))
        if rename.target_id in numbers:
            edits.set(SHEET_PAGE_RECORD, numbers[rename.target_id], "content", merged.content())
        else:
            edits.add(SHEET_PAGE_RECORD, {
                "id": rename.target_id, "page": RENAMES_PAGE, "piece_id": rename.piece_id, "content": merged.content(),
            })


def pending_folders(rows: Iterable[Sequence[str]]) -> List[NewFolder]:
    """頁面紀錄工作表的列裡，新版本還沒建立的資料夾；內容看不懂的重新要 ID"""
    found = []
    for row in rows:
        if len(row) < 4 or row[1] != FOLDERS_PAGE:
            continue
        try:
            folder_id, piece_folder_id, scores_id = (str(value) for value in json.loads(row[3]))
        except (ValueError, TypeError):
            folder_id = piece_folder_id = scores_id = ""
        found.append(NewFolder(row[0], row[2], folder_id, piece_folder_id, scores_id))
    return found


def record_folders(edits: SheetEdits, folders: Sequence[NewFolder], drive_ids: Callable[[int], List[str]]) -> None:
    """把新版本要建立的資料夾連同預先要到的 Drive ID 記進頁面紀錄工作表；沒有時不要 ID

    Args:
        edits: 這次寫入
        folders: 要建立的，還沒有 ID
        drive_ids: 向 Drive 要幾個 ID
    """
    if not folders:
        return
    scores_id, *ids = drive_ids(1 + 2 * len(folders))
    for index, folder in enumerate(folders):
        reserved = replace(folder, folder_id=ids[2 * index], piece_folder_id=ids[2 * index + 1], scores_id=scores_id)
        edits.add(SHEET_PAGE_RECORD, {
            "id": folder.edition_id, "page": FOLDERS_PAGE, "piece_id": folder.piece_id, "content": reserved.content(),
        })
