# -*- coding: utf-8 -*-
"""
樂章寫成什麼（新視窗）：編號一律寫 Ⅰ、Ⅱ、Ⅲ，單獨指一個樂章寫「春天 Ⅳ 水鄉綠野」（GLOSSARY.md 的「樂章」）

使用範例：
    from core.movement_names import movement_numeral, movement_title
    movement_numeral("第四樂章")                     # "Ⅳ"
    movement_title("春天", "Ⅳ", "水鄉綠野")          # "春天 Ⅳ 水鄉綠野"
"""
import re
import unicodedata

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


def is_movement_numeral(number: str) -> bool:
    """這個編號是數字（Ⅰ 到 Ⅻ，或更後面寫成阿拉伯數字的），不是「尾聲」這種寫在編號欄的名稱"""
    return number in tuple(_NUMERALS) or number.isdecimal()


def movement_title(piece_title: str, number: str, name: str) -> str:
    """單獨指一個樂章時的寫法；編號或名稱空白的略過

    Args:
        piece_title: 曲名
        number: 樂章的編號（movement_numeral）
        name: 樂章名稱
    """
    return " ".join(words for words in (piece_title, number, name) if words)
