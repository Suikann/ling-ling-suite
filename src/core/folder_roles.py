# -*- coding: utf-8 -*-
"""
資料夾與檔案的名稱說的是什麼：哪一個版本、哪一場或哪一年、根本不是名稱；都不是的才可能是曲名、樂章或聲部

舊的譜庫常常「望春風/舊版」「望春風(修訂)」「2018公演/望春風」這樣放，「舊版」「2018公演」不能當成曲名，也不是樂章。

使用範例：
    is_version("舊版"), is_version("望春風")          # (True, False)
    split_version("望春風(修訂)")                     # ("望春風", "修訂")
    is_occasion("2018公演"), is_occasion("音樂會序曲")  # (True, False)
    is_a_name("scan0001"), is_a_name("新增資料夾 (2)")  # (False, False)
"""
import re
import unicodedata
from typing import Tuple

# 簡體的名稱也認得，比對時換成繁體的；寫法同 core/movement_guess.py
_SIMPLIFIED = str.maketrans({
    "\u65e7": "舊", "\u5907": "備", "\u8ba2": "訂", "\u8c03": "調", "\u8c31": "譜", "\u7b80": "簡", "\u7ebf": "線",
    "\u7ec8": "終", "\u6863": "檔", "\u603b": "總", "\u4e50": "樂", "\u4f1a": "會", "\u8d5b": "賽", "\u5c4a": "屆",
    "\u7ea7": "級",
})
_SAYS = (
    "最新|新|舊|原始|原|更新|更正|修正|修訂|修改|修|改|校訂|校正|訂正|定稿|最終|最後|完整|簡易|精簡|刪節|移調|轉調|手抄|手寫|電腦打譜|打譜|備份|副本|"
    "複製|正式|初|以前|之前|電子|數位|掃描|影印"
)
_KIND = "版本|版|譜|檔案|檔|稿|的"
_NUMBER = r"(?:\d{1,2}|[一二三四五六七八九十]{1,3})"
_YEAR = r"(?:19|20)\d\d"
_KEY = r"(?:[降升]?[A-G][#b♯♭]?\s*[大小]?調)"
_DATE = rf"{_YEAR}(?:\s*年)?(?:[.\-/_ ]?\d{{1,2}}月?(?:[.\-/_ ]?\d{{1,2}}日?)?)?"
# 整個就是在說哪一個版本：舊版、最新修訂版、第二版、v2、D 調、2019、簡譜
_VERSION = "|".join((
    rf"(?:{_SAYS})+(?:{_KIND})*", rf"第?{_NUMBER}(?:版本|版|稿)", r"(?:版本|version|ver|v|rev)\.?\s*\d+(?:\.\d+)*", _KEY,
    rf"{_DATE}(?:{_SAYS})*(?:{_KIND})?", "(?:五線|線|簡)譜版?", "old|new|backup|final|original|revised|latest|copy", "[AB][3-5]",
))
_IS_VERSION = re.compile(rf"(?:{_VERSION})", re.IGNORECASE)
_OPENING, _CLOSING = "[(\\[【〔「]", "[)\\]】〕」]"
# 曲名後面連著的：括號裡的、斷開的，或以「版」「稿」「調」結尾的
_WITH_VERSION = re.compile(
    rf"(.+?)\s*(?:{_OPENING}\s*({_VERSION})\s*{_CLOSING}|[\s_\-–—]+({_VERSION})|((?:{_SAYS})+(?:版本|版|稿)|第{_NUMBER}(?:版本|版|稿)|{_KEY}))",
    re.IGNORECASE,
)
_WITH_COPY = re.compile(r"(.+?)(?:\s*\(\s*(\d{1,2})\s*\)|[\s_\-]+(\d{1,2})|\s*-?\s*(?:複製|副本|copy)(?:\s*\(\d+\))?)", re.IGNORECASE)
# 哪一場、哪一年
_OCCASION = re.compile(
    "公演|音樂會|演奏會|演唱會|演出|比賽|大賽|成發|成果|巡演|巡迴|展演|校慶|社慶|週年|周年|學年|學期|年度|暑訓|寒訓|暑期|寒假|暑假|concert|recital|festival",
    re.IGNORECASE,
)
# 以體裁結尾的是一首曲子，不是哪一場：「音樂會序曲」「校慶進行曲」；「安可曲」「指定曲」是一類，不算
_IS_A_PIECE = re.compile(
    r"(?:(?:序|進行|組|套|協奏|交響|奏鳴|狂想|幻想|隨想|圓舞|舞|變奏|小夜|敘事|嬉遊|前奏|間奏|練習|大合)[曲唱]|(?<![a-z])(?:overture|march|suite|fanfare|waltz|concerto|symphony))"
    r"\s*(?:[(\[【〔].*)?", re.IGNORECASE,
)
_ONLY_DATE = re.compile(rf"(?:{_DATE}|(?:民國)?\s*\d{{2,3}}\s*年(?:\s*\d{{1,2}}\s*月)?|\d{{1,2}}\s*月(?:\s*\d{{1,2}}\s*日)?)")
# 只有數字與符號，或掃描、相機、系統自己取的，或只說放的是檔案
_NOT_A_NAME = re.compile(
    r"[\W\d_]*(?:掃描(?:檔|文件)?|未命名(?:資料夾)?|新增(?:資料夾|文字文件)?|新資料夾|資料夾|其他|其它|雜項?|下載|輸出|匯出|文件|檔案|圖檔|圖片|照片|樂譜|譜|譜庫|"
    r"scan(?:ned)?|img|image|dsc|untitled(?:\s*folder)?|new\s*folder|document|doc|file|page|p|misc|others?|downloads?|temp|tmp|export|musescore|sibelius|finale|dorico)?[\W\d_]*",
    re.IGNORECASE,
)


def is_version(name: str) -> bool:
    """整個名稱就是在說哪一個版本：「舊版」「D 調」「2019」「v2」；曲名後面連著的是 split_version"""
    return _IS_VERSION.fullmatch(_bare(name)) is not None


def split_version(title: str) -> Tuple[str, str]:
    """曲名後面連著的版本分開：「望春風(修訂)」是（「望春風」，「修訂」）；沒有連著的版本是空字串"""
    match = _WITH_VERSION.fullmatch(_plain(title))
    if match is None or not is_a_name(match[1]) or is_version(match[1]):
        return title, ""
    return _as_written(title, match[1]), next(filter(None, match.groups()[1:]))


def split_copy(title: str) -> Tuple[str, str]:
    """又下載、又複製了一次的名稱：「望春風 (2)」是（「望春風」，「2」）。「練習曲 2」也是這種寫法，另外有一個「望春風」才算"""
    match = _WITH_COPY.fullmatch(_plain(title))
    if match is None or not is_a_name(match[1]):
        return title, ""
    return _as_written(title, match[1]), _plain(title)[len(match[1]):].strip(" ()-_")


def is_occasion(name: str) -> bool:
    """說的是哪一場、哪一年：「2018公演」「113 學年」「2019-03」；「音樂會序曲」是曲名"""
    plain = _plain(name)
    is_a_piece = any(match.end() == len(plain) for match in _IS_A_PIECE.finditer(plain))
    return bool(_OCCASION.search(plain) and not is_a_piece or _ONLY_DATE.fullmatch(plain))


def is_a_name(words: str) -> bool:
    """像是名稱：不是只有編號，也不是掃描、系統自己取的"""
    return _NOT_A_NAME.fullmatch(_plain(words)) is None


def _plain(words: str) -> str:
    """比對用的寫法：全形換半形、簡體的那幾個字換成繁體，去掉前後空白"""
    return unicodedata.normalize("NFKC", words).translate(_SIMPLIFIED).strip()


def _bare(name: str) -> str:
    """比對用的寫法，去掉包著的括號"""
    plain = _plain(name)
    match = re.fullmatch(rf"{_OPENING}(.+){_CLOSING}", plain)
    return match[1].strip() if match else plain


def _as_written(words: str, plain: str) -> str:
    """plain 是 words 換過寫法之後的開頭；回傳原本寫的那幾個字"""
    return next((words[:end].strip() for end in range(len(words) + 1) if _plain(words[:end]) == plain), plain)
