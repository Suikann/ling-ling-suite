# -*- coding: utf-8 -*-
"""
譜庫核心：讀寫譜庫的唯一入口，沒有畫面（規格 #155 的〈譜庫核心〉、ADR 0009）

    - 讀：view 是現在的譜庫，不會變；改了之後是另一份。譜在這台電腦的哪裡是 score_path
    - 改：每個操作一個方法，回來時已經寫進這台電腦；做不成時丟出例外，譜庫維持原本的樣子
    - 通知：改了之後呼叫 subscribe 的函式，在做這件事的執行緒；畫面自己轉回主執行緒
    - 打開時的事：trouble 是譜庫讀不出來，unfinished 是上次沒匯入完的

畫面只透過它讀寫，不碰檔案、試算表與 Drive。每個操作都是一個 plan：看著現在的內容，把改動放進 SheetEdits，
經 _change 一次套用、一次寫下，所以只會整個做完或整個沒做。可以在背景執行緒呼叫。

使用範例：
    core = CatalogCore(os.path.join(LOCAL_CATALOGS_DIR, LOCAL_ONLY_CATALOG), FileService(), LOCALE_ZH_TW)
    draft = core.read_scores(["/home/me/望春風"])
    piece_id = core.import_piece(draft.chosen())
    piece = core.view.piece(piece_id)
    core.score_path(piece.voices[0].md5)
"""
import threading
import uuid
from typing import Callable, Dict, List, Optional, Sequence, TypeVar

from core.catalog_constants import NUMBERED_SHEETS
from core.catalog_edits import SheetEdits
from core.catalog_import import PieceImport, add_import
from core.catalog_trouble import Trouble
from core.catalog_view import CatalogView
from core.import_draft import ImportDraft
from services.catalog_writer import CatalogBatch
from services.file_service import FileService
from services.import_reader import read_scores
from services.local_catalog import Importing, LocalCatalog

T = TypeVar("T")


class CatalogReadOnly(Exception):
    """這次不能改譜庫；原因見 CatalogCore.trouble"""


def _random_id() -> str:
    """抽一個 16 碼的編號（十六進位）：離線時沒有別台電腦的編號可以對照，要長到不會撞"""
    return uuid.uuid4().hex[:16]


class CatalogCore:
    """一個譜庫"""

    def __init__(self, folder: str, files: FileService, locale: str):
        """打開譜庫

        Args:
            folder: 譜庫在這台電腦上的資料夾；還沒有時第一次改動才建
            files: 檔案服務
            locale: 還沒有內容時，新譜庫的欄位語言
        """
        self._files = files
        self._store = LocalCatalog(folder, files)
        self._lock = threading.Lock()
        self._listeners: List[Callable[[], None]] = []
        opened = self._store.open(locale)
        self._state = opened.state
        self._trouble = opened.trouble
        self._view = CatalogView(opened.state)
        importing = opened.importing
        self._unfinished = importing.title if importing and not self._view.has(*importing) else ""

    # --- 讀 ---

    @property
    def view(self) -> CatalogView:
        """現在的譜庫"""
        return self._view

    @property
    def trouble(self) -> Optional[Trouble]:
        """打開時出了什麼事；沒事時為 None"""
        return self._trouble

    @property
    def unfinished(self) -> str:
        """上次關掉或當掉時匯入到一半、沒有放進來的那一首的曲名；沒有時為空字串。只有那之後第一次打開說得出來"""
        return self._unfinished

    def score_path(self, md5: str) -> str:
        """一份譜在這台電腦的哪裡（樂器表一列的 md5）；不在這台電腦上時為空字串。只能讀，不能改"""
        return self._store.score_path(md5)

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        """譜庫每次改了之後呼叫 listener，在做這件事的執行緒

        Returns:
            不再聽時呼叫的函式；呼叫幾次都可以
        """
        self._listeners.append(listener)

        def stop() -> None:
            """不再聽"""
            if listener in self._listeners:
                self._listeners.remove(listener)
        return stop

    # --- 匯入 ---

    def read_scores(self, paths: Sequence[str]) -> ImportDraft:
        """讀進使用者選的檔與資料夾，猜出要匯入的一首；還沒放進譜庫

        Raises:
            OSError: 有資料夾讀不到，或選的檔已經不在
        """
        return read_scores(self._files, paths)

    def import_piece(self, chosen: PieceImport) -> str:
        """把一首新的曲目連同譜放進譜庫；使用者的檔只讀

        沒做成時譜庫維持原本的樣子，這次抄進來的譜檔也刪掉，不佔空間。做到一半關掉或當掉的，下次打開由 unfinished 說。

        Args:
            chosen: 要放什麼

        Returns:
            曲目的編號

        Raises:
            PieceExists: 譜庫已經有同名的一首
            CatalogReadOnly: 這次不能改譜庫
            OSError: 有檔讀不到，或寫不進這台電腦
        """
        self._check_writable()
        contents: Dict[str, str] = {}
        new: List[str] = []
        try:
            self._store.begin_import(Importing(chosen.title, chosen.composer))
            for path in dict.fromkeys(chosen.paths):
                contents[path], is_new = self._store.keep(path)
                if is_new:
                    new.append(contents[path])
            piece_id = self._change(lambda edits: add_import(edits, chosen, contents))
        except Exception:
            self._discard_unused(new)
            self._store.end_import()
            raise
        self._store.end_import()
        return piece_id

    # --- 改 ---

    def _check_writable(self) -> None:
        """不能改時丟出 CatalogReadOnly"""
        if self._trouble is not None and self._trouble.read_only:
            raise CatalogReadOnly(self._trouble.path)

    def _change(self, plan: Callable[[SheetEdits], T]) -> T:
        """套用一次改動並寫下；全部的改動都經這裡。改完跟原本一樣時不寫也不通知

        Args:
            plan: 看著現在的內容放進改動；丟出例外就什麼都不改

        Returns:
            plan 的回傳值
        """
        self._check_writable()
        with self._lock:
            batch = CatalogBatch(self._state.tables(), set(), self._state.locale, _random_id)
            result = plan(batch)
            state = self._state.with_tables({sheet: batch.result(sheet) for sheet in NUMBERED_SHEETS})
            if state == self._state:
                return result
            view = CatalogView(state)
            self._store.save(state)
            self._state, self._view = state, view
        for listener in list(self._listeners):
            listener()
        return result

    def _discard_unused(self, scores: Sequence[str]) -> None:
        """刪掉沒有用到的譜檔

        Args:
            scores: 可以刪的（內容的 MD5）；譜庫有用到的留著
        """
        with self._lock:
            used = self._state.scores()
            for md5 in scores:
                if md5 not in used:
                    self._store.discard(md5)
