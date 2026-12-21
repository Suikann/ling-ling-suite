# -*- coding: utf-8 -*-
"""
一首曲目的時長是多少

時長屬於曲目，各版本共用（ADR 0006）：整首一個、每個樂章也各一個。全程式只有這裡決定：連到譜庫的群組、
譜庫視窗的曲目清單與曲目資訊都經 PieceDurations。整首依序取：

1. 時長工作表裡整首的值
2. 每個樂章都填了時的加總；還有樂章沒填就不加總
3. 曲目工作表原本的分鐘數。那一欄只讀不寫；整首的時長在泠靈清空過（有曲目編號的空白列）之後不再看它

時長工作表的一列以曲目編號認曲目，沒有曲目編號的（舊版泠靈寫的）以版本找到曲目；樂章的列以樂章編號認。
同一首（或同一個樂章）有幾列時取使用中的版本那一列的值，它沒填時取第一列有填的。

使用範例：
    from core.catalog_durations import PieceDurations
    durations = PieceDurations(numbered_rows, pieces, editions, movements)
    durations.whole("p1")                       # 整首（曲目清單、曲目資訊）
    durations.at("e1", "m1")                    # 群組連到的一處
    for row, line in durations.rows(durations.key("p1")): ...   # 要改的列
"""
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from core.catalog_models import Duration, Edition, Movement, Piece, active_edition
from core.models import parse_duration

# 認一個時長的鍵：（曲目，空字串）是整首，（空字串，樂章）是一個樂章
DurationKey = Tuple[str, str]


def _seconds(value: str) -> Optional[int]:
    """秒數欄的值；空白、0 或不是正整數時為 None"""
    value = value.strip()
    return int(value) or None if value.isdecimal() else None


def _legacy_seconds(minutes: str) -> Optional[int]:
    """曲目工作表的分鐘數換成秒；空白或看不懂時為 None"""
    try:
        return parse_duration(minutes)
    except ValueError:
        return None


class PieceDurations:
    """讀到的各工作表裡，每首曲目與每個樂章的時長，連同它們在時長工作表的列"""

    def __init__(
        self, rows: Sequence[Tuple[int, Duration]], pieces: Iterable[Piece], editions: Sequence[Edition],
        movements: Iterable[Movement],
    ):
        """
        Args:
            rows: 時長工作表的列號與列；還沒有這張工作表時為空
            pieces: 曲目
            editions: 版本
            movements: 樂章
        """
        self._pieces = {piece.id: piece for piece in pieces}
        self._piece_of = {edition.id: edition.piece_id for edition in editions}
        self._movements: Dict[str, List[str]] = {}
        for movement in movements:
            self._movements.setdefault(movement.piece_id, []).append(movement.id)
        editions_of: Dict[str, List[Edition]] = {}
        for edition in editions:
            editions_of.setdefault(edition.piece_id, []).append(edition)
        active = {
            edition.id for piece in self._pieces.values()
            for edition in [active_edition(piece, editions_of.get(piece.id, []))] if edition is not None
        }
        self._rows: Dict[DurationKey, List[Tuple[int, Duration]]] = {}
        # 使用中的版本的列排在前面，其餘依工作表的順序
        for row, line in sorted(rows, key=lambda pair: pair[1].edition_id not in active):
            self._rows.setdefault(self._key(line.piece_id, line.edition_id, line.movement_id), []).append((row, line))
        self._stored: Dict[DurationKey, Optional[int]] = {
            key: next((seconds for _, line in lines if (seconds := _seconds(line.seconds))), None)
            for key, lines in self._rows.items()
        }
        self._cleared = {
            key for key, lines in self._rows.items()
            if self._stored[key] is None and any(line.piece_id for _, line in lines)
        }

    def key(self, piece_id: str, movement_id: str = "") -> DurationKey:
        """一首曲目的整首（movement_id 為空字串）或其中一個樂章的鍵"""
        return ("", movement_id) if movement_id else (piece_id, "")

    def key_at(self, edition_id: str, movement_id: str) -> DurationKey:
        """群組連到的一處的鍵：同一首的各版本是同一個"""
        return self._key("", edition_id, movement_id)

    def piece_id(self, edition_id: str) -> str:
        """版本所屬的曲目；版本不在譜庫時為空字串"""
        return self._piece_of.get(edition_id, "")

    def rows(self, key: DurationKey) -> List[Tuple[int, Duration]]:
        """時長工作表裡記著這個時長的列號與列；沒有時為空清單"""
        return self._rows.get(key, [])

    def whole(self, piece_id: str) -> Optional[int]:
        """整首的時長（秒），依模組說明的順序；沒有時為 None"""
        return self._whole((piece_id, ""))

    def at(self, edition_id: str, movement_id: str) -> Optional[int]:
        """群組連到的一處（版本的整首或一個樂章）的時長（秒）；沒有時為 None"""
        return self._value(self.key_at(edition_id, movement_id))

    def record(self, key: DurationKey, seconds: Optional[int]) -> None:
        """記下剛寫進譜庫的時長（None 為清空），之後照新的值回答"""
        self._stored[key] = seconds or None
        self._cleared.add(key)

    def places(self) -> Dict[Tuple[str, str], Optional[int]]:
        """每個版本的整首與它的曲目的每個樂章：（版本，樂章；整首為空字串）→ 時長"""
        return {
            (edition_id, movement_id): self.at(edition_id, movement_id)
            for edition_id, piece_id in self._piece_of.items() for movement_id in ["", *self._movements.get(piece_id, [])]
        }

    def _key(self, piece_id: str, edition_id: str, movement_id: str) -> DurationKey:
        """一列或一處的鍵；找不到曲目的版本以版本編號認，才不會跟別的混在一起"""
        return self.key(piece_id or self.piece_id(edition_id) or edition_id, movement_id)

    def _value(self, key: DurationKey) -> Optional[int]:
        """一個鍵的時長：樂章只看自己的值，整首照順序"""
        return self._stored.get(key) if key[1] else self._whole(key)

    def _whole(self, key: DurationKey) -> Optional[int]:
        """整首：自己的值，其次每個樂章都填了的加總，再其次曲目工作表的分鐘數"""
        if self._stored.get(key):
            return self._stored[key]
        movements = [self._stored.get(("", movement_id)) for movement_id in self._movements.get(key[0], [])]
        if movements and all(movements):
            return sum(movements)
        piece = self._pieces.get(key[0])
        return _legacy_seconds(piece.duration_minutes) if piece and key not in self._cleared else None
