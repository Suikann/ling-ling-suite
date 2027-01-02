# -*- coding: utf-8 -*-
"""
切譜的工作檯：從哪一份切、切法改到哪裡、切出新的檔

切法改到一半的留在這台電腦（services/local_catalog.py 的 cutting.json），離開那一頁、關掉再開都接著改；取消或收下才拿掉。
收下是改譜庫，由 services/catalog_core.py 的 take_cut 做，這裡只替它切出檔案。規則在 core/catalog_cuts.py 與 core/cutting.py。

由譜庫核心建一個（CatalogCore.cuts），畫面在主執行緒經它讀、記下切法。收下在背景做，那時 current、voices、cut_files 與 drop 在背景
那一條；改到一半的那幾份由一把鎖管，兩邊同時記也不會少一份。

使用範例：
    path = core.cuts.source_path(part_id)                 # 要切的那一份；頁數由畫面問
    draft = core.cuts.open(part_id, page_count=31)
    core.cuts.keep(replace(draft, cutting=draft.cutting.toggled(4)))
    core.take_cut(core.cuts.open(part_id, 31))            # 在背景
"""
import hashlib
import threading
from dataclasses import replace
from datetime import datetime
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_EDITIONS, SHEET_PARTS
from core.catalog_cuts import (
    CutDraft, CutVoice, NewVoice, Origin, cut_voices, first_cutting, left_alone, new_pages, origin_of,
    replaced_voices,
)
from core.catalog_models import is_true
from core.catalog_state import CatalogState
from core.cutting import Cutting
from core.voice_edits import NotThere
from services.catalog_writer import CatalogBatch
from services.local_catalog import LocalCatalog
from services.pdf_service import PageCutter


class CutFiles(NamedTuple):
    """切出來的檔

    Attributes:
        contents: 要換內容的聲部 → 內容（MD5）
        origin: 從哪一份切的
        edition_id: 哪個版本
    """
    contents: Dict[str, str]
    origin: Origin
    edition_id: str


class CutDesk:
    """切譜的工作檯"""

    def __init__(
        self, store: LocalCatalog, state: Callable[[], CatalogState], now: Callable[[], datetime], new_id: Callable[[], str],
        drafts: Sequence[CutDraft],
    ):
        """
        Args:
            store: 這台電腦上的檔
            state: 譜庫現在的內容
            now: 現在幾點，帶時區
            new_id: 抽一個編號
            drafts: 上次關掉時改到一半的；要切的已經不在的不留
        """
        self._store, self._state, self._now, self._new_id = store, state, now, new_id
        self._lock = threading.Lock()
        self._drafts: List[CutDraft] = [draft for draft in map(self.current, drafts) if draft is not None]

    def source_path(self, part_id: str) -> str:
        """在樂器表的這一列上切譜是切哪一份，在這台電腦的哪裡；已經不在、沒有譜，或這台電腦上還沒有時為空字串"""
        try:
            return self._store.score_path(self._origin(part_id).source)
        except NotThere:
            return ""

    def source_name(self, part_id: str) -> str:
        """在這一列上切譜切的那一份匯入時叫什麼；從一個聲部自己的譜切的、不知道的是空字串"""
        try:
            return self._origin(part_id).name
        except NotThere:
            return ""

    def is_started(self, part_id: str) -> bool:
        """這一列的切法改到一半"""
        try:
            return self._started(self._whole(part_id, self._origin(part_id).source, 1)) is not None
        except NotThere:
            return False

    @property
    def started(self) -> Tuple[CutDraft, ...]:
        """改到一半的每一份"""
        with self._lock:
            return tuple(self._drafts)

    def open(self, part_id: str, page_count: int) -> CutDraft:
        """打開切法：改到一半的接著改，切過的照上次，沒切過的是一整份

        Args:
            part_id: 樂器表選到的那一列
            page_count: 要切的那一份有幾頁

        Raises:
            NotThere: 那一列已經不在，或沒有譜
        """
        origin = self._origin(part_id)
        draft = self._whole(part_id, origin.source, page_count)
        started = self._started(draft)
        if started is not None and started.cutting.page_count == page_count:
            started = replace(started, part_id=part_id)
            return started.on_sheet(self._ids(started))
        voices = self._ids(draft)
        cutting = first_cutting(self._state().rows, origin, part_id, voices, page_count)
        return replace(draft, cutting=cutting, voices=tuple(voices))

    def voices(self, draft: CutDraft) -> List[CutVoice]:
        """切譜時的樂器表，依順序，連同這次新增、還沒收下的

        Raises:
            NotThere: 要切的已經不在
        """
        state = self._state()
        return cut_voices(CatalogBatch(state.tables(), set(), state.locale, self._new_id), state.rows, draft)

    def replaced(self, draft: CutDraft, voices: Sequence[str]) -> Set[str]:
        """收下時會換掉別處來的譜的聲部；要切的剛在別處沒了時是空的，畫面馬上會知道

        Args:
            draft: 切法
            voices: 樂器表的聲部，依順序，連同新增的
        """
        try:
            return replaced_voices(self._state().rows, draft, voices, self._origin(draft.part_id).applied)
        except NotThere:
            return set()

    def left_alone(self, draft: CutDraft, voices: Sequence[str]) -> Set[str]:
        """收下時留著現在的譜、這次的頁不放進去的聲部：切好之後換過譜的。參數同 replaced"""
        try:
            return left_alone(self._state().rows, draft, voices, self._origin(draft.part_id).applied)
        except NotThere:
            return set()

    def with_new_voice(self, draft: CutDraft, name: str, beside: str) -> CutDraft:
        """多一個聲部，收下時才放進樂器表

        Args:
            draft: 切法
            name: 聲部名稱
            beside: 接在哪個聲部後面；最後面為空字串
        """
        draft = replace(draft, added=(*draft.added, NewVoice(self._new_id(), name.strip(), beside)))
        return replace(draft, voices=tuple(self._ids(draft)))

    def current(self, draft: CutDraft) -> Optional[CutDraft]:
        """譜庫改了之後，這個切法現在的樣子；要切的那一份已經被別處切掉、換掉或刪掉時為 None

        打開的那個聲部不在了、換了譜，同一次切出來的別份還在時，算是從那一份打開的。樂器表改了的，名稱照人看過的（on_sheet）。
        """
        draft, rows = self.followed(draft), self._state().rows[SHEET_PARTS]
        mine = [draft.part_id, *(voice for voice in draft.voices if voice != draft.part_id and voice in rows)]
        part_id = next((each for each in mine if self._is_from(each, draft.source)), None)
        if part_id is None:
            return None
        draft = replace(draft, part_id=part_id, movement_id=rows[part_id]["movement_id"])
        return draft.on_sheet(self._ids(draft))

    def followed(self, draft: CutDraft) -> CutDraft:
        """切的是總譜，打開之後那一列換了編號的（別台也放了一份，換成同一列，見 core/catalog_shared_scores.py），算是從換成的那一列打開的：
        同一處、同一份內容的總譜。其他的照原樣"""
        rows = self._state().rows
        if draft.part_id in rows[SHEET_PARTS]:
            return draft
        part_id = next((
            row_id for row_id, row in rows[SHEET_PARTS].items() if is_true(row["is_score"]) and row["movement_id"] == draft.movement_id
            and rows[SHEET_EDITIONS].get(row["edition_id"], {}).get("piece_id") == draft.piece_id and self._is_from(row_id, draft.source)
        ), draft.part_id)
        return replace(draft, part_id=part_id)

    def _is_from(self, part_id: str, source: str) -> bool:
        """在這一列上切譜，切的是不是這一份"""
        try:
            return self._origin(part_id).source == source
        except NotThere:
            return False

    def _ids(self, draft: CutDraft) -> List[str]:
        """樂器表的聲部，依順序，連同新增的"""
        return [voice.part_id for voice in self.voices(draft)]

    def keep(self, draft: CutDraft) -> None:
        """記下改到哪裡；寫不進這台電腦時只留到關掉為止"""
        with self._lock:
            self._drafts = [*(each for each in self._drafts if not each.is_of(draft)), draft]
            self._store.save_drafts(self._drafts)

    def follow(self, before: str, after: str) -> None:
        """同一份轉過了，內容換成 after：切到一半的接著切；復原之後，原本的那一個也還在

        Args:
            before: 轉之前的內容（MD5）
            after: 轉好的內容
        """
        with self._lock:
            moved = [replace(draft, source=after) for draft in self._drafts if draft.source == before]
            if moved:
                self._drafts = [*(each for each in self._drafts if not any(each.is_of(draft) for draft in moved)), *moved]
                self._store.save_drafts(self._drafts)

    def drop(self, draft: CutDraft) -> None:
        """取消，或已經收下"""
        with self._lock:
            self._drafts = [each for each in self._drafts if not each.is_of(draft)]
            self._store.save_drafts(self._drafts)

    def cut_files(self, draft: CutDraft, voices: Sequence[str], new: List[str]) -> CutFiles:
        """切出要換內容的那幾份，放進這台電腦；跟上次一樣的不切

        Args:
            draft: 切法
            voices: 樂器表的聲部，依順序，連同新增的
            new: 這次才放進這台電腦的加在裡面，做到一半丟出例外時也刪得掉

        Raises:
            NotThere: 要切的已經不是那一份
            OSError: 合併譜讀不到，或寫不進這台電腦
            DefectivePdf: 合併譜打不開
        """
        origin, rows = self._origin(draft.part_id), self._state().rows
        if origin.source != draft.source:
            raise NotThere(draft.part_id)
        contents: Dict[str, str] = {}
        wanted = new_pages(rows, draft, voices, origin.applied)
        whole = self._store.read_score(draft.source) if wanted else b""
        if whole is None:
            raise FileNotFoundError(draft.source)
        cutter = PageCutter(whole) if wanted else None
        for voice, pages in wanted.items():
            content = cutter.cut(pages)
            contents[voice] = hashlib.md5(content).hexdigest()
            if not self._store.score_path(contents[voice]):
                self._store.put(contents[voice], content)
                new.append(contents[voice])
        return CutFiles(contents, origin, rows[SHEET_PARTS][draft.part_id]["edition_id"])

    def _origin(self, part_id: str) -> Origin:
        """在這一列上切譜是切哪一份；合併譜過期、已經不在這台電腦上的不算"""
        state = self._state()
        cuts = [cut for cut in state.cuts if self._store.score_path(cut.source)]
        return origin_of(state.rows, cuts, part_id)

    def _whole(self, part_id: str, source: str, page_count: int) -> CutDraft:
        """還沒切的一整份"""
        rows = self._state().rows
        part = rows[SHEET_PARTS][part_id]
        piece_id = rows[SHEET_EDITIONS].get(part["edition_id"], {}).get("piece_id", "")
        return CutDraft(piece_id, part["movement_id"], part_id, source, Cutting.whole(page_count))

    def _started(self, draft: CutDraft) -> Optional[CutDraft]:
        """同一份改到一半的切法；沒有時為 None"""
        return next((each for each in self._drafts if each.is_of(draft)), None)
