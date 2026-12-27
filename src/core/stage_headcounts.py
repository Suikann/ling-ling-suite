# -*- coding: utf-8 -*-
"""
這場人數：一場演出裡一個聲部要幾個人，沒有另外設就沿用樂譜要求的；試算表的演出頁上只寫不同的

四種要分得出來：沒有設（chosen 是 None）、設成跟樂譜一樣（is_changed 是 False）、改了、0 是這場不用（is_unused）。
樂譜的人數裡單獨的 0 是沒填（Headcount.filled），這裡不是，所以 0 要看 is_unused，不看 filled。

頁上寫「梆笛 不用、二胡 I 8」。聲部名稱自己可以有空白、數字與頓號（「新笛 I、II」），所以對著那一首的樂器表認，
從最長的名稱認起。整首演、各樂章各有樂器表的，同一個名稱在幾個樂章不一樣時前面寫是哪個樂章：「Ⅰ 梆笛 不用」；同一份樂器表有
好幾個同名的、人數不一樣時寫是第幾個：「梆笛（2） 3」。只寫名稱的是每一個都改。

使用範例：
    voices = [StageVoice("t1", "梆笛", Headcount(2), Headcount(0)), StageVoice("t2", "二胡 I", Headcount(6), Headcount(8))]
    headcounts_text(voices, LOCALE_ZH_TW)               # "梆笛 不用、二胡 I 8"
    read_headcounts("梆笛 不用、二胡 I 8", voices)        # {"t1": Headcount(0), "t2": Headcount(8)}
"""
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from core.catalog_headers import in_language
from core.catalog_models import ConcertHeadcount
from core.catalog_voices import EditionVoices, asked_headcount, has_file, larger, part_headcount
from core.models import Headcount, sum_headcounts
from core.movement_names import movement_numeral

# 這場不用的聲部（中文、英文）；0 也認
UNUSED = ("不用", "none")
_BETWEEN = ("、", ", ")
# 同名的寫是第幾個
_WHICH = ("（{}）", " ({})")
_SEPARATOR = r"\s*[、,;\n]\s*"
_COUNT = r"[0-9]+(?:\s*人)?(?:\s*[-~–—〜到至]\s*[0-9]+(?:\s*人)?|\s*(?:↑|\+|以上))?"
_VALUE = re.compile(rf"(?:(?P<unused>{'|'.join(UNUSED)}|unused)|(?P<count>{_COUNT}))(?=\s*[、,;\n]|\s*$)")


@dataclass(frozen=True)
class StageVoice:
    """一場演出裡的一個聲部

    Attributes:
        part_id: 分譜的編號
        name: 聲部名稱
        written: 樂譜要求的人數；沒填時是空的
        chosen: 這場另外設的；沒有設時為 None，Headcount(0) 是這場不用
        movement: 哪個樂章（「Ⅰ」，沒有編號時是名稱）；這首只有一處樂器表時為空字串
        number: 在樂器表的序號
        missing: 還沒有譜
    """
    part_id: str
    name: str
    written: Headcount
    chosen: Optional[Headcount] = None
    movement: str = ""
    number: int = 0
    missing: bool = False

    @property
    def now(self) -> Headcount:
        """這場幾個人"""
        return self.written if self.chosen is None else self.chosen

    @property
    def is_unused(self) -> bool:
        """這場不用這個聲部"""
        return self.chosen == Headcount(0)

    @property
    def is_changed(self) -> bool:
        """跟樂譜要求的不同"""
        return self.chosen is not None and self.chosen != self.written


def chosen_headcounts(rows: Iterable[ConcertHeadcount]) -> Dict[str, Dict[str, Headcount]]:
    """這場另外設的人數：演出紀錄的編號 → 分譜的編號 → 幾個人；人數空白的是回到沿用，不在裡面"""
    found: Dict[str, Dict[str, Headcount]] = {}
    for each in rows:
        if (count := part_headcount(each)) != Headcount():
            found.setdefault(each.performance_id, {})[each.part_id] = count
    return found


def stage_voices(
    voices: EditionVoices, edition_id: str, movement_id: str, chosen: Mapping[str, Headcount],
) -> Tuple[StageVoice, ...]:
    """一場演的一首（或一個樂章）有哪些聲部，依樂器表的順序

    整首演的看整首的樂器表；只有各樂章才有樂器表時，每個樂章的都在，依樂章的先後。

    Args:
        voices: 分譜
        edition_id: 哪個版本
        movement_id: 哪個樂章；整首為空字串
        chosen: 這場另外設的：分譜的編號 → 幾個人
    """
    places = [place for place in voices.places(edition_id) if place.named and (place.movement or not place.movement_id)]
    if movement_id or any(not place.movement_id for place in places):
        places = [place for place in places if place.movement_id == movement_id]
    return tuple(
        StageVoice(
            part.id, part.instrument_name.strip(), asked_headcount(part), chosen.get(part.id),
            (movement_numeral(place.movement.movement_number) or place.movement.name.strip()) if len(places) > 1 else "",
            number, not has_file(part),
        )
        for place in places for number, part in enumerate(place.named, start=1)
    )


def needed(stages: Iterable[Sequence[StageVoice]]) -> Headcount:
    """一首（或一項的每個樂章）這場總共要幾個人；不用的與沒填人數的不算

    同一批人演各樂章，所以每個聲部取各樂章最多的，再加起來；同一個樂章裡同名的是不同的人。

    Args:
        stages: 每個樂章的聲部；整首演、只有各樂章有樂器表的也一樣，看 StageVoice.movement
    """
    most: Dict[Tuple[str, int], Headcount] = {}
    for stage in stages:
        met = Counter()
        for voice in stage:
            met[(voice.movement, voice.name)] += 1
            key = voice.name, met[(voice.movement, voice.name)]
            most[key] = larger(most.get(key, Headcount()), voice.now)
    return sum_headcounts(most.values())


def typed_stage_headcount(text: str) -> Optional[Headcount]:
    """人在一格裡打的這場人數：「3」「6-8」「2↑」「8 人」，0 或「不用」是這場不用；空著是沿用樂譜的，為 None

    Raises:
        ValueError: 看不懂
    """
    words = unicodedata.normalize("NFKC", text).strip().casefold()
    if words in UNUSED:
        return Headcount(0)
    return Headcount.parse(words.replace("人", "")) if words else None


def headcounts_text(voices: Sequence[StageVoice], locale: str) -> str:
    """頁上寫的這場人數，只寫跟樂譜不同的；locale 是譜庫目錄的語言"""
    same_name: Dict[str, List[StageVoice]] = {}
    which = _which(voices)
    for voice in voices:
        same_name.setdefault(voice.name, []).append(voice)
    written = []
    for name, group in same_name.items():
        changed = [voice for voice in group if voice.is_changed]
        if len(changed) == len(group) and len({voice.now for voice in group}) == 1:
            changed = [StageVoice("", name, Headcount(), group[0].now)]
        written += (
            " ".join(words for words in (
                voice.movement, f"{name}{in_language(_WHICH, locale).format(which[voice.part_id])}" if voice.part_id in which else name,
                in_language(UNUSED, locale) if voice.is_unused else voice.now.text(),
            ) if words) for voice in changed
        )
    return in_language(_BETWEEN, locale).join(written)


def _which(voices: Sequence[StageVoice]) -> Dict[str, int]:
    """同一份樂器表裡同名的，各是第幾個；分譜的編號 → 第幾個，沒有同名的不在裡面"""
    same: Dict[Tuple[str, str], List[str]] = {}
    for voice in voices:
        same.setdefault((voice.movement, voice.name), []).append(voice.part_id)
    return {part_id: place for listed in same.values() if len(listed) > 1 for place, part_id in enumerate(listed, start=1)}


def read_headcounts(text: str, voices: Sequence[StageVoice]) -> Dict[str, Headcount]:
    """看懂頁上寫的這場人數

    Args:
        text: 頁上的字
        voices: 那一首的樂器表

    Returns:
        分譜的編號 → 這場幾個人；沒寫的與跟樂譜一樣的不在裡面

    Raises:
        ValueError: 有一處看不懂，或同一個聲部寫了兩次；整格都不收
    """
    names: Dict[str, List[str]] = {}
    which = _which(voices)
    for voice in voices:
        for name in (voice.name, *([f"{voice.name}({which[voice.part_id]})"] if voice.part_id in which else [])):
            names.setdefault(name, []).append(voice.part_id)
            if voice.movement:
                names.setdefault(f"{voice.movement} {name}", []).append(voice.part_id)
    known = sorted(((_pattern(name), tuple(ids)) for name, ids in names.items()), key=lambda pair: -len(pair[0].pattern))
    found = _read(unicodedata.normalize("NFKC", text).casefold().strip(), known)
    if found is None:
        raise ValueError(f"not headcounts: {text}")
    chosen: Dict[str, Headcount] = {}
    for part_ids, count in found:
        for part_id in part_ids:
            if part_id in chosen:
                raise ValueError(f"written twice: {text}")
            chosen[part_id] = count
    written = {voice.part_id: voice.written for voice in voices}
    return {part_id: count for part_id, count in chosen.items() if count != written[part_id]}


def _pattern(name: str) -> "re.Pattern[str]":
    """認這個名稱：不看大小寫、全形半形與中間的空白；名稱的最後是數字時，跟人數之間要有空白"""
    letters = [re.escape(letter) for letter in re.sub(r"\s", "", unicodedata.normalize("NFKC", name).casefold())]
    between = r"(?:\s+|\s*[:=]\s*)" if letters and letters[-1].isdigit() else r"\s*[:=]?\s*"
    return re.compile(r"\s*".join(letters) + between)


def _read(
    text: str, known: Sequence[Tuple["re.Pattern[str]", Tuple[str, ...]]],
) -> Optional[List[Tuple[Tuple[str, ...], Headcount]]]:
    """從頭認一個一個的聲部與人數；認不得時為 None。名稱從最長的試起，後面認不下去就換短一點的"""
    text = re.sub(rf"^(?:{_SEPARATOR})+|\s+$", "", text)
    if not text:
        return []
    for pattern, part_ids in known:
        name = pattern.match(text)
        value = _VALUE.match(text, name.end()) if name else None
        if value is None:
            continue
        try:
            count = Headcount(0) if value["unused"] else Headcount.parse(value["count"].replace("人", ""))
        except ValueError:
            continue
        rest = _read(text[value.end():], known)
        if rest is not None:
            return [(part_ids, count), *rest]
    return None
