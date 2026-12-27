# -*- coding: utf-8 -*-
"""
從資料夾名稱或人打的字認出是第幾樂章、叫什麼，與一起放的幾個資料夾是不是同一套的樂章

認得第幾樂章（第三樂章、樂章三、III、Ⅲ）、幾月（正月、三月、冬月、臘月）、春夏秋冬與宮商角徵羽，簡體也認得。編號怎麼寫照
core/movement_names.py。前面連著曲名的（「四季-春」「《四季》第一樂章」「四季（一）」）去掉曲名再認。

只寫著數字的（「02 花好月圓」）多半是節目單上的先後，不當成樂章，數字跟季節、月份對得上的（「1.春」）才算；人說是的時候編號仍然認得
出來。字母寫的羅馬數字可能是曲名的一部分（「I Got Rhythm」），曲名後面只寫國字的（「四季 一」）可能是別的意思，從一開始連著的好幾個
才算；曲名後面寫阿拉伯數字的不算，那多半是同一首放了兩次（「望春風 (2)」）。

使用範例：
    from core.movement_guess import movement_from, suite_of
    movement_from("第三樂章 秋之歌")       # MovementName("Ⅲ", "秋之歌", 3)
    movement_from("夏")                    # MovementName("Ⅱ", "夏", 2)
    suite_of(["四季-春", "四季-夏"], "下載")   # Suite("四季", (MovementName("Ⅰ", "春", 1), MovementName("Ⅱ", "夏", 2)), False)
    suite_of(["春江花月夜", "秋湖月夜"], "")   # None
"""
import os
import re
import unicodedata
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

from core.catalog_display import text_key
from core.import_guess import split_form, unwrapped
from core.movement_names import is_movement_numeral, movement_numeral, movement_title

_GAP = r"[\s.．。、,，:：;；·~～_)）\-－–—]"
_HAN = "[一二三四五六七八九十]{1,3}"
_ROMAN = r"[IVX]{1,7}(?![A-Za-z])"
# 比對時換成繁體的：樂、宮、臘
_SIMPLIFIED = str.maketrans({"\u4e50": "樂", "\u5bab": "宮", "\u814a": "臘"})
# 第三樂章、第 3 樂章、樂章三、Movement III、Mvt. 2
_ONE = (
    rf"(?:第\s*(\d{{1,2}}|{_HAN}|{_ROMAN})\s*樂?章|(?:樂章|(?<![a-z])(?:movement|mov|mvt)\.?)\s*(\d{{1,2}}(?!\w)|{_ROMAN}(?!\w)|{_HAN}(?=$|{_GAP})))"
)
_NUMBERED = re.compile(rf"{_ONE}{_GAP}*(.*)", re.IGNORECASE | re.DOTALL)
_OPENING = r"[(\[【〔]"
# 前面還有字的：四季 第一樂章、四季第一樂章、四季(第一樂章)
_NUMBERED_AFTER = re.compile(rf"(.+?){_GAP}*{_OPENING}?{_ONE}{_GAP}*(.*)", re.IGNORECASE | re.DOTALL)
# IV. 水鄉綠野；Ⅳ水鄉綠野的羅馬數字是一個字，後面不必斷開
_LEADING_ROMAN = re.compile(rf"({_ROMAN})(?:{_GAP}+(.*)|)$", re.DOTALL)
_LEADING_SIGN = re.compile(rf"([Ⅰ-Ⅻ]){_GAP}*(.*)$", re.DOTALL)
# 4 水鄉綠野、四、水鄉綠野、(四)水鄉綠野：看不出是不是樂章
_LEADING_NUMBER = re.compile(rf"(?:\(\s*)?(\d{{1,2}}|{_HAN}){_GAP}+(.+)$", re.DOTALL)
_ONLY_NUMBER = re.compile(rf"\d{{1,2}}|{_HAN}")
_MONTH = re.compile(rf"(\d{{1,2}}|{_HAN}|[正元冬臘])月")
_NAMED_MONTHS = {"正": 1, "元": 1, "冬": 11, "臘": 12}
_SEASONS, _TONES = "春夏秋冬", "宮商角徵羽征"  # 征是徵的簡體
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


@dataclass(frozen=True)
class Suite:
    """同一套的幾個樂章

    Attributes:
        title: 名稱裡寫的曲名；沒有寫時是上一層的
        movements: 每一個，依給的先後
        is_numbered: 寫著第幾樂章；不是時是照季節、月份、五音取名的，也可能只是照時間分的資料夾
    """
    title: str
    movements: Tuple[MovementName, ...]
    is_numbered: bool = True


def suite_of(names: Sequence[str], above: str) -> Optional[Suite]:
    """一起放的這幾個資料夾，從名稱就看得出是同一套的樂章：同一種寫法、沒有兩個一樣，中間可以夾著序曲、尾聲。不是時為 None

    每個都連著曲名的（「四季-春」「四季第一樂章」）先去掉：上一層寫的曲名，或它們共同的開頭；曲名前面還有節目單的先後（「01 四季-春」）時
    一起去掉。上一層連著體裁的（「四季組曲」），這些資料夾只寫「四季」也是它。

    Args:
        names: 資料夾名稱
        above: 上一層的名稱
    """
    whole = split_form(above)[0]
    for these in (list(names), [_without_number(name) for name in names]):
        for title in dict.fromkeys(filter(None, (above, whole, _shared_start(these), _before_number(these)))):
            cut = [without_title(name, title) for name in these]
            if cut != these and _are_movements(cut, is_titled=True):
                return _suite(above if unwrapped(title) == whole else unwrapped(title), cut)
    return _suite(above, names) if _are_movements(names) else None


def _suite(title: str, names: Sequence[str]) -> Suite:
    """這幾個名稱（已經沒有曲名）的一套"""
    return Suite(title, tuple(movement_from(name) for name in names), not any(map(is_by_time, names)))


def is_by_time(name: str) -> bool:
    """名稱是季節、月份或五音的：可能是樂章，也可能只是照時間分的資料夾"""
    return _recognized(name)[0] in ("month", "season", "tone")


def is_same_time(words: str, name: str) -> bool:
    """words 說的就是 name 這個季節、月份或五音：「春之晨」是「春」，「春江花月夜」「三月街」是別的事"""
    kind, movement = _recognized(words)
    other_kind, other = _recognized(name)
    is_glued = kind == "month" and _MONTH.sub("", _plain(words), count=1)[:1].isalnum()
    return is_by_time(words) and (kind, movement.place) == (other_kind, other.place) and not is_glued


def without_title(words: str, title: str) -> str:
    """去掉開頭連著的曲名：「四季-春」「四季春」「《四季》春」是「春」；沒有連著、去掉之後沒有字的照原樣"""
    title = re.escape(unwrapped(_plain(title)))
    start = re.match(rf"(?:{title}|[《「]{title}[》」]){_GAP}*", _plain(words)) if title else None
    rest = _plain(words)[start.end():] if start else ""
    # 換過寫法的只拿來比，留下原本寫的字
    return next((words[place:].strip() for place in range(len(words)) if _plain(words[place:]) == rest), words) if rest else words


def _shared_start(names: Sequence[str]) -> str:
    """好幾個名稱共同的開頭，切在斷得開的地方；沒有時為空字串"""
    shared = os.path.commonprefix([_plain(name) for name in names]) if len(names) > 1 else ""
    start = re.match(rf"(.*[^\s])(?:{_GAP}|{_OPENING})", shared, re.DOTALL)
    return re.sub(rf"{_GAP}+$", "", start[1]) if start else ""


def _before_number(names: Sequence[str]) -> str:
    """每個名稱在「第幾樂章」前面都寫著一樣的字時，就是它；沒有時為空字串"""
    found = {match[1].strip() if match else "" for match in (_NUMBERED_AFTER.match(_plain(name)) for name in names)}
    return found.pop() if len(found) == 1 else ""


def _without_number(name: str) -> str:
    """去掉開頭的編號：「01 四季-春」是「四季-春」；沒有的照原樣"""
    match = _LEADING_NUMBER.match(name.strip())
    return match[2] if match else name


def _are_movements(names: Sequence[str], is_titled: bool = False) -> bool:
    """suite_of 的內裡，名稱裡已經沒有曲名；is_titled 是原本連著曲名"""
    found = [_recognized(name) for name in names if _plain(name) not in (*_FIRST, *_LAST)]
    kinds, places = {kind for kind, _movement in found}, [movement.place for _kind, movement in found]
    if None in places or len(set(places)) < len(places):
        return False
    if kinds == {"letters"} or is_titled and kinds == {"counted"}:
        return len(found) > 1 and sorted(places) == list(range(1, len(places) + 1))
    return bool(kinds) and kinds <= {"numbered", "letters"} or len(kinds) == 1 and len(found) > 1 and kinds <= {"month", "season", "tone"}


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
    """（是哪一種寫法，認出來的樂章）；認不出來的、只寫著阿拉伯數字的寫法是空字串"""
    written = unicodedata.normalize("NFC", words).strip()
    inner = written if written[:1] in "《「" else unwrapped(written)  # 書名號裡的是曲名
    if inner != written:
        kind, movement = _recognized(inner)
        return (kind, movement) if movement.place else ("", MovementName("", written))
    plain = _plain(words)
    sign = _LEADING_SIGN.match(written)
    if sign:
        return "numbered", _numbered(sign[1], sign[2])
    match = _NUMBERED.match(plain)
    if match:
        return "numbered", _numbered(match[1] or match[2], match[3])
    match = _LEADING_ROMAN.match(plain)
    if match and _place(match[1]):
        return "letters", _numbered(match[1], match[2] or "")
    match = _LEADING_NUMBER.match(plain)
    if match and _place(match[1]):
        kind, movement = _recognized(match[2])
        is_agreed = kind and movement.place == _place(match[1])  # 「1.春」「01 第一樂章」：兩個說的一樣
        return (kind, movement) if is_agreed else ("", _numbered(match[1], match[2]))
    match = _NUMBERED_AFTER.match(plain)
    if match:
        return "numbered", _numbered(match[2] or match[3], " ".join(filter(None, (unwrapped(match[1].strip()), match[4].strip()))))
    match = _MONTH.match(plain)
    if match:
        place = _NAMED_MONTHS.get(match[1]) or _place(match[1])
        return ("month", _named(place, written)) if place and place <= 12 else ("", MovementName("", written))
    for kind, pattern, cycle in (("season", _SEASON, _SEASONS), ("tone", _TONE, _TONES)):
        match = pattern.match(plain)
        if match:
            place = cycle.index(match[1]) + 1
            return kind, _named(place if place <= len(_TONES) - 1 else _TONES.index("徵") + 1, written)
    if _ONLY_NUMBER.fullmatch(plain) and _place(plain):
        return "" if plain.isdecimal() else "counted", _numbered(plain, "")
    return "", MovementName("", written)


def _plain(words: str) -> str:
    """比對用的寫法：全形換半形、簡體的那幾個字換成繁體，去掉前後空白"""
    return unicodedata.normalize("NFKC", words).translate(_SIMPLIFIED).strip()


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
