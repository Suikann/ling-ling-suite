# -*- coding: utf-8 -*-
"""
換掉、刪掉、切過的留 KEPT_DAYS 天，滿了不再記著；之後沒有任何地方提到的譜檔就清得掉。清單上列得出來的就是還記著的

電腦的時鐘可能錯一陣子，所以不拿現在的時間減刪掉的時間，照「看到它之後經過了多久」（CatalogState.ages）：打開時與之後每天一次，加上離
上次過了多久，只加合理的。往回跳的、隔了 _BELIEVABLE 以上的不加（時鐘多半是錯的，或剛調回來），所以時鐘快一年、慢一年都不會早清；很久
才開一次的只會多留。

使用範例：
    state = with_expired_gone(state, now)
"""
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Dict, Optional

from core.catalog_constants import KEPT_DAYS
from core.catalog_cuts import Cut
from core.catalog_drive_bin import Binned, binned, without_old
from core.catalog_state import CatalogState

# 隔多久看一次
CLEAN_EVERY = timedelta(days=1)
# 離上次超過這麼久的不加：不知道是時鐘錯了還是真的很久沒開
_BELIEVABLE = timedelta(days=35)
_KEPT_SECONDS = timedelta(days=KEPT_DAYS).total_seconds()
# 一次最多加這麼久：時鐘錯了幾週的，也不會一次就滿
_AT_MOST = timedelta(days=14)


def with_expired_gone(state: CatalogState, now: datetime) -> CatalogState:
    """加上離上次過了多久，拿掉滿 30 天的；離上次還不到一天、沒有會過期的時不動

    Args:
        state: 這台電腦的譜庫
        now: 現在幾點，帶時區
    """
    last = datetime.fromisoformat(state.cleaned) if state.cleaned else None
    kept = _kept(state)
    if not kept or last is not None and timedelta() <= now - last < CLEAN_EVERY:
        return state
    ages = {
        key: state.ages[key] + _passed(last, now) if key in state.ages else _passed(since, now) for key, since in kept.items()
    }
    full = {key for key, age in ages.items() if age >= _KEPT_SECONDS}
    state = replace(
        state, cleaned=now.isoformat(timespec="seconds"),
        ages={key: age for key, age in ages.items() if key not in full or key == _BROUGHT},
        thrown=tuple(each for each in state.thrown if _THROWN + each.mark not in full),
        cuts=tuple(each for each in state.cuts if _cut_key(each) not in full),
    )
    return without_old(state, {each.key for each in binned(state) if _bin_key(each) in full})


def is_brought_over(state: CatalogState) -> bool:
    """沒登入時整理的都放進來、滿 30 天了（core/catalog_arrivals.py）：來源那一份可以清掉"""
    return _BROUGHT in _kept(state) and state.ages.get(_BROUGHT, 0) >= _KEPT_SECONDS


def _passed(since: Optional[datetime], now: datetime) -> int:
    """從 since 到現在算過了幾秒：只算合理的"""
    gap = now - since if since is not None else timedelta()
    return int(min(gap, _AT_MOST).total_seconds()) if timedelta() <= gap <= _BELIEVABLE else 0


# --- 會過期的每一件，在 CatalogState.ages 的鍵 ---

_THROWN = "thrown/"
# 沒登入時整理的都放進來了；看到都放好的那天算起，又拿回去的從頭算
_BROUGHT = "brought"


def _cut_key(cut: Cut) -> str:
    """切過的一次"""
    return f"cut/{cut.at}/{cut.edition_id}/{cut.movement_id}"


def _bin_key(item: Binned) -> str:
    """丟進 Drive 垃圾桶的一個；又丟了一次的從頭算"""
    return f"bin/{item.thrown_at}/{item.key}"


def _kept(state: CatalogState) -> Dict[str, Optional[datetime]]:
    """會過期的每一件 → 什麼時候不見、切好、丟的；讀不懂的是 None，從現在算起"""
    return {
        **{_THROWN + each.mark: each.date for each in state.thrown},
        **{_cut_key(each): _time(each.at) for each in state.cuts},
        **{_bin_key(each): each.thrown_at for each in binned(state) if each.thrown_at is not None},
        **({_BROUGHT: None} if state.brought and all(state.brought.values()) else {}),
    }


def _time(text: str) -> Optional[datetime]:
    """一個時間；讀不懂、沒有時區的是 None"""
    try:
        found = datetime.fromisoformat(text)
    except (ValueError, TypeError):
        return None
    return found if found.tzinfo is not None else None
