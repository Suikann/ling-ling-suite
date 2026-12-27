# -*- coding: utf-8 -*-
"""
還在用的舊版泠靈在演出紀錄上改的日期與場地，換到那一場

有了場次就看場次的日期與場地（core/catalog_performances.py 的 dated），新的泠靈不再改演出紀錄自己的那兩欄，所以那兩欄變了就是
舊版改的。舊版一列一筆：那一場的每一列都改成一樣時是那一場改了，只改了幾列時是那幾列移到別場。

合併（core/catalog_reconcile.py）之後做。編號由日期與場地算出來，幾台新的泠靈各做一次結果都一樣。

使用範例：
    rows = with_older_dates(base, remote, both.rows)
"""
from typing import Dict, List, Mapping

from core.catalog_constants import SHEET_CONCERTS, SHEET_HEADERS, SHEET_PERFORMANCES
from core.catalog_models import Concert
from core.catalog_rows import Row, Rows, model_of
from core.concerts import is_unfilled, placed_id, when_and_where
from core.typed_date import day_of

# 演出紀錄的欄 → 場次的欄
_COLUMNS = {"performance_date": "date", "venue": "venue"}


def with_older_dates(base: Rows, remote: Rows, rows: Rows) -> Rows:
    """舊版改了的日期與場地換到場次

    Args:
        base: 上次同步時的樣子
        remote: Google 上現在的
        rows: 合好的內容

    Returns:
        換好的內容；沒有要換的時就是 rows
    """
    typed: Dict[str, Dict[str, Dict[str, str]]] = {}  # 場次 → 演出紀錄 → 改成什麼（場次的欄）
    for row_id, row in rows[SHEET_PERFORMANCES].items():
        before, now, concert_id = base[SHEET_PERFORMANCES].get(row_id), remote[SHEET_PERFORMANCES].get(row_id), row["concert_id"]
        if before is None or now is None or not concert_id == before["concert_id"] == now["concert_id"]:
            continue
        changed = {there: _stored(column, now[column]) for column, there in _COLUMNS.items() if now[column] != before[column]}
        concert = rows[SHEET_CONCERTS].get(concert_id)
        if changed and concert is not None and concert == base[SHEET_CONCERTS].get(concert_id):  # 場次也改了的照場次的
            typed.setdefault(concert_id, {})[row_id] = changed
    if not typed:
        return rows
    concerts, performances = dict(rows[SHEET_CONCERTS]), dict(rows[SHEET_PERFORMANCES])
    for concert_id, listed in typed.items():
        program = [row_id for row_id, row in rows[SHEET_PERFORMANCES].items() if row["concert_id"] == concert_id]
        places = [listed.get(row_id) for row_id in program]
        if all(place == places[0] for place in places) and not is_unfilled(model_of(concerts[concert_id], Concert)):
            concerts[concert_id] = {**concerts[concert_id], **places[0]}
            continue
        for row_id, changed in listed.items():
            there = _concert_at(concerts, {**concerts[concert_id], **changed})
            performances[row_id] = {**performances[row_id], "concert_id": there}
        if is_unfilled(model_of(concerts[concert_id], Concert)) and all(performances[each]["concert_id"] != concert_id for each in program):
            del concerts[concert_id]
    return {**rows, SHEET_CONCERTS: concerts, SHEET_PERFORMANCES: performances}


def _stored(column: str, text: str) -> str:
    """場次存的寫法：日期是「年-月-日」，看不懂的照原樣"""
    day = day_of(text) if column == "performance_date" else None
    return day.isoformat() if day else text.strip()


def _concert_at(concerts: Dict[str, Row], wanted: Mapping[str, str]) -> str:
    """這一天、這個場地的那一場（編號）；沒有時新開一場，加在 concerts"""
    place = when_and_where(wanted["date"], wanted["venue"])
    found: List[str] = [
        row_id for row_id, row in concerts.items() if when_and_where(row["date"], row["venue"]) == place
        and (row["date"].strip() or is_unfilled(model_of(row, Concert)))
    ]
    if found:
        return found[0]
    made = placed_id(place, concerts)
    concerts[made] = {**dict.fromkeys(SHEET_HEADERS[SHEET_CONCERTS], ""), "id": made, "date": wanted["date"], "venue": wanted["venue"]}
    return made
