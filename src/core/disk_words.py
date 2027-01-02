# -*- coding: utf-8 -*-
"""
跟人說磁碟上的事：寫不進這台電腦的原因（磁碟滿了、已經換成別的譜庫說得出來，其他照系統的說法）、檔案多大

使用範例：
    phrase("library.not_stored", error=why_not_stored(error))
    size_text(24_100_000)     # "24.1 MB"
"""
import errno
from typing import Union

from core.catalog_trouble import CatalogClosed
from core.locale import Phrase, phrase

# 磁碟滿了，或這個使用者的額度用完了（Windows 沒有後者）
_FULL = {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)}


def is_full(error: OSError) -> bool:
    """這台電腦放不下了"""
    return error.errno in _FULL


def why_not_stored(error: OSError) -> Union[str, Phrase]:
    """為什麼寫不進去"""
    if isinstance(error, CatalogClosed):
        return phrase("catalog.closed")
    return phrase("disk.full") if is_full(error) else str(error)


def size_text(size: int) -> str:
    """檔案大小（MB，與大小上限同一種單位）"""
    return f"{size / 1000 / 1000:.1f} MB"


def limit_text(size: int) -> str:
    """大小上限：「20 MB」，整數的不寫小數"""
    return f"{size / 1000 / 1000:g} MB"
