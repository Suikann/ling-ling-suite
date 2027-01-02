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
from typing import Any, Dict, Iterable, Mapping, NamedTuple, Optional, Tuple

from core.catalog_arrivals import Source
from core.catalog_state import CatalogState
from services.file_service import FileService
from services.local_catalog import LocalCatalog, Peeked

# 記著要併進哪一個譜庫的檔，與裡面的鍵
_HOME, _SPREADSHEET, _ROOT, _BROUGHT = "home.json", "spreadsheet", "root", "brought"
# 人說也放進去的其他譜庫（譜庫目錄的 ID → 同 _BROUGHT）
_ALSO = "also"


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
        note = self._note
        return Home(note[_SPREADSHEET], note[_ROOT]) if note else None

    @property
    def has_note(self) -> bool:
        """記著放在哪裡、也讀得懂；沒有放過、不見了、壞了、被別的程式佔用時是 False"""
        return bool(self._note)

    @property
    def homes(self) -> Tuple[str, ...]:
        """放進過的每一個譜庫（譜庫目錄的 ID），連同人說也放進去的；全部拿回去了的也在裡面"""
        note = self._note
        return (note[_SPREADSHEET], *note[_ALSO]) if note else ()

    def is_shared_with(self, spreadsheet_id: str) -> bool:
        """已經放在別的譜庫了，人說也放進這一個"""
        return spreadsheet_id in self._note.get(_ALSO, {})

    def brought_to(self, spreadsheet_id: str) -> Dict[str, str]:
        """一個譜庫上次跟 Google 一樣的時候，每一件放到哪裡了（CatalogState.brought）：它在這台電腦上的內容壞了，還知道放過哪些"""
        note = self._note
        return note[_BROUGHT] if note and note[_SPREADSHEET] == spreadsheet_id else note.get(_ALSO, {}).get(spreadsheet_id, {})

    def claim(self, home: Home, others: Iterable[str] = ()) -> None:
        """記下要併進哪一個；放之前先記，做到一半關掉、又換了譜庫，才知道剩下的是誰的

        Args:
            home: 哪一個
            others: 原本記的不見了、壞了時，從譜庫自己的內容看出來也放著的那幾個

        Raises:
            OSError: 寫不進去；或有那個檔卻讀不到：不當成空的整份重寫
        """
        note = self._read_note()
        if not note or home.spreadsheet_id not in (note[_SPREADSHEET], *note[_ALSO]):
            self._write(home, {}, note[_ALSO] if note else {each: {} for each in others})

    def share(self, home: Home, others: Iterable[str] = ()) -> None:
        """已經放在別的譜庫了，人說也放進這一個；參數與例外同 claim"""
        note = self._read_note()
        if not note:
            self.claim(home, others)
        elif home.spreadsheet_id not in (note[_SPREADSHEET], *note[_ALSO]):
            self._write(self.home, note[_BROUGHT], {**note[_ALSO], home.spreadsheet_id: {}})

    def note_brought(self, spreadsheet_id: str, brought: Mapping[str, str]) -> None:
        """那個譜庫跟 Google 一樣了：記下每一件放到哪裡了；沒有要放進它的不記

        Raises:
            OSError: 寫不進去
        """
        note = self._note
        if spreadsheet_id not in self.homes or self.brought_to(spreadsheet_id) == brought:
            return
        if note[_SPREADSHEET] == spreadsheet_id:
            self._write(self.home, brought, note[_ALSO])
        else:
            self._write(self.home, note[_BROUGHT], {**note[_ALSO], spreadsheet_id: brought})

    @property
    def _note(self) -> Dict[str, Any]:
        """記著的；沒有、讀不到、讀不懂時是空的"""
        try:
            return self._read_note()
        except OSError:
            return {}

    def _read_note(self) -> Dict[str, Any]:
        """記著的；沒有、讀不懂時是空的

        Raises:
            OSError: 有那個檔，卻讀不到（被別的程式佔用）
        """
        try:
            found = self._files.read_json(os.path.join(self._folder, _HOME))
            return {
                _SPREADSHEET: str(found[_SPREADSHEET]), _ROOT: str(found[_ROOT]), _BROUGHT: dict(found.get(_BROUGHT, {})),
                _ALSO: {str(each): dict(brought) for each, brought in found.get(_ALSO, {}).items()},
            }
        except (FileNotFoundError, NotADirectoryError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def _write(self, home: Home, brought: Mapping[str, str], also: Mapping[str, Mapping[str, str]]) -> None:
        """整份寫下"""
        self._files.write_json_atomic(os.path.join(self._folder, _HOME), {
            _SPREADSHEET: home.spreadsheet_id, _ROOT: home.root_folder_id, _BROUGHT: dict(brought),
            _ALSO: {each: dict(placed) for each, placed in also.items()},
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
