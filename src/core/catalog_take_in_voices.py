# -*- coding: utf-8 -*-
"""
收進編制與分譜：既有的列的聲部名稱、人數、分譜與備註，與新增的列登記成聲部或總譜

既有的列是哪首、哪個版本、哪個樂章不在這裡改。樂器表的順序不從列的位置讀，新的聲部接在那一處的最後。編制的改動另寫編制寫入
紀錄。同一處不能有兩個同一聲部（core/voice_names.py），全部改好之後才比，兩個聲部可以互換名稱。

使用範例：
    from core.catalog_take_in_voices import take_voices
    take_voices(turn)
"""
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from core.catalog_constants import CATALOG_TRUE, SHEET_EDITIONS, SHEET_PARTS
from core.catalog_decisions import Choice, ChoiceField, Typed, UndecidedChange, UndecidedKind
from core.catalog_display import movement_text, movements_named, says_whole, text_key
from core.catalog_models import DriveFile, Edition, Part, sort_order_key
from core.catalog_numbering import is_numbered
from core.catalog_pages import CatalogContent, LinkedText, PageColumn, PageRow, is_score_row, score_row_id
from core.catalog_register import add_editions, add_score, file_cells, register_file
from core.catalog_rows import numbered_models, read_models
from core.catalog_sync import SyncField, SyncItem, spreadsheet_record, spreadsheet_voice_records
from core.catalog_take_in_report import AddedKind
from core.catalog_take_in_titles import Titles
from core.catalog_take_in_turn import EditedCell, Groups, NewRow, Turn, drive_link, pick_one, relink, required_text, revert
from core.catalog_voices import headcount_cells, next_sort_order, part_headcount, parts_at, score_part, voice_parts
from core.constants import LOCALE_EN, LOCALE_ZH_TW
from core.locale import Phrase, phrase, t, t_in
from core.models import Headcount
from core.voice_names import same_voice

# 說明一列是哪一筆的欄：在這一頁改不了，改了哪一列是哪一筆就變了
_PLACE_KEYS = ("piece", "label", "movement")
# 總譜沒有的欄
_VOICE_ONLY = ("voice", "headcount")
# 欄的鍵 → 怎麼讀
_VOICE_READERS: Dict[str, Callable[[LinkedText], object]] = {
    "piece": required_text, "voice": required_text, "headcount": lambda cell: Headcount.parse(cell.text), "file": drive_link,
}


class _VoicePlaces:
    """分譜工作表裡的每一處（版本，樂章；整首為空字串）：頁上的每一列是哪一處、哪一筆"""

    def __init__(self, turn: Turn):
        """
        Args:
            turn: 這次收進，既有的格子還沒改
        """
        self._parts = numbered_models(turn.edits.tables[SHEET_PARTS], SHEET_PARTS, Part)
        self._rows = {part.id: (row, part) for row, part in self._parts}
        # 頁上一列的編號 → 哪一處；總譜的編號是版本與樂章組成的
        self.place_of: Dict[str, Tuple[str, str]] = {}
        for editions in turn.content.editions_of.values():
            for edition in editions:
                for place in turn.content.voices.places(edition.id):
                    where = edition.id, place.movement_id
                    self.place_of[score_row_id(*where)] = where
                    self.place_of.update({part.id: where for part in place.voices})

    def parts(self, place: Tuple[str, str]) -> List[Tuple[int, Part]]:
        """一處的分譜列連同列號"""
        return parts_at(self._parts, *place)

    def part(self, row_id: str) -> Optional[Tuple[int, Part]]:
        """頁上一列的分譜列連同列號；還沒登記的總譜為 None"""
        if is_score_row(row_id):
            return score_part(self.parts(self.place_of[row_id]))
        return self._rows[row_id]


def take_voices(turn: Turn) -> None:
    """收進編制與分譜：既有的列只收聲部的名稱、人數、分譜與備註，樂器表的順序不從列的位置讀；都改好之後才看新增的列。
    聲部名稱換成全名才存（core/instrument_book.py），兩種語言的寫法都認；換的時候要看同一處別的聲部，所以讀進來的先照人打的"""
    places = _VoicePlaces(turn)

    def locked(row: PageRow, column: PageColumn) -> str:
        """不能在這裡改的原因：哪首、哪個版本、哪個樂章要在泠靈裡改；總譜沒有名稱與人數"""
        if column.key in _PLACE_KEYS:
            return t("take_in.elsewhere")
        return t("take_in.score_only") if is_score_row(row.id) and column.key in _VOICE_ONLY else ""
    readers = {**_VOICE_READERS, "voice": required_text}
    groups = turn.agreed(turn.edited(readers, locked), lambda edit: edit.row.id)
    _check_voice_names(turn, places, groups)
    _check_files(turn, groups)
    _write_voices(turn, places, groups)
    turn.edits.show_changes()
    registered = _register_voices(turn, places, turn.added(readers, (*_PLACE_KEYS, "voice")))
    turn.ask_about_missing()
    after = CatalogContent(turn.edits.tables, turn.edits.locale)
    for group in groups.values():
        turn.accept(group, after, {})
    for new in registered:
        _accept_voice(turn, new, after)


def _check_voice_names(turn: Turn, places: _VoicePlaces, groups: Groups) -> None:
    """改名之後同一處不能有兩個同一聲部，也不能叫總譜；不合的從 groups 拿掉。全部改好之後才比，兩個聲部可以互換名稱"""
    names: Dict[Tuple[str, str], Dict[str, str]] = {}
    book = turn.content.book
    for row_id, place in places.place_of.items():
        if not is_score_row(row_id):
            names.setdefault(place, {})[row_id] = places.part(row_id)[1].instrument_name
    for here in names.values():
        changed = {row_id: str(groups[(row_id, "voice")][0].value) for row_id in here if (row_id, "voice") in groups}
        while True:
            after = {**here, **changed}
            wrong = {}
            for row_id, name in changed.items():
                there = next((
                    other for other_id, other in after.items() if other_id != row_id and same_voice(book.full(other), book.full(name))
                ), "")
                if there or _names_score(name):
                    wrong[row_id] = there or name
            if not wrong:
                break
            for row_id, there in wrong.items():
                del changed[row_id]
                shown = book.writer(here.values())(there)  # 跟頁上寫的一樣
                _ask_about_voice_name(turn, groups.pop((row_id, "voice"))[0], shown)


def _names_score(name: str) -> bool:
    """聲部欄寫的是不是總譜（兩種欄位語言的寫法都認）"""
    return text_key(name) in {text_key(t_in(locale, "catalog_page.missing.score")) for locale in (LOCALE_ZH_TW, LOCALE_EN)}


def _ask_about_voice_name(turn: Turn, typed: EditedCell, there: str) -> None:
    """既有的聲部改成那一處已經有的，等人選：改回原本的名稱，或改寫；there 是已經有的那個"""
    def describe(content: CatalogContent) -> UndecidedChange:
        """寫出原本的名稱"""
        now = turn.now(content, typed.row)
        return UndecidedChange(
            turn.spot(now, now.id, typed.column, content), UndecidedKind.VOICE, phrase("decide.why.voice_there", name=there),
            (
                revert([Typed(now.id, "voice", now.cells["voice"])]),
                _rename_voice(now.id),
            ),
            basis=(typed.shown.cells["voice"].displayed,),
        )
    turn.undecide(describe)


def _rename_voice(row_id: str) -> Choice:
    """改寫聲部名稱"""
    return Choice(
        phrase("decide.rewrite_voice"), (Typed(row_id, "voice", field="voice"),),
        (ChoiceField("voice", phrase("decide.field.voice"), phrase("decide.hint.voice")),),
    )


def _check_files(turn: Turn, groups: Groups) -> None:
    """貼上的分譜連結要是讀得到的 PDF；不合的從 groups 拿掉。同一份檔可以登記給好幾個聲部"""
    for (row_id, key), group in list(groups.items()):
        if key == "file" and group[0].value and turn.pdf(str(group[0].value)) is None:
            turn.ask_about_link(
                groups.pop((row_id, key))[0], UndecidedKind.FILE, lambda content: phrase("decide.why.file_unreadable"),
                "decide.keep_file", "decide.hint.file_link",
            )


def _write_voices(turn: Turn, places: _VoicePlaces, groups: Groups) -> None:
    """分譜工作表：既有的列改過的格子，與編制寫入紀錄"""
    changes: Dict[str, Dict[str, object]] = {}
    for (row_id, key), group in groups.items():
        if key not in _PLACE_KEYS:
            changes.setdefault(row_id, {})[key] = group[0].value
    beside: Dict[Tuple[str, str], List[str]] = {}  # 一處 → 改好之後的每一個聲部，照人打的
    for row_id, place in places.place_of.items():
        if not is_score_row(row_id):
            beside.setdefault(place, []).append(str(changes.get(row_id, {}).get("voice", places.part(row_id)[1].instrument_name)))
    for row_id, values in changes.items():
        place, target = places.place_of[row_id], places.part(row_id)
        file_id = str(values.get("file", ""))
        file = turn.pdf(file_id) if file_id else None
        if target is None:
            add_score(turn.edits, *place, notes=str(values.get("notes", "")), **file_cells(file))
            continue
        row, part = target
        if "file" in values:
            register_file(turn.edits, target, file)
        if "notes" in values and values["notes"] != part.notes:
            turn.edits.set(SHEET_PARTS, row, "notes", str(values["notes"]))
        if is_score_row(row_id):
            continue
        name = turn.content.book.full(str(values["voice"]), beside[place]) if "voice" in values else part.instrument_name
        if name not in (part.instrument_name, turn.content.book.full(part.instrument_name, beside[place])):
            turn.edits.set(SHEET_PARTS, row, "instrument_name", name)
            turn.log(spreadsheet_voice_records(*place, part.instrument_name, name))
        old, new = part_headcount(part), values.get("headcount", part_headcount(part))
        if new != old:
            for column, value in headcount_cells(new).items():
                if getattr(part, column).strip() != value:
                    turn.edits.set(SHEET_PARTS, row, column, value)
            turn.log([spreadsheet_record(*place, SyncItem(SyncField.HEADCOUNT, name, old, new))])


@dataclass
class _NewVoice:
    """登記成一個聲部（或還沒有聲部的一處的總譜）的一列

    Attributes:
        row: 人新增的那一列
        id: 登記好之後那一列的編號
        kind: 聲部或總譜
        file: 登記的檔；沒有時為 None
    """
    row: NewRow
    id: str
    kind: AddedKind
    file: Optional[DriveFile]


def _register_voices(turn: Turn, places: _VoicePlaces, rows: Sequence[NewRow]) -> List[_NewVoice]:
    """把人新增的列登記成聲部，接在那一處樂器表的最後；曲名、版本、樂章對不到，已有同一聲部或檔案用不了的整列不收

    聲部欄寫總譜的是總譜；曲目還沒有版本時新增它的第一個版本並設成使用中，跟曲目總覽填了版本的欄時相同。

    Returns:
        登記了的列；聲部、版本與編制寫入紀錄都放進這次寫入
    """
    content, titles, book = turn.content, Titles(turn), turn.content.book
    # 手動加、還沒有編號的版本或樂章也是可能的對象：打開譜庫時補好編號才看這首的列
    editions = read_models(turn.edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition)
    waiting = {record.piece_id for record in (*editions, *content.movements) if not is_numbered(record.id)}
    parts = numbered_models(turn.edits.tables[SHEET_PARTS], SHEET_PARTS, Part)
    here_of: Dict[Tuple[str, str], List[Tuple[int, Part]]] = {}
    listed = set(places.place_of.values())
    first_editions: List[Dict[str, str]] = []
    registered: List[_NewVoice] = []
    for row in rows:
        piece_id = titles.piece(row.shown, str(row.values["piece"]))
        if piece_id is None or piece_id in waiting:
            continue
        label, first = str(row.values["label"]), not titles.editions_of(piece_id)
        edition = Edition(turn.edits.new_id(SHEET_EDITIONS), piece_id, edition_label=label) if first else next(
            (known for edition_id in [titles.edition(row.shown, piece_id, label, needed=True)]
             for known in titles.editions_of(piece_id) if known.id == edition_id), None,
        )
        movement_id = _movement_of(turn, row, edition) if edition is not None else None
        if edition is None or movement_id is None:
            continue
        place = edition.id, movement_id
        here = here_of.setdefault(place, parts_at(parts, *place))
        beside = [part.instrument_name for _, part in voice_parts(here)]
        together = [str(each.values["voice"]) for each in rows if all(each.values[key] == row.values[key] for key in _PLACE_KEYS)]
        name = book.full(str(row.values["voice"]), [*beside, *together])
        is_score = _names_score(name)
        there = name if is_score and (place in listed or score_part(here)) else next(
            (each for each in beside if same_voice(book.full(each), book.full(name))), "",
        )
        if there:
            shown = book.writer(beside)(there)
            _ask_about_new_voice(turn, row, UndecidedKind.VOICE, "voice", phrase("decide.why.voice_there", name=shown),
                                 [_rename_voice(row.shown.id)])
            continue
        file_id = turn.typed_link(row, "file")
        file = turn.pdf(file_id) if file_id else None
        if file_id and file is None:
            _ask_about_new_voice(turn, row, UndecidedKind.FILE, "file", phrase("decide.why.file_unreadable"), [
                Choice(phrase("decide.skip_file"), (Typed(row.shown.id, "file"),)),
                relink(row.shown.id, "file", "decide.hint.file_link"),
            ])
            continue
        if first:
            titles.add_edition(edition)
            first_editions.append({"id": edition.id, "piece_id": piece_id, "edition_label": edition.edition_label})
        part = Part(
            id=turn.edits.new_id(SHEET_PARTS), edition_id=edition.id, movement_id=movement_id,
            instrument_name="" if is_score else name, sort_order="" if is_score else next_sort_order(here),
            notes=str(row.values["notes"]), is_score=CATALOG_TRUE if is_score else "", **file_cells(file),
        )
        here.append((0, part))
        _add_part(turn, part, Headcount() if is_score else row.values.get("headcount", Headcount()))
        registered.append(_NewVoice(
            row, score_row_id(*place) if is_score else part.id, AddedKind.SCORE if is_score else AddedKind.VOICE, file,
        ))
    add_editions(turn.edits, first_editions)
    turn.edits.show_changes()
    return registered


def _add_part(turn: Turn, part: Part, headcount: Headcount) -> None:
    """分譜工作表新增一列，連同編制寫入紀錄"""
    place = part.edition_id, part.movement_id
    file = {"drive_file_id": part.drive_file_id, "file_name": part.file_name, "md5": part.md5, "notes": part.notes}
    if part.is_score:
        add_score(turn.edits, *place, id=part.id, **file)
        return
    turn.edits.add(SHEET_PARTS, {
        "id": part.id, "edition_id": part.edition_id, "movement_id": part.movement_id, "instrument_name": part.instrument_name,
        "sort_order": part.sort_order, **file, **headcount_cells(headcount),
    })
    turn.log(spreadsheet_voice_records(*place, "", part.instrument_name))
    if headcount != Headcount():
        turn.log([spreadsheet_record(*place, SyncItem(SyncField.HEADCOUNT, part.instrument_name, Headcount(), headcount))])


def _ask_about_new_voice(
    turn: Turn, row: NewRow, kind: UndecidedKind, key: str, reason: Phrase, choices: Sequence[Choice],
) -> None:
    """新增的一列登記不了，等人選：choices，或不要這一列；key 是哪一欄"""
    turn.undecide(lambda content: turn.unplaced(row.shown, None, content, kind, key, reason, choices))


def _movement_of(turn: Turn, row: NewRow, edition: Edition) -> Optional[str]:
    """新增的一列寫的是哪個樂章（編號；整首為空字串）；對不到或對到兩個以上時為 None，等人選

    寫頁上的寫法、樂章名稱或編號都認，編號寫成 4、IV、四也一樣。留空是整首，版本的編制只登記在各樂章時除外：不知道是漏寫還是整首，加進整首會讓
    編制只剩這一個聲部；真的是整首時寫「整首」。
    """
    typed, content = str(row.values["movement"]), turn.content
    key, locale = text_key(typed), content.locale
    movements = sorted(
        (movement for movement in content.movements if movement.piece_id == edition.piece_id),
        key=lambda movement: sort_order_key(movement.sort_order),
    )
    voiced = {
        place.movement_id for place in content.voices.places(edition.id)
        if place.voices and (place.movement or not place.movement_id)
    }
    if says_whole(typed):
        return ""
    if not key and ("" in voiced or not voiced):
        return ""
    found = movements_named(typed, movements)
    if len(found) == 1:
        return found[0]
    reason = phrase("decide.why.movement_unsaid") if not key else (
        phrase("decide.why.movement_many", count=len(found), name=typed) if found else
        phrase("decide.why.movement_unknown", name=typed)
    )
    names = [t_in(locale, "catalog.link.whole"), *(movement_text(movement) for movement in movements)]
    keys = [text_key(name) for name in names]
    _ask_about_new_voice(turn, row, UndecidedKind.MOVEMENT, "movement", reason, pick_one(
        row.shown.id, "movement", phrase("decide.this_movement"), phrase("decide.field.movement"),
        tuple(name for name, each in zip(names, keys) if keys.count(each) == 1),
    ))
    return None


def _accept_voice(turn: Turn, new: _NewVoice, after: CatalogContent) -> None:
    """新增的一列登記好了：分譜寫檔名；總譜沒有人數，填了的當成看不懂"""
    typed = new.row.shown.cells["headcount"] != LinkedText()
    turn.accept_added(
        new.row, new.id, new.kind, after, ("headcount", "file", "notes"), texts={"file": new.file.name} if new.file else {},
        ignored={"headcount": t("take_in.score_only")} if new.kind is AddedKind.SCORE and typed else {},
    )
