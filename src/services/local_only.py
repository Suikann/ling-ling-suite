# -*- coding: utf-8 -*-
"""
沒登入時用的那一份（LOCAL_ONLY_CATALOG），接上 Google 的譜庫之後當成來源：只讀，另外記著要併進哪一個譜庫、那裡放過哪些

怎麼併進去在 services/catalog_arrivals.py。

使用範例：
    local = LocalOnly(os.path.join(LOCAL_CATALOGS_DIR, LOCAL_ONLY_CATALOG), FileService())
    local.source.pieces
    local.claim(Home(spreadsheet_id, root_folder_id))        # 放之前先記
"""
import os
from functools import cached_property
from typing import Any, Dict, Mapping, NamedTuple, Optional

from core.catalog_arrivals import Source
from core.catalog_state import CatalogState
from services.file_service import FileService
from services.local_catalog import LocalCatalog, Peeked

# 記著要併進哪一個譜庫的檔，與裡面的鍵
_HOME, _SPREADSHEET, _ROOT, _BROUGHT = "home.json", "spreadsheet", "root", "brought"


class Home(NamedTuple):
    """併進哪一個譜庫：譜庫目錄與根資料夾的 ID"""
    spreadsheet_id: str
    root_folder_id: str


class LocalOnly:
    """沒登入時用的那一份；接上 Google 的譜庫之後才建一個，那時沒有人會再改它"""

    def __init__(self, folder: str, files: FileService):
        """
        Args:
            folder: 那一份在這台電腦的資料夾；沒有也可以
            files: 檔案服務
        """
        self._folder, self._files = folder, files
        self._store = LocalCatalog(folder, files)

    @cached_property
    def _kept(self) -> Optional[Peeked]:
        """那一份的內容；沒有、讀不出來時為 None"""
        return self._store.peek()

    @cached_property
    def source(self) -> Source:
        """有哪些東西；沒有那一份，或讀不出來時是空的"""
        kept = self._kept
        return Source(kept.state if kept else CatalogState.empty(""), kept.drafts if kept else ())

    @property
    def trouble_path(self) -> str:
        """有那一份、卻讀不出來時，檔案在哪裡（不動它）；沒事時為空字串"""
        return self._store.content_path if self._kept is None else ""

    # --- 併進哪一個 ---

    @property
    def home(self) -> Optional[Home]:
        """記著要併進哪一個譜庫；還沒併過，或記的讀不懂時為 None"""
        try:
            found = self._note
            return Home(str(found[_SPREADSHEET]), str(found[_ROOT]))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    @property
    def brought(self) -> Dict[str, str]:
        """那個譜庫上次跟 Google 一樣的時候，每一件放到哪裡了（CatalogState.brought）：它在這台電腦上的內容壞了，還知道放過哪些"""
        try:
            found = self._note.get(_BROUGHT, {})
            return {str(unit): str(into) for unit, into in found.items()}
        except (OSError, ValueError, AttributeError):
            return {}

    def claim(self, home: Home) -> None:
        """記下要併進哪一個；放之前先記，做到一半關掉、又換了譜庫，才知道剩下的是誰的

        Raises:
            OSError: 寫不進去
        """
        if self.home != home:
            self._write(home, {})

    def note_brought(self, home: Home, brought: Mapping[str, str]) -> None:
        """那個譜庫跟 Google 一樣了：記下每一件放到哪裡了；要併進的不是它時不記

        Raises:
            OSError: 寫不進去
        """
        if self.home == home and self.brought != brought:
            self._write(home, brought)

    @property
    def _note(self) -> Dict[str, Any]:
        """記著的"""
        return self._files.read_json(os.path.join(self._folder, _HOME))

    def _write(self, home: Home, brought: Mapping[str, str]) -> None:
        """整份寫下"""
        self._files.write_json_atomic(os.path.join(self._folder, _HOME), {
            _SPREADSHEET: home.spreadsheet_id, _ROOT: home.root_folder_id, _BROUGHT: dict(brought),
        })

    # --- 譜檔 ---

    def has(self, md5: str) -> bool:
        """有沒有這份譜檔"""
        return md5 in self._store.here

    def score_path(self, md5: str) -> str:
        """一份譜檔在哪裡；沒有時為空字串。只能讀"""
        return self._store.score_path(md5)

    def can_read(self, md5: str) -> bool:
        """這份譜檔讀得到：抄不過去時，分得出是讀不到還是寫不進去"""
        try:
            self._files.md5(self.score_path(md5))
        except OSError:
            return False
        return True

    def discard(self) -> bool:
        """整份清掉；內容先刪，刪到一半停下來也看得出已經不要了

        Returns:
            內容刪掉了；刪不掉時什麼都沒動，下次再來
        """
        if self._store.content_path:
            try:
                self._files.remove_file(self._store.content_path)
            except OSError:
                return False
        self._files.discard_directory(self._folder)
        return True
