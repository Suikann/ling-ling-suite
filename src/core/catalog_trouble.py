# -*- coding: utf-8 -*-
"""
打開這台電腦上的譜庫時出了什麼事

譜庫核心以 trouble 交出，畫面照它說。
"""
from dataclasses import dataclass
from enum import Enum


class TroubleKind(Enum):
    """打開譜庫時出了什麼事"""
    SET_ASIDE = "set_aside"    # 內容讀不懂，改名留著，從空的開始
    NEWER = "newer"            # 更新版的泠靈存的，打不開也不能改
    UNREADABLE = "unreadable"  # 檔案讀不到，打不開也不能改


@dataclass(frozen=True)
class Trouble:
    """打開譜庫時出了什麼事

    Attributes:
        kind: 哪一種
        path: 說的是哪個檔；SET_ASIDE 是改名之後的
        error: 作業系統或 JSON 的錯誤訊息；上次打開時就改名留著的是空字串
    """
    kind: TroubleKind
    path: str
    error: str = ""

    @property
    def read_only(self) -> bool:
        """這次不能改譜庫，免得蓋掉讀不到的內容；看到的譜庫是空的"""
        return self.kind is not TroubleKind.SET_ASIDE
