# -*- coding: utf-8 -*-
"""
換掉、刪掉、切過的留 KEPT_DAYS 天，滿了不再記著；之後沒有任何地方提到的譜檔就清得掉

電腦的時鐘可能錯一陣子：快了一年時全部看起來都滿了，調回來之後才發現清掉了剛刪的。所以滿不滿照「上次清的那時候」算，不照現在：現在幾點
先記下，隔天以後再清時，那時就已經滿的才拿掉。時鐘錯一次只會多留幾天，不會早清；往後跳的這次也不清。

使用範例：
    state = with_expired_gone(state, now)
"""
from dataclasses import replace
from datetime import datetime, timedelta

from core.catalog_cuts import still_kept
from core.catalog_drive_bin import without_old
from core.catalog_state import CatalogState
from core.catalog_thrown import without_expired

# 隔多久清一次
CLEAN_EVERY = timedelta(days=1)


def with_expired_gone(state: CatalogState, now: datetime) -> CatalogState:
    """拿掉上次清的那時候就已經滿 30 天的，記下這次是幾點；離上次還不到一天、沒有會過期的時不動

    Args:
        state: 這台電腦的譜庫
        now: 現在幾點，帶時區
    """
    last = datetime.fromisoformat(state.cleaned) if state.cleaned else None
    is_early = last is not None and timedelta() <= now - last < CLEAN_EVERY
    if is_early or not (state.thrown or state.cuts or state.drive_bin):
        return state
    state = replace(state, cleaned=now.isoformat(timespec="seconds"))
    if last is None or now < last:
        return state
    return without_old(replace(state, thrown=without_expired(state.thrown, last), cuts=still_kept(state.cuts, last)), last)
