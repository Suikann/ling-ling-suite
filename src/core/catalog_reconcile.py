# -*- coding: utf-8 -*-
"""
讀到 Google 上的內容之後，跟這台電腦的合在一起的唯一一處：認出自己上次送的、併掉兩台都加了的作曲家、三方比對，說出收進了什麼

讀進整份與送出之前都走這裡，所以「能不能合」的判斷（例如整張工作表被刪掉、又補了空白的）也放在這裡：看過 base 與 remote 之後、
比對之前。

使用範例：
    found = reconciled(state.rows, state.sent, base, remote)
    found.both.rows, found.both.base, found.both.conflicts
    taken_in(state.rows, found.both.rows)     # 收進了什麼，原本是什麼
"""
from dataclasses import dataclass
from typing import Dict, List, NamedTuple, Optional, Tuple

from core.catalog_constants import FILLED_COLUMNS, SHEET_COMPOSERS, SHEET_PIECES, STAMPS
from core.catalog_display import composer_named
from core.catalog_merge import Merged, merged
from core.catalog_models import Composer
from core.catalog_rows import Row, Rows
from core.catalog_unsent import acknowledged


@dataclass(frozen=True)
class Reconciled:
    """合好的

    Attributes:
        both: 合好的內容、下次的 base 與要人選的
        rows: 比對的時候這台電腦的：併掉重複的作曲家之後；送的時候人又改了什麼，以它來比
        base: 比對的時候的 base：上次送出去的已經算進去
    """
    both: Merged
    rows: Rows
    base: Rows


class TakenIn(NamedTuple):
    """收進來的一列：這台電腦原本的與現在的；沒有那一列時為 None"""
    sheet: str
    row_id: str
    before: Optional[Row]
    after: Optional[Row]


def reconciled(rows: Rows, sent: Rows, base: Rows, remote: Rows) -> Reconciled:
    """把 Google 上的跟這台電腦的合起來

    Args:
        rows: 這台電腦現在的內容
        sent: 上次送出去、不知道有沒有寫進去的（CatalogState.sent）
        base: 上次同步時的樣子
        remote: 剛讀到的 Google 上的內容
    """
    base = acknowledged(base, sent, remote)
    rows = with_shared_composers(base, rows, remote)
    both = merged(base, rows, remote)
    return Reconciled(_with_used_composers(both, base, rows, remote), rows, base)


def taken_in(before: Rows, after: Rows) -> Tuple[TakenIn, ...]:
    """合好之後，這台電腦上跟原本不同的每一列；只有泠靈填的欄不同的不算

    Args:
        before: 這台電腦原本的
        after: 合好的
    """
    found: List[TakenIn] = []
    for sheet, now in after.items():
        for row_id in dict.fromkeys((*before[sheet], *now)):
            old, row = before[sheet].get(row_id), now.get(row_id)
            if old is row or old == row:
                continue
            if old is None or row is None or any(old[key] != row[key] for key in row if key not in FILLED_COLUMNS[sheet]):
                found.append(TakenIn(sheet, row_id, old, row))
    return tuple(found)


def with_shared_composers(base: Rows, local: Rows, remote: Rows) -> Rows:
    """這台電腦新增、還沒送出去的作曲家，Google 上已經有同名的就換成那一位：兩台都離線時會各加一個

    這台電腦把那一位改成別的名稱、還沒送出去的不算同名：新增的是另一位。

    Args:
        base: 上次同步時的樣子
        local: 這台電腦現在的內容
        remote: 剛讀到的 Google 上的內容

    Returns:
        換好的這台電腦的內容；沒有要換的時就是 local
    """
    old, here, there = (each[SHEET_COMPOSERS] for each in (base, local, remote))
    new = [row for row_id, row in here.items() if row_id not in old and row_id not in there]
    if not new:
        return local

    def name(row_id: str, key: str) -> str:
        """合好之後會叫什麼"""
        mine, before = here.get(row_id), old.get(row_id)
        return mine[key] if mine and before and mine[key] != before[key] else there[row_id][key]
    known = [  # 這台電腦刪掉的不算
        Composer(row_id, name(row_id, "name"), name(row_id, "name_short")) for row_id in there if row_id in here or row_id not in old
    ]
    same: Dict[str, str] = {}
    for row in new:
        found = composer_named(row["name"], known)
        # 還填了別的（簡稱、年代）的留著，不默默丟掉
        if found and not any(value for key, value in row.items() if key not in ("id", "name", *STAMPS)):
            same[row["id"]] = found.id
    if not same:
        return local
    return {
        **local,
        SHEET_COMPOSERS: {
            **{row_id: row for row_id, row in here.items() if row_id not in same},
            **{row_id: there[row_id] for row_id in same.values() if row_id not in here},
        },
        SHEET_PIECES: {
            row_id: {**row, "composer_id": same[row["composer_id"]]} if row["composer_id"] in same else row
            for row_id, row in local[SHEET_PIECES].items()
        },
    }


def _with_used_composers(both: Merged, base: Rows, local: Rows, remote: Rows) -> Merged:
    """一邊刪掉了作曲家、另一邊剛有曲目用他的，把那一位放回去：刪的時候沒有這首，不必問人

    Args:
        both: 合好的
        base: 上次同步時的樣子
        local: 這台電腦的
        remote: Google 上的
    """
    composers, known = both.rows[SHEET_COMPOSERS], base[SHEET_PIECES]
    # 刪掉的在 both.base 裡也已經沒有了：這台電腦刪的不送出去，別處刪的再送一次
    back = {
        composer: remote[SHEET_COMPOSERS].get(composer) or local[SHEET_COMPOSERS][composer]
        for composer in (
            row["composer_id"] for row_id, row in both.rows[SHEET_PIECES].items()
            if row_id not in known or known[row_id]["composer_id"] != row["composer_id"]
        ) if composer not in composers and (composer in remote[SHEET_COMPOSERS] or composer in local[SHEET_COMPOSERS])
    }
    return Merged({**both.rows, SHEET_COMPOSERS: {**composers, **back}}, both.base, both.conflicts) if back else both
