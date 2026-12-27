# -*- coding: utf-8 -*-
"""
樂章寫成什麼（新視窗）：編號一律寫 Ⅰ、Ⅱ、Ⅲ，單獨指一個樂章寫「春天 Ⅳ 水鄉綠野」，節目單上整套在前寫「《春天》組曲 Ⅰ、Ⅲ、Ⅳ」
（GLOSSARY.md 的「樂章」）

使用範例：
    from core.movement_names import movement_numeral, movement_title, program_line
    movement_numeral("第四樂章")                     # "Ⅳ"
    movement_title("春天", "Ⅳ", "水鄉綠野")          # "春天 Ⅳ 水鄉綠野"
    program_line("春天", "組曲", [("Ⅰ", "杜鵑花開"), ("Ⅲ", "採茶對歌")])     # "《春天》組曲 Ⅰ、Ⅲ"
"""
import re
import unicodedata
from typing import Callable, Optional, Sequence, Tuple, TypeVar

T = TypeVar("T")

_NUMERALS = "ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫ"
_HAN = "一二三四五六七八九"
_ROMAN_TENS = {"": 0, "X": 1, "XX": 2, "XXX": 3}
_ROMAN_ONES = {words: place for place, words in enumerate(("", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX"))}


def movement_numeral(words: str) -> str:
    """樂章的編號：4、04、4.、IV、Ⅳ、四、第四樂章都寫成「Ⅳ」；十三以後沒有一個字的寫法，寫「13」；不是數字的照原樣"""
    plain = re.sub(r"第|樂章|\s", "", unicodedata.normalize("NFKC", words)).upper().rstrip(".。、,:)")
    place = _number(plain)
    if place is None:
        return words.strip()
    return _NUMERALS[place - 1] if place <= len(_NUMERALS) else str(place)


def _number(plain: str) -> Optional[int]:
    """寫成阿拉伯數字、國字（到九十九）或羅馬數字（到三十九）的一個數，從 1 起算；不是時為 None"""
    if re.fullmatch(r"[0-9]{1,3}", plain):
        return int(plain) or None
    han = re.fullmatch(rf"(?:([{_HAN}]?)(十))?([{_HAN}]?)", plain)
    if plain and han is not None:
        tens = _HAN.index(han[1]) + 1 if han[1] else 1 if han[2] else 0
        return tens * 10 + (_HAN.index(han[3]) + 1 if han[3] else 0)
    roman = re.fullmatch(r"(X{0,3})(IX|IV|V?I{0,3})", plain)
    return _ROMAN_TENS[roman[1]] * 10 + _ROMAN_ONES[roman[2]] if plain and roman is not None else None


def movement_place(number: str) -> Optional[int]:
    """這個編號（movement_numeral）是第幾個，排先後用；不是數字時為 None"""
    if number and number in _NUMERALS:
        return _NUMERALS.index(number) + 1
    return int(number) if number.isdecimal() else None


def in_number_order(movements: Sequence[T], number: Callable[[T], str]) -> Sequence[T]:
    """樂章的先後：每個都有編號時照編號；有沒寫編號的，不知道要插在哪裡，先後不動

    Args:
        movements: 原本的先後
        number: 一個樂章的編號（movement_numeral）
    """
    places = [movement_place(number(each)) for each in movements]
    if None in places:
        return list(movements)
    return [each for _place, _index, each in sorted(zip(places, range(len(places)), movements), key=lambda found: found[:2])]


def is_movement_numeral(number: str) -> bool:
    """這個編號是數字（Ⅰ 到 Ⅻ，或更後面寫成阿拉伯數字的），不是「尾聲」這種寫在編號欄的名稱"""
    return movement_place(number) is not None


def is_written_by_us(written: str) -> bool:
    """開頭是「Ⅳ」這樣一個字的編號，自己一段：泠靈寫的才會這樣，人打的多半是「4」「IV」"""
    number = written.partition(" ")[0]
    return len(number) == 1 and number in _NUMERALS


def movement_title(piece_title: str, number: str, name: str) -> str:
    """單獨指一個樂章時的寫法；編號或名稱空白的略過

    Args:
        piece_title: 曲名
        number: 樂章的編號（movement_numeral）
        name: 樂章名稱
    """
    return " ".join(words for words in (piece_title, number, name) if words)


def movement_words(written: str) -> str:
    """人寫的「4 水鄉綠野」「第四樂章 水鄉綠野」換成「Ⅳ 水鄉綠野」，比對時寫法不同也是同一個；開頭不是編號的照原樣"""
    number, _blank, name = written.replace("\u3000", " ").strip().partition(" ")
    return movement_title("", movement_numeral(number), name.strip())


def program_line(piece_title: str, form: str, movements: Sequence[Tuple[str, str]]) -> str:
    """節目單上的一項：曲名加書名號、體裁寫在外面，連著演的樂章只寫編號；只演一個樂章時寫到樂章名稱

    Args:
        piece_title: 曲名；自己有書名號的照原樣，不再加
        form: 體裁（組曲、套曲）；沒有時為空字串
        movements: 要演的樂章，依順序：（編號，名稱）；沒有分樂章的是空的
    """
    if len(movements) == 1:
        return movement_title(piece_title, *movements[0])
    name = f"{piece_title if '《' in piece_title else f'《{piece_title}》'}{form}"
    listed = "、".join(number or name for number, name in movements)
    return f"{name} {listed}" if listed else name
