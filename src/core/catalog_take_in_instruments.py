# -*- coding: utf-8 -*-
"""
收進樂器：人在「樂器」那一頁改的全名、英文、譜上的寫法與聲部組，與新增的樂器

規則跟設定頁改的是同一套（core/instrument_edits.py），所以全部的曲目一起換。這一頁列的比樂器對照工作表多：譜庫用到、還沒有改過的
也列出來，改了才加一列。已經是別種樂器的寫法、不認得的聲部組不收，留在頁上，列在看不懂的裡面；空著的照內建的，頁上會補回來。

使用範例：
    take_instruments(turn)                                   # core/catalog_take_in.py 的 _TAKERS
"""
from typing import Callable, Dict, Tuple

from core.catalog_pages import SECTION_KEYS, CatalogContent, LinkedText
from core.catalog_take_in_report import AddedKind
from core.catalog_take_in_turn import EditedCell, NewRow, Turn, required_text
from core.constants import OTHER_SECTION, OrchestraType
from core.instrument_edits import BadName, InstrumentField, NoInstrument, add_instrument, check_ways, choose_section, set_words
from core.locale import t
from core.score_order import section_names
from core.sections import section_from

# 名稱的欄 → 改哪一欄
_WORDS = {"name": InstrumentField.NAME, "english": InstrumentField.ENGLISH, "aliases": InstrumentField.ALIASES}
_ORDER = (*_WORDS, *SECTION_KEYS)


def take_instruments(turn: Turn) -> None:
    """收進樂器：既有的列、新增的列，少了的列等人選"""
    readers = {"name": required_text, **{key: _section_reader(turn, orchestra) for key, orchestra in SECTION_KEYS.items()}}
    groups = turn.agreed(turn.edited(readers), lambda edit: edit.row.id)
    taken = [
        groups[place] for place in sorted(groups, key=lambda place: _ORDER.index(place[1])) if _write(turn, groups[place][0])
    ]
    registered = [found for row in turn.added(readers, ("name",)) if (found := _register(turn, row))]
    turn.ask_about_missing()
    after = CatalogContent(turn.edits.tables, turn.edits.locale)
    for group in taken:
        turn.accept(group, after, {})
    for row, instrument_id, ignored in registered:
        turn.accept_added(row, instrument_id, AddedKind.INSTRUMENT, after, _ORDER[1:], ignored=ignored)


def _section_reader(turn: Turn, orchestra: OrchestraType) -> Callable[[LinkedText], str]:
    """讀一格聲部組：那種樂團的、「其他」，與社團已經在用的；兩種語言的寫法都認，空白是照內建的"""
    here = {entry.section(orchestra) for entry in turn.content.book.listed(())}
    known = {*section_names(orchestra), OTHER_SECTION, *here, ""}

    def read(cell: LinkedText) -> str:
        """交出存的寫法；不認得時丟出 ValueError"""
        section = section_from(cell.text.strip())
        if section not in known:
            raise ValueError(section)
        return section
    return read


def _change(turn: Turn, instrument_id: str, key: str, value: str) -> None:
    """改一種樂器的一欄；「譜上也會寫成」裡有一個不能用就整格不收，打的字才留在頁上

    Raises:
        BadName: 這個名稱不能用
        NoInstrument: 譜庫裡已經沒有這種樂器
    """
    if key in SECTION_KEYS:
        choose_section(turn.edits, instrument_id, SECTION_KEYS[key], value)
    elif key == "aliases":
        check_ways(turn.edits, instrument_id, value)
        set_words(turn.edits, instrument_id, _WORDS[key], value)
    else:
        set_words(turn.edits, instrument_id, _WORDS[key], value)
    turn.edits.show_changes()


def _write(turn: Turn, edit: EditedCell) -> bool:
    """既有的一列改了一格；不能用的列在看不懂的裡面，交出 False"""
    try:
        _change(turn, edit.row.id, edit.column.key, str(edit.value))
    except (BadName, NoInstrument) as error:
        record = turn.record_of(edit.shown.id)
        turn.unreadable(
            turn.spot(edit.row, edit.shown.id, edit.column), edit.shown.cells[edit.column.key],
            edit.row.cells[edit.column.key].displayed, edit.column,
            new=record is None or edit.column.key not in record.marked,
            hint=_why(error) if isinstance(error, BadName) else t("instruments.gone", instrument=edit.row.cells["name"].text),
        )
        return False
    return True


def _register(turn: Turn, row: NewRow) -> Tuple[NewRow, str, Dict[str, str]]:
    """登記人新增的一列：（那一列，樂器的編號，沒收的欄 → 原因）；全名不能用時整列不收，是空的"""
    name, ignored = str(row.values["name"]), {}
    try:
        instrument_id = add_instrument(turn.edits, name)
    except BadName as error:
        column = turn.page.column("name")
        turn.unreadable(turn.added_spot(row.shown, column), row.shown.cells["name"], "", column, new=False, hint=_why(error))
        return ()
    for key in _ORDER[1:]:
        value = str(row.values.get(key, ""))
        if value:
            try:
                _change(turn, instrument_id, key, value)
            except BadName as error:
                ignored[key] = _why(error)
    return row, instrument_id, ignored


def _why(error: BadName) -> str:
    """名稱為什麼不能用"""
    return t(f"instruments.problem.{error.problem.value}", words=error.words, owner=error.owner)
