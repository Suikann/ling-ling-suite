# -*- coding: utf-8 -*-
"""
兩台電腦都離線替同一處放上第一份總譜：是同一份，不是兩份

一處只有一份總譜，看得到的只有一列；各加一列的話，其中一份在畫面上看不到，也沒有人說。所以這台電腦還沒送出去的那一列，換成 Google 上那一列的
編號，接著照平常合：內容不同就是兩邊改到同一份，由人選（core/catalog_merge.py）。

使用範例：
    names = shared_scores(base, state.rows, remote)      # {"這台那一列": "Google 上那一列"}
    if names:
        state = renumbered(state, names)
"""
import json
from dataclasses import replace
from typing import Dict, Mapping, Tuple

from core.catalog_constants import SHEET_PARTS
from core.catalog_models import is_true
from core.catalog_rows import Rows
from core.catalog_state import CatalogState, as_json, packed, unpacked


def shared_scores(base: Rows, local: Rows, remote: Rows) -> Dict[str, str]:
    """這台電腦新加、還沒送出去的總譜那一列 → Google 上別台剛加的同一處的那一列；沒有這種時是空的

    Args:
        base: 上次同步時的樣子
        local: 這台電腦的
        remote: Google 上現在的
    """
    here, there = _scores(local), _scores(remote)
    known, mine, theirs = (side[SHEET_PARTS] for side in (base, local, remote))
    return {
        row_id: there[place] for place, row_id in here.items()
        if row_id not in known and row_id not in theirs and place in there and there[place] not in known and there[place] not in mine
    }


def _scores(rows: Rows) -> Dict[Tuple[str, str], str]:
    """（版本，樂章）→ 看得到的那一列總譜"""
    found: Dict[Tuple[str, str], str] = {}
    for row_id, row in rows[SHEET_PARTS].items():
        if is_true(row["is_score"]):
            found.setdefault((row["edition_id"], row["movement_id"]), row_id)
    return found


def renumbered(state: CatalogState, names: Mapping[str, str]) -> CatalogState:
    """這幾列換一個編號，記著它們的每一處都跟著換：要傳的、復原、換掉的…。編號是隨機抽的 16 碼，整份文字換掉不會換到別的

    Args:
        state: 這台電腦的譜庫
        names: 原本的編號 → 換成的
    """
    text = as_json(packed(state))
    for old, new in names.items():
        text = text.replace(old, new)
    return replace(unpacked(json.loads(text)), taken=state.taken)
