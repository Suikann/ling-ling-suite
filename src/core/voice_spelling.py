# -*- coding: utf-8 -*-
"""
聲部名稱的拆與寫：樂器的名稱、結尾的編號、後面的括號

「高嗩1、2」是「高嗩」加上 1 與 2，寫成「高音嗩吶 I、II」；「揚琴（簡譜）」是「揚琴」加上括號。是哪種樂器由 core/instrument_book.py 查，
這裡只管字怎麼拆、怎麼拼回去。編號到十寫羅馬數字，跟比對的規則（core/voice_names.py）認得的一樣；再大的照寫阿拉伯數字。

使用範例：
    split_numbers("新笛 1、2").words             # 新笛
    numbered("新笛", (1, 2))                     # 新笛 I、II
    numbered("Xindi", (1, 2), is_english=True)   # Xindi I, II
"""
import re
import unicodedata
from typing import Callable, List, NamedTuple, Optional, Sequence, Tuple

ROMAN_NUMERALS = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X")
_CHINESE = "一二三四五六七八九十"
# 羅馬數字的字元 Ⅰ 到 Ⅻ 先換成這裡的，兩個連在一起（ⅠⅡ）才不會看成另一個數（III）
_SIGNS = {chr(start + place): chr(0xE001 + place) for start in (0x2160, 0x2170) for place in range(12)}
_SIGN = "[\ue001-\ue00c]"
_NUMBER = (
    rf"(?:[0-9]+|{_SIGN}|(?<![^\W_一-鿿])(?:viii|vii|vi|iv|ix|iii|ii|i|v|x)(?![a-z])|(?<![{_CHINESE}])[{_CHINESE}](?![{_CHINESE}]))"
)
_BETWEEN = rf"(?:[\s、,，&+/.~\-–]+|(?<={_SIGN})(?={_SIGN}))"
# 結尾的編號：前面隔開的、幾個編號、後面的括號
_NUMBERS = re.compile(rf"(?P<gap>[\s\-_.、()\[\]【】〔〕]*)(?P<numbers>{_NUMBER}(?:{_BETWEEN}{_NUMBER})*)[\s\-_.、()\[\]【】〔〕]*$")
_RANGE = re.compile(r"[~\-–]")
# 用橫線接的兩個數：「1-2」是範圍，也可能是第一部的第二份
_PAIR = re.compile(r"([0-9]+)\s*[\-–]\s*([0-9]+)")
_BRACKETED = re.compile(r"[(\[【〔].*[)\]】〕]")
# 一個人兼兩樣，或幾樣寫在一起
_SEVERAL = re.compile(r"[兼、/&+]")
# 接在編號前面時，那不是樂器的名稱：「1至4」「第1」
_NOT_A_NAME = "至到和與及跟第"


class Numbered(NamedTuple):
    """去掉結尾編號的名稱

    Attributes:
        words: 編號前面的字，照原本的寫法
        numbers: 結尾的編號，依先後；沒有、看不懂時是空的
        is_glued: 有中文的編號緊接在字後面：「二胡一」是二胡的一部，「萬一」不是
        unread: 看不懂的編號，照原本的寫法：「1-1、1-2」「3~1」
        ranged: 看成範圍的編號，照原本的寫法：「1-2」；旁邊的聲部寫著 1-1、2-1 時它不是範圍
        is_split: 一定是一部分成幾份的寫法：「1-1」「2-1」「1-2、1-3」
        desk: 用橫線接的第一對數：「1-2」是（1，2）；沒有時為 None
    """
    words: str
    numbers: Tuple[int, ...] = ()
    is_glued: bool = False
    unread: str = ""
    ranged: str = ""
    is_split: bool = False
    desk: Optional[Tuple[int, int]] = None


def split_numbers(name: str) -> Numbered:
    """拆出結尾的編號，「新笛 1、2」有兩個；沒有編號，或整個就是編號時照原樣"""
    folded, places = _folded(name)
    found = _NUMBERS.search(folded)
    if found is None or not name[:places[found.start()]].strip():
        return Numbered(name)
    words, typed = name[:places[found.start()]], found["numbers"]
    is_glued = typed[0] in _CHINESE and not found["gap"]
    numbers, pairs = _numbers_in(typed), [(int(pair[1]), int(pair[2])) for pair in _PAIR.finditer(typed)]
    as_typed = name[places[found.start("numbers")]:places[found.end("numbers")]]
    is_split = not numbers and (
        any(first >= last for first, last in pairs) or any(last >= after for (_first, last), (after, _last) in zip(pairs, pairs[1:]))
    )
    unread, ranged = "" if numbers else as_typed, as_typed if numbers and pairs else ""
    return Numbered(words, numbers, is_glued, unread, ranged, is_split, next(iter(pairs), None))


def ending_of(name: str) -> str:
    """結尾的編號，連同前面的空白：「二胡 II」是「 II」；沒有編號時是空字串。名稱放不下時留著它，才分得出第一部與第二部"""
    return name[len(split_numbers(name).words):]


def _numbers_in(typed: str) -> Tuple[int, ...]:
    """幾個編號各是多少，範圍「1-3」是 1、2、3；範圍看不懂（1-1、3~1、1-2 接著 1-3、超過十）時是空的

    Args:
        typed: _NUMBERS 找到的
    """
    found = list(re.finditer(_NUMBER, typed))
    numbers: List[int] = []
    was_range = False
    for before, each in zip([None, *found], found):
        number, between = _number_of(each.group()), typed[before.end():each.start()] if before else ""
        is_range = bool(_RANGE.search(between))
        if is_range and (was_range or not numbers[-1] < number <= len(ROMAN_NUMERALS)):
            return ()
        if before and not between and numbers[-1] >= number:
            return ()  # ⅩⅠ 可能是十一
        numbers += range(numbers[-1] + 1, number + 1) if is_range else (number,)
        was_range = is_range
    has_range = any(_RANGE.search(typed[before.end():each.start()]) for before, each in zip(found, found[1:]))
    return () if has_range and numbers != sorted(set(numbers)) else tuple(numbers)


def _number_of(typed: str) -> int:
    """一個編號是多少"""
    if typed.isdecimal():
        return int(typed)
    if typed in _CHINESE:
        return _CHINESE.index(typed) + 1
    return ord(typed) - 0xE000 if typed in _SIGNS.values() else ROMAN_NUMERALS.index(typed.upper()) + 1


def split_note(name: str) -> Tuple[str, str, str]:
    """拆出括號：（前面的，括號連同裡面的，後面的）；沒有括號、括號在最前面時後兩個是空的"""
    folded, places = _folded(name)
    found = _BRACKETED.search(folded)
    if found is None or not found.start():
        return name, "", ""
    start, end = places[found.start()], places[found.end()]
    return name[:start].strip(), name[start:end], name[end:].strip()


def numbered(name: str, numbers: Sequence[int], is_english: bool = False) -> str:
    """名稱加上編號：「新笛 I、II」，英文「Xindi I, II」"""
    written = (", " if is_english else "、").join(
        ROMAN_NUMERALS[number - 1] if 0 < number <= len(ROMAN_NUMERALS) else str(number) for number in numbers
    )
    return f"{name} {written}" if written else name


def with_note(name: str, note: str, numbers: Sequence[int], is_english: bool = False) -> str:
    """名稱接上括號與括號後面的編號：「揚琴（簡譜）II」，英文「Yangqin (簡譜) II」"""
    if is_english:
        return numbered(f"{name} {note.replace('（', '(').replace('）', ')')}", numbers, is_english)
    return name + note.replace("(", "（").replace(")", "）") + numbered("", numbers).strip()


def with_numerals(name: str, is_instrument: Callable[[str], bool]) -> str:
    """認不得的名稱：字照原樣，編號寫羅馬數字，「排鼓2」是「排鼓 II」。英文的與看不出是不是編號的不動；兼奏的是前面那一樣的編號

    Args:
        name: 聲部名稱
        is_instrument: 這幾個字是不是一種樂器：中文的編號緊接在它後面才算（「竹笛一」是，「萬一」不是）
    """
    before, several, after = name.partition("兼")
    found = split_numbers(before if several else name)
    stem, _note, rest = split_note(found.words)
    is_whole = _is_a_name(stem) and not rest and (not re.search(r"[（(\[【〔]", stem) or bool(_note))
    if not found.numbers or not is_whole or _SEVERAL.search(found.words) or found.is_glued and not is_instrument(found.words):
        return name
    return numbered(found.words, found.numbers) + (f" 兼{after}" if several else "")


def names_several(words: str) -> bool:
    """寫了不只一種樂器：「竹笛兼口笛」「大鑼、小鑼」"""
    return bool(_SEVERAL.search(words))


def _is_a_name(words: str) -> bool:
    """像一種樂器的中文名稱：沒有數字，最後一個字是中文、不是接著編號的字"""
    return bool(words) and unicodedata.category(words[-1]) == "Lo" and words[-1] not in _NOT_A_NAME and not re.search(r"\d", words)


def _folded(name: str) -> Tuple[str, List[int]]:
    """（全形轉半形、不分大小寫的，其中每一個字原本在第幾個；最後多一個是結尾）；羅馬數字的字元換成 _SIGNS 的"""
    pieces = [_SIGNS.get(char) or unicodedata.normalize("NFKC", char).casefold() for char in name]
    return "".join(pieces), [*(place for place, piece in enumerate(pieces) for _char in piece), len(name)]
