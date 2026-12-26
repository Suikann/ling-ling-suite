# -*- coding: utf-8 -*-
"""
從檔名猜一首切好的譜：曲名、哪份是總譜、每份是哪個聲部、第幾份

曲名取檔名共同的開頭，沒有才用資料夾名。共同的開頭只切在看得出斷開的地方（分隔符號，或後面整個就是樂器、總譜），
「望春風-高胡」「望春風-高音笙」共同的是「望春風」，不是「望春風-高」；切在哪裡以切完之後看得出樂器的多少決定，
「二胡 I」「二胡 II」共同的「二胡」是樂器，不是曲名。

聲部名稱照檔名寫，不換成全名。

使用範例：
    from core.import_guess import guess
    found = guess(["00-望春風-總譜.pdf", "01-望春風-梆笛.pdf"], "0312")
    found.title                                   # 望春風
    [(file.is_score, file.voice, file.number) for file in found.files]   # [(True, "", (0, 0)), (False, "梆笛", (1, 0))]
"""
import os
import re
import unicodedata
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from core.constants import SCORE_KEYWORDS
from core.score_order import is_instrument, names_an_instrument
from core.voice_names import voice_key

# 檔名裡表示總譜的字：英文要是單獨的一個字，「beautiful」裡的 full 不算
_SCORE = re.compile("|".join(
    re.escape(word) if not word.isascii() else rf"(?<![a-z]){re.escape(word)}(?![a-z])"
    for word in sorted((*SCORE_KEYWORDS, "全譜", "fs"), key=len, reverse=True)
), re.IGNORECASE)
# 只說「這是分譜」、不是名稱的字
_PARTS = re.compile(r"分譜|(?<![a-z])parts?(?![a-z])", re.IGNORECASE)
# 混在曲名裡、說明是什麼譜的字；full、conductor 單獨出現時可能就是曲名
_KINDS = re.compile(r"總譜|全譜|指揮譜|分譜|(?<![a-z])(?:full[\s_-]*)?(?:scores?|parts?)(?![a-z])", re.IGNORECASE)
_SEPARATORS = " \t\u3000-－–—_.、，,:：;；·~～"
_OPENING = "（([【〔「"
# 整個被一對括號或引號包著
_WRAPPED = re.compile(r"《([^《》]+)》|「([^「」]+)」|（([^（）]+)）|\(([^()]+)\)|\[([^\[\]]+)\]|【([^【】]+)】|〔([^〔〕]+)〕")
# 開頭的編號：最多三位（1812 是曲名）；「1st Violin」不是編號；「13-2」是第 13 之 2
_NUMBER = re.compile(
    rf"(\d{{1,3}})(?:-(\d{{1,3}})(?!\d))?(?!\d|st\b|nd\b|rd\b|th\b)[)）{re.escape(_SEPARATORS)}]*", re.IGNORECASE,
)
# 縮寫裡的點不是分隔：b.di、s.sheng
_ABBREVIATED = re.compile(r"(?:^|[^a-z])[a-z]{1,2}\.[a-z]", re.IGNORECASE)
# 說明這份檔有什麼譜的括號：「（總譜＋分譜）」
_ABOUT_SCORES = re.compile(r"[（(\[【][^（()）\[\]【】]*譜[^（()）\[\]【】]*[）)\]】]")

Number = Tuple[int, int]


@dataclass(frozen=True)
class FileGuess:
    """一份檔猜出來的

    Attributes:
        is_score: 是總譜
        voice: 聲部名稱；總譜與看不出來的是空字串
        number: 檔名開頭的編號（第幾，之幾）；沒有編號時為 None
    """
    is_score: bool
    voice: str
    number: Optional[Number]


@dataclass(frozen=True)
class Guess:
    """一首猜出來的：曲名，與每份檔（依給的順序）"""
    title: str
    files: Tuple[FileGuess, ...]


def guess(names: Sequence[str], folder: str) -> Guess:
    """從檔名猜出曲名與每份檔是什麼

    Args:
        names: 檔名（不含路徑）
        folder: 檔案所在的資料夾名稱；檔名看不出曲名時用它

    Returns:
        猜的結果
    """
    stems, numbers = _numbered([unicodedata.normalize("NFC", os.path.splitext(name)[0]).strip() for name in names])
    cut = _title_end(stems)
    title = _clean(stems[0][:cut]) if stems else ""
    rests = [stem[cut:].strip(_SEPARATORS) for stem in stems]
    known = [_looks_named(rest) for rest in rests]
    if not _is_title(title, any(known)):
        title = ""
    score = next((index for index, rest in enumerate(rests) if _SCORE.search(rest)), None)
    if score is None and title and len(rests) > 1 and rests.count("") == 1:
        score = rests.index("")  # 其他都寫著聲部，只寫曲名的那份就是總譜
    voices = [index for index in range(len(rests)) if index != score]
    named = dict(zip(voices, _voices([rests[index] for index in voices])))
    files = []
    for index, number in enumerate(numbers):
        voice, inner = named.get(index, ("", None))
        files.append(FileGuess(index == score, voice, number or inner))
    return Guess(title or _folder_title(folder), tuple(files))


# --- 編號 ---


def _numbered(stems: Sequence[str]) -> Tuple[List[str], List[Optional[Number]]]:
    """去掉開頭的編號；每份都是同一個編號時是曲名的一部分（「3月」），不去掉"""
    found = [_split_number(stem) for stem in stems]
    numbers = [number for _rest, number in found]
    if len(stems) > 1 and None not in numbers and len(set(numbers)) == 1:
        return list(stems), [None] * len(stems)
    return [rest for rest, _number in found], numbers


def _split_number(words: str) -> Tuple[str, Optional[Number]]:
    """切出開頭的編號：（剩下的，編號）；沒有編號時編號為 None"""
    match = _NUMBER.match(words)
    return (words[match.end():], (int(match[1]), int(match[2] or 0))) if match else (words, None)


# --- 曲名 ---


def _title_end(stems: Sequence[str]) -> int:
    """曲名到第幾個字為止；沒有共同的開頭時為 0"""
    if len(stems) == 1:
        return _title_end_alone(stems[0])
    shared = len(os.path.commonprefix(list(stems)))
    ends = [end for end in range(shared + 1) if all(_breaks_at(stem, end) for stem in stems)]
    # 切完看得出最多樂器的；一樣多時取最長的
    end = max(ends, key=lambda end: (sum(_looks_named(stem[end:]) for stem in stems), end), default=0)
    if end:
        return end
    return next((end for end in range(shared, 1, -1) if all(_is_exactly_named(stem[end:]) for stem in stems)), 0)


def _title_end_alone(stem: str) -> int:
    """只有一份檔時，曲名到第幾個字為止：後面看得出是樂器或總譜的地方，看不出來時整個是曲名"""
    if _looks_named(stem) and not any(_breaks_at(stem, end) for end in range(1, len(stem))):
        return 0
    for end in range(1, len(stem)):
        rest = stem[end:]
        if _is_exactly_named(rest) or _breaks_at(stem, end) and _looks_named(rest):
            return end
    return 0 if _looks_named(stem) else len(stem)


def _breaks_at(stem: str, end: int) -> bool:
    """第 end 個字前面斷得開：在分隔符號旁邊、左括號或「總譜」這些字前面，或是整個開頭與結尾"""
    if end in (0, len(stem)) or stem[end] in _OPENING or _SCORE.match(stem, end) and not stem[end].isascii():
        return True
    return any(
        stem[place] in _SEPARATORS and not (stem[place] == "." and _ABBREVIATED.search(stem[max(0, place - 3):place + 2]))
        for place in (end - 1, end)
    )


def _clean(words: str) -> str:
    """整理成曲名：去掉「總譜」「分譜」這些字、說明有什麼譜的括號、前後的分隔符號，與包著整個曲名的括號"""
    words = _KINDS.sub("", _ABOUT_SCORES.sub("", words))
    return _unwrapped(words.lstrip(_SEPARATORS).rstrip(_SEPARATORS + _OPENING))


def _unwrapped(words: str) -> str:
    """去掉包著整段字的一對括號或引號：「《望春風》」是望春風，「幻想曲《秦・兵馬俑》」照原樣"""
    match = _WRAPPED.fullmatch(words)
    return next(inner for inner in match.groups() if inner).strip() if match else words


def _is_title(words: str, named_after: bool) -> bool:
    """看起來是曲名：後面看得出樂器時有字就算，否則要兩個中文字或三個英文字母，而且不是樂器的名稱"""
    letters = sum(3 if ord(char) > 0x2E7F else 1 for char in words if char.isalpha())
    return letters >= 3 if named_after else letters >= (6 if any(ord(char) > 0x2E7F for char in words) else 3) and not is_instrument(words)


def _folder_title(folder: str) -> str:
    """資料夾名當曲名：去掉開頭的編號；去完沒有字時照原樣"""
    folder = unicodedata.normalize("NFC", folder).strip()
    return _clean(_split_number(folder)[0]) or folder


# --- 聲部 ---


def _voices(rests: Sequence[str]) -> List[Tuple[str, Optional[Number]]]:
    """每份分譜的（聲部名稱，曲名後面的編號）：去掉共同的結尾（曲名寫在後面時）與「分譜」這些字"""
    found = [_split_number(_unwrapped(rest)) for rest in rests]
    words = [rest for rest, _number in found]
    if len(words) > 1:
        shared = len(os.path.commonprefix([word[::-1] for word in words]))
        cuts = [cut for cut in range(shared + 1) if cut == 0 or all(_ends_at(word, len(word) - cut) for word in words)]
        cut = max(cuts, key=lambda cut: (sum(_looks_named(word[:len(word) - cut]) for word in words), cut))
        words = [word[:len(word) - cut] for word in words]
    return [
        (_PARTS.sub("", word).strip(_SEPARATORS), number) for word, (_rest, number) in zip(words, found)
    ]


def _ends_at(word: str, end: int) -> bool:
    """聲部名稱可以停在第 end 個字前面：斷得開，前面還有字，後面不只是編號（「二胡 I」「高胡 I」的 I）"""
    if end <= 0 or not _breaks_at(word, end) or not word[:end].strip(_SEPARATORS):
        return False
    return voice_key("聲部 " + word[end:].strip(_SEPARATORS))[0] != "聲部"


def _looks_named(words: str) -> bool:
    """看得出是總譜或哪種樂器"""
    return bool(_SCORE.search(words)) or names_an_instrument(_split_number(words.strip(_SEPARATORS))[0])


def _is_exactly_named(words: str) -> bool:
    """整個就是總譜或一種樂器的名稱"""
    return bool(_SCORE.fullmatch(words.strip(_SEPARATORS))) or is_instrument(words)
