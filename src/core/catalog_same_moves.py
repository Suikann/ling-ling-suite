# -*- coding: utf-8 -*-
"""
兩台同時把同一份譜移到同一首：那首沒有那個聲部時，兩台各多一列，合起來會有兩個「琵琶」，各有一份一樣的譜

別台的已經寫進試算表了，這台還沒送的那一列就當成是它：換成它的編號（core/catalog_shared_scores.py 的 renumbered），接著照兩邊都有的一列來合，
人數改得不同的照樣由人選。補上缺的、換掉那首的本來就是同一列，不必管。

使用範例：
    ids = same_moves(base, state.rows, remote)      # {"這台那一列": "別台那一列"}
"""
from typing import Dict, List, Tuple

from core.catalog_constants import SHEET_PARTS
from core.catalog_rows import Row, Rows

# 這幾欄都一樣的是同一份放在同一個聲部
_ALIKE = ("edition_id", "movement_id", "instrument_name", "is_score", "is_combined", "md5")


def same_moves(base: Rows, local: Rows, remote: Rows) -> Dict[str, str]:
    """這台剛加、還沒送的分譜裡，別台也加了一樣的：這台的編號 → 別台的

    登記的檔也要同一個，檔跟著譜走；別台的還沒登記上去的也算。登記的是另一個檔，是各自放上一樣的 PDF，兩份都留著。

    Args:
        base: 上次同步時的樣子
        local: 這台電腦現在的內容
        remote: 剛讀到的 Google 上的內容
    """
    old, here, there = (each[SHEET_PARTS] for each in (base, local, remote))
    theirs: Dict[Tuple[str, ...], List[str]] = {}
    for part_id, part in there.items():
        if part_id not in old and part_id not in here and part["md5"]:
            theirs.setdefault(_alike(part), []).append(part_id)
    found: Dict[str, str] = {}
    for part_id, part in here.items() if theirs else ():
        if part_id in old or part_id in there or not part["drive_file_id"]:
            continue
        same = theirs.get(_alike(part), [])
        other = next((each for each in same if there[each]["drive_file_id"] in ("", part["drive_file_id"])), None)
        if other is not None:
            same.remove(other)
            found[part_id] = other
    return found


def _alike(part: Row) -> Tuple[str, ...]:
    """認是不是同一份放在同一個聲部的"""
    return tuple(part[key] for key in _ALIKE)
