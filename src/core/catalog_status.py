# -*- coding: utf-8 -*-
"""
這台電腦的譜庫跟 Google 上的那一份現在怎麼樣：最左欄一直看得到的那個狀態

譜庫核心（services/catalog_core.py）與譜庫帳號（services/catalogs.py）交出 CatalogStatus，畫面照它寫字與給按鈕。

使用範例：
    status = CatalogStatus(StatusKind.DOWNLOADING, remaining=12)
    if status.kind is StatusKind.INCOMPLETE:
        [(each.place.title, each.place.voice, each.why) for each in status.lacking]
"""
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Tuple

from core.catalog_scores import ScorePlace

class StatusKind(Enum):
    """現在怎麼樣"""
    SIGNED_OUT = "signed_out"    # 沒登入 Google
    EXPIRED = "expired"          # 登入過期了
    UNCHOSEN = "unchosen"        # 登入了，還沒選要用哪個譜庫
    OFFLINE = "offline"          # 連不上 Google，連上就接著做
    UNREADABLE = "unreadable"    # 讀不到譜庫目錄
    READING = "reading"          # 正在讀譜庫目錄
    DOWNLOADING = "downloading"  # 正在把譜抄到這台電腦
    INCOMPLETE = "incomplete"    # 有幾份沒抄下來，其他的都在
    COMPLETE = "complete"        # 每一份都在這台電腦


class Why(Enum):
    """讀不到譜庫目錄，或一份譜沒抄下來的原因"""
    GONE = "gone"                    # 已經不在 Google 上
    NO_PERMISSION = "no_permission"  # 這個帳號看不到
    DAMAGED = "damaged"              # 抄下來的跟 Google 上的不一樣
    NOT_STORED = "not_stored"        # 寫不進這台電腦
    NO_ANSWER = "no_answer"          # Google 沒有照平常回應
    NEWER = "newer"                  # 更新版的泠靈改過的譜庫


# 再試一次也沒有用的
LASTING = frozenset({Why.GONE, Why.NEWER})


@dataclass(frozen=True)
class LackingScore:
    """沒抄下來的一份譜：在譜庫的哪裡，與原因"""
    place: ScorePlace
    why: Why


@dataclass(frozen=True)
class CatalogStatus:
    """現在怎麼樣

    Attributes:
        kind: 哪一種
        remaining: 還有幾份譜沒抄到這台電腦，不算抄不下來的
        lacking: 抄不下來的
        why: 讀不到譜庫目錄（UNREADABLE）的原因；其他時候為 None
    """
    kind: StatusKind
    remaining: int = 0
    lacking: Tuple[LackingScore, ...] = ()
    why: Optional[Why] = None

    @property
    def can_retry(self) -> bool:
        """按「再試一次」有沒有用"""
        if self.kind is StatusKind.UNREADABLE:
            return self.why not in LASTING
        return any(each.why not in LASTING for each in self.lacking)
