# -*- coding: utf-8 -*-
"""
華夏的事怎麼跟人說：為什麼不能發、為什麼沒登入成、一首跟上次發的差在哪裡

發譜、撤回、收回的畫面都用這裡的，同一個原因只有一種說法。

使用範例：
    trouble_words(desk.trouble)
    login_words(error)                      # HuaXiaLoginFailed
    difference_words(row)                   # 「換 2 份譜：梆笛、二胡　改人數：琵琶」
"""
from typing import Sequence, Tuple, Union

from core.locale import Phrase, phrase
from core.publish_contents import Change, Difference
from core.publish_state import KeptCount
from services.huaxia_auth_service import AccountStanding, HuaXiaLoginFailed, HuaXiaLoginFailure, NotOfficer
from services.huaxia_client import PUBLISH_INTERFACE_VERSION
from services.huaxia_trouble import Halt, Trouble
from services.publish_sheet import Problem
from ui.app.parts import Words, beside

# 一種改動最多寫幾個聲部，其他的寫「…」
_NAMED = 3
_LOGIN = {
    HuaXiaLoginFailure.BROWSER_NOT_OPENED: phrase("google.failed.browser"),
    HuaXiaLoginFailure.TIMED_OUT: phrase("distribute.login.timed_out"), HuaXiaLoginFailure.DENIED: phrase("distribute.login.denied"),
}
_STANDING = {
    AccountStanding.JUST_CREATED: "distribute.officer.just_created", AccountStanding.AWAITING_APPROVAL: "distribute.officer.awaiting",
    AccountStanding.DISABLED: "distribute.officer.disabled", AccountStanding.NOT_OFFICER: "distribute.officer.not_officer",
}
_CHANGES = {
    Change.REPLACED: "distribute.change.replaced", Change.ADDED: "distribute.change.added", Change.TAKEN: "distribute.change.taken",
    Change.COUNT: "distribute.change.count", Change.MORE: "distribute.change.more", Change.UNUSED: "distribute.change.unused",
}


def trouble_words(trouble: Trouble) -> Words:
    """為什麼不能發，要做什麼才行"""
    if trouble.halt is Halt.NOT_OFFICER and trouble.not_officer is not None:
        return officer_words(trouble.not_officer)
    if trouble.halt is Halt.WRONG_VERSION:
        return phrase("distribute.halt.wrong_version", found=trouble.version, expected=PUBLISH_INTERFACE_VERSION)
    return phrase(f"distribute.halt.{trouble.halt.value}", error=trouble.detail)


def officer_words(not_officer: NotOfficer) -> Words:
    """不是幹部：登入的是誰、帳號怎麼了、要做什麼"""
    return phrase(_STANDING[not_officer.standing], name=not_officer.discord_name or "Discord")


def login_words(error: Exception) -> Words:
    """沒登入成的原因；人自己取消的是空字串"""
    if not isinstance(error, HuaXiaLoginFailed):
        return phrase("distribute.login.failed", error=str(error))
    if error.failure is HuaXiaLoginFailure.CANCELLED:
        return ""
    if error.not_officer is not None:
        return officer_words(error.not_officer)
    return _LOGIN.get(error.failure, phrase("distribute.login.failed", error=error.detail))


def difference_words(difference: Difference, copies: int) -> Words:
    """跟上次發的差在哪裡；第一次發的寫有幾份。華夏上不見了的另外寫（lost_words）

    Args:
        difference: 差在哪裡
        copies: 要發幾份
    """
    if difference.is_first:
        return phrase("distribute.first", count=copies) if copies else phrase("distribute.first.none")
    if difference.is_same:
        return phrase("distribute.same")
    return beside(*(
        phrase("distribute.change.about", names=_about(names)) if change is Change.ABOUT else
        phrase(_CHANGES[change], count=len(names), names=_names(names)) for change, names in difference.changes.items()
        if change is not Change.LOST
    ))


def lost_words(difference: Difference) -> Words:
    """「華夏上不見了：二胡」；都在時是空字串"""
    lost = difference.changes.get(Change.LOST, ())
    return phrase("distribute.change.lost", names=_names(lost)) if lost else ""


def about_words(names: Sequence[str]) -> Words:
    """曲名、作曲家或時長有人在華夏上改過，不動它；names 是哪幾欄，沒有時是空字串"""
    return phrase("distribute.about.theirs", names=_about(names)) if names else ""


def _about(names: Sequence[str]) -> Tuple[Phrase, ...]:
    """「曲名、作曲」"""
    return tuple(phrase(f"distribute.about.{name}") for name in names)


def _names(names: Sequence[str]) -> Union[Phrase, Tuple[Phrase, ...]]:
    """幾個聲部寫成「梆笛、二胡、琵琶…」；總譜（空字串）照介面語言寫"""
    listed = tuple(phrase("distribute.name", name=name) if name else phrase("library.score") for name in names[:_NAMED])
    return phrase("distribute.names.more", names=listed) if len(names) > _NAMED else listed


def lacking_words(names: Sequence[str]) -> Words:
    """「缺 低音笙」；沒有缺的是空字串"""
    return phrase("distribute.lacking", names=_names(names)) if names else ""


def kept_words(name: str, kept: Sequence[KeptCount]) -> Words:
    """別人在華夏上改過人數、先留著沒動的是哪幾個聲部，現在各幾人；name 是演出名稱"""
    voices = tuple(phrase("distribute.kept.voice", title=each.title, name=each.name, count=each.count) for each in kept[:_NAMED])
    return phrase("distribute.kept", name=name, voices=phrase("distribute.names.more", names=voices) if len(kept) > _NAMED else voices)


def problem_words(problem: Problem, names: Sequence[str]) -> Words:
    """一首為什麼發不了；names 是哪幾個聲部"""
    if not names:
        return phrase(f"distribute.problem.{problem.value}")
    return phrase(f"distribute.problem.{problem.value}", names=_names(names))
