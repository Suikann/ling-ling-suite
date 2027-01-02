# -*- coding: utf-8 -*-
"""
切譜的切法：一份合併譜在哪幾頁切開、每一份是哪個聲部、哪幾頁不要

只記切法，不碰檔案；改了交出另一份。頁碼從 0 起算，一份以它的第一頁認。聲部以編號認（分譜的編號），總譜是 SCORE_VOICE。

名稱照樂器表往下帶：從上一份的聲部接著往下找，跳過已經有的與標了這份裡沒有的，到底再從頭找；人指定過的不動。所以合併譜的
順序跟樂器表不同時，只要在轉折的地方改一次。整份的頁都不要的（例如封面）不佔名稱。

使用範例：
    cutting = Cutting.whole(31).toggled(2).toggled(4)       # 第 3 頁、第 5 頁起各是一份
    cutting = cutting.with_voice(4, "t14")                  # 第 5 頁起是高胡，後面接著它帶
    [(each.start, each.pages, each.voice) for each in cutting.segments(["t1", "t2", …])]
"""
from dataclasses import dataclass, field, replace
from typing import Any, Collection, Dict, FrozenSet, Mapping, Optional, Sequence, Tuple

# 切出來的這一份是總譜；樂器表上的聲部以分譜的編號認
SCORE_VOICE = "score"
CUTTING_KEYS = ("pages", "starts", "dropped", "chosen", "absent", "scored")


@dataclass(frozen=True)
class Segment:
    """切出來的一份

    Attributes:
        start: 第一頁
        pages: 留下的頁；每一頁都不要時是空的
        voice: 哪個聲部；不要的、還沒選的是空字串
        is_chosen: 人指定的，不要也是
    """
    start: int
    pages: Tuple[int, ...]
    voice: str
    is_chosen: bool

    @property
    def is_unwanted(self) -> bool:
        """這一份不要：人說不要，或每一頁都丟掉了"""
        return not self.voice and (self.is_chosen or not self.pages)


@dataclass(frozen=True)
class Cutting:
    """一份合併譜的切法

    Attributes:
        page_count: 合併譜有幾頁
        starts: 每一份的第一頁；第 0 頁一定在
        dropped: 不要的頁
        chosen: 人指定的：一份的第一頁 → 聲部；空字串是這一份不要。已經不在樂器表上的要重新選，不另外帶名稱上去
        absent: 這份合併譜裡沒有的聲部
        scored: absent 裡不是人標的：本來就有別處來的譜，先不帶到
    """
    page_count: int
    starts: FrozenSet[int] = frozenset({0})
    dropped: FrozenSet[int] = frozenset()
    chosen: Mapping[int, str] = field(default_factory=dict)
    absent: FrozenSet[str] = frozenset()
    scored: FrozenSet[str] = frozenset()

    @classmethod
    def whole(cls, page_count: int, scored: Collection[str] = ()) -> "Cutting":
        """還沒切的一整份

        Args:
            page_count: 有幾頁
            scored: 本來就有別處來的譜的聲部，先當成不在這份裡
        """
        return cls(page_count, absent=frozenset(scored), scored=frozenset(scored))

    def toggled(self, page: int) -> "Cutting":
        """從這一頁切開；已經切開的接回前一份，指定過的聲部也放掉"""
        if not page:
            return self
        return replace(self, starts=self.starts ^ {page}, chosen=_without(self.chosen, page))

    def with_dropped(self, page: int) -> "Cutting":
        """這一頁不要；已經不要的拿回來"""
        return replace(self, dropped=self.dropped ^ {page})

    def with_voice(self, start: int, voice: str) -> "Cutting":
        """指定一份是哪個聲部，後面的接著它帶；別份原本指定成它的放掉，重新帶

        Args:
            start: 哪一份
            voice: 哪個聲部；空字串是這一份不要
        """
        kept = {other: each for other, each in self.chosen.items() if other != start and (each != voice or not voice)}
        return replace(self, chosen={**kept, start: voice}, absent=self.absent - {voice}, scored=self.scored - {voice})

    def with_absent(self, voice: str) -> "Cutting":
        """人標成這份裡沒有這個聲部，不再帶到；已經標了的拿掉記號"""
        kept = {start: each for start, each in self.chosen.items() if each != voice}
        return replace(self, absent=self.absent ^ {voice}, scored=self.scored - {voice}, chosen=kept)

    def with_scored(self, voices: Collection[str]) -> "Cutting":
        """這幾個聲部有別處來的譜，也先當成不在這份裡；人指定過、標過的照舊"""
        new = set(voices) - set(self.chosen.values()) - self.absent
        return replace(self, absent=self.absent | new, scored=self.scored | new)

    def segments(self, voices: Sequence[str]) -> Tuple[Segment, ...]:
        """每一份是哪幾頁、哪個聲部

        Args:
            voices: 樂器表的聲部，依順序
        """
        gone = {start for start, voice in self.chosen.items() if voice not in ("", SCORE_VOICE, *voices)}
        used, last, found = set(self.chosen.values()) | self.absent, -1, []
        starts = sorted(self.starts)
        for start, end in zip(starts, (*starts[1:], self.page_count)):
            pages = tuple(page for page in range(start, end) if page not in self.dropped)
            if start in self.chosen:
                voice = "" if start in gone else self.chosen[start]
            else:
                below = (*voices[last + 1:], *voices[:last + 1]) if pages else ()
                voice = next((each for each in below if each not in used), "")
                used.add(voice)
            if voice in voices:
                last = voices.index(voice)
            found.append(Segment(start, pages, voice, start in self.chosen and start not in gone))
        return tuple(found)

    def nameless(self, voices: Sequence[str]) -> Optional[Segment]:
        """第一份還沒選聲部的；都選好了時為 None"""
        return next((each for each in self.segments(voices) if not each.voice and not each.is_unwanted), None)

    def kept(self, voices: Sequence[str]) -> Dict[str, Tuple[int, ...]]:
        """收下時每個聲部是哪幾頁；沒有頁的不在裡面"""
        return {each.voice: each.pages for each in self.segments(voices) if each.voice and each.pages}

    def pinned(self, voices: Sequence[str]) -> "Cutting":
        """每一份都當成人指定的：樂器表之後改了，打開來還是當時的名稱

        Args:
            voices: 當時的樂器表
        """
        return replace(self, chosen={
            **self.chosen, **{each.start: each.voice for each in self.segments(voices) if each.voice or each.is_chosen},
        })


    def handed_over(self, voices: Sequence[str], others: Mapping[str, str]) -> "Cutting":
        """譜移到別首之後在那首的切法：同樣的頁，聲部換成那首的；沒有移過去的那幾份不要

        Args:
            voices: 當時的樂器表
            others: 移過去的聲部 → 那首的聲部
        """
        chosen = {each.start: others.get(each.voice, "") for each in self.segments(voices)}
        return replace(self, chosen=chosen, absent=frozenset(), scored=frozenset())


def _without(chosen: Mapping[int, str], start: int) -> Dict[int, str]:
    """拿掉一份指定過的"""
    return {other: voice for other, voice in chosen.items() if other != start}


def packed_cutting(cutting: Cutting) -> Dict[str, Any]:
    """換成可以存成 JSON 的樣子"""
    return dict(zip(CUTTING_KEYS, (
        cutting.page_count, sorted(cutting.starts), sorted(cutting.dropped),
        {str(start): voice for start, voice in cutting.chosen.items()}, sorted(cutting.absent), sorted(cutting.scored),
    )))


def unpacked_cutting(data: Any) -> Cutting:
    """packed_cutting 的反方向；之前存的沒有 scored，都當成人標的

    Raises:
        ValueError: 內容壞了
    """
    try:
        page_count, starts, dropped, chosen, absent, scored = (
            data.get(key, ()) if key == "scored" else data[key] for key in CUTTING_KEYS
        )
        cutting = Cutting(
            page_count, frozenset(starts), frozenset(dropped), {int(start): voice for start, voice in chosen.items()},
            frozenset(absent), frozenset(scored),
        )
        in_range = all(0 <= page < page_count for page in cutting.starts | cutting.dropped)
        is_text = all(isinstance(voice, str) for voice in (*cutting.chosen.values(), *cutting.absent, *cutting.scored))
        if in_range and is_text and 0 in cutting.starts and set(cutting.chosen) <= cutting.starts:
            return cutting
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise ValueError(f"unreadable cutting: {error}") from error
    raise ValueError("unreadable cutting")
