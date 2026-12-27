# -*- coding: utf-8 -*-
"""
從分譜工作表的列認出一處的聲部、總譜列與人數，以及一個版本的編制

同一聲部（core/voice_names.py）有兩列時只認排在前面那一列（voice_parts）；重名的也要看得到的地方用 named_parts。
總譜列另外認，不算聲部。一列有沒有譜是 has_file。
新的聲部接在樂器表最後時，排序欄寫什麼也在這裡（next_sort_order）。
一個版本的編制：整首有樂器表就用它，否則依樂章的排序把各樂章的聲部合在一起。譜庫視窗的曲目清單、版本頁與
譜庫目錄的曲目總覽都從這裡取，寫法一致。

使用範例：
    from core.catalog_voices import EditionVoices, parts_at, voice_parts, voice_row
    voices = EditionVoices(numbered_models(rows, SHEET_PARTS, Part), movements)
    voices.listed("e1")                              # [("曲笛", Headcount(2)), ...]
    for place in voices.places("e1"): ...            # 整首與各樂章的聲部列、總譜列
    voice_row(parts_at(parts, "e1", ""), "琵琶", "t2")    # 讀到時編號是 t2 的琵琶現在的列，改了名稱也找得到
"""
from dataclasses import dataclass
from typing import Dict, Iterator, List, Optional, Sequence, Tuple, Union

from core.catalog_constants import CATALOG_TRUE
from core.catalog_models import ConcertHeadcount, Movement, Part, is_true, sort_order_key
from core.models import Headcount
from core.voice_names import VoiceKey, voice_key


def has_file(part: Optional[Part]) -> bool:
    """這一列有沒有譜：登記了 Drive 檔，或記著內容（還沒上傳的）；沒有這一列時沒有"""
    return part is not None and bool(part.drive_file_id.strip() or part.md5.strip())


def named_parts(parts: Sequence[Tuple[int, Part]]) -> List[Tuple[int, Part]]:
    """一處有名稱的聲部列（連同列號），重名的都在：依排序欄排，略過總譜、合併譜與沒有名稱的列"""
    return [
        (row, part) for row, part in sorted(parts, key=lambda pair: sort_order_key(pair[1].sort_order))
        if not (is_true(part.is_score) or is_true(part.is_combined)) and part.instrument_name.strip()
    ]


def voice_parts(parts: Sequence[Tuple[int, Part]]) -> List[Tuple[int, Part]]:
    """一處認得的聲部列（連同列號）：依排序欄排，略過總譜列與沒有名稱的列；同一聲部有兩列時只認排在前面那一列"""
    seen = set()
    voices = []
    for row, part in named_parts(parts):
        key = voice_key(part.instrument_name)
        if key in seen:
            continue
        seen.add(key)
        voices.append((row, part))
    return voices


def score_part(parts: Sequence[Tuple[int, Part]]) -> Optional[Tuple[int, Part]]:
    """一處的總譜列與列號：有幾列時只認排在前面那一列；沒有時為 None"""
    return next(((row, part) for row, part in parts if is_true(part.is_score)), None)


def parts_at(parts: Sequence[Tuple[int, Part]], edition_id: str, movement_id: str) -> List[Tuple[int, Part]]:
    """一處（版本、樂章）的分譜列連同列號"""
    return [(row, part) for row, part in parts if (part.edition_id, part.movement_id) == (edition_id, movement_id)]


def voice_row(parts: Sequence[Tuple[int, Part]], name: str, part_id: str = "") -> Optional[Tuple[int, Part]]:
    """一處的一個聲部現在的列與列號；已經沒有時為 None

    先以分譜編號認，再以名稱（同一聲部）認：讀出來到寫進去之間，人在譜庫目錄上改了名稱的仍是同一個聲部，別的聲部也可能
    改成了原本那個名稱。在寫入出口外先讀、規劃好才寫的，都帶著讀到時的編號。

    Args:
        parts: 那處的分譜列連同列號（parts_at）
        name: 規劃時看到的名稱
        part_id: 規劃時看到的分譜編號；不知道時為空字串
    """
    voices = voice_parts(parts)
    return next(((row, part) for row, part in voices if part_id and part.id == part_id), None) or next(
        ((row, part) for row, part in voices if voice_key(part.instrument_name) == voice_key(name)), None,
    )


def next_sort_order(parts: Sequence[Tuple[int, Part]]) -> str:
    """一處新增的聲部接在樂器表最後時的排序欄：最大的加一；有聲部的排序欄空白或不是數字時（排在有數字的後面）留空，
    才不會排到它前面

    Args:
        parts: 那處的分譜列連同列號（parts_at），含這次已經新增的
    """
    orders = [part.sort_order.strip() for _, part in parts if not (is_true(part.is_score) or is_true(part.is_combined))]
    if not all(order.isdigit() for order in orders):
        return ""
    return str(max(map(int, orders), default=0) + 1)


def headcount_cells(headcount: Headcount) -> Dict[str, str]:
    """人數寫進分譜列的三欄：最少（留空時空白，0 寫「0」）、最多（留空＝未填或等於最少）、是否「以上」"""
    return {
        "headcount_min": "" if headcount.minimum is None else str(headcount.minimum),
        "headcount_max": str(headcount.maximum) if headcount.maximum else "",
        "headcount_open_ended": CATALOG_TRUE if headcount.open_ended else "",
    }


def part_headcount(part: Union[Part, ConcertHeadcount]) -> Headcount:
    """分譜或這場人數的一列記的人數（整理過）；最少欄的「0」是 0，空白是留空"""
    return Headcount(
        _count(part.headcount_min, allow_zero=True), _count(part.headcount_max), is_true(part.headcount_open_ended),
    ).normalized()


def asked_headcount(part: Part) -> Headcount:
    """樂譜要求一個聲部幾個人；單獨的 0 是沒填（Headcount.filled），跟空白一樣"""
    count = part_headcount(part)
    return count if count.filled else Headcount()


def _count(value: str, allow_zero: bool = False) -> Optional[int]:
    """人數欄的值；空白或不是正整數時為 None（allow_zero 時 0 也算一個值）"""
    value = value.strip()
    return int(value) if value.isdigit() and (allow_zero or int(value) > 0) else None


@dataclass(frozen=True)
class PlaceParts:
    """一個版本的一處（整首或一個樂章）的分譜列

    Attributes:
        movement_id: 樂章 ID；整首為空字串
        movement: 樂章；整首或已經不在樂章工作表的為 None
        voices: 認得的聲部，依樂器表的順序
        score: 總譜列；沒有時為 None
        named: 有名稱的聲部列，重名的都在，依樂器表的順序
        combined: 還沒切的合併譜
    """
    movement_id: str
    movement: Optional[Movement]
    voices: Tuple[Part, ...]
    score: Optional[Part]
    named: Tuple[Part, ...]
    combined: Tuple[Part, ...] = ()

    @property
    def is_listed(self) -> bool:
        """有樂器表、樂章也還在的：才看得出缺哪些譜"""
        return bool(self.voices) and (self.movement is not None or not self.movement_id)

    @property
    def lacks_score(self) -> bool:
        """缺總譜"""
        return self.is_listed and not has_file(self.score)

    @property
    def lacking(self) -> Tuple[Part, ...]:
        """缺譜的聲部，依樂器表的順序；重名的每一列都看，才不會漏掉"""
        return tuple(part for part in self.named if not has_file(part)) if self.is_listed else ()


class EditionVoices:
    """讀到的分譜列裡，每個版本的編制與各處的列"""

    def __init__(self, parts: Sequence[Tuple[int, Part]], movements: Sequence[Movement]):
        """
        Args:
            parts: 分譜工作表的列號與列
            movements: 樂章
        """
        order = sorted(movements, key=lambda m: sort_order_key(m.sort_order))
        self._movements = {movement.id: movement for movement in order}
        positions = {movement.id: position for position, movement in enumerate(order, start=1)}
        # 版本 → 樂章（整首為空字串）→ 列；整首在最前面，樂章依排序，已經不在樂章工作表的在最後
        self._places: Dict[str, Dict[str, List[Tuple[int, Part]]]] = {}
        for row, part in parts:
            self._places.setdefault(part.edition_id, {}).setdefault(part.movement_id, []).append((row, part))
        for edition_id, places in self._places.items():
            self._places[edition_id] = dict(sorted(
                places.items(), key=lambda place: positions.get(place[0], len(positions) + 1) if place[0] else 0,
            ))

    def places(self, edition_id: str) -> List[PlaceParts]:
        """版本有分譜列的每一處：整首在前，樂章依排序"""
        return [
            PlaceParts(
                movement_id, self._movements.get(movement_id), tuple(part for _, part in voice_parts(rows)),
                score[1] if (score := score_part(rows)) else None, tuple(part for _, part in named_parts(rows)),
                tuple(part for _, part in rows if is_true(part.is_combined) and has_file(part)),
            )
            for movement_id, rows in self._places.get(edition_id, {}).items()
        ]

    def all_places(self) -> Iterator[PlaceParts]:
        """全部版本有分譜列的每一處"""
        for edition_id in self._places:
            yield from self.places(edition_id)

    def listed(self, edition_id: str) -> List[Tuple[str, Headcount]]:
        """一個版本的編制（聲部與人數）：整首有樂器表就用它，否則依樂章的排序合併各樂章的（同一聲部只列一次，人數取最多的）"""
        places = self._places.get(edition_id, {})
        whole = voice_parts(places.get("", []))
        if whole:
            return [(part.instrument_name, part_headcount(part)) for _, part in whole]
        merged: Dict[VoiceKey, Tuple[str, Headcount]] = {}
        for movement_id, rows in places.items():
            for _, part in voice_parts(rows):
                key = voice_key(part.instrument_name)
                name, count = merged.get(key, (part.instrument_name, Headcount()))
                merged[key] = (name, _larger(count, part_headcount(part)))
        return list(merged.values())


def _larger(a: Headcount, b: Headcount) -> Headcount:
    """兩個樂章同一聲部的人數合在一起：最少、最多各取大的，其中一個是「以上」就是「以上」"""
    def most(x: Optional[int], y: Optional[int]) -> Optional[int]:
        """兩個可能留空的數取大的（都留空時留空）"""
        return max(v for v in (x, y) if v is not None) if x is not None or y is not None else None
    return Headcount(most(a.minimum, b.minimum), most(a.maximum, b.maximum), a.open_ended or b.open_ended).normalized()
