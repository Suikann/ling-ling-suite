# -*- coding: utf-8 -*-
"""
總譜由上往下的順序：一種樂器在哪個聲部組、排在第幾，與一份編制是國樂團還是西樂團

新視窗（規格 #155）的樂器表照這裡分段、排序；舊畫面用 core/sections.py，兩者不同的地方：
    - 聲部組照總譜的先後（吹管、彈撥、打擊、拉弦、低音），不是舊選單的先後
    - 認不得的樂器沒有聲部組（未設定），不歸到「其他」

國樂的樂器與先後是維護者定的（docs/notes/ui-needs.md 的〈演出、匯出與設定〉）。

使用範例：
    from core.score_order import orchestra_of, placement, section_of
    orchestra = orchestra_of(["梆笛", "揚琴（線譜）"])      # OrchestraType.CHINESE
    section_of("揚琴（線譜）", orchestra)                   # 彈撥
    sorted(voices, key=lambda voice: placement(voice, orchestra))
"""
import re
from typing import Dict, Iterable, List, Mapping, Tuple

from core.constants import OTHER_SECTION, OrchestraType
from core.sections import detect_section
from core.voice_names import instrument_key, voice_key

# 各聲部組與組裡的樂器，都依總譜由上往下；沒有固定先後的打擊照鼓、鑼、鈸、其他
_SCORE_ORDER: Mapping[OrchestraType, Tuple[Tuple[str, Tuple[str, ...]], ...]] = {
    OrchestraType.CHINESE: (
        ("吹管", (
            "短笛", "梆笛", "曲笛", "新笛", "高笛", "中笛", "低笛", "笛子", "簫", "高音笙", "中音笙", "低音笙",
            "高音嗩吶", "加鍵高音嗩吶", "中音嗩吶", "次中音嗩吶", "低音嗩吶",
        )),
        ("彈撥", ("揚琴", "柳琴", "琵琶", "中阮", "大阮", "三弦", "古箏", "箜篌", "豎琴")),
        ("打擊", ("鼓", "鑼", "鈸", "擊樂")),
        ("拉弦", ("高胡", "二胡", "中胡", "板胡")),
        ("低音", ("大提琴", "低音提琴", "革胡", "倍革胡")),
    ),
    OrchestraType.WESTERN: (
        ("木管", (
            "Piccolo", "Flute", "Oboe", "English Horn", "Clarinet", "Bass Clarinet", "Bassoon", "Contrabassoon",
            "Alto Saxophone", "Tenor Saxophone", "Baritone Saxophone",
        )),
        ("銅管", ("Horn", "Trumpet", "Trombone", "Bass Trombone", "Euphonium", "Tuba")),
        ("打擊", ("Timpani", "Percussion")),
        ("鍵盤", ()),
        ("弦樂", ("Violin", "Viola", "Violoncello", "Contrabass", "String Bass")),
    ),
}
# 同一種樂器的另一個名稱裡，剛好包含表上別種樂器的：「低音大提琴」是低音提琴，不是大提琴
_OTHER_NAMES = {"低音大提琴": "低音提琴", "低革胡": "倍革胡"}
# 樂器的比對鍵 →（聲部組是第幾個，在組裡是第幾個）
_PLACES: Dict[OrchestraType, Dict[str, Tuple[int, int]]] = {
    orchestra: {
        instrument_key(name): (section, position)
        for section, (_section, listed) in enumerate(sections) for position, listed_name in enumerate(listed)
        for name in (listed_name, *(other for other, same in _OTHER_NAMES.items() if same == listed_name))
    }
    for orchestra, sections in _SCORE_ORDER.items()
}
_BRACKETED = re.compile(r"[（(\[【〔].*$")
# 只有國樂團才有的聲部組；大提琴、鼓兩種樂團都有，看不出來
_ONLY_CHINESE = ("吹管", "彈撥", "拉弦")


def section_of(voice: str, orchestra: OrchestraType) -> str:
    """聲部在這種樂團屬於哪個聲部組（中文名稱）；認不得的樂器是空字串（未設定）"""
    found = _listed(voice, orchestra)
    if found:
        return _SCORE_ORDER[orchestra][_PLACES[orchestra][found][0]][0]
    detected = detect_section(voice, orchestra)
    return "" if detected == OTHER_SECTION else detected


def placement(voice: str, orchestra: OrchestraType) -> Tuple[int, int, int]:
    """聲部在總譜上的先後，拿來排序：聲部組、組裡的樂器、結尾編號；表上沒有的接在同一組的最後，未設定的在最後面"""
    found, number = _listed(voice, orchestra), voice_key(voice)[1] or 0
    if found:
        return (*_PLACES[orchestra][found], number)
    sections: List[str] = [section for section, _names in _SCORE_ORDER[orchestra]]
    section = section_of(voice, orchestra)
    return sections.index(section) if section else len(sections), len(_PLACES[orchestra]), number


def orchestra_of(voices: Iterable[str]) -> OrchestraType:
    """這些聲部是國樂團還是西樂團：有只有西樂團才有的樂器，又沒有國樂器的是西樂團，其他（包含看不出來的）是國樂團"""
    western = False
    for voice in voices:
        section = section_of(voice, OrchestraType.CHINESE)
        if section in _ONLY_CHINESE:
            return OrchestraType.CHINESE
        western = western or not section and bool(section_of(voice, OrchestraType.WESTERN))
    return OrchestraType.WESTERN if western else OrchestraType.CHINESE


def is_instrument(words: str) -> bool:
    """words 整個就是一種樂器的名稱，可以帶結尾編號；拿來分辨曲名與聲部"""
    return any(instrument_key(words) in places for places in _PLACES.values())


def names_an_instrument(words: str) -> bool:
    """words 看起來是一個聲部的名稱：中文以樂器結尾（「加鍵中音嗩吶 I」，「二胡協奏曲」不是），英文以樂器開頭
    （「Horn in F 2」）；後面的括號不看"""
    name = instrument_key(_BRACKETED.sub("", words))
    return any(
        name.startswith(key) if key.isascii() else name.endswith(key) for places in _PLACES.values() for key in places
    )


def _listed(voice: str, orchestra: OrchestraType) -> str:
    """聲部名稱裡有表上的哪種樂器（比對鍵），有幾種時取最長的：「揚琴（線譜）」是揚琴，「倍革胡」不是革胡；沒有時為空字串"""
    name = instrument_key(voice)
    return max((key for key in _PLACES[orchestra] if key in name), key=len, default="")
