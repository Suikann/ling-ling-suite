# -*- coding: utf-8 -*-
"""
整個譜庫一套的設定（社團設定工作表裡譜庫核心管的那幾列，core/catalog_constants.py 的 CORE_SETTINGS）

跟曲目一樣是譜庫核心的內容：改了留在這台電腦、送到 Google，復原得回來，別台與試算表上改的也收得進來。人可以直接在試算表上打，所以
讀到的不一定能用。加一種設定：在 CORE_SETTINGS 加鍵，這裡加讀與寫，core/catalog_words.py 的 SETTING_NAMES 加它叫什麼。

使用範例：
    set_file_format(edits, "{序號}-{聲部}")
    file_format(state.rows)                 # 寫著的，沒有寫時是預設的
"""
from core.catalog_constants import (
    CLUB_SETTING_FILE_NAMES, CLUB_SETTING_KEY, CLUB_SETTING_VALUE, CLUB_SETTING_VOICE_LANGUAGE, SHEET_CLUB_SETTINGS,
)
from core.catalog_edits import SheetEdits
from core.catalog_rows import Rows, core_records
from core.constants import LOCALE_EN, LOCALE_ZH_TW
from core.file_name_format import DEFAULT_FORMAT, FormatProblem, format_in, format_problem

# 聲部名稱寫哪種語言：代碼 → 試算表上的寫法（譜庫目錄是中文的、英文的在前兩個），後面的也認
_LANGUAGES = {
    LOCALE_ZH_TW: ("中文", "Chinese", "漢語", "華語", "zh", LOCALE_ZH_TW), LOCALE_EN: ("英文", "English", "英語", "en"),
}
LANGUAGES = tuple(_LANGUAGES)


class BadFormat(Exception):
    """檔名格式不能用"""

    def __init__(self, problem: FormatProblem):
        """
        Args:
            problem: 為什麼
        """
        super().__init__(problem.value)
        self.problem = problem


def file_format(rows: Rows) -> str:
    """寫著的檔名格式，不管能不能用；沒有寫時是預設的"""
    return rows[SHEET_CLUB_SETTINGS].get(CLUB_SETTING_FILE_NAMES, {}).get(CLUB_SETTING_VALUE, "").strip() or DEFAULT_FORMAT


def set_file_format(edits: SheetEdits, template: str) -> None:
    """改檔名格式，照譜庫目錄的語言寫；跟現在一樣的不寫

    Raises:
        BadFormat: 這個格式不能用
    """
    problem = format_problem(template)
    if problem is not None:
        raise BadFormat(problem)
    _put(edits, CLUB_SETTING_FILE_NAMES, format_in(template.strip(), edits.locale), format_in(DEFAULT_FORMAT, edits.locale))


def voice_language(rows: Rows, locale: str) -> str:
    """聲部名稱寫哪種語言（介面語言的代碼）；沒有寫、看不懂時照譜庫目錄的欄位語言

    Args:
        rows: 譜庫的內容；社團設定那一張可以沒有
        locale: 譜庫目錄的欄位語言
    """
    return chosen_language(rows) or locale


def chosen_language(rows: Rows) -> str:
    """人選的聲部名稱的語言（介面語言的代碼）；沒有選過、看不懂時是空字串"""
    return language_in(_typed_language(rows))


def is_language_unread(rows: Rows) -> bool:
    """聲部名稱的語言寫了看不懂的字"""
    return bool(_typed_language(rows)) and not chosen_language(rows)


def _typed_language(rows: Rows) -> str:
    """社團設定的「聲部名稱」寫著什麼；沒有寫時是空字串"""
    return rows.get(SHEET_CLUB_SETTINGS, {}).get(CLUB_SETTING_VOICE_LANGUAGE, {}).get(CLUB_SETTING_VALUE, "").strip()


def language_in(typed: str) -> str:
    """人打的是哪種語言（介面語言的代碼）；空白、看不懂時是空字串"""
    words = typed.strip().casefold()
    return next((language for language, names in _LANGUAGES.items() if words in map(str.casefold, names)), "")


def set_voice_language(edits: SheetEdits, language: str) -> None:
    """改聲部名稱寫哪種語言，照譜庫目錄的語言寫；跟現在一樣的不寫

    Args:
        edits: 這次改動
        language: 介面語言的代碼
    """
    place = tuple(_LANGUAGES).index(edits.locale)
    _put(edits, CLUB_SETTING_VOICE_LANGUAGE, _LANGUAGES[language][place], _LANGUAGES[edits.locale][place])


def retype_setting(edits: SheetEdits, key: str, text: str) -> None:
    """看不懂的一項重打，照打的寫；還是看不懂的會再列出來"""
    language = language_in(text) if key == CLUB_SETTING_VOICE_LANGUAGE else ""
    if language:
        set_voice_language(edits, language)
    else:
        _put(edits, key, text, "")


def _put(edits: SheetEdits, key: str, value: str, default: str) -> None:
    """寫下一項設定；沒有那一列、要寫的也是預設的時不必寫"""
    number, record = core_records(edits.tables.get(SHEET_CLUB_SETTINGS, []), SHEET_CLUB_SETTINGS).get(key, (0, {}))
    if not number and value != default:
        edits.add(SHEET_CLUB_SETTINGS, {CLUB_SETTING_KEY: key, CLUB_SETTING_VALUE: value})
    elif number and value != (record[CLUB_SETTING_VALUE].strip() or default):
        edits.set(SHEET_CLUB_SETTINGS, number, CLUB_SETTING_VALUE, value)
