# -*- coding: utf-8 -*-
"""
一個譜庫在這台電腦上的資料夾：內容（catalog.json）與譜檔

    catalog.json            整份內容（core/catalog_state.py），先寫暫名再換上去
    files/<前兩碼>/<md5>.pdf  譜檔，檔名就是內容的 MD5；寫好就不再改，換一份譜是換一個檔名
    incoming/               抄到一半的，打開譜庫時清掉

譜檔先放好，才寫提到它的 catalog.json：中途當掉時多出來的只是沒有人提到的譜檔，不會有提到了卻不在的。

只有 services/catalog_core.py 使用。

使用範例：
    store = LocalCatalog(os.path.join(LOCAL_CATALOGS_DIR, LOCAL_ONLY_CATALOG), FileService())
    opened = store.open(LOCALE_ZH_TW)
    md5 = store.keep("/media/usb/望春風-二胡.pdf")
    store.save(state)
"""
import json
import os
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from core.catalog_state import CatalogState, NewerCatalog, packed, unpacked
from core.constants import PDF_EXTENSION
from core.filename import numbered
from services.file_service import FileService

_CONTENT = "catalog.json"
# 讀不懂的 catalog.json 改成這個名字留著，不蓋掉
_SET_ASIDE = "catalog-unreadable.json"
_FILES = "files"
_INCOMING = "incoming"


class TroubleKind(Enum):
    """打開譜庫時出了什麼事"""
    SET_ASIDE = "set_aside"  # 內容讀不懂，改名留著，從空的開始
    NEWER = "newer"          # 更新版的泠靈存的，不能改
    UNREADABLE = "unreadable"  # 檔案讀不到，不能改


@dataclass(frozen=True)
class Trouble:
    """打開譜庫時出了什麼事

    Attributes:
        kind: 哪一種
        path: 說的是哪個檔；SET_ASIDE 是改名之後的
        error: 作業系統或 JSON 的錯誤訊息
    """
    kind: TroubleKind
    path: str
    error: str = ""

    @property
    def read_only(self) -> bool:
        """這次不能改譜庫，免得蓋掉讀不到的內容"""
        return self.kind is not TroubleKind.SET_ASIDE


@dataclass(frozen=True)
class OpenedLocal:
    """打開的結果：內容，與出了什麼事（沒事時為 None）"""
    state: CatalogState
    trouble: Optional[Trouble] = None


class LocalCatalog:
    """一個譜庫在這台電腦上的資料夾"""

    def __init__(self, folder: str, files: FileService):
        """
        Args:
            folder: 這個譜庫的資料夾；還沒有時第一次寫入才建
            files: 檔案服務
        """
        self._files = files
        self._content = os.path.join(folder, _CONTENT)
        self._scores = os.path.join(folder, _FILES)
        self._incoming = os.path.join(folder, _INCOMING)

    def open(self, locale: str) -> OpenedLocal:
        """讀出內容，清掉上次寫到一半的

        Args:
            locale: 還沒有內容時，新譜庫的欄位語言
        """
        self._files.discard_directory(self._incoming)
        self._files.remove_atomic_residue(self._content)
        empty = CatalogState.empty(locale)
        try:
            return OpenedLocal(unpacked(self._files.read_json(self._content)))
        except FileNotFoundError:
            return OpenedLocal(empty)
        except NewerCatalog as e:
            return OpenedLocal(empty, Trouble(TroubleKind.NEWER, self._content, str(e)))
        except OSError as e:
            return OpenedLocal(empty, Trouble(TroubleKind.UNREADABLE, self._content, str(e)))
        except ValueError as e:
            return OpenedLocal(empty, self._set_aside(str(e)))

    def save(self, state: CatalogState) -> None:
        """寫下整份內容：磁碟上只會是完整的舊版或新版

        Raises:
            OSError: 寫不進去，原本的還在
        """
        self._files.write_text_atomic(self._content, json.dumps(packed(state), ensure_ascii=False, separators=(",", ":")))

    def keep(self, source: str) -> str:
        """抄一份譜進來；一樣的內容已經有時不再放一份

        Args:
            source: 使用者的檔；只讀一次，不會被改動

        Returns:
            內容的 MD5，以 score_path 找得到

        Raises:
            OSError: 讀不到，或寫不進去
        """
        temporary = os.path.join(self._incoming, uuid.uuid4().hex)
        try:
            md5 = self._files.copy_counting_md5(source, temporary)
            if not self.score_path(md5):
                self._files.put_in_place(temporary, self._place_of(md5))
        finally:
            if self._files.file_exists(temporary):
                self._files.remove_file(temporary)
        return md5

    def score_path(self, md5: str) -> str:
        """這份內容的譜檔在哪裡；不在這台電腦上時為空字串"""
        path = self._place_of(md5) if md5 else ""
        return path if path and self._files.file_exists(path) else ""

    def _place_of(self, md5: str) -> str:
        """這份內容該放在哪裡"""
        return os.path.join(self._scores, md5[:2], md5 + PDF_EXTENSION)

    def _set_aside(self, error: str) -> Trouble:
        """讀不懂的內容改名留著，之後才能寫新的；改不了名時不能寫"""
        kept, count = os.path.join(os.path.dirname(self._content), _SET_ASIDE), 0
        name = kept
        while self._files.file_exists(name):
            count += 1
            name = numbered(kept, count)
        try:
            self._files.put_in_place(self._content, name)
        except OSError as e:
            return Trouble(TroubleKind.UNREADABLE, self._content, str(e))
        return Trouble(TroubleKind.SET_ASIDE, name, error)
