# -*- coding: utf-8 -*-
"""
寬鬆比對文字：不看標點、空白、大小寫與重音符號，臺與台、Ⅳ 與 IV 一樣；找曲目與提示曲名差一點的共用

使用範例：
    from core.loose_words import loose_key, word_units
    word_units("幻想曲《秦・兵馬俑》IV")    # ["幻", "想", "曲", "秦", "兵", "馬", "俑", "iv"]
    loose_key("幻想曲《秦・兵馬俑》")       # "幻想曲秦兵馬俑"
"""
import re
import unicodedata
from typing import List

# 一個一個字看的文字：漢字、注音與假名；其他的（英文、數字）連在一起的算一個
_SINGLE = "\u2e80-\u9fff\uf900-\ufaff\U00020000-\U0003ffff"
_UNITS = re.compile(rf"[{_SINGLE}]|[^\W_{_SINGLE}]+")
# 比對時當成同一個字的。只放一定是同一個字的，不是全面的異體字對照；排序不經過這裡
_SAME = str.maketrans("臺", "台")


def word_units(words: str) -> List[str]:
    """切成一個一個字"""
    found = _UNITS.findall(unicodedata.normalize("NFKD", words).casefold().translate(_SAME))
    return [unit for unit in found if unit.isalnum()]  # 「《」「・」也在漢字與假名的範圍裡


def loose_key(words: str) -> str:
    """比對用的樣子：每個字接在一起"""
    return "".join(word_units(words))
