# -*- coding: utf-8 -*-
"""
經譜庫核心改一次，沒做成時說原因：要改的已經被別台電腦刪掉在下方說，寫不進這台電腦在上方說

使用範例：
    do(window, lambda: core.remove_concert(concert_id), lambda _done: window.say(words, undoable=True), "concerts.gone")
"""
from enum import Enum
from typing import Any, Callable, TYPE_CHECKING

from core.disk_words import why_not_stored
from core.locale import phrase
from core.voice_edits import NotThere
from ui.app.messages import Notice

if TYPE_CHECKING:
    from ui.app.window import AppWindow

# 上方提示的鍵：寫不進這台電腦
NOT_STORED = "library.not_stored"


class Done(Enum):
    """改一次的結果"""
    DONE = "done"                # 改好了
    GONE = "gone"                # 要改的已經不在
    NOT_STORED = "not_stored"    # 寫不進這台電腦，可以再試


def do(window: "AppWindow", change: Callable[[], Any], done: Callable[[Any], Any], gone: str) -> Done:
    """改一次

    Args:
        window: 主視窗；要跟人說的話經它的 say 與 set_notice
        change: 經譜庫核心改什麼
        done: 改好之後，以 change 的回傳值呼叫
        gone: 要改的已經不在時說什麼（字串鍵）
    """
    try:
        result = change()
    except NotThere:
        window.say(phrase(gone))
        return Done.GONE
    except OSError as error:
        window.set_notice(NOT_STORED, Notice(phrase("library.not_stored", error=why_not_stored(error)), urgent=True))
        return Done.NOT_STORED
    window.set_notice(NOT_STORED, None)
    done(result)
    return Done.DONE
