# -*- coding: utf-8 -*-
"""
從資料夾名稱或人打的字認出是第幾樂章、叫什麼，與一起放的幾個資料夾是不是同一套的樂章

認得第幾樂章（第三樂章、III、Ⅲ）、幾月（正月、三月、冬月、臘月）、春夏秋冬與宮商角徵羽。編號怎麼寫照 core/movement_names.py。
只寫著數字的（「02 花好月圓」）多半是節目單上的先後，不當成樂章；人說是的時候編號仍然認得出來。

使用範例：
    from core.movement_guess import are_movements, movement_from
    movement_from("第三樂章 秋之歌")       # MovementName("Ⅲ", "秋之歌", 3)
    movement_from("夏")                    # MovementName("Ⅱ", "夏", 2)
    are_movements(["春", "夏", "秋", "冬"])   # True
    are_movements(["春江花月夜", "秋湖月夜"])  # False
"""
import re
import unicodedata
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

from core.catalog_display import text_key
from core.movement_names import is_movement_numeral, movement_numeral, movement_title

_GAP = r"[\s.．。、,，:：;；·~～_)）\-－–—]"
_HAN = "[一二三四五六七八九十]{1,3}"
_ROMAN = r"[IVX]{1,5}(?![A-Za-z])"
# 第三樂章、第 3 樂章、Movement III、Mvt. 2
_NUMBERED = re.compile(
    rf"(?:第\s*(\d{{1,2}}|{_HAN}|{_ROMAN})\s*樂?章|(?:movement|mov|mvt)\.?\s*(\d{{1,2}}|{_ROMAN})(?!\w)){_GAP}*(.*)", re.IGNORECASE | re.DOTALL,
)
# IV. 水鄉綠野；Ⅳ水鄉綠野的羅馬數字是一個字，後面不必斷開
_LEADING_ROMAN = re.compile(rf"({_ROMAN})(?:{_GAP}+(.*)|)$", re.DOTALL)
_LEADING_SIGN = re.compile(rf"([Ⅰ-Ⅻ]){_GAP}*(.*)$", re.DOTALL)
# 4 水鄉綠野、四、水鄉綠野：看不出是不是樂章
_LEADING_NUMBER = re.compile(rf"(\d{{1,2}}|{_HAN}){_GAP}+(.+)$", re.DOTALL)
_ONLY_NUMBER = re.compile(rf"\d{{1,2}}|{_HAN}")
_MONTH = re.compile(rf"(\d{{1,2}}|{_HAN}|[正元冬臘腊])月")
_NAMED_MONTHS = {"正": 1, "元": 1, "冬": 11, "臘": 12, "腊": 12}
_SEASONS, _TONES = "春夏秋冬", "宮商角徵羽"
# 春、春之晨、春天、春 杜鵑花開；「春江花月夜」「夏夜」是曲名
_SEASON = re.compile(rf"([{_SEASONS}])(?:之.*|[天季]?(?:{_GAP}+.*)?)$", re.DOTALL)
_TONE = re.compile(rf"([{_TONES}])(?:[調音]?(?:{_GAP}+.*)?)$", re.DOTALL)
# 夾在一套裡、不照編號或季節取名的
_FIRST = ("序", "序曲", "序奏", "前奏", "引子", "楔子")
_LAST = ("尾", "尾聲", "尾奏", "終曲", "終章")


@dataclass(frozen=True)
class MovementName:
    """一個樂章

    Attributes:
        number: 第幾樂章，寫成「Ⅳ」；看不出來時為空字串
        name: 樂章名稱；只寫第幾樂章時為空字串
        place: 第幾個，排先後用；看不出來時為 None
    """
    number: str = ""
    name: str = ""
    place: Optional[int] = None

    @property
    def text(self) -> str:
        """畫面上寫成「Ⅳ 水鄉綠野」"""
        return movement_title("", self.number, self.name)


def movement_from(words: str) -> MovementName:
    """從資料夾名稱或人打的字認出一個樂章；認不出第幾個時整個是名稱"""
    return _recognized(words)[1]


def listed_movement(number: str, name: str) -> MovementName:
    """樂章工作表的一列（樂章編號、名稱）是哪個樂章"""
    return movement_from(f"{number} {name}".strip())


def are_movements(names: Sequence[str]) -> bool:
    """一起放的這幾個資料夾，從名稱就看得出是同一套的樂章：同一種寫法、沒有兩個一樣，中間可以夾著序曲、尾聲

    Args:
        names: 資料夾名稱
    """
    found = [_recognized(name) for name in names if _plain(name) not in (*_FIRST, *_LAST)]
    kinds, places = {kind for kind, _movement in found}, [movement.place for _kind, movement in found]
    if len(kinds) != 1 or len(set(places)) < len(places):
        return False
    return kinds == {"numbered"} or len(found) > 1 and kinds <= {"month", "season", "tone"}


def movement_order(movements: Sequence[MovementName]) -> List[int]:
    """這幾個樂章的先後，回傳各在第幾個；看不出第幾個的接在後面，照原本的先後"""
    def key(index: int) -> Tuple[int, int, int]:
        """排序鍵：序曲、照編號的、看不出來的、尾聲"""
        movement = movements[index]
        if movement.place is not None:
            return 1, movement.place, index
        return 0 if movement.name in _FIRST else 3 if movement.name in _LAST else 2, 0, index
    return sorted(range(len(movements)), key=key)


def matching_movements(wanted: Sequence[MovementName], known: Sequence[MovementName]) -> List[Optional[int]]:
    """要放的每個樂章是已經有的哪一個

    先看名稱一樣的，再看編號一樣、名稱說的不是別的事的（「春」就是「Ⅰ 春之晨」，「Ⅰ 杜鵑花開」不是）；一個只對到一次。

    Args:
        wanted: 要放的
        known: 已經有的

    Returns:
        各是 known 的第幾個；沒有時為 None
    """
    found: Dict[int, int] = {}
    taken: Set[int] = set()
    for is_same in (_same_name, _same_place):
        for index, movement in enumerate(wanted):
            place = next((
                place for place, other in enumerate(known) if place not in taken and is_same(movement, other)
            ), None) if index not in found else None
            if place is not None:
                found[index] = place
                taken.add(place)
    return [found.get(index) for index in range(len(wanted))]


def _same_name(a: MovementName, b: MovementName) -> bool:
    """名稱一樣，編號沒有說是別的"""
    return bool(a.name) and text_key(a.name) == text_key(b.name) and None in (a.place, b.place) or a == b


def _same_place(a: MovementName, b: MovementName) -> bool:
    """同一個編號；兩邊都有名稱時，一個是另一個的開頭"""
    names = sorted((text_key(a.name), text_key(b.name)), key=len)
    return a.place is not None and a.place == b.place and names[1].startswith(names[0])


def _recognized(words: str) -> Tuple[str, MovementName]:
    """（是哪一種寫法，認出來的樂章）；認不出來的寫法是空字串"""
    written = unicodedata.normalize("NFC", words).strip()
    plain = _plain(words)
    sign = _LEADING_SIGN.match(written)
    if sign:
        return "numbered", _numbered(sign[1], sign[2])
    match = _NUMBERED.match(plain)
    if match:
        return "numbered", _numbered(match[1] or match[2], match[3])
    match = _LEADING_ROMAN.match(plain)
    if match:
        return "numbered", _numbered(match[1], match[2] or "")
    match = _MONTH.match(plain)
    if match:
        place = _NAMED_MONTHS.get(match[1]) or _place(match[1])
        return ("month", _named(place, written)) if place and place <= 12 else ("", MovementName("", written))
    for kind, pattern, cycle in (("season", _SEASON, _SEASONS), ("tone", _TONE, _TONES)):
        match = pattern.match(plain)
        if match:
            return kind, _named(cycle.index(match[1]) + 1, written)
    match = _LEADING_NUMBER.match(plain)
    if match and _place(match[1]):
        return "", _numbered(match[1], match[2])
    return "", _numbered(plain, "") if _ONLY_NUMBER.fullmatch(plain) and _place(plain) else MovementName("", written)


def _plain(words: str) -> str:
    """比對用的寫法：全形換半形，去掉前後空白"""
    return unicodedata.normalize("NFKC", words).strip()


def _numbered(number: str, rest: str) -> MovementName:
    """寫著第幾的：編號與後面的名稱"""
    place = _place(number)
    return MovementName(_numeral(place) if place else "", rest.strip(), place)


def _named(place: int, words: str) -> MovementName:
    """名稱自己說了是第幾個的（三月、春）：整個都是名稱"""
    return MovementName(_numeral(place), words, place)


def _numeral(place: int) -> str:
    """第幾個寫成的編號"""
    return movement_numeral(str(place))


def _place(number: str) -> Optional[int]:
    """「3」「03」「三」「III」「Ⅲ」是第幾個；不是數字時為 None"""
    if number.isdecimal():
        return int(number) or None
    numeral = movement_numeral(number)
    if not is_movement_numeral(numeral):
        return None
    return int(numeral) if numeral.isdecimal() else int(unicodedata.numeric(numeral))
