# -*- coding: utf-8 -*-
"""
亂切一份譜，收下之後核對：兩支亂序測試（test_catalog_undo_random.py、test_catalog_core_random.py）共用，一台電腦一個

使用範例：
    cuts = RandomCuts(random.Random(3))
    cuts.cut_somehow(core, part_id)
    cuts.check(core)        # 之後不管又做了什麼
"""
import random
from dataclasses import replace
from typing import Dict, List, Optional, Set, Tuple

import pymupdf

from core.catalog_cuts import CutDraft
from core.catalog_view import PieceView
from core.cutting import SCORE_VOICE
from services.catalog_core import CatalogCore

NEW_VOICES = ("嗩吶", "中胡", "木魚")


class RandomCuts:
    """亂切，與記著切過的"""

    def __init__(self, chance: random.Random):
        """
        Args:
            chance: 亂數
        """
        self._chance = chance
        self._made: Dict[Tuple[str, str], str] = {}  # （分譜，切出來的內容）→ 從哪一份切的
        self._cuts: List[Set[Tuple[str, str]]] = []  # 每切一次，樂器表上是它切出來的有哪些：（分譜，內容）
        self._wrong: List[str] = []                  # 核對不對的：插隊時是在背景工作裡切的，丟出去會被當成送不出去吃掉

    def cut_somehow(self, core: CatalogCore, part_id: str) -> None:
        """從樂器表的一列切：隨便切幾刀、指定幾個聲部、丟掉幾頁；有時改到一半就離開，有時取消。沒有譜可以切、不在使用中的版本
        （畫面上打不開）時什麼都不做

        Args:
            core: 譜庫
            part_id: 哪一列
        """
        core.rotating.save()  # 打開切譜之前，看譜那一欄先存好轉到一半的
        path, pages = core.cuts.source_path(part_id), []
        if path:
            pages = written_on(path)
        if not pages:
            return  # 假的 Google 上本來就有的那幾份不是真的 PDF
        opened = core.cuts.open(part_id, len(pages))
        piece = piece_of(core, opened)
        if part_id not in {row.part_id for row in (piece.score, *piece.combined, *piece.voices)}:
            return
        # 有時照打開的樣子就收下：復原之後再切一次常常是這樣
        draft = opened if self._chance.random() < 0.2 else self._changed(core, opened, len(pages))
        voices, roll = [voice.part_id for voice in core.cuts.voices(draft)], self._chance.random()
        if roll < 0.15:
            core.cuts.keep(draft)
        elif roll < 0.25:
            core.cuts.drop(draft)
        elif draft.cutting.kept(voices):
            try:
                self._take(core, draft, pages)
            except AssertionError as error:
                self._wrong.append(str(error))
                raise

    def _changed(self, core: CatalogCore, draft: CutDraft, count: int) -> CutDraft:
        """隨便改幾下"""
        chance = self._chance
        for _time in range(chance.randint(1, 6)):
            voices = [voice.part_id for voice in core.cuts.voices(draft)]
            cutting, page, roll = draft.cutting, chance.randrange(count), chance.random()
            if roll < 0.45:
                cutting = cutting.toggled(page)
            elif roll < 0.65:
                cutting = cutting.with_voice(chance.choice(sorted(cutting.starts)), chance.choice(("", SCORE_VOICE, *voices, *voices)))
            elif roll < 0.8:
                cutting = cutting.with_dropped(page)
            elif roll < 0.92 and voices:
                cutting = cutting.with_absent(chance.choice(voices))
            else:
                draft = core.cuts.with_new_voice(draft, chance.choice(NEW_VOICES), chance.choice(("", *voices)))
            draft = replace(draft, cutting=cutting)
        return draft

    def _take(self, core: CatalogCore, draft: CutDraft, pages: List[str]) -> None:
        """收下，核對每個聲部的譜就是分到的那幾頁，沒有分到的除了這一份切出來的都沒有動"""
        voices = [voice.part_id for voice in core.cuts.voices(draft)]
        kept, path = draft.cutting.kept(voices), core.cuts.source_path(draft.part_id)
        before = scores_of(core, draft)
        piece = piece_of(core, draft)
        is_combined = any(row.part_id == draft.part_id for row in piece.combined)
        own = SCORE_VOICE if draft.part_id == piece.score.part_id else draft.part_id
        core.take_cut(draft)
        after = scores_of(core, draft)
        # 切的那一份是哪幾次切出來的：再切是改其中一次的切法
        lasts, made = [cut for cut in self._cuts if (own, before.get(own)) in cut and not is_combined], set()
        for voice, numbers in kept.items():
            wanted = [pages[number] for number in numbers]
            if not is_combined and after[voice] == before.get(voice) and after[voice]:
                made |= {each for cut in lasts for each in cut if each[0] == voice}
                continue  # 頁沒有變的那一份留著，之後可能換過
            assert written_on(core.score_path(after[voice])) == wanted, f"{voice} 不是分到的那幾頁：{wanted}"
            self._made[(voice, after[voice])] = path
            made.add((voice, after[voice]))
        self._cuts.append(made)
        for voice, md5 in before.items():
            if voice in kept or not md5:
                continue
            # 同一次切出來的拿掉；別處來的、更早切的又拿回來的留著。那幾次裡有的有它、有的沒有時兩種都對
            told = {(voice, md5) in cut for cut in lasts} or {False} if voice != own else {not is_combined}
            if len(told) == 1:
                gone = told.pop()
                assert after.get(voice, "") == ("" if gone else md5), f"{voice} 沒有分到，譜{'還在' if gone else '不見了'}"
        assert all(row.md5 != draft.source for row in piece_of(core, draft).combined), "合併譜切好了還在"

    def check(self, core: CatalogCore) -> None:
        """收下時核對都對；切出來的那幾份，只要還是當時的內容，再切都接得上當時的合併譜"""
        assert not self._wrong, self._wrong
        for entry in core.view.pieces:
            for place in [""] + [movement.id for movement in entry.movements]:
                for row in core.view.piece(entry.id, place).voices:
                    path = self._made.get((row.part_id, row.md5))
                    assert path in (None, core.cuts.source_path(row.part_id)), f"{row.name} 忘了從哪一份切的"


def written_on(path: str) -> List[str]:
    """每一頁寫著什麼；不是 PDF 時是空的"""
    try:
        with pymupdf.open(path) as doc:
            return [page.get_text().strip() for page in doc]
    except pymupdf.FileDataError:
        return []


def piece_of(core: CatalogCore, draft: CutDraft) -> Optional[PieceView]:
    """切的是哪一首"""
    return core.view.piece(draft.piece_id, draft.movement_id)


def scores_of(core: CatalogCore, draft: CutDraft) -> Dict[str, str]:
    """那一首每個聲部現在的內容，連同總譜"""
    piece = piece_of(core, draft)
    return {SCORE_VOICE: piece.score.md5, **{row.part_id: row.md5 for row in piece.voices}}
