# -*- coding: utf-8 -*-
"""
預設的樂器表：還沒有樂器表的曲目可以先放上一套，再照總譜改

有哪些聲部跟舊畫面用的同一份（core/constants.py 的 INSTRUMENT_PRESETS），這裡換成規格 #155 的寫法：西樂的樂器寫中文全名、
打擊寫擊樂、結尾編號寫羅馬數字；國樂的照總譜由上往下排。

使用範例：
    from core.preset_sheets import PRESET_SHEETS
    [(preset.key, len(preset.voices)) for preset in PRESET_SHEETS]
"""
import re
from dataclasses import dataclass
from typing import Tuple

from core.constants import INSTRUMENT_PRESETS, OrchestraType
from core.score_order import ENGLISH_NAMES, orchestra_of, placement
from core.voice_names import voice_key

# 選單的先後：舊的名稱 → 認它用的鍵（介面上叫什麼是 library.preset.<鍵>）
_KEYS = {"國樂合奏": "chinese", "絲竹室內樂": "sizhu", "管弦樂團": "orchestra", "管樂團": "band", "弦樂團": "strings"}
_NUMERALS = ("I", "II", "III", "IV")
_PITCHED = re.compile(r" in (?:Bb|F)\b")
_NUMBER = re.compile(r"\s+(?:[0-9]|[IV]+)$")


@dataclass(frozen=True)
class PresetSheet:
    """一套預設的樂器表

    Attributes:
        key: 認它用的
        voices: 聲部，依樂器表的順序
    """
    key: str
    voices: Tuple[str, ...]


def _full_name(voice: str) -> str:
    """舊的寫法換成全名：「Horn in F 2」→「法國號 II」、「打擊 I」→「擊樂 I」"""
    number, name = voice_key(voice)[1], _PITCHED.sub("", _NUMBER.sub("", voice))
    name = "擊樂" if name == "打擊" else ENGLISH_NAMES.get(name, name)
    return f"{name} {_NUMERALS[number - 1]}" if number else name


def _preset(key: str, voices: Tuple[str, ...]) -> PresetSheet:
    """換好寫法；國樂的照總譜的先後排"""
    names = [_full_name(voice) for voice in voices]
    if orchestra_of(names) is OrchestraType.CHINESE:
        names.sort(key=lambda name: placement(name, OrchestraType.CHINESE))
    return PresetSheet(key, tuple(names))


PRESET_SHEETS: Tuple[PresetSheet, ...] = tuple(
    _preset(key, preset.instruments) for name, key in _KEYS.items() for preset in INSTRUMENT_PRESETS if preset.name == name
)
