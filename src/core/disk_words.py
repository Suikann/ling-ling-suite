# -*- coding: utf-8 -*-
"""
寫不進這台電腦時跟人說的原因：磁碟滿了說得出來，其他照系統的說法

使用範例：
    phrase("library.not_stored", error=why_not_stored(error))
"""
import errno
from typing import Union

from core.locale import Phrase, phrase

# 磁碟滿了，或這個使用者的額度用完了（Windows 沒有後者）
_FULL = {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)}


def is_full(error: OSError) -> bool:
    """這台電腦放不下了"""
    return error.errno in _FULL


def why_not_stored(error: OSError) -> Union[str, Phrase]:
    """為什麼寫不進去"""
    return phrase("disk.full") if is_full(error) else str(error)
