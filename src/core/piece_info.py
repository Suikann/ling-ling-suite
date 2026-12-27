# -*- coding: utf-8 -*-
"""
曲目資訊：一首（或它的一個樂章、一個版本）填了什麼，與改了之後節目單、華夏與檔名會變成什麼樣子

InfoField 是每一欄，改寫在 core/piece_edits.py。預覽用的就是真正取名的規則：節目單與樂章的寫法是 core/movement_names.py，檔名是
core/catalog_drive_names.py 用的那一套。

使用範例：
    info = core.view.info("p1", "m4")
    info.values[InfoField.NUMBER]                        # "Ⅳ"
    info.preview({InfoField.FORM: "套曲"}).program       # "《春天》套曲 Ⅰ、Ⅱ、Ⅲ、Ⅳ"
"""
import re
import unicodedata
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Mapping, Optional, Sequence, Tuple

from core.catalog_display import composer_label, composer_named, text_key
from core.catalog_models import Composer
from core.file_name_format import DEFAULT_FORMAT, FileNaming, format_problem, name_file
from core.models import format_duration, parse_duration
from core.movement_names import in_number_order, is_movement_numeral, movement_numeral, movement_title, program_line

# 時長寫了單位的：幾分幾秒（秒的單位可以不寫）、只有分（可以有小數）、只有秒；秒不到 60
_MINUTE, _SECOND = "(?:分鐘?|['′’])", "(?:秒鐘?|[\"″”]|''|′′|’’)"
_MINUTES_SECONDS = re.compile(
    rf"(?P<minutes>[0-9]+){_MINUTE}(?P<seconds>[0-5]?[0-9]){_SECOND}?|(?P<only>[0-5]?[0-9]){_SECOND}|(?P<whole>[0-9]+(?:\.[0-9]+)?){_MINUTE}"
)

# 選單列出來的曲種；其他的自己打
GENRES = ("國樂合奏", "協奏曲", "絲竹", "獨奏與重奏")


class InfoField(str, Enum):
    """曲目資訊的一欄；改哪一欄影響哪些：曲目的每個樂章都改，樂章的各版本共用，版本的只有那個版本"""
    TITLE = "title"
    FORM = "form"
    NUMBER = "number"        # 樂章的
    MOVEMENT = "movement"    # 樂章的
    COMPOSER = "composer"
    ARRANGER = "arranger"
    GENRE = "genre"
    DURATION = "duration"    # 樂章的；沒有分樂章時是整首的
    LEVEL = "level"
    NOTES = "notes"
    EDITION = "edition"      # 版本的
    PUBLISHER = "publisher"  # 版本的
    YEAR = "year"            # 版本的


# 給人看的「曲目總覽」頁的欄 → 曲目資訊的哪一欄：那一頁看不懂的一格要改時，帶人到那一欄
FIELD_ON_OVERVIEW: Mapping[str, InfoField] = {
    "title": InfoField.TITLE, "form": InfoField.FORM, "composer": InfoField.COMPOSER, "arranger": InfoField.ARRANGER,
    "genre": InfoField.GENRE, "duration": InfoField.DURATION, "level": InfoField.LEVEL, "notes": InfoField.NOTES,
    "label": InfoField.EDITION, "publisher": InfoField.PUBLISHER, "year": InfoField.YEAR,
}


@dataclass(frozen=True)
class Preview:
    """照現在打的，會寫成什麼

    Attributes:
        program: 節目單：整套都演時的寫法
        huaxia: 華夏上的曲名
        file: 第一個聲部的檔名；還沒有樂器表時是總譜的
    """
    program: str
    huaxia: str
    file: str


@dataclass(frozen=True)
class PieceInfo:
    """一首的資訊，某一刻的

    Attributes:
        piece_id: 哪一首
        movement_id: 哪個樂章；沒有分樂章的是空字串
        edition_id: 哪個版本
        values: 每一欄填了什麼；沒填的是空字串
        summed: 每個樂章的時長加起來；整首沒有填、樂章都填了時才有，其他是空字串
        movements: 全部的樂章，依順序：（編號，第幾樂章，名稱）
        file_format: 檔名格式
        voice: 檔名用的聲部：第一個，還沒有樂器表時是總譜
        number: 那個聲部的序號
        composers: 全部的作曲家：檔名與資料夾寫的是簡稱
    """
    piece_id: str
    movement_id: str = ""
    edition_id: str = ""
    values: Mapping[InfoField, str] = field(default_factory=dict)
    summed: str = ""
    movements: Tuple[Tuple[str, str, str], ...] = ()
    file_format: str = DEFAULT_FORMAT
    voice: str = ""
    number: str = ""
    composers: Tuple[Composer, ...] = ()

    def preview(self, typed: Mapping[InfoField, str]) -> Preview:
        """打成這樣時會寫成什麼；還沒打好的（曲名空著、看不懂第幾樂章）照原本的

        Args:
            typed: 正在打的欄，不在裡面的照原本的
        """
        now = {each: typed.get(each, self.values.get(each, "")).strip() for each in InfoField}
        title = now[InfoField.TITLE] or self.values.get(InfoField.TITLE, "")
        number = movement_numeral(now[InfoField.NUMBER])
        if number and not is_movement_numeral(number):
            number = self.values.get(InfoField.NUMBER, "")
        name = now[InfoField.MOVEMENT]
        if not number and not name and len(self.movements) > 1 and self.movement_id:  # 有好幾個樂章的不能都清空
            number, name = (self.values.get(each, "") for each in (InfoField.NUMBER, InfoField.MOVEMENT))
        others = [
            (number, name) if movement_id == self.movement_id else (numeral, called)
            for movement_id, numeral, called in self.movements
        ]
        if not self.movement_id:
            others.append((number, name))
        others = in_number_order([each for each in others if any(each)], lambda each: each[0])
        composer = composer_named(now[InfoField.COMPOSER], self.composers) if now[InfoField.COMPOSER] else None
        template = DEFAULT_FORMAT if format_problem(self.file_format) else self.file_format
        return Preview(
            program_line(title, now[InfoField.FORM], others),
            movement_title(title, number, name),
            name_file(template, FileNaming(
                self.number, title_in_file(title, number, name), number, self.voice,
                composer_label(composer) if composer else now[InfoField.COMPOSER],
            )),
        )


def title_in_file(piece_title: str, number: str, name: str) -> str:
    """檔名上的曲名：有樂章時用樂章名稱，樂章沒有名稱時寫到第幾樂章

    Args:
        piece_title: 曲名
        number: 樂章的編號（movement_numeral）；整首的是空字串
        name: 樂章名稱
    """
    return name or movement_title(piece_title, number, "")


def minutes_text(seconds: Optional[int]) -> str:
    """時長在曲目資訊裡的寫法：幾分鐘（12.5）；寫不成一位小數的寫「分:秒」；未填是空字串"""
    if not seconds:
        return ""
    return f"{seconds / 60:g}" if seconds % 6 == 0 else format_duration(seconds)


def typed_duration(text: str) -> Optional[int]:
    """人打的時長換成秒：12.5、12:30、12 分 30 秒、12'30"、1 分鐘 30、45 秒；空白是 None

    Raises:
        ValueError: 看不懂，或太長
    """
    plain = re.sub(r"\s", "", unicodedata.normalize("NFKC", text))
    found = _MINUTES_SECONDS.fullmatch(plain) if plain else None
    if found is None:
        return parse_duration(plain)
    if found["whole"]:
        return parse_duration(found["whole"])
    return parse_duration(f"{found['minutes'] or 0}:{int(found['seconds'] or found['only']):02}")


def typed_year(text: str) -> str:
    """人打的年份，去掉前後空白；約 1985、民國 74 年都可以

    Raises:
        ValueError: 裡面沒有像年份的數字
    """
    text = text.strip()
    if text and not re.search(r"[0-9]{2}", unicodedata.normalize("NFKC", text)):
        raise ValueError(f"not a year: {text}")
    return text


def suggested_genres(used: Iterable[str]) -> Sequence[str]:
    """曲種的選單：四個常用的，再加上譜庫用過的"""
    known = {text_key(genre) for genre in GENRES}
    return (*GENRES, *dict.fromkeys(genre.strip() for genre in used if genre.strip() and text_key(genre) not in known))
