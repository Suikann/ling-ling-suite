# -*- coding: utf-8 -*-
"""
一類樂器的總稱：聲部組（「吹管」「打擊組」「Strings」）、一整組打擊（「擊樂」），與只說是哪一類的（「笛」「鼓」）

檔名把總稱寫在前面時（「打擊-大鑼」「笛(梆笛)」「擊樂 定音鼓」），連著後面的才是聲部，那一段不是曲名。總稱照聲部組的名稱（core/score_order.py）、
它們的關鍵字與樂器表（core/instrument_table.py）認，不另外列。一種樂器（「笙」「琵琶」）不在裡面：它可能就是曲名，由 core/import_guess.py 看後面寫的是什麼。

使用範例：
    names_a_section("吹管組"), names_a_section("梆笛")     # (True, False)
    family_start("打擊樂1-大鑼", is_instrument)           # 4：前四個字是總稱，連同編號
    are_one_family("笙", "高音笙"), are_one_family("琵琶", "二胡")   # (True, False)
"""
import re
from typing import Callable, Set, Tuple

from core.constants import SECTION_KEYWORDS, SECTION_NAMES_EN, OrchestraType
from core.instrument_table import KNOWN_INSTRUMENTS
from core.score_order import section_names, section_of

_SECTIONS = {name for orchestra in OrchestraType for name in section_names(orchestra)}
_SECTION_WORDS = {name.removesuffix("樂") for name in _SECTIONS}
_IN_ENGLISH = {SECTION_NAMES_EN[name].casefold() for name in _SECTIONS}
# 樂器表上一整個聲部組當成一種的，與它的別的寫法：擊樂
_WHOLE_SECTIONS = {
    name.casefold() for known in KNOWN_INSTRUMENTS if _SECTIONS.intersection(known.aliases)
    for name in (known.name, known.english, *known.aliases) if name
}
# 只說是哪一類的，樂器表上不是一種樂器時才算；英文的多半就是一種樂器，「Snare Drum」的 Drum 不是總稱
_KINDS = {word for sections in SECTION_KEYWORDS.values() for _section, words in sections for word in words if not word.isascii()}


def _one_of(words: Set[str]) -> str:
    """其中一個，長的先比；英文要是單獨的字"""
    return "|".join(re.escape(word) + ("(?![a-z])" if word.isascii() else "") for word in sorted(words, key=lambda word: (-len(word), word)))


# 整個就是聲部組：吹管、吹管樂、吹管組、弦樂聲部、Strings
_SECTION = re.compile(rf"(?:{_one_of(_SECTION_WORDS)})(?:樂器?)?(?:組|聲?部)?|(?:{_one_of(_IN_ENGLISH)})", re.IGNORECASE)
_FAMILY = re.compile(
    rf"(?:(?P<whole>(?:{_one_of(_SECTION_WORDS | _WHOLE_SECTIONS)})(?:樂器?)?(?:組|聲?部)?|(?:{_one_of(_IN_ENGLISH)}))|(?P<kind>{_one_of(_KINDS)})組?)"
    r"(?:\s*(?:\d{1,2}|[IVX]{1,4}(?![A-Za-z])|[Ⅰ-Ⅻ]|[一二三四五六](?![一-鿿])))?", re.IGNORECASE,
)


def names_a_section(words: str) -> bool:
    """整個就是聲部組的名稱：「吹管」「吹管組」「弦樂聲部」「Strings」"""
    return _SECTION.fullmatch(words) is not None


def family_start(words: str, knows: Callable[[str], bool]) -> int:
    """開頭的總稱到第幾個字為止，連同編號；開頭不是總稱時為 0

    Args:
        words: 一段字
        knows: 一段字整個是不是一種樂器；是的不算總稱
    """
    match = _FAMILY.match(words)
    return 0 if match is None or match["kind"] and knows(match["kind"]) else match.end()


def are_one_family(one: str, other: str) -> bool:
    """在同一種樂團裡是同一個聲部組的：「笙」與「高音笙」"""
    return bool(sections_of(one) & sections_of(other))


def sections_of(voice: str) -> Set[Tuple[OrchestraType, str]]:
    """在哪一種樂團裡是哪個聲部組，寫的就是聲部組的名稱也算；都認不得時是空的"""
    is_section = names_a_section(voice)
    return {
        (orchestra, section) for orchestra in OrchestraType for section in section_names(orchestra) if section_of(voice, orchestra) == section
        or is_section and (voice.startswith(section.removesuffix("樂")) or voice.casefold() == SECTION_NAMES_EN[section].casefold())
    }
