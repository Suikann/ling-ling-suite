# -*- coding: utf-8 -*-
"""
收進之後的資料夾：名稱跟著改，替新版本建立（FolderTodos）

收進時在同一個請求把要做的記在頁面紀錄工作表（core/catalog_folder_todo.py），寫好之後由 FolderTodos.finish 接著做，做好才刪掉
那筆：中途失敗、回應沒收到或泠靈關掉時，下次寫入或打開譜庫再呼叫一次就接著做。這裡只管還有哪些要做、做了怎麼記；
一個資料夾怎麼改名、建在哪裡是譜庫服務的規則（跟泠靈裡改曲目、新建版本相同），建立時傳進來。

FolderFollow 是一個要跟著改名的資料夾，EditionFolderIds 是建版本資料夾時預先要到的 ID，兩者譜庫服務的其他操作也用。

使用範例：
    from services.catalog_folder_service import FolderTodos
    todos = FolderTodos(writer, follow, scores, place)
    done = todos.finish(written)          # written 是 CatalogWriter.write 的結果
    report = done.noted(written.report)   # 哪些改了名、建好了，寫進要讓人看到的
"""
from dataclasses import dataclass, replace
from typing import Callable, Collection, Dict, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_PAGE_RECORD, SHEET_PIECES
from core.catalog_display import edition_folder_name, piece_folder_name
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_folder_todo import FolderRename, NewFolder, pending_folders, pending_renames
from core.catalog_models import Composer, Edition, Piece
from core.catalog_rows import numbered_models, read_models
from core.catalog_take_in_report import TakeInReport, TakenNote
from services.catalog_writer import WHOLE, CatalogBatch, CatalogWriter, Written

# 連不上時其他的資料夾也做不了
_UNREACHABLE = (CatalogErrorKind.OFFLINE, CatalogErrorKind.SIGN_IN)


class PendingRootFolder:
    """要在譜庫根目錄建立的「樂譜」或「雜項」：預先要到的 ID 記下來，重送時沿用

    建資料夾的回應沒收到、或建好了卻沒寫進社團設定時，以同一個物件再呼叫一次，Drive 回已經存在而取那一個，不建第二個。
    """

    def __init__(self, file_id: str = ""):
        """
        Args:
            file_id: 已經預先要到的 ID；空字串時需要才要
        """
        self.file_id = file_id


class EditionFolderIds:
    """建版本資料夾時預先要到的 Drive ID：回應沒收到而重送時 Drive 回已經存在，取那一個，不建第二個"""

    def __init__(self, scores: str = "", piece: str = "", edition: str = ""):
        """
        Args:
            scores: 還沒有「樂譜」時建它用的；空字串時需要才要
            piece: 曲目有第二個版本、還沒有曲目資料夾時建它用的
            edition: 版本資料夾本身
        """
        self.scores = PendingRootFolder(scores)
        self.piece = piece
        self.edition = edition

    @classmethod
    def reserved(cls, folder: NewFolder) -> "EditionFolderIds":
        """收進新版本時預先要到、記在頁面紀錄工作表的 ID"""
        return cls(folder.scores_id, folder.piece_folder_id, folder.folder_id)


class FolderFollow:
    """一個要跟著改名的資料夾：名稱是 old 其中一個（照改之前的資料取的）時改成 new

    Attributes:
        folder_ids: 版本資料夾的 Drive ID
        old: 照改之前的資料取的名稱；收進時上次還沒改好的也在裡面
        new: 照改之後的資料取的名稱
        piece: True 時改的是曲目資料夾（版本資料夾在曲目資料夾裡時改它的上層，否則版本資料夾本身就是曲目資料夾）；
            False 時改版本資料夾本身
        taken: 譜庫裡各版本記的資料夾 ID（認曲目資料夾時排除，同 piece_folder_of）
    """

    def __init__(
        self, folder_ids: Sequence[str], old: Collection[str], new: str, piece: bool, taken: Collection[str] = (),
    ):
        self.folder_ids = tuple(folder_ids)
        self.old = frozenset(old)
        self.new = new
        self.piece = piece
        self.taken = frozenset(taken)

    @property
    def needed(self) -> bool:
        """有沒有可能要改：有資料夾，而且改之後的名稱不同"""
        return bool(self.folder_ids) and bool(self.old - {self.new})

    @classmethod
    def of_piece(
        cls, piece_id: str, old: Collection[str], new: str, editions: Sequence[Edition],
    ) -> "FolderFollow":
        """一首曲目的曲目資料夾

        Args:
            piece_id: 曲目 ID
            old: 照改之前的資料取的名稱
            new: 照改之後的資料取的名稱
            editions: 譜庫裡全部的版本
        """
        folders = [e.drive_folder_id for e in editions if e.piece_id == piece_id and e.drive_folder_id]
        return cls(
            list(dict.fromkeys(folders)), old, new, piece=True, taken={e.drive_folder_id for e in editions if e.drive_folder_id},
        )

    @classmethod
    def of_edition(cls, edition: Edition, old: Collection[str], new: str) -> "FolderFollow":
        """一個版本的版本資料夾"""
        return cls([edition.drive_folder_id] if edition.drive_folder_id else [], old, new, piece=False)


@dataclass(frozen=True)
class FinishedFolders:
    """這次做了哪些

    Attributes:
        renamed: 改了名稱的曲目或版本（編號）
        created: 建好資料夾的新版本（編號）
        waiting: 還沒建好的新版本（編號），下次接著建
        error: 第一個做不成的錯誤；都做好時為 None
    """
    renamed: FrozenSet[str] = frozenset()
    created: FrozenSet[str] = frozenset()
    waiting: FrozenSet[str] = frozenset()
    error: Optional[CatalogError] = None

    def noted(self, report: TakeInReport) -> TakeInReport:
        """把資料夾改了名、建好了或還沒建好寫進收進的結果"""
        return replace(report, taken=tuple(
            replace(cell, notes=(*cell.notes, TakenNote.FOLDER_RENAMED)) if cell.folder_of in self.renamed else cell
            for cell in report.taken
        ), added=tuple(
            replace(row, notes=(*row.notes, TakenNote.FOLDER_CREATED)) if row.spot.row_id in self.created else
            replace(row, notes=(*row.notes, TakenNote.FOLDER_PENDING)) if row.spot.row_id in self.waiting else row
            for row in report.added
        ))


class FolderTodos:
    """頁面紀錄工作表記著的、還沒做的資料夾"""

    def __init__(
        self, writer: CatalogWriter, follow: Callable[[FolderFollow], bool], scores: Callable[[PendingRootFolder, str], str],
        place: Callable[[str, Piece, Edition, Sequence[Edition], Sequence[Composer], str, EditionFolderIds], str],
    ):
        """
        Args:
            writer: 寫入出口：做好的從頁面紀錄工作表刪掉，建好的記進版本
            follow: 改一個資料夾的名稱，回傳有沒有改到
            scores: （預先要到的 ID，欄位語言）→「樂譜」的 Drive ID，還沒有時建立
            place: （「樂譜」，曲目，版本，全部的版本，全部的作曲家，欄位語言，預先要到的 ID）→ 建好的版本資料夾
        """
        self._writer = writer
        self._follow = follow
        self._scores = scores
        self._place = place

    def finish(self, written: Written) -> FinishedFolders:
        """做完 written 裡還沒改名與建立的資料夾

        名稱取自現在的曲目與版本：資料夾還叫記下的其中一個名稱時才改。改好（或不必改）的從頁面紀錄工作表刪掉；
        刪不掉時下次再看一次，名稱已經不是舊的，不會再改。建好的 ID 記進版本與刪掉那筆在同一個請求裡，寫不進去時下次以同樣的
        ID 取已經建好的那個。只有一個資料夾做不成時，其他的照樣做。

        Args:
            written: 收進的寫入（CatalogWriter.write）
        """
        renamed, done, error = self._rename(written)
        made: Dict[NewFolder, str] = {}
        if written.folders and error is None:
            made, error = self._make(written)
        if done or made:
            try:
                self._writer.write(
                    lambda batch: _settle(batch, done, made), {SHEET_EDITIONS: WHOLE} if made else {},
                    {SHEET_PAGE_RECORD: WHOLE}, take_in=False,
                )
            except CatalogError as failure:
                if made:
                    error, made = error or failure, {}
        created = frozenset(folder.edition_id for folder, folder_id in made.items() if folder_id)
        waiting = frozenset(folder.edition_id for folder in written.folders) - created
        return FinishedFolders(frozenset(renamed), created, waiting, error)

    def _rename(self, written: Written) -> Tuple[Set[str], List[FolderRename], Optional[CatalogError]]:
        """（改到的曲目或版本，不必再看的，最後一個錯誤）"""
        renamed: Set[str] = set()
        done: List[FolderRename] = []
        error = None
        for rename in written.renames:
            follow = _rename_follow(rename, written)
            try:
                if follow is not None and self._follow(follow):
                    renamed.add(rename.target_id)
                done.append(rename)
            except CatalogError as failure:
                error = failure
                if failure.kind in _UNREACHABLE:
                    break
        return renamed, done, error

    def _make(self, written: Written) -> Tuple[Dict[NewFolder, str], Optional[CatalogError]]:
        """替新版本建立資料夾；同一首的幾個版本共用同一個曲目資料夾的 ID，還沒有「樂譜」時全部共用同一個「樂譜」的 ID

        Returns:
            （建好的 → 資料夾的 Drive ID，已經不必建的為空字串；第一個建不起來的錯誤，都建好時為 None）
        """
        pieces = {piece.id: piece for piece in read_models(written.tables[SHEET_PIECES], SHEET_PIECES, Piece)}
        composers = read_models(written.tables[SHEET_COMPOSERS], SHEET_COMPOSERS, Composer)
        editions = read_models(written.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)
        made: Dict[NewFolder, str] = {}
        piece_folder_ids: Dict[str, str] = {}
        error = scores = None
        for folder in written.folders:
            edition = next((e for e in editions if e.id == folder.edition_id), None)
            if edition is None or edition.piece_id not in pieces or edition.drive_folder_id.strip():
                made[folder] = ""
                continue
            ids = EditionFolderIds.reserved(folder)
            ids.piece = piece_folder_ids.setdefault(edition.piece_id, ids.piece)
            try:
                if scores is None:
                    scores = self._scores(ids.scores, written.locale)
                made[folder] = self._place(scores, pieces[edition.piece_id], edition, editions, composers, written.locale, ids)
            except CatalogError as failure:
                error = error or failure
                # 連「樂譜」都沒有時其他的也建不了
                if scores is None or failure.kind in _UNREACHABLE:
                    break
                continue
            editions = [replace(e, drive_folder_id=made[folder]) if e is edition else e for e in editions]
        return made, error


def _rename_follow(rename: FolderRename, written: Written) -> Optional[FolderFollow]:
    """收進時記下的資料夾照寫入之後的譜庫要怎麼改名；曲目或版本已不在、或名稱不必改時為 None"""
    editions = read_models(written.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)
    if rename.target_id == rename.piece_id:
        pieces = read_models(written.tables[SHEET_PIECES], SHEET_PIECES, Piece)
        piece = next((p for p in pieces if p.id == rename.target_id), None)
        if piece is None:
            return None
        composers = read_models(written.tables[SHEET_COMPOSERS], SHEET_COMPOSERS, Composer)
        name = piece_folder_name(piece, composers, written.locale)
        follow = FolderFollow.of_piece(piece.id, rename.names, name, editions)
    else:
        edition = next((e for e in editions if e.id == rename.target_id), None)
        if edition is None:
            return None
        follow = FolderFollow.of_edition(edition, rename.names, edition_folder_name(edition, written.locale))
    return follow if follow.needed else None


def _settle(batch: CatalogBatch, renamed: Sequence[FolderRename], made: Mapping[NewFolder, str]) -> None:
    """改好名與建好的資料夾從頁面紀錄工作表刪掉，建好的記進版本；這段期間又收進、名稱記得更多的留著

    Args:
        batch: 這次寫入
        renamed: 改好（或不必改）的
        made: 建好的 → 資料夾的 Drive ID；不必建的為空字串
    """
    for number, row in enumerate(batch.tables.get(SHEET_PAGE_RECORD, []), start=1):
        if any(rename in renamed for rename in pending_renames([row])) or any(f in made for f in pending_folders([row])):
            batch.delete(SHEET_PAGE_RECORD, number)
    folder_ids = {folder.edition_id: folder_id for folder, folder_id in made.items() if folder_id}
    if not folder_ids:
        return
    for row, edition in numbered_models(batch.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition):
        if edition.id in folder_ids and not edition.drive_folder_id.strip():
            batch.set(SHEET_EDITIONS, row, "drive_folder_id", folder_ids[edition.id])
