# -*- coding: utf-8 -*-
"""
為什麼不能在華夏上做事：發譜、撤回、收回共用的原因與動手前的重查

Halt 是每一首都會碰到的原因，一碰到就整個停下來；接著做得了沒有、要人做什麼，畫面照它寫（ui/app/huaxia_words.py）。

使用範例：
    try:
        operator = check(account)            # 背景執行緒
    except Halted as error:
        error.trouble.halt is Halt.NOT_OFFICER
"""
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from core.catalog_words import Words
from services.huaxia_account import HuaXiaAccount
from services.huaxia_auth_service import NotOfficer
from services.huaxia_client import HuaXiaError, HuaXiaErrorKind
from services.publish_service import FunctionProblem, recheck


class Halt(Enum):
    """每一首都發不了、停下來的原因；值存在這台電腦"""
    OFFLINE = "offline"              # 連不上華夏
    SIGNED_OUT = "signed_out"        # 沒有登入華夏
    EXPIRED = "expired"              # 登入失效了
    NOT_OFFICER = "not_officer"      # 不是幹部
    NO_FUNCTION = "no_function"      # 華夏沒有發譜函式
    WRONG_VERSION = "wrong_version"  # 發譜函式的版本不同
    ARCHIVED = "archived"            # 這一場的資料夾在華夏上封存了，團員看不到；要不要取消由人到華夏決定
    NOT_STORED = "not_stored"        # 寫不進這台電腦
    STOPPED = "stopped"              # 要關閉泠靈，發完手上那一首就停
    UNREADABLE = "unreadable"        # 華夏的回應看不懂（中間的機器換成一頁網頁），再試一次多半就好
    REJECTED = "rejected"            # 有幾首華夏不收，別首都發好了
    ERROR = "error"                  # 其他


@dataclass(frozen=True)
class Trouble:
    """為什麼發不了

    Attributes:
        halt: 哪一種
        not_officer: 不是幹部時，帳號的狀況
        version: 版本不同時，華夏是第幾版
        detail: 其他原因時，錯誤的說明
    """
    halt: Halt
    not_officer: Optional[NotOfficer] = None
    version: Optional[int] = None
    detail: Words = ""


class Halted(Exception):
    """整個停下來"""

    def __init__(self, trouble: Trouble):
        """
        Args:
            trouble: 原因
        """
        super().__init__(trouble.halt.value)
        self.trouble = trouble


def check(account: HuaXiaAccount) -> str:
    """重查登入、幹部身分與發譜函式的版本；會連網

    Args:
        account: 華夏帳號

    Returns:
        登入的 Discord 帳號名稱

    Raises:
        Halted: 發不了
        HuaXiaError: 連不上
    """
    if not account.look():
        raise Halted(trouble_of(account, HuaXiaError(HuaXiaErrorKind.SIGNED_OUT)))
    try:
        readiness = recheck(account.auth)
    except HuaXiaError as error:
        if not _is_token_refused(error):
            raise
        account.auth.drop_access_token()
        readiness = recheck(account.auth)
    if readiness.not_officer is not None:
        account.look()
        raise Halted(Trouble(Halt.NOT_OFFICER, readiness.not_officer))
    if readiness.function_problem is not None:
        is_missing = readiness.function_problem is FunctionProblem.MISSING
        raise Halted(Trouble(Halt.NO_FUNCTION if is_missing else Halt.WRONG_VERSION, version=readiness.function_version))
    return readiness.discord_name


def trouble_of(account: HuaXiaAccount, error: HuaXiaError) -> Trouble:
    """連華夏失敗的原因；登入沒了的也記下

    Args:
        account: 華夏帳號
        error: 請求的錯誤
    """
    halt = {
        HuaXiaErrorKind.UNREACHABLE: Halt.OFFLINE, HuaXiaErrorKind.SIGNED_OUT: Halt.SIGNED_OUT,
        HuaXiaErrorKind.SESSION_GONE: Halt.EXPIRED, HuaXiaErrorKind.MISSING_FUNCTION: Halt.NO_FUNCTION,
    }.get(error.kind, Halt.ERROR)
    if _is_token_refused(error):
        account.auth.drop_access_token()  # 換得到新的，接著做就好；換不到的會是 SESSION_GONE
        return Trouble(Halt.EXPIRED)
    if error.kind is HuaXiaErrorKind.REJECTED and error.status is None:
        return Trouble(Halt.UNREADABLE)
    if halt in (Halt.SIGNED_OUT, Halt.EXPIRED):
        account.look()
    return Trouble(halt, detail=error.detail or str(error))


def _is_token_refused(error: HuaXiaError) -> bool:
    """帶的 access token 過期了：PostgREST 回 401，Storage 回 400、說的是 JWT 或它的到期時間"""
    words = error.detail.lower()
    return error.status == 401 or error.kind is HuaXiaErrorKind.REJECTED and ("jwt" in words or '"exp" claim' in words)
