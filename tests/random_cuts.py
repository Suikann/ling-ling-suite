# -*- coding: utf-8 -*-
"""
亂切一份譜：兩支亂序測試（test_catalog_undo_random.py、test_catalog_core_random.py）共用

使用範例：
    cut_somehow(core, random.Random(3), part_id)
"""
import random
from dataclasses import replace

from PyPDF2.errors import PdfReadError

from core.cutting import SCORE_VOICE
from services.catalog_core import CatalogCore
from services.pdf_service import get_page_count

NEW_VOICES = ("嗩吶", "中胡", "木魚")


def cut_somehow(core: CatalogCore, chance: random.Random, part_id: str) -> None:
    """從樂器表的一列切：隨便切幾刀、指定幾個聲部、丟掉幾頁；有時改到一半就離開，有時取消。沒有譜可以切時什麼都不做

    Args:
        core: 譜庫
        chance: 亂數
        part_id: 哪一列
    """
    path = core.cuts.source_path(part_id)
    if not path:
        return
    try:
        pages = get_page_count(path)
    except PdfReadError:
        return  # 假的 Google 上本來就有的那幾份不是真的 PDF
    draft = core.cuts.open(part_id, pages)
    for _time in range(chance.randint(1, 6)):
        voices = [voice.part_id for voice in core.cuts.voices(draft)]
        page, roll = chance.randrange(pages), chance.random()
        if roll < 0.45:
            draft = replace(draft, cutting=draft.cutting.toggled(page))
        elif roll < 0.65:
            start = chance.choice(sorted(draft.cutting.starts))
            draft = replace(draft, cutting=draft.cutting.with_voice(start, chance.choice(("", SCORE_VOICE, *voices, *voices))))
        elif roll < 0.8:
            draft = replace(draft, cutting=draft.cutting.with_dropped(page))
        elif roll < 0.92 and voices:
            draft = replace(draft, cutting=draft.cutting.with_absent(chance.choice(voices)))
        else:
            draft = core.cuts.with_new_voice(draft, chance.choice(NEW_VOICES), chance.choice(("", *voices)))
    voices = [voice.part_id for voice in core.cuts.voices(draft)]
    roll = chance.random()
    if roll < 0.15:
        core.cuts.keep(draft)
    elif roll < 0.25:
        core.cuts.drop(draft)
    elif draft.cutting.kept(voices):
        core.take_cut(draft)
