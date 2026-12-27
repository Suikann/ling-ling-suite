# -*- coding: utf-8 -*-
"""
聲部組對照：一種樂器歸哪個聲部組，全社團共用

聲部組跟著樂器走，不跟著聲部或曲目，「新笛 I、II」「揚琴（簡譜）」都照樂器算，樂器對照上寫的別的寫法也算：人把二胡換到低音，每一首的二胡都在低音。國樂團與西樂團各記一個（大提琴在國樂團是
低音，在西樂團是弦樂）。人選過的以樂器對照工作表為準；沒有的看舊的聲部組對照；都沒有才照內建的（core/score_order.py），
內建的也認不得的是空字串，畫面寫「未設定」，不亂猜。

使用範例：
    sections = SharedSections(tables)
    sections.section_of("二胡 II", OrchestraType.CHINESE)     # 拉弦
    put_section(edits, "二胡 II", OrchestraType.CHINESE, "低音")
"""
import hashlib
import re
from typing import Dict, List, Mapping, Sequence, Tuple

from core.catalog_constants import SHEET_INSTRUMENTS, SHEET_SECTIONS
from core.catalog_edits import SheetEdits
from core.catalog_models import Instrument
from core.catalog_rows import numbered_models, read_records
from core.constants import OrchestraType
from core.score_order import common_key, section_of
from core.voice_names import bare_instrument_key, bare_instrument_name

# 樂器對照工作表記這種樂團的聲部組的欄
_COLUMNS: Mapping[OrchestraType, str] = {
    OrchestraType.CHINESE: "section_chinese", OrchestraType.WESTERN: "section_western",
}
# 「譜上也會寫成」一格裡幾個寫法之間
_BETWEEN = re.compile("[、,，;；]")


class SharedSections:
    """某一刻的聲部組對照"""

    def __init__(self, tables: Mapping[str, Sequence[Sequence[str]]]):
        """
        Args:
            tables: 樂器對照與聲部組對照工作表的列（含標題列）
        """
        self._chosen: Dict[Tuple[str, str], str] = {}  # （樂團類型，哪種樂器）→ 人選的聲部組
        self._names: Dict[str, str] = {}               # 樂器對照上每一種寫法的比對鍵 → 那一列的第一種
        for _row, instrument in numbered_models(tables[SHEET_INSTRUMENTS], SHEET_INSTRUMENTS, Instrument):
            keys = _keys(instrument)
            for key in keys:
                self._names.setdefault(key, keys[0])
            for orchestra, column in _COLUMNS.items():
                self._choose(orchestra.value, instrument.name_zh or instrument.name_en, getattr(instrument, column))
        for record in read_records(tables[SHEET_SECTIONS], SHEET_SECTIONS):
            self._choose(record["orchestra_type"].strip(), record["instrument"], record["section"])

    def instrument_of(self, voice: str) -> str:
        """聲部是哪種樂器：同一種的交出一樣的（比對用，不是名稱）"""
        key = _key(voice)
        return self._names.get(key, key)

    def section_of(self, voice: str, orchestra: OrchestraType) -> str:
        """聲部在這種樂團屬於哪個聲部組（中文名稱）；人沒有選過、內建的也認不得的是空字串（未設定）"""
        return self._chosen.get((orchestra.value, self.instrument_of(voice))) or section_of(voice, orchestra)

    def _choose(self, orchestra: str, voice: str, section: str) -> None:
        """記下一種樂器選的聲部組；前面記過的為準"""
        if section.strip():
            self._chosen.setdefault((orchestra, self.instrument_of(voice)), section.strip())


def put_section(edits: SheetEdits, voice: str, orchestra: OrchestraType, section: str) -> None:
    """把聲部那種樂器換到一個聲部組，寫在樂器對照

    還沒有這種樂器時加一列，編號由樂器名稱算出來：兩台電腦都離線時各加一次，加的是同一列，不會變成兩種樂器。

    Args:
        edits: 這次改動
        voice: 聲部名稱
        orchestra: 哪一種樂團的
        section: 聲部組（中文名稱）
    """
    key, instruments = _key(voice), numbered_models(edits.tables[SHEET_INSTRUMENTS], SHEET_INSTRUMENTS, Instrument)
    known = [row for row, instrument in instruments if key in _keys(instrument)]
    for row in known:
        edits.set(SHEET_INSTRUMENTS, row, _COLUMNS[orchestra], section)
    if known:
        return
    row_id = hashlib.md5(f"instrument:{key}".encode("utf-8")).hexdigest()[:16]
    if any(instrument.id == row_id for _row, instrument in instruments):  # 那一列後來改成別種樂器了
        row_id = edits.new_id(SHEET_INSTRUMENTS)
    orders = [int(instrument.sort_order) for _row, instrument in instruments if instrument.sort_order.strip().isdigit()]
    name = bare_instrument_name(voice)
    edits.add(SHEET_INSTRUMENTS, {
        "id": row_id, "name_en" if name.isascii() else "name_zh": name, _COLUMNS[orchestra]: section,
        "sort_order": str(max(orders, default=0) + 1),
    })


def _key(voice: str) -> str:
    """聲部是哪種樂器的比對鍵；內建的認得是同一種的另一個名稱也算"""
    return common_key(bare_instrument_key(voice))


def _keys(instrument: Instrument) -> List[str]:
    """樂器對照的一列認得的每一種寫法的比對鍵；至少有一個"""
    names = (instrument.name_zh, instrument.name_en, *_BETWEEN.split(instrument.aliases))
    return [_key(name) for name in names if name.strip()] or [""]
