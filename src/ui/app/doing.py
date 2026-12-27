# -*- coding: utf-8 -*-
"""
經譜庫核心改一次，沒做成時說原因：要改的已經被別台電腦刪掉在下方說，寫不進這台電腦在上方說

使用範例：
    do(window, lambda: core.remove_concert(concert_id), lambda _done: window.say(words, undoable=True), "concerts.gone")
"""
from enum import Enum
from typing import Any, Callable, TYPE_CHECKING

from core.locale import phrase
from core.voice_edits import NotThere

if TYPE_CHECKING:
    from ui.app.window import AppWindow


class Done(Enum):
    """改一次的結果"""
    DONE = "done"                # 改好了
    GONE = "gone"                # 要改的已經不在
    NOT_STORED = "not_stored"    # 寫不進這台電腦，可以再試


def do(window: "AppWindow", change: Callable[[], Any], done: Callable[[Any], Any], gone: str) -> Done:
    """改一次

    Args:
        window: 主視窗；要跟人說的話經它的 say，寫進這台電腦經它的 store
        change: 經譜庫核心改什麼
        done: 改好之後，以 change 的回傳值呼叫
        gone: 要改的已經不在時說什麼（字串鍵）
    """
    try:
        is_stored, result = window.store(change)
    except NotThere:
        window.say(phrase(gone))
        return Done.GONE
    if not is_stored:
        return Done.NOT_STORED
    done(result)
    return Done.DONE
