# -*- coding: utf-8 -*-
"""
從檔名猜一首切好的譜：曲名、哪份是總譜、每份是哪個聲部、第幾份

曲名取檔名共同的開頭，沒有才用資料夾名。共同的開頭只切在看得出斷開的地方（分隔符號，或後面整個就是樂器、總譜），
「望春風-高胡」「望春風-高音笙」共同的是「望春風」，不是「望春風-高」；切在哪裡以切完之後看得出樂器的多少決定，
「二胡 I」「二胡 II」共同的「二胡」是樂器，不是曲名。

樂器、一類樂器的總稱寫在前面的（「打擊-大鑼」「笛(梆笛)」「笙-高音笙」），那一段是聲部的一部分，不是曲名（core/voice_families.py）。曲名真的叫一種樂器的
（「琵琶-總譜」「琵琶-梆笛」「琵琶-二胡」）看後面寫的是不是別的聲部組、資料夾是不是也這樣寫；說不準的記在 Guess.doubt。

聲部名稱照檔名寫，不換成全名；看不出來的拿檔名剩下的字先當名稱（FileGuess.certain 是 False），人再改。

使用範例：
    from core.import_guess import guess
    found = guess(["00-望春風-總譜.pdf", "01-望春風-梆笛.pdf"], "0312")
    guess(["春江花月夜.pdf", "梆笛.pdf"], "0312", scores=[0])     # 第一份放在「總譜」資料夾裡
    found.title                                   # 望春風
    [(file.is_score, file.voice, file.number) for file in found.files]   # [(True, "總譜", (0, 0)), (False, "梆笛", (1, 0))]
"""
import os
import re
import unicodedata
from dataclasses import dataclass
from typing import Callable, Collection, List, Optional, Sequence, Tuple

from core.constants import SCORE_KEYWORDS
from core.folder_roles import is_a_name, is_occasion, is_version
from core.loose_words import loose_key
from core.score_order import is_instrument, names_an_instrument
from core.voice_families import are_one_family, family_start, sections_of
from core.voice_names import voice_key

# 寫在書名號外面的體裁
_FORMS = ("組曲", "套曲")
# 檔名裡表示總譜的字：英文要是單獨的一個字，「beautiful」裡的 full 不算
_SCORE = re.compile("|".join(
    re.escape(word) if not word.isascii() else rf"(?<![a-z]){re.escape(word)}(?![a-z])"
    for word in sorted((*SCORE_KEYWORDS, "全譜", "fs"), key=len, reverse=True)
), re.IGNORECASE)
_SEPARATORS = " \t\u3000-－–—_.、，,:：;；·~～"
# 放在「總譜」資料夾、檔名只寫曲名的，當成檔名也寫著總譜
_AS_SCORE = "-總譜"
# 只說「這是分譜」、不是名稱的字
_PARTS = re.compile(r"分譜|合併譜|(?<![a-z])parts?(?![a-z])", re.IGNORECASE)
# 說它是分譜、沒說只有一份的；英文單數的 part 是一份
_ALL_PARTS = re.compile(r"分譜|合併譜|(?<![a-z])parts(?![a-z])", re.IGNORECASE)
# 接在聲部名稱後面的
_PARTS_AFTER = re.compile(rf"[{re.escape(_SEPARATORS)}]*(?:分譜|(?<![a-z])parts?)[{re.escape(_SEPARATORS)}]*$", re.IGNORECASE)
# 混在曲名裡、說明是什麼譜的字；full、conductor 單獨出現時可能就是曲名
_KINDS = re.compile(r"總譜|全譜|指揮譜|分譜|合併譜|(?<![a-z])(?:full[\s_-]*)?(?:scores?|parts?)(?![a-z])", re.IGNORECASE)
_OPENING = "（([【〔「"
# 整個被一對括號或引號包著
_WRAPPED = re.compile(r"《([^《》]+)》|「([^「」]+)」|（([^（）]+)）|\(([^()]+)\)|\[([^\[\]]+)\]|【([^【】]+)】|〔([^〔〕]+)〕")
# 開頭的編號：最多三位（1812 是曲名）；「1st Violin」「3月」不是編號；「13-2」是第 13 之 2
_NUMBER = re.compile(
    rf"(\d{{1,3}})(?:-(\d{{1,3}})(?!\d))?(?!\d|st\b|nd\b|rd\b|th\b|[年月日](?:$|\d|[{re.escape(_SEPARATORS)}]))[)）{re.escape(_SEPARATORS)}]*",
    re.IGNORECASE,
)
# 資料夾名稱開頭寫國字的編號：「一、江樓」「(二)月上」
_HAN_NUMBER = re.compile(r"[（(]?[一二三四五六七八九十]{1,3}[)）、.．]\s*(?=\S)")
# 縮寫裡的點不是分隔：b.di、s.sheng
_ABBREVIATED = re.compile(r"(?:^|[^a-z])[a-z]{1,2}\.[a-z]", re.IGNORECASE)
# 說明這份檔有什麼譜的括號：「（總譜＋分譜）」
_ABOUT_SCORES = re.compile(r"[（(\[【][^（()）\[\]【】]*譜[^（()）\[\]【】]*[）)\]】]")

# 曲名後面說「裡面是全部」的
_WHOLE = re.compile("全部?|全套|完整|合輯|合集|all", re.IGNORECASE)

Number = Tuple[int, int]
Knows = Callable[[str], bool]


@dataclass(frozen=True)
class FileGuess:
    """一份檔猜出來的

    Attributes:
        is_score: 是總譜
        voice: 聲部名稱；看不出來的與總譜是檔名剩下的字，不會是空的
        certain: voice 是檔名寫的聲部名稱，不是剩下的字
        number: 檔名開頭的編號（第幾，之幾）；沒有編號時為 None
        is_set: 檔名說它是分譜，看不出是哪一種樂器：一份裡可能連著好幾份
    """
    is_score: bool
    voice: str
    certain: bool
    number: Optional[Number]
    is_set: bool = False


@dataclass(frozen=True)
class Guess:
    """一首猜出來的

    Attributes:
        title: 曲名
        files: 每份檔，依給的順序
        doubt: 說不準是曲名還是聲部的那一段：檔名都寫著「琵琶-」，資料夾寫的卻是別的；沒有時為空字串
    """
    title: str
    files: Tuple[FileGuess, ...]
    doubt: str = ""


def guess(names: Sequence[str], folder: str, scores: Collection[int] = (), knows: Knows = is_instrument) -> Guess:
    """從檔名猜出曲名與每份檔是什麼

    Args:
        names: 檔名（不含路徑）
        folder: 檔案所在的資料夾名稱；檔名看不出曲名時用它
        scores: 哪幾份放在「總譜」資料夾裡；檔名沒有一份寫著總譜時，其中第一份就是
        knows: 一段字整個是不是一種樂器（core/instrument_book.py 的 knows）；譜上的別的寫法由它認

    Returns:
        猜的結果
    """
    whole = [unicodedata.normalize("NFC", os.path.splitext(name)[0]).strip() for name in names]
    if scores and not any(_SCORE.search(name) for name in whole):
        whole[min(scores)] += _AS_SCORE
    stems, numbers = _numbered(whole)
    cuts = _title_ends(stems, knows)
    title = _clean(next((stem[:cut] for stem, cut in zip(stems, cuts) if cut), ""))
    of_folder = _folder_title(folder)
    doubt = ""
    if title:
        is_title, doubt = _title_or_voice(title, [stem[cut:] for stem, cut in zip(stems, cuts) if cut], len(stems), of_folder, knows)
        if not is_title:
            title, cuts = "", [0] * len(stems)
    rests = [stem[cut:].strip(_SEPARATORS) for stem, cut in zip(stems, cuts)]
    known = [_looks_named(rest, knows) for rest in rests]
    if not _is_title(title, any(known), knows):
        title = ""
    scores = [index for index, rest in enumerate(rests) if _SCORE.search(rest)]
    # 「擊樂總譜」只是打擊的，有別份時不是它
    score = next((index for index in scores if not _is_in_a_family(rests[index], knows)), next(iter(scores), None))
    if score is None and title and len(rests) > 1 and rests.count("") == 1:
        score = rests.index("")  # 其他都寫著聲部，只寫曲名的那份就是總譜
    voices = [index for index in range(len(rests)) if index != score]
    named = dict(zip(voices, _voices([rests[index] for index in voices], knows)))
    files = []
    for index, number in enumerate(numbers):
        voice, inner = named.get(index, ("", None))
        left_over = _left_over(whole[index], stems[index], cuts[index])
        is_voice = names_an_instrument(voice or left_over) or knows(voice or left_over)
        is_set = index != score and bool(_ALL_PARTS.search(whole[index])) and not is_voice
        files.append(FileGuess(index == score, voice or left_over, bool(voice), number or inner, is_set))
    if title.startswith(of_folder) and _WHOLE.fullmatch(title[len(of_folder):].strip(_SEPARATORS)):
        title = of_folder  # 「山歌全.pdf」是全部的分譜，不是另一首
    return Guess(title or of_folder, tuple(files), doubt or ("" if title or not names_only_a_voice(of_folder, knows) else of_folder))


def folder_title(name: str) -> str:
    """資料夾名稱拿掉編號與「總譜」「分譜」這些字之後剩下的；只寫著那些字的是空字串：「02 望春風分譜」是望春風，「一、江樓」是江樓，「總譜」是空的"""
    name = unicodedata.normalize("NFC", name).strip()
    title = _clean(_split_number(_HAN_NUMBER.sub("", name, count=1) if _HAN_NUMBER.match(name) else name)[0])
    return title if any(char.isalnum() for char in title) else ""


def split_form(title: str) -> Tuple[str, str]:
    """曲名後面連著的體裁分開：「春天組曲」是（「春天」，「組曲」）；沒有連著的體裁是空字串"""
    form = next((form for form in _FORMS if title.endswith(form) and title != form), "")
    return title.removesuffix(form).strip(), form


def title_in_name(name: str, knows: Knows = is_instrument) -> str:
    """一個檔名自己寫著的曲名：「望春風-梆笛.pdf」是望春風；後面看不出是樂器或總譜的（可能整個是聲部）為空字串。knows 同 guess"""
    found = guess([name], "", knows=knows)
    file, = found.files
    return found.title if file.certain or file.is_score else ""


def names_a_voice(words: str, knows: Knows = is_instrument) -> bool:
    """看得出是總譜或哪種樂器；knows 同 guess"""
    return _looks_named(words, knows)


def names_only_a_voice(words: str, knows: Knows) -> bool:
    """整個就是一種樂器或一類樂器的總稱：「二胡」「打擊組」「笛」；knows 同 guess"""
    return bool(words) and (knows(words) or family_start(words, knows) == len(words))


def says_which_scores(name: str) -> bool:
    """資料夾名稱說了裡面是哪一種譜：「總譜」「望春風分譜」"""
    return bool(_KINDS.search(name))


def holds_score(name: str) -> bool:
    """資料夾名稱說裡面是總譜，不連著分譜：「總譜」是，「總譜＋分譜」不是"""
    return bool(_SCORE.search(name)) and not _PARTS.search(name)


# --- 編號 ---


def _numbered(stems: Sequence[str]) -> Tuple[List[str], List[Optional[Number]]]:
    """去掉開頭的編號。每份都是同一個編號時不是先後：後面有分隔符號的是這首在節目單上的編號（「03-望春風」），照樣去掉；
    沒有的是曲名的一部分（「3月」），留著"""
    found = [_split_number(stem) for stem in stems]
    rests, numbers = [rest for rest, _number in found], [number for _rest, number in found]
    if len(stems) > 1 and None not in numbers and len(set(numbers)) == 1:
        separated = all(stem[:len(stem) - len(rest)][-1] in _SEPARATORS + ")）" for stem, rest in zip(stems, rests))
        return rests if separated else list(stems), [None] * len(stems)
    return rests, numbers


def _split_number(words: str) -> Tuple[str, Optional[Number]]:
    """切出開頭的編號：（剩下的，編號）；沒有編號時編號為 None"""
    match = _NUMBER.match(words)
    return (words[match.end():], (int(match[1]), int(match[2] or 0))) if match else (words, None)


# --- 曲名 ---


def _title_ends(stems: Sequence[str], knows: Knows) -> List[int]:
    """每份檔名裡曲名到第幾個字為止；沒有寫曲名的是 0

    有幾份只寫聲部（「總譜」「二胡」）時，看其他的共同的開頭；其他的切完要看得出樂器，不然那個開頭可能就是樂器
    （「CELLO 1」「CELLO 2」）。
    """
    end = _title_end(stems, knows) if stems else 0
    others = [stem for stem in stems if not _is_exactly_named(stem, knows)]
    if end or not 0 < len(others) < len(stems):
        return [end] * len(stems)
    end = _title_end(others, knows)
    if not any(_looks_named(stem[end:], knows) for stem in others):
        end = 0
    return [0 if _is_exactly_named(stem, knows) else end for stem in stems]


def _title_or_voice(title: str, rests: Sequence[str], count: int, folder: str, knows: Knows) -> Tuple[bool, str]:
    """檔名共同的開頭是曲名，還是聲部前面寫的樂器：（是不是曲名，說不準的那一段）

    總稱（「打擊-大鑼」）是聲部的；一種樂器（「琵琶-揚琴」）的，後面大半是別的聲部組的樂器、有它的總譜，或資料夾也這樣寫的才是曲名。

    Args:
        title: 共同的開頭
        rests: 有這個開頭的檔，後面剩下的
        count: 共有幾份檔
        folder: 資料夾寫的曲名
        knows: 同 guess
    """
    is_everywhere, is_folder = len(rests) == count, loose_key(title) == loose_key(folder)
    is_other = is_a_name(folder) and not is_occasion(folder) and not is_version(folder) and loose_key(title) not in loose_key(folder)
    voices = [rest for rest in rests if not _SCORE.search(rest) and _looks_named(rest, knows)]
    apart = sum(bool(sections_of(title) and sections_of(voice)) and not are_one_family(title, voice) for voice in voices)
    is_apart = 2 * apart > len(voices) and (apart > 1 or is_everywhere)
    is_group = family_start(title, knows) == len(title)
    if not is_group and not knows(title):
        if not is_everywhere and is_other and voices and not apart and sections_of(title):
            return False, ""  # 「胡琴-高胡」「胡琴-板胡」，旁邊的「總譜」「梆笛」沒有寫：不是曲名
        return True, title if is_other and 2 * len(rests) <= count else ""  # 只有幾份寫著「合唱-」，資料夾是別的
    is_title = is_folder or not is_group and (is_apart or any(map(_SCORE.search, rests)))
    is_sure = bool(voices) and (is_everywhere or is_folder) and not is_group if is_title else is_group or not is_everywhere
    return is_title, "" if is_sure else title


def _is_in_a_family(words: str, knows: Knows) -> bool:
    """開頭寫著總稱的一個聲部：「打擊-大鑼」「打擊組-木魚」「擊樂 定音鼓」「笛(梆笛)」，連同「擊樂總譜」；「打擊-望春風-大鑼」不是"""
    words = words.strip(_SEPARATORS)
    start = family_start(words, knows)
    rest = _without_parts(words[start:].strip(_SEPARATORS))
    if not start or not rest:
        return False
    is_apart = words[start:start + 1].strip() != "" and _breaks_at(words, start) and _breaks_at(words, start + 1)  # 不是只空一格的
    is_one = not re.search(rf"[{re.escape(_SEPARATORS.replace(' ', ''))}]", rest)
    is_named = _breaks_at(words, start) and not rest.isascii() and names_an_instrument(rest)
    return knows(rest) or bool(_SCORE.fullmatch(rest)) or is_one and (is_apart or is_named)


def _title_end(stems: Sequence[str], knows: Knows) -> int:
    """曲名到第幾個字為止；沒有共同的開頭時為 0"""
    if len(stems) == 1:
        return _title_end_alone(stems[0], knows)
    shared = len(os.path.commonprefix(list(stems)))
    ends = [end for end in range(shared + 1) if all(_breaks_at(stem, end) for stem in stems) and not _is_inside_a_voice(stems, end, knows)]
    # 切完看得出最多樂器的；一樣多時取最長的
    end = max(ends, key=lambda end: (sum(_looks_named(stem[end:], knows) for stem in stems), end), default=0)
    if end or all(_is_exactly_named(stem, knows) for stem in stems):  # 「高音笙」「高音嗩吶」共同的開頭不是曲名
        return end
    return next((end for end in range(shared, 1, -1) if all(_is_voice_from(stem, end, knows) for stem in stems)), 0)


def _is_inside_a_voice(stems: Sequence[str], end: int, knows: Knows) -> bool:
    """切在這裡會切開「打擊-大鑼」這種聲部：「望春風-打擊」不是曲名"""
    before = stems[0][:end].rstrip(_SEPARATORS + _OPENING)
    start = next((place for place in range(len(before) - 1, 0, -1) if _breaks_at(before, place)), 0)
    family = before[start:].strip(_SEPARATORS + _OPENING)
    is_word = before.isascii() and before[start - 1:start + 1].strip() != before[start - 1:start + 1]  # Concerto for Percussion
    return bool(start and family) and not is_word and family_start(family, knows) == len(family) and any(
        _is_in_a_family(stem[start:], knows) for stem in stems)


def _title_end_alone(stem: str, knows: Knows) -> int:
    """只有一份檔時，曲名到第幾個字為止：後面看得出是樂器或總譜的地方，看不出來時整個是曲名"""
    if _is_in_a_family(stem, knows) or _looks_named(stem, knows) and not any(_breaks_at(stem, end) for end in range(1, len(stem))):
        return 0
    for end in range(1, len(stem)):
        rest = stem[end:]
        if _is_voice_from(stem, end, knows) or _breaks_at(stem, end) and _looks_named(rest, knows):
            return end
    return 0 if _looks_named(stem, knows) else len(stem)


def _breaks_at(stem: str, end: int) -> bool:
    """第 end 個字前面斷得開：在分隔符號旁邊、左括號或「總譜」「分譜」這些字前面，或是整個開頭與結尾"""
    if end in (0, len(stem)) or stem[end] in _OPENING:
        return True
    if not stem[end].isascii() and (_SCORE.match(stem, end) or _PARTS.match(stem, end)):
        return True
    return any(
        stem[place] in _SEPARATORS and not (stem[place] == "." and _ABBREVIATED.search(stem[max(0, place - 3):place + 2]))
        for place in (end - 1, end)
    )


def _clean(words: str) -> str:
    """整理成曲名：去掉「總譜」「分譜」這些字、說明有什麼譜的括號、前後的分隔符號，與包著整個曲名的括號"""
    words = _KINDS.sub("", _ABOUT_SCORES.sub("", words))
    return unwrapped(words.lstrip(_SEPARATORS).rstrip(_SEPARATORS + _OPENING))


def unwrapped(words: str) -> str:
    """去掉包著整段字的一對括號或引號：「《望春風》」是望春風，「幻想曲《秦・兵馬俑》」照原樣"""
    match = _WRAPPED.fullmatch(words)
    return next(inner for inner in match.groups() if inner).strip() if match else words


def _is_title(words: str, named_after: bool, knows: Knows) -> bool:
    """看起來是曲名：後面看得出樂器時有字就算，否則要兩個中文字或三個英文字母，而且不是樂器的名稱；掃描、系統取的（「scan0001」）不是"""
    if not is_a_name(words):
        return False
    letters = sum(3 if ord(char) > 0x2E7F else 1 for char in words if char.isalpha())
    if named_after:
        return letters >= 3
    return letters >= (6 if any(ord(char) > 0x2E7F for char in words) else 3) and not knows(words)


def _folder_title(folder: str) -> str:
    """資料夾名當曲名：去掉開頭的編號；去完沒有字時照原樣"""
    folder = unicodedata.normalize("NFC", folder).strip()
    return _clean(_split_number(folder)[0]) or folder


# --- 聲部 ---


def _left_over(whole: str, stem: str, cut: int) -> str:
    """看不出聲部時先當名稱的：檔名（去掉副檔名）拿掉曲名之後剩下的字，連同編號；都沒有剩時是整個檔名

    Args:
        whole: 整個檔名
        stem: 去掉開頭編號的
        cut: 曲名在 stem 裡到第幾個字為止
    """
    return (whole[:len(whole) - len(stem)] + stem[cut:]).strip(_SEPARATORS) or whole


def _voices(rests: Sequence[str], knows: Knows) -> List[Tuple[str, Optional[Number]]]:
    """每份分譜的（聲部名稱，曲名後面的編號）：去掉共同的結尾（曲名寫在後面時）與「分譜」這些字"""
    found = [_split_number(unwrapped(rest)) for rest in rests]
    words = [rest for rest, _number in found]
    if len(words) > 1:
        shared = len(os.path.commonprefix([word[::-1] for word in words]))
        cuts = [cut for cut in range(shared + 1) if cut == 0 or all(_ends_at(word, len(word) - cut) for word in words)]
        cut = max(cuts, key=lambda cut: (sum(_looks_named(word[:len(word) - cut], knows) for word in words), cut))
        words = [word[:len(word) - cut] for word in words]
    return [
        (_without_family(unwrapped(_PARTS.sub("", word).strip(_SEPARATORS)), knows), number) for word, (_rest, number) in zip(words, found)
    ]


def _without_family(voice: str, knows: Knows) -> str:
    """後面自己就說得出是哪種樂器的，前面的總稱不必寫：「笛(梆笛)」是梆笛，「笙-高音笙」是高音笙；「打擊-大鑼」「梆笛-曲笛」照原樣"""
    start = family_start(voice, knows) or next((end for end in range(1, len(voice)) if _breaks_at(voice, end)), 0)
    head, rest = voice[:start].strip(_SEPARATORS), unwrapped(voice[start:].strip(_SEPARATORS))
    if not head or not knows(rest) or voice_key(head)[1] is not None:
        return voice
    one, other = voice_key(head)[0], voice_key(rest)[0]
    is_general = family_start(head, knows) == len(head) or other.endswith(one) and other != one
    return rest if is_general and are_one_family(head, rest) else voice


def _ends_at(word: str, end: int) -> bool:
    """聲部名稱可以停在第 end 個字前面：斷得開，前面還有字，後面不只是編號（「二胡 I」「高胡 I」的 I）"""
    if end <= 0 or not _breaks_at(word, end) or not word[:end].strip(_SEPARATORS):
        return False
    return voice_key("聲部 " + word[end:].strip(_SEPARATORS))[0] != "聲部"


def _looks_named(words: str, knows: Knows) -> bool:
    """看得出是總譜或哪種樂器"""
    named = _split_number(_without_parts(words).strip(_SEPARATORS))[0]
    return bool(_SCORE.search(words)) or names_an_instrument(named) or knows(named)


def _without_parts(words: str) -> str:
    """拿掉結尾的「分譜」與包著的括號：「梆笛分譜」「（梆笛分譜）」「（梆笛）分譜」就是梆笛；只寫著「分譜」的照原樣"""
    return unwrapped(_PARTS_AFTER.sub("", unwrapped(words.strip(_SEPARATORS)))) or words


def _is_exactly_named(words: str, knows: Knows) -> bool:
    """整個就是總譜、一種樂器或一類樂器的名稱，連同「打擊-大鑼」"""
    name = _without_parts(words).strip(_SEPARATORS)
    return bool(_SCORE.fullmatch(words.strip(_SEPARATORS))) or names_only_a_voice(name, knows) or _is_in_a_family(name, knows)


def _is_voice_from(stem: str, end: int, knows: Knows) -> bool:
    """從第 end 個字起整個是總譜或一個聲部；斷不開的地方只認總譜與一種樂器，「望春風二胡」不是「望春風二」的胡"""
    rest = stem[end:]
    return _is_exactly_named(rest, knows) if _breaks_at(stem, end) else bool(_SCORE.fullmatch(rest)) or knows(_without_parts(rest))
