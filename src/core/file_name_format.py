# -*- coding: utf-8 -*-
"""
檔名格式：譜庫的一份譜叫什麼，整個譜庫一套（社團設定的「檔名格式」，core/club_settings.py）

格式裡的 {…} 換成那份譜的值，空的連同旁邊的分隔符號省略（core/naming.py）。中英文的寫法都認得。Drive 上的檔名、曲目資訊的預覽與
匯出都經 name_file，不各寫一套。

使用範例：
    from core.file_name_format import DEFAULT_FORMAT, FileNaming, name_file
    name_file(DEFAULT_FORMAT, FileNaming(number="01", title="水鄉綠野", voice="梆笛"))     # "01-水鄉綠野-梆笛.pdf"
    format_problem("{曲名}")                                                              # FormatProblem.SAME_NAMES
"""
import re
from dataclasses import dataclass, replace
from enum import Enum
from typing import Dict, Optional, Set, Tuple

from core.constants import LOCALE_EN, PDF_EXTENSION
from core.naming import file_name_of, variables_in

DEFAULT_FORMAT = "{序號}-{曲名}-{聲部}"
# 格式可以用的：（中文，英文，FileNaming 的欄位），依按鈕的先後
FORMAT_PARTS: Tuple[Tuple[str, str, str], ...] = (
    ("序號", "Number", "number"), ("曲名", "Title", "title"), ("樂章", "Movement", "movement"), ("聲部", "Voice", "voice"),
    ("作曲家", "Composer", "composer"),
)
# 聲部以前的叫法，也認得：舊視窗的命名格式，與新視窗原本的英文
_OLDER = {"樂器": "voice", "Instrument": "voice", "Part": "voice"}
_FIELDS: Dict[str, str] = {**{name: field for zh, en, field in FORMAT_PARTS for name in (zh, en)}, **_OLDER}
# 有它們之一，同一處的每一份才不會同名
_TELLS_APART = frozenset({"number", "voice"})


@dataclass(frozen=True)
class FileNaming:
    """一份譜的檔名用得到的

    Attributes:
        number: 序號；總譜是 00
        title: 曲名；有樂章時是樂章名稱
        movement: 第幾樂章，寫成「Ⅳ」；整首的是空字串
        voice: 聲部
        composer: 作曲家；沒填時是空字串
    """
    number: str = ""
    title: str = ""
    movement: str = ""
    voice: str = ""
    composer: str = ""


class FormatProblem(Enum):
    """格式為什麼不能用"""
    SAME_NAMES = "same_names"      # 沒有序號也沒有聲部：一首的每一份都同名
    UNKNOWN_PART = "unknown_part"  # 有認不得的 {…}


def name_file(template: str, naming: FileNaming) -> str:
    """一份譜的檔名，結尾有 .pdf。沒有序號的（還沒切的合併譜），格式裡又沒有聲部時，聲部寫在序號的地方：才有名稱、好幾份才分得開

    Args:
        template: 檔名格式；結尾有沒有 .pdf 都可以
        naming: 那份譜的值
    """
    bare = re.sub(rf"{re.escape(PDF_EXTENSION)}\s*$", "", template, flags=re.IGNORECASE)
    if not naming.number and "voice" not in _fields_in(template):
        naming = replace(naming, number=naming.voice)
    return file_name_of(bare, {name: getattr(naming, field) for name, field in _FIELDS.items()})


def _fields_in(template: str) -> Set[str]:
    """格式用到 FileNaming 的哪幾欄"""
    return {_FIELDS[name] for name in variables_in(template) if name in _FIELDS}


def format_problem(template: str) -> Optional[FormatProblem]:
    """格式為什麼不能用；可以用時為 None"""
    if any(name not in _FIELDS for name in variables_in(template)):
        return FormatProblem.UNKNOWN_PART
    return None if _TELLS_APART & _fields_in(template) else FormatProblem.SAME_NAMES


def format_in(template: str, locale: str) -> str:
    """格式裡的 {…} 換成這個語言的寫法；認不得的照留"""
    names = {field: en if locale == LOCALE_EN else zh for zh, en, field in FORMAT_PARTS}

    def written(found: "re.Match[str]") -> str:
        """一個 {…}"""
        field = _FIELDS.get(found[1])
        return f"{{{names[field]}}}" if field else found[0]
    return re.sub(r"\{([^{}]+)\}", written, template)
