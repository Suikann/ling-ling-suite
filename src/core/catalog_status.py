# -*- coding: utf-8 -*-
"""
這台電腦的譜庫跟 Google 上的那一份現在怎麼樣：最左欄一直看得到的那個狀態

譜庫核心（services/catalog_core.py）與譜庫帳號（services/catalogs.py）交出 CatalogStatus，畫面照它寫字與給按鈕。

使用範例：
    status = CatalogStatus(StatusKind.DOWNLOADING, remaining=12)
    if status.kind is StatusKind.INCOMPLETE:
        [(each.place.title, each.place.voice, each.why) for each in (*status.not_sent, *status.lacking)]
"""
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Tuple

from core.catalog_columns import SheetTrouble
from core.catalog_scores import ScorePlace


class StatusKind(Enum):
    """現在怎麼樣"""
    SIGNED_OUT = "signed_out"    # 沒登入 Google
    EXPIRED = "expired"          # 登入過期了
    UNCHOSEN = "unchosen"        # 登入了，還沒選要用哪個譜庫
    OFFLINE = "offline"          # 連不上 Google，連上就接著做
    FULL = "full"                # 寫不進這台電腦，寫得進去就接著做
    UNREADABLE = "unreadable"    # 讀不到譜庫目錄
    READING = "reading"          # 正在讀譜庫目錄
    UPLOADING = "uploading"      # 還有沒送到 Google 的，正在送
    DOWNLOADING = "downloading"  # 正在把譜抄到這台電腦
    INCOMPLETE = "incomplete"    # 有幾份沒傳上去或沒抄下來，其他的都好了
    NOT_UPDATED = "not_updated"  # 譜都在，Google 上的譜庫目錄有地方寫不進去或停了
    NOT_PLACED = "not_placed"    # 其他的都好了，沒登入時整理的有沒放進來的：檔讀不到、寫不進這台電腦
    UNDECIDED = "undecided"      # 其他的都好了，剩下別處改的、同名的要人選
    COMPLETE = "complete"        # 改的都在 Google 上，每一份譜也都在這台電腦


class Why(Enum):
    """讀不到譜庫目錄，或一份譜沒抄下來、沒傳上去的原因"""
    GONE = "gone"                    # 已經不在 Google 上
    NO_PERMISSION = "no_permission"  # 這個帳號看不到
    DAMAGED = "damaged"              # 抄下來的跟 Google 上的不一樣
    NOT_STORED = "not_stored"        # 寫不進這台電腦
    NO_ANSWER = "no_answer"          # Google 沒有照平常回應
    NEWER = "newer"                  # 更新版的泠靈改過的譜庫
    LACKING = "lacking"              # 譜庫目錄少了工作表或欄
    BROKEN = "broken"                # 這台電腦上的檔壞了，要換一個檔
    NOT_ARRIVED = "not_arrived"      # 不在這台電腦，Google 上也沒有：有的那一台還沒傳上來
    NO_SPACE = "no_space"            # Google 雲端硬碟的空間用完了
    NO_FOLDER = "no_folder"          # 要放進去的資料夾已經不在 Google 上
    CHANGED = "changed"              # 別處也換過這份譜
    NOT_RENAMED = "not_renamed"      # Google 上的資料夾或檔名沒有跟著改


# 再試一次也沒有用的
LASTING = frozenset({Why.GONE, Why.NEWER, Why.BROKEN, Why.NOT_ARRIVED})


@dataclass(frozen=True)
class LackingScore:
    """沒抄下來、或沒傳上去的一份譜：在譜庫的哪裡，與原因"""
    place: ScorePlace
    why: Why


@dataclass(frozen=True)
class CatalogStatus:
    """現在怎麼樣

    Attributes:
        kind: 哪一種
        remaining: 還有幾份譜沒抄到這台電腦，不算抄不下來的
        lacking: 抄不下來的，連同別台電腦還沒傳上來、這台復原時要用到的
        not_sent: 傳不上去的
        why: 讀不到譜庫目錄（UNREADABLE）的原因；其他時候為 None
        troubles: 譜庫目錄哪裡有問題：少了什麼、哪一頁停了、為什麼寫不進去
        never_read: 還沒讀到過這個譜庫：不能說成譜庫是空的，也不能說譜都在這台電腦上
        unsent: 這台電腦改了、還沒送到 Google 的有幾處，不算傳不上去的與要人選的；一份譜一處，一首的其他資訊一處
        to_choose: 別處改的有幾處要人選（core/catalog_elsewhere.py）：兩邊改到同一格的先照這台電腦的，沒有寫到 Google
        arriving: 沒登入時整理的，跟譜庫裡的同名、要人選了才放進來的有幾首
    """
    kind: StatusKind
    remaining: int = 0
    lacking: Tuple[LackingScore, ...] = ()
    not_sent: Tuple[LackingScore, ...] = ()
    why: Optional[Why] = None
    troubles: Tuple[SheetTrouble, ...] = ()
    never_read: bool = False
    unsent: int = 0
    to_choose: int = 0
    arriving: int = 0

    @property
    def will_send(self) -> bool:
        """放著就會送完：關閉前值得等"""
        return self.unsent > 0 and self.kind in (StatusKind.READING, StatusKind.UPLOADING, StatusKind.INCOMPLETE)

    @property
    def not_uploaded(self) -> Tuple[LackingScore, ...]:
        """not_sent 裡內容還沒到 Google 的"""
        return tuple(each for each in self.not_sent if each.why is not Why.NOT_RENAMED)

    @property
    def not_renamed(self) -> int:
        """譜在 Google 上、只是資料夾或檔名沒改到的有幾首"""
        return len({each.place.piece_id for each in self.not_sent if each.why is Why.NOT_RENAMED})

    @property
    def failed_uploads(self) -> int:
        """傳不上去、再試一次可能傳得上去的有幾份；壞掉的檔、只是名稱沒改到的不算"""
        return sum(each.why not in LASTING for each in self.not_uploaded)

    @property
    def can_retry(self) -> bool:
        """按「再試一次」有沒有用：讀不到、寫不進去或有幾份沒抄下來，而且不是再試也一樣的"""
        if self.kind is StatusKind.UNREADABLE:
            return self.why not in LASTING
        if self.kind in (StatusKind.NOT_UPDATED, StatusKind.FULL):
            return True
        return self.kind is StatusKind.INCOMPLETE and any(each.why not in LASTING for each in (*self.not_sent, *self.lacking))
