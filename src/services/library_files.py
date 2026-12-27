# -*- coding: utf-8 -*-
"""
Drive 上的一個檔或資料夾是不是這個譜庫的

不在譜庫資料夾裡的都是人自己的：人在試算表上貼了自己資料夾的連結，或把泠靈傳的檔搬走了。泠靈不丟、不改內容、不改名、不搬。只在這裡判斷，
要動 Drive 上登記的檔、版本的資料夾之前都先問它。

在譜庫裡的是「樂譜」底下的，不管隔幾層；還有舊的泠靈直接放在根資料夾裡的版本的資料夾。根資料夾的其他地方（「雜項」、散著的檔）是人的。

使用範例：
    library = LibraryFiles()                                    # 一輪一個：看過的資料夾不重問，人之後搬走的下一輪再看
    library.holds(service, file, edition_folders(state.rows))
"""
from typing import TYPE_CHECKING, Collection, Dict, FrozenSet, Iterable, Optional

from core.catalog_constants import SHEET_EDITIONS
from core.catalog_models import DriveFile
from core.catalog_rows import Rows

if TYPE_CHECKING:
    from services.catalog_service import CatalogService

# 往上最多看幾層
_DEPTH = 12


def edition_folders(rows: Rows) -> FrozenSet[str]:
    """版本登記的每一個資料夾"""
    return frozenset(row["drive_folder_id"] for row in rows[SHEET_EDITIONS].values() if row["drive_folder_id"])


class LibraryFiles:
    """這個譜庫的資料夾，與看過的每一個資料夾在哪裡；可以在任何執行緒用"""

    def __init__(self, scores: Optional[str] = None, root: Optional[str] = None):
        """
        Args:
            scores: 「樂譜」的 Drive ID；還不知道時省略，用到時才問
            root: 譜庫根資料夾的 Drive ID；省略時照服務的
        """
        self._scores, self._root = scores, root
        self._above: Dict[str, str] = {}    # 資料夾 → 上一層；沒有、看不到的是空字串

    def note(self, files: Iterable[DriveFile]) -> None:
        """列出來時順便看到的資料夾在哪裡，不必再問"""
        self._above.update((each.id, next(iter(each.parents), "")) for each in files if each.is_folder)

    def holds(self, service: "CatalogService", file: DriveFile, editions: Collection[str]) -> bool:
        """這個檔或資料夾是不是這個譜庫的

        Args:
            service: 接好的服務
            file: 它在 Drive 上現在的樣子
            editions: 版本登記的資料夾（edition_folders）；剛從譜庫刪掉的也算的話，由呼叫端加進來

        Raises:
            CatalogError: 讀不到
        """
        if file.is_folder:
            self.note((file,))
            return self.holds_folder(service, file.id, editions)
        return self.holds_folder(service, next(iter(file.parents), ""), editions)

    def holds_folder(self, service: "CatalogService", folder_id: str, editions: Collection[str]) -> bool:
        """同 holds，只知道資料夾的 ID；「樂譜」自己也算"""
        if self._scores is None:
            self._scores = service.known_scores_folder()
        root, is_edition = service.root_folder_id if self._root is None else self._root, False
        for _level in range(_DEPTH):
            if not folder_id:
                return False
            if folder_id == self._scores:
                return True
            if folder_id == root:
                return is_edition
            is_edition = is_edition or folder_id in editions
            if folder_id not in self._above:
                folder = service.drive_file(folder_id)
                self._above[folder_id] = next(iter(folder.parents), "") if folder is not None else ""
            folder_id = self._above[folder_id]
        return False
