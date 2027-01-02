# -*- coding: utf-8 -*-
"""
譜庫的一列、一格寫成人看得懂的：在哪一首、叫什麼、哪一欄、什麼值

「別處改的」要寫出改了什麼、兩邊各是什麼，程式用的工作表卻是編號與代碼。這裡把它們換成曲名、聲部名稱、「8:30」這種寫法，不碰畫面；
回傳的是 Phrase 或資料本身的字（曲名），換介面語言時照樣跟著換。

加一欄給人改的：在 _FIELDS 加上它叫什麼，值要換寫法的在 _VALUES 加一個。沒有登記的寫「其他資料」。

使用範例：
    words = CatalogWords(state.rows, state.locale)
    words.title(words.piece_of(SHEET_PARTS, row))           # 望春風
    words.name(SHEET_PARTS, row)                            # 梆笛
    field_words(SHEET_PARTS, "headcount_min").text          # 人數
    words.value(SHEET_PARTS, row, ("headcount_min", ...))   # 2-4
"""
from difflib import SequenceMatcher
from typing import Callable, Dict, Iterable, List, Mapping, Sequence, Tuple, Union

from core.catalog_constants import (
    CLUB_SETTING_FILE_NAMES, CLUB_SETTING_KEY, CLUB_SETTING_VALUE, CLUB_SETTING_VOICE_LANGUAGE, PERFORMANCE_STATUS_LABELS,
    SHEET_CLUB_SETTINGS, SHEET_COMPOSERS, SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_DURATIONS, SHEET_EDITIONS, SHEET_INSTRUMENTS,
    SHEET_LOANS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PERFORMANCES, SHEET_PIECES, SHEET_SECTIONS,
)
from core.catalog_models import Part, is_true
from core.catalog_voices import has_file, part_headcount
from core.catalog_rows import Row, Rows
from core.club_settings import language_in
from core.day_and_time import written_day
from core.file_name_format import DEFAULT_FORMAT, format_in
from core.instrument_book import SECTION_COLUMNS, VoiceWords, book_of, instrument_of_row
from core.locale import Phrase, phrase
from core.models import format_duration
from core.movement_names import movement_numeral
from core.sections import section_label

Words = Union[str, Phrase]

# 工作表的一列叫什麼單位：少了幾個、新增了哪幾個（字串鍵的最後一段）；沒有列的是 rows
UNITS: Mapping[str, str] = {
    SHEET_PIECES: "pieces", SHEET_EDITIONS: "editions", SHEET_MOVEMENTS: "movements", SHEET_PARTS: "voices",
    SHEET_PERFORMANCES: "performances", SHEET_COMPOSERS: "composers", SHEET_CONCERTS: "concerts", SHEET_LOANS: "loans",
}
# 一次列出幾個名稱，再多的寫「等 N 個」
NAMED = 3

BLANK = phrase("elsewhere.blank")
_OTHER = phrase("elsewhere.field.other")
_A_CONCERT = phrase("elsewhere.a_concert")
_GAP = phrase("elsewhere.text", text="…")
# 兩個先後裡，中間連著這麼多個一樣的才省略：只寫頭尾
_SAME_RUN = 4

_NOTES = {"notes": "notes"}
_ORCHESTRAS = {column: orchestra for orchestra, column in SECTION_COLUMNS.items()}
_HEADCOUNT = dict.fromkeys(("headcount_min", "headcount_max", "headcount_open_ended"), "headcount")
# 工作表 → 欄 → 字串鍵 elsewhere.field.<它>
_FIELDS: Mapping[str, Mapping[str, str]] = {
    SHEET_PIECES: {
        "title": "title", "title_short": "title_short", "composer_id": "composer", "arranger": "arranger", "distinction": "distinction",
        "form": "form", "opus": "opus", "catalog_number": "catalog_number", "genre": "genre", "instrumentation": "instrumentation",
        "duration_minutes": "duration", "difficulty_level": "level", "active_edition_id": "active_edition", **_NOTES,
    },
    SHEET_COMPOSERS: {"name": "name", "name_short": "name_short", "nationality": "nationality", "era": "era", **_NOTES},
    SHEET_EDITIONS: {
        "publisher": "publisher", "edition_label": "edition", "catalog_number": "catalog_number", "year": "year",
        "not_for_loan": "not_for_loan", "notes": "edition_notes",
    },
    SHEET_MOVEMENTS: {
        "movement_number": "movement_number", "name": "movement_name", "tempo_marking": "tempo", "key_signature": "key",
        "sort_order": "movement_order", **_NOTES,
    },
    SHEET_PARTS: {
        "instrument_name": "voice", "md5": "score", "file_name": "score", "drive_file_id": "score", "sort_order": "voice_order",
        "movement_id": "movement", "edition_id": "edition", "status": "status", **_HEADCOUNT, **_NOTES,
    },
    SHEET_PERFORMANCES: {
        "piece_id": "title", "edition_id": "edition", "performance_date": "date", "venue": "venue", "conductor": "conductor",
        "ensemble": "ensemble", "status": "status", "program_order": "program_order", "concert_id": "concert", "movement_id": "movement",
        "soloist": "soloist", **_NOTES,
    },
    SHEET_DURATIONS: {"seconds": "duration"},
    SHEET_CLUB_SETTINGS: {CLUB_SETTING_VALUE: "setting"},
    SHEET_SECTIONS: {"section": "section", "instrument": "instrument"},
    SHEET_CONCERTS: {"name": "concert", "date": "date", "venue": "venue", "keep": "keep", **_NOTES},
    SHEET_CONCERT_HEADCOUNTS: {**dict.fromkeys(_HEADCOUNT, "stage_headcount"), "part_id": "voice"},
    SHEET_LOANS: {"date": "date", "borrower": "borrower", "items": "items", "edition_id": "title", **_NOTES},
    SHEET_INSTRUMENTS: {
        "name_zh": "name_zh", "name_en": "name_en", "aliases": "aliases", "section_chinese": "section_chinese",
        "section_western": "section_western", "sort_order": "instrument_order",
    },
}


# 譜庫核心管的每一項設定叫什麼：字串鍵 elsewhere.setting.<它>
SETTING_NAMES: Mapping[str, str] = {CLUB_SETTING_FILE_NAMES: "file_names", CLUB_SETTING_VOICE_LANGUAGE: "voice_language"}


def field_words(sheet: str, key: str) -> Phrase:
    """一欄叫什麼；人改不到、沒有登記的寫「其他資料」"""
    name = _FIELDS.get(sheet, {}).get(key)
    return phrase(f"elsewhere.field.{name}") if name else _OTHER


# 一列自己的名稱寫在哪一欄 → 改了它時寫「聲部改名」，不寫「高笛的聲部」（字串鍵 elsewhere.renamed.<它>）
_NAMES: Mapping[Tuple[str, str], str] = {
    (SHEET_PARTS, "instrument_name"): "voices", (SHEET_MOVEMENTS, "name"): "movements", (SHEET_EDITIONS, "edition_label"): "editions",
}


def is_name(sheet: str, key: str) -> bool:
    """這一欄是那一列自己的名稱"""
    return (sheet, key) in _NAMES


def is_known_field(sheet: str, key: str) -> bool:
    """人看得懂這一欄"""
    return key in _FIELDS.get(sheet, {})


def of(owner: Words, field_name: Words) -> Words:
    """「梆笛的人數」；沒有要寫是誰的時只有欄名"""
    return phrase("elsewhere.of", owner=owner, field=field_name) if owner else field_name


def names_listed(names: Sequence[Words], limit: int = NAMED, count: int = 0, more: str = "elsewhere.names_more") -> Words:
    """幾個名稱以頓號隔開，沒有寫完的寫「等 N 個」

    Args:
        names: 每一個的名稱
        limit: 最多寫幾個；0 是全部寫
        count: 一共有幾個，names 只是前幾個時給；省略時就是 names 的個數
        more: 沒有寫完時怎麼寫（字串鍵，{names} 與 {count}）
    """
    shown, count = names[:limit] if limit else names, count or len(names)
    joined = tuple(name if isinstance(name, Phrase) else phrase("elsewhere.text", text=name) for name in shown)
    if not joined:
        return ""
    return phrase("elsewhere.names", names=joined) if len(shown) >= count else phrase(more, names=joined, count=count)


def orders_apart(first: Sequence[Tuple[str, Words]], second: Sequence[Tuple[str, Words]]) -> List[Words]:
    """兩個先後各寫成一排名稱：中間連著好幾個都一樣的省略成「…」，看得出差在哪裡

    Args:
        first: 一邊的先後，每一個是（編號，名稱）
        second: 另一邊的
    """
    ids = [[row_id for row_id, _name in side] for side in (first, second)]
    lines: List[List[Words]] = [[], []]
    for kind, *spans in SequenceMatcher(None, *ids, autojunk=False).get_opcodes():
        for line, side, start, end in zip(lines, (first, second), spans[::2], spans[1::2]):
            names = [name for _row_id, name in side[start:end]]
            if kind == "equal" and _SAME_RUN <= len(names) < len(side):
                names = [*(names[:1] if start else []), _GAP, *(names[-1:] if end < len(side) else [])]
            line += names
    return [names_listed(line, limit=0) for line in lines]


def has_score(part: Row) -> bool:
    """分譜的一列有沒有譜，不管傳上去了沒有"""
    return has_file(Part(md5=part.get("md5", ""), drive_file_id=part.get("drive_file_id", "")))


class CatalogWords:
    """照一份譜庫的內容寫"""

    def __init__(self, rows: Rows, locale: str, gone: Iterable[Tuple[str, str, Row]] = ()):
        """
        Args:
            rows: 譜庫的內容
            locale: 譜庫目錄的欄位語言
            gone: 已經不在裡面、照樣要寫出來的列：（工作表，編號，那一列）
        """
        self._rows, self.locale = rows, locale
        self._voices, self._book = VoiceWords(rows, locale), book_of(rows, locale)
        self._gone: Dict[Tuple[str, str], Row] = {(sheet, row_id): row for sheet, row_id, row in gone}

    def row(self, sheet: str, row_id: str) -> Row:
        """一列；找不到時是空的"""
        return self._rows[sheet].get(row_id) or self._gone.get((sheet, row_id)) or {}

    # --- 在哪裡 ---

    def piece_of(self, sheet: str, row: Row) -> str:
        """一列算在哪一首：曲目的編號；不屬於哪一首的是空字串"""
        if sheet == SHEET_PIECES:
            return row.get("id", "")
        if sheet == SHEET_LOANS and not self.row(SHEET_EDITIONS, row.get("edition_id", "")):  # 版本刪掉了，那一首可能還在
            return self.row(SHEET_PIECES, row.get("piece_id", "")).get("id", "")
        if sheet in (SHEET_PARTS, SHEET_LOANS) or sheet == SHEET_DURATIONS and not row.get("piece_id"):
            return self.row(SHEET_EDITIONS, row.get("edition_id", "")).get("piece_id", "")
        if sheet == SHEET_CONCERT_HEADCOUNTS:
            return self.row(SHEET_PERFORMANCES, row.get("performance_id", "")).get("piece_id", "")
        return row.get("piece_id", "") if sheet in (SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_DURATIONS, SHEET_PERFORMANCES) else ""

    def concert_of(self, sheet: str, row: Row) -> str:
        """一列算在哪一場：場次的編號；不屬於哪一場的是空字串"""
        if sheet == SHEET_CONCERT_HEADCOUNTS:
            row = self.row(SHEET_PERFORMANCES, row.get("performance_id", ""))
        elif sheet == SHEET_CONCERTS:
            return row.get("id", "")
        return row.get("concert_id", "") if sheet in (SHEET_PERFORMANCES, SHEET_CONCERT_HEADCOUNTS) else ""

    def title(self, piece_id: str) -> Words:
        """一首的曲名；已經從譜庫刪掉的照演出記著的"""
        return self.row(SHEET_PIECES, piece_id).get("title", "").strip() or next((
            row["piece_title"].strip() for row in self._rows[SHEET_PERFORMANCES].values()
            if row["piece_id"] == piece_id and row["piece_title"].strip()
        ), "") or phrase("elsewhere.untitled")

    def name(self, sheet: str, row: Row) -> Words:
        """一列叫什麼，寫在它的欄前面：聲部連同是哪個樂章、哪個版本；一首只有一個、不必分的是空字串"""
        if sheet == SHEET_COMPOSERS:
            return row.get("name", "").strip() or _OTHER
        if sheet == SHEET_CONCERTS:
            return row.get("name", "").strip() or written_day(row.get("date", "")) or _A_CONCERT
        if sheet == SHEET_INSTRUMENTS:
            return (self._book.entry(row.get("id", "")) or instrument_of_row(row)).name or _OTHER
        if sheet == SHEET_SECTIONS:
            return row.get("instrument", "").strip() or _OTHER
        if sheet == SHEET_CLUB_SETTINGS:
            name = SETTING_NAMES.get(row.get(CLUB_SETTING_KEY, ""))
            return phrase(f"elsewhere.setting.{name}") if name else _OTHER
        if sheet == SHEET_EDITIONS:
            return self._edition(row.get("id", ""))
        if sheet == SHEET_MOVEMENTS:
            return self.movement(row.get("id", ""))
        if sheet == SHEET_PARTS:
            return self._joined(self.place(row), self.voice(row))
        if sheet == SHEET_DURATIONS:
            return self.movement(row.get("movement_id", ""))
        if sheet == SHEET_PERFORMANCES:
            concert = self.row(SHEET_CONCERTS, row.get("concert_id", ""))
            day = written_day(row.get("performance_date", "") or concert.get("date", ""))
            return concert.get("name", "").strip() or day or _A_CONCERT
        if sheet == SHEET_CONCERT_HEADCOUNTS:
            part = self.row(SHEET_PARTS, row.get("part_id", ""))
            concert = self.name(SHEET_PERFORMANCES, self.row(SHEET_PERFORMANCES, row.get("performance_id", "")))
            return self._joined(concert, self.voice(part) if part else "")
        if sheet == SHEET_LOANS:
            return row.get("borrower", "").strip() or written_day(row.get("date", "")) or _OTHER
        return ""

    def title_of(self, sheet: str, row: Row) -> Words:
        """寫在最前面的：曲名；不屬於哪一首的寫那一列叫什麼"""
        piece_id = self.piece_of(sheet, row)
        return self.title(piece_id) if piece_id else self._gone_title(sheet, row) or self.name(sheet, row) or phrase("elsewhere.no_piece")

    def which(self, sheet: str, row: Row) -> Words:
        """欄名前面要不要寫是哪一列：曲名已經寫了的不再寫"""
        is_titled = self.piece_of(sheet, row) or self._gone_title(sheet, row)
        return self.name(sheet, row) if is_titled and sheet != SHEET_PIECES else ""

    @staticmethod
    def _gone_title(sheet: str, row: Row) -> str:
        """外借的那一首已經刪掉時，記著的曲名"""
        return row.get("piece_title", "").strip() if sheet == SHEET_LOANS else ""

    def cell_name(self, sheet: str, row: Row, key: str) -> Words:
        """一格叫什麼：「難度」「梆笛的人數」；改的是那一列自己的名稱時寫「聲部改名」"""
        renamed = _NAMES.get((sheet, key))
        if renamed is not None:
            return of(self.place(row) if sheet == SHEET_PARTS else "", phrase(f"elsewhere.renamed.{renamed}"))
        return of(self.which(sheet, row), field_words(sheet, key))

    def named(self, sheet: str, row: Row) -> Words:
        """新增、刪掉的一列叫什麼：聲部不連同樂章；沒有名稱的是空字串"""
        name = self.voice(row) if sheet == SHEET_PARTS else self.name(sheet, row)
        return "" if name in (_OTHER, _A_CONCERT) else name

    def short_name(self, sheet: str, row: Row) -> Words:
        """排成一排時每一列的名稱：聲部不連同樂章，演出寫曲名"""
        if sheet == SHEET_PARTS:
            return self.voice(row)
        return self.title(row.get("piece_id", "")) if sheet == SHEET_PERFORMANCES else self.name(sheet, row)

    def voice(self, part: Row) -> Words:
        """分譜的一列是哪個聲部；總譜寫「總譜」，還沒切的合併譜寫「合併譜」"""
        if is_true(part.get("is_combined", "")):
            return phrase("library.combined")
        return phrase("library.score") if is_true(part.get("is_score", "")) else self._voices.of(part) or _OTHER

    def place(self, part: Row) -> str:
        """分譜的一列在哪個版本、哪個樂章；只有一個時不寫"""
        return self._joined(self._edition(part.get("edition_id", "")), self.movement(part.get("movement_id", "")))

    def movement(self, movement_id: str) -> str:
        """樂章：編號與名稱；整首的是空字串"""
        row = self.row(SHEET_MOVEMENTS, movement_id)
        return self._joined(movement_numeral(row.get("movement_number", "")), row.get("name", "").strip())

    def _edition(self, edition_id: str) -> str:
        """版本的名稱；一首只有一個版本時是空字串"""
        row = self.row(SHEET_EDITIONS, edition_id)
        is_sole = not any(
            each["piece_id"] == row.get("piece_id") and each["id"] != edition_id for each in self._rows[SHEET_EDITIONS].values()
        )
        return "" if is_sole else row.get("edition_label", "").strip() or row.get("publisher", "").strip()

    @staticmethod
    def _joined(*texts: Words) -> Words:
        """空白隔開，空的不寫"""
        found = [text for text in texts if text]
        if len(found) == 1 or all(isinstance(text, str) for text in found):
            return found[0] if len(found) == 1 else " ".join(found)
        return phrase("elsewhere.beside", first=found[0], second=found[1])

    # --- 是什麼 ---

    def value(self, sheet: str, row: Row, keys: Sequence[str]) -> Words:
        """一格寫成人看得懂的；沒有填的寫「空白」

        Args:
            sheet: 哪張工作表
            row: 那一列
            keys: 哪幾欄：人數的三欄一起是一格
        """
        key = keys[0]
        write = _VALUES.get((sheet, key)) or _VALUES.get(("", key))
        return (write(self, row) if write else row.get(key, "").strip()) or BLANK

    @property
    def language_name(self) -> Words:
        """聲部名稱現在寫哪種語言"""
        return phrase(f"settings.naming.voices.{self._book.language}")

    def _setting(self, row: Row) -> Words:
        """社團設定的一項；沒有寫的是預設的"""
        typed = row.get(CLUB_SETTING_VALUE, "").strip()
        if row.get(CLUB_SETTING_KEY) == CLUB_SETTING_VOICE_LANGUAGE:
            language = language_in(typed) if typed else self.locale
            return phrase(f"settings.naming.voices.{language}") if language else typed
        return typed or format_in(DEFAULT_FORMAT, self.locale)

    @staticmethod
    def _instrument(key: str) -> Callable[["CatalogWords", Row], Words]:
        """樂器對照的一欄：空著的照內建的"""
        def write(_words: "CatalogWords", row: Row) -> Words:
            """現在是什麼"""
            entry = instrument_of_row(row)
            if key in _ORCHESTRAS:
                section = entry.section(_ORCHESTRAS[key])
                return section_label(section) if section else phrase("library.section.unset")
            return "、".join(entry.aliases) if key == "aliases" else entry.english if key == "name_en" else entry.name
        return write

    def _composer(self, row: Row) -> Words:
        """曲目的作曲家"""
        return self.row(SHEET_COMPOSERS, row.get("composer_id", "")).get("name", "").strip()

    def _concert(self, row: Row) -> Words:
        """演出紀錄是哪一場"""
        found = self.row(SHEET_CONCERTS, row.get("concert_id", ""))
        return self.name(SHEET_CONCERTS, found) if found else ""

    def _lent(self, row: Row) -> Words:
        """外借紀錄是哪一首，有好幾個版本時連同哪一個"""
        return self._joined(self.title_of(SHEET_LOANS, row), self._edition(row.get("edition_id", "")) or row.get("edition_title", "").strip())

    def _active_edition(self, row: Row) -> Words:
        """使用中的版本"""
        return self._edition(row.get("active_edition_id", "")) or (phrase("elsewhere.only_edition") if row.get("active_edition_id") else "")


def _yes(key: str) -> Callable[[CatalogWords, Row], Words]:
    """是非欄"""
    return lambda _words, row: phrase("elsewhere.yes") if is_true(row.get(key, "")) else phrase("elsewhere.no")


def _score(_words: CatalogWords, row: Row) -> Words:
    """有沒有譜"""
    return phrase("elsewhere.has_score") if has_score(row) else phrase("elsewhere.no_score")


def _seconds(_words: CatalogWords, row: Row) -> Words:
    """秒數寫成 8:30"""
    text = row.get("seconds", "").strip()
    return format_duration(int(text)) if text.isdigit() else text


def _headcount(_words: CatalogWords, row: Row) -> Words:
    """人數寫成 2-4、2 以上"""
    return part_headcount(Part(**{key: row.get(key, "") for key in _HEADCOUNT})).stored_text()


def _stage_headcount(words: CatalogWords, row: Row) -> Words:
    """這場幾個人；0 是這場不用"""
    count = _headcount(words, row)
    return phrase("concerts.unused") if count == "0" else count


def _status(_words: CatalogWords, row: Row) -> Words:
    """演出的狀態；不認得的照原樣"""
    text = row.get("status", "").strip()
    return phrase(f"catalog.performance.status.{text}") if text in PERFORMANCE_STATUS_LABELS else text


# 值要換寫法的：（工作表，欄），工作表空白的是哪一張都一樣
_VALUES: Mapping[Tuple[str, str], Callable[[CatalogWords, Row], Words]] = {
    (SHEET_CLUB_SETTINGS, CLUB_SETTING_VALUE): CatalogWords._setting,
    (SHEET_PIECES, "composer_id"): CatalogWords._composer, (SHEET_PIECES, "active_edition_id"): CatalogWords._active_edition,
    (SHEET_EDITIONS, "not_for_loan"): _yes("not_for_loan"), (SHEET_CONCERTS, "keep"): _yes("keep"),
    (SHEET_PERFORMANCES, "piece_id"): lambda words, row: words.title(row.get("piece_id", "")),
    (SHEET_PERFORMANCES, "concert_id"): CatalogWords._concert, (SHEET_PERFORMANCES, "status"): _status,
    (SHEET_DURATIONS, "seconds"): _seconds, (SHEET_PARTS, "instrument_name"): lambda words, row: words._voices.of(row),
    (SHEET_LOANS, "edition_id"): CatalogWords._lent,
    ("", "edition_id"): lambda words, row: words._edition(row.get("edition_id", "")) or phrase("elsewhere.only_edition"),
    ("", "movement_id"): lambda words, row: words.movement(row.get("movement_id", "")) or phrase("elsewhere.whole_piece"),
    ("", "part_id"): lambda words, row: words.voice(words.row(SHEET_PARTS, row.get("part_id", ""))),
    **{("", key): _headcount for key in _HEADCOUNT}, **{(SHEET_CONCERT_HEADCOUNTS, key): _stage_headcount for key in _HEADCOUNT},
    **{(SHEET_INSTRUMENTS, key): CatalogWords._instrument(key) for key in ("name_zh", "name_en", "aliases", *_ORCHESTRAS)},
    **{(SHEET_PARTS, key): _score for key in ("md5", "drive_file_id", "file_name")},
    **{("", key): (lambda key: lambda _words, row: written_day(row.get(key, "")))(key) for key in ("date", "performance_date")},
}
