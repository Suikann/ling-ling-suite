# -*- coding: utf-8 -*-
"""
還在用的舊版泠靈在演出紀錄上改的日期與場地，換到那一場

有了場次就看場次的日期與場地（core/catalog_performances.py 的 dated），新的泠靈不再改演出紀錄自己的那兩欄，所以那兩欄變了就是
舊版改的。舊版一列一筆：那一場的每一列都改成一樣時是那一場改了，只改了幾列時是那幾列移到別場。

舊版只能一首一首改，中間新的泠靈看過一次，先改的幾首就先到了別場；等最後一首也改過去，那一天那個場地已經有它們的一場了，這時併成一場。
真的是兩場的（午場與晚場）不能併，看得出是同一場的才併：

    - 兩場都沒有取過名稱、寫過備註，每一列自己的日期與場地都就是那一場的：本來就只憑日期與場地分場（core/concerts.py 的
      place_in_concerts）
    - 只有一場取過名稱的：兩場的節目序都填了、合起來沒有重複，是同一份曲目單拆開來的；留著取過名稱的那一場

合併（core/catalog_reconcile.py）之後做。編號由日期與場地算出來，幾台新的泠靈各做一次結果都一樣。

使用範例：
    rows = with_older_dates(base, remote, both.rows)
"""
from typing import Dict, List, Mapping, Optional, Sequence

from core.catalog_constants import SHEET_CONCERTS, SHEET_HEADERS, SHEET_PERFORMANCES
from core.catalog_models import Concert
from core.catalog_rows import Row, Rows, as_model
from core.concerts import is_unfilled, placed_id, when_and_where
from core.typed_date import day_of

# 演出紀錄的欄 → 場次的欄
_COLUMNS = {"performance_date": "date", "venue": "venue"}
# 場次裡人填的、發到華夏後記的：都空白的那一場只看得出日期與場地
_OWN = ("name", "keep", "huaxia_folder_id", "huaxia_event_ids", "notes")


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
    for concert_id, listed in sorted(typed.items()):  # 幾台新的各做一次，先後也要一樣
        program = [row_id for row_id, row in rows[SHEET_PERFORMANCES].items() if row["concert_id"] == concert_id]
        places = [listed.get(row_id) for row_id in program]
        if all(place == places[0] for place in places) and not is_unfilled(as_model(concerts[concert_id], Concert)):
            there = _same_one(concerts, performances, base[SHEET_PERFORMANCES], concert_id, places[0])
            concerts[concert_id] = {**concerts[concert_id], **places[0]}
            if there is not None:
                gone, kept = (there, concert_id) if _has_own(concerts[concert_id]) else (concert_id, there)
                del concerts[gone]
                performances = {
                    row_id: {**row, "concert_id": kept} if row["concert_id"] == gone else row for row_id, row in performances.items()
                }
            continue
        for row_id, changed in listed.items():
            there = _concert_at(concerts, {**concerts[concert_id], **changed})
            performances[row_id] = {**performances[row_id], "concert_id": there}
        if is_unfilled(as_model(concerts[concert_id], Concert)) and all(performances[each]["concert_id"] != concert_id for each in program):
            del concerts[concert_id]
    return {**rows, SHEET_CONCERTS: concerts, SHEET_PERFORMANCES: performances}


def _stored(column: str, text: str) -> str:
    """場次存的寫法：日期是「年-月-日」，看不懂的照原樣"""
    day = day_of(text) if column == "performance_date" else None
    return day.isoformat() if day else text.strip()


def _same_one(
    concerts: Mapping[str, Row], performances: Mapping[str, Row], before: Mapping[str, Row], concert_id: str, changed: Mapping[str, str],
) -> Optional[str]:
    """整場改到的那一天那個場地，已經有的那一場（編號）其實是同一場；沒有、有好幾場、看不出是不是同一場時為 None

    Args:
        concerts: 每一場；這一場還沒有換
        performances: 每一筆演出紀錄，日期與場地已經是舊版改的
        before: 上次同步時的每一筆演出紀錄
        concert_id: 整場改了的那一場
        changed: 它改成什麼（場次的欄）
    """
    old = concerts[concert_id]
    place = when_and_where(changed.get("date", old["date"]), changed.get("venue", old["venue"]))
    found = [
        row_id for row_id, row in concerts.items()
        if row_id != concert_id and row["date"].strip() and when_and_where(row["date"], row["venue"]) == place
    ]
    if len(found) != 1:
        return None
    programs = [[row for row in performances.values() if row["concert_id"] == each] for each in (concert_id, found[0])]
    owned = [_has_own(old), _has_own(concerts[found[0]])]
    if not any(owned):
        mine = [before[row["id"]] for row in programs[0]]
        if _is_only_there(old, mine) and _is_only_there(concerts[found[0]], programs[1]):
            return found[0]
    orders = [row["program_order"].strip() for program in programs for row in program]
    return found[0] if not all(owned) and all(orders) and len({*orders}) == len(orders) else None


def _has_own(concert: Row) -> bool:
    """人取過名稱、寫過備註，或發到華夏過"""
    return any(concert[key].strip() for key in _OWN)


def _is_only_there(concert: Row, program: Sequence[Row]) -> bool:
    """這一場的每一列，自己的日期與場地就是這一場的：是舊版寫的，或從舊版的併成的"""
    place = when_and_where(concert["date"], concert["venue"])
    return all(when_and_where(row["performance_date"], row["venue"]) == place for row in program)


def _concert_at(concerts: Dict[str, Row], wanted: Mapping[str, str]) -> str:
    """這一天、這個場地的那一場（編號）；沒有時新開一場，加在 concerts"""
    place = when_and_where(wanted["date"], wanted["venue"])
    found: List[str] = [
        row_id for row_id, row in concerts.items() if when_and_where(row["date"], row["venue"]) == place
        and (row["date"].strip() or is_unfilled(as_model(row, Concert)))
    ]
    if found:
        return found[0]
    made = placed_id(place, concerts)
    concerts[made] = {**dict.fromkeys(SHEET_HEADERS[SHEET_CONCERTS], ""), "id": made, "date": wanted["date"], "venue": wanted["venue"]}
    return made
