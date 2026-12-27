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
from typing import Optional, Sequence, Tuple

_NUMERALS = "ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫ"
_HAN_NUMBERS = ("一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二")
# 每一種寫法 → 編號：4、IV（Ⅳ 正規化之後也是）、四
_NUMBERS = {
    words: numeral for place, numeral in enumerate(_NUMERALS)
    for words in (str(place + 1), unicodedata.normalize("NFKC", numeral), _HAN_NUMBERS[place])
}


def movement_numeral(words: str) -> str:
    """樂章的編號：4、IV、Ⅳ、四、第四樂章都寫成「Ⅳ」；認不得的（十二以後、不是數字的）照原樣"""
    plain = re.sub(r"第|樂章|\s", "", unicodedata.normalize("NFKC", words)).upper()
    return _NUMBERS.get(plain, words.strip())


def movement_place(number: str) -> Optional[int]:
    """這個編號（movement_numeral）是第幾個，排先後用；不是數字時為 None"""
    if number and number in _NUMERALS:
        return _NUMERALS.index(number) + 1
    return int(number) if number.isdecimal() else None


def is_movement_numeral(number: str) -> bool:
    """這個編號是數字（Ⅰ 到 Ⅻ，或更後面寫成阿拉伯數字的），不是「尾聲」這種寫在編號欄的名稱"""
    return movement_place(number) is not None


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
