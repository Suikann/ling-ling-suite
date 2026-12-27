# -*- coding: utf-8 -*-
"""
收進曲目總覽：曲目與版本的欄，與新增的列登記成曲目或版本

曲目的欄改了其中一列就整首都改，版本的欄只改那個版本。跟泠靈裡編輯走同一套檢查：分不分得出來（indistinct_piece）、
版本的名稱（edition_names）與資料夾。收不收得進看的是全部的改動放在一起之後的樣子，依譜庫的順序，兩首可以互換名稱。
新增的列在既有的格子都改好之後才看：跟既有的（或同一次前面的列）是同一首的是新版本，其餘是新曲目；整列收或整列不收。

使用範例：
    from core.catalog_take_in_overview import take_overview
    take_overview(turn)
"""
from dataclasses import dataclass, field, replace
from typing import Dict, Hashable, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_PIECES
from core.catalog_decisions import (
    Choice, ChoiceField, Comparison, Dropped, Step, Typed, UndecidedChange, UndecidedKind,
)
from core.catalog_display import (
    NEW_EDITION, composer_name, composer_named, edition_folder_name, edition_names, indistinct_piece, piece_folder_name,
    text_key,
)
from core.catalog_durations import PieceDurations, write_duration
from core.catalog_edits import SheetEdits
from core.catalog_folder_todo import FolderRename, NewFolder
from core.catalog_headers import in_language
from core.catalog_models import Composer, Edition, Piece, active_edition
from core.catalog_numbering import is_numbered
from core.catalog_page_compare import ShownRow, cell_identity, editable_columns
from core.catalog_pages import CatalogContent, LinkedText, PageColumn, PageRow
from core.catalog_register import add_editions
from core.catalog_rows import numbered_models, read_models
from core.catalog_sync import SyncField, SyncItem, spreadsheet_record
from core.catalog_take_in_report import AddedKind, TakenNote
from core.catalog_take_in_turn import EditedCell, Groups, NewRow, Turn, drive_link, relink, required_text, revert, yes_or_no
from core.locale import Phrase, phrase
from core.models import parse_duration
from core.piece_info import typed_year

# 欄的鍵 → 曲目工作表的欄；作曲家與時長不在曲目工作表裡，另外處理
_PIECE_FIELDS = {
    "title": "title", "composer": "composer_id", "arranger": "arranger", "distinction": "distinction", "genre": "genre",
    "level": "difficulty_level", "notes": "notes", "form": "form",
}
# 分不分得出來看的欄，改了曲目資料夾的名稱也跟著變
_IDENTITY = ("title", "composer", "arranger", "distinction")
# 欄的鍵 → 版本工作表的欄
_EDITION_FIELDS = {
    "label": "edition_label", "folder": "drive_folder_id", "edition_notes": "notes", "publisher": "publisher", "year": "year",
    "not_for_loan": "not_for_loan",
}
# 版本資料夾的名稱照這兩欄取：版本名稱，沒有就出版社
_EDITION_NAMED_BY = ("label", "publisher")
# 新增的列裡，決定它是哪一首、哪個版本、用哪個資料夾的欄：看不懂時整列不收
_DECIDING = (*_IDENTITY, "label", "folder")
# 曲目其餘的欄：各版本的列都有，新增的版本填了不同的值時由人選
_SHARED = ("form", "genre", "level", "duration", "notes")
# 兩列並排比較時寫出來的欄
_COMPARED = ("title", "composer", "arranger", "distinction", "label", "level", "duration")
# 跟另一首分不出來時填的區別
_DISTINCTION_FIELD = ChoiceField("distinction", phrase("decide.field.distinction"), phrase("decide.hint.distinction"))


class _Composers:
    """收進時的作曲家：人填的名稱對到既有的，沒有的先抽好編號，曲目真的收進了才新增"""

    def __init__(self, edits: SheetEdits):
        """
        Args:
            edits: 這次寫入，作曲家工作表讀了全部的欄
        """
        self._edits = edits
        self.known = read_models(edits.tables.get(SHEET_COMPOSERS, []), SHEET_COMPOSERS, Composer)
        self._new: Dict[str, Composer] = {}
        self._added: Set[str] = set()

    def read(self, cell: LinkedText) -> str:
        """人填的名稱是哪一位（編號）；空白時為空字串"""
        name = cell.text.strip()
        if not name:
            return ""
        composer = composer_named(name, self.everyone)
        if composer is None:
            composer = Composer(id=self._edits.new_id(SHEET_COMPOSERS), name=name)
            self._new[composer.id] = composer
        return composer.id

    @property
    def everyone(self) -> List[Composer]:
        """既有的與這次新填的"""
        return [*self.known, *self._new.values()]

    def is_new(self, composer_id: str) -> bool:
        """是不是這次新填的"""
        return composer_id in self._new

    def add(self, composer_ids: Iterable[str]) -> None:
        """新增這幾位裡這次新填的，各一列；加過的不再加"""
        for composer_id in dict.fromkeys(composer_ids):
            if composer_id in self._new and composer_id not in self._added:
                self._added.add(composer_id)
                self._edits.add(SHEET_COMPOSERS, {"id": composer_id, "name": self._new[composer_id].name})


def take_overview(turn: Turn) -> None:
    """收進曲目總覽：曲目的欄改了其中一列就整首都改，版本的欄只改那個版本；既有的都改好之後才看新增的列"""
    composers = _Composers(turn.edits)
    readers = {
        "title": required_text, "composer": composers.read, "duration": lambda cell: parse_duration(cell.text), "folder": drive_link,
        "not_for_loan": yes_or_no, "year": lambda cell: typed_year(cell.text),
    }
    cells = turn.edited(readers)
    # 填的是手動加、還沒有編號的作曲家：打開譜庫時補好編號才收
    cells = [edit for edit in cells if edit.column.key != "composer" or is_numbered(str(edit.value))]
    groups = turn.agreed(cells, lambda edit: edit.row.id if edit.column.key in _EDITION_FIELDS else edit.row.piece_id)
    pieces = _changed_pieces(turn, groups, composers)
    _check_edition_names(turn, groups)
    _check_folders(turn, groups)
    composers.add(piece.composer_id for piece in pieces.values())
    _write_pieces(turn, groups)
    first_editions = _write_editions(turn, groups)
    _write_durations(turn, groups)
    turn.edits.show_changes()
    renames = _folder_renames(turn, pieces, composers, groups)
    turn.found.renames += renames
    renamed = {rename.target_id for rename in renames}
    registered = _register_rows(turn, turn.added(readers, _DECIDING), composers)
    # 還沒有版本的曲目自己的那一列，換成第一個版本的
    for new in registered:
        if not turn.content.editions_of.get(new.piece_id):
            first_editions.setdefault(new.piece_id, new.edition_id)
    turn.ask_about_missing()
    _ask_about_left(turn, registered)
    after = CatalogContent(turn.edits.tables, turn.edits.locale)
    for (owner, key), group in groups.items():
        notes = (TakenNote.COMPOSER_ADDED,) if key == "composer" and composers.is_new(str(group[0].value)) else ()
        follows = owner if owner in renamed and key in (*_IDENTITY, *_EDITION_NAMED_BY) else ""
        turn.accept(group, after, first_editions, notes, follows)
    for new in registered:
        _accept_row(turn, new, after, composers)


def _changed_pieces(turn: Turn, groups: Groups, composers: _Composers) -> Dict[str, Piece]:
    """收進之後的曲目（編號 → 曲目，只有分得出來的欄改了的）；跟另一首分不出來的從 groups 拿掉

    全部改好之後才比，兩首互換名稱也收得進；拿掉一首之後別首可能又分不出來，所以比到都分得出來為止。
    """
    everyone = read_models(turn.edits.tables[SHEET_PIECES], SHEET_PIECES, Piece)
    drafts: Dict[str, Piece] = {}
    for piece in everyone:
        changes = {_PIECE_FIELDS[key]: str(groups[(piece.id, key)][0].value) for key in _IDENTITY if (piece.id, key) in groups}
        if changes:
            drafts[piece.id] = replace(piece, **changes)

    def identity(piece: Piece) -> Tuple[Hashable, ...]:
        """分不分得出來看的值"""
        return text_key(piece.title), piece.composer_id, text_key(piece.arranger), text_key(piece.distinction)
    typed = {piece_id: [edit for key in _IDENTITY for edit in groups.get((piece_id, key), ())] for piece_id in drafts}
    unchanged = {piece.id for piece in everyone if piece.id in drafts and identity(drafts[piece.id]) == identity(piece)}
    while True:
        after = [drafts.get(piece.id, piece) for piece in everyone]
        clashing = {
            piece_id: clash.id for piece_id, piece in drafts.items() if piece_id not in unchanged
            for clash in [indistinct_piece(
                piece.title, composer_name(piece, composers.everyone), piece.arranger, piece.distinction, after,
                composers.everyone, exclude_id=piece_id,
            )] if clash is not None
        }
        if not clashing:
            return drafts
        for piece_id, other_id in clashing.items():
            del drafts[piece_id]
            for key in _IDENTITY:
                groups.pop((piece_id, key), None)
            _ask_about_indistinct(turn, typed[piece_id], other_id, typed.get(other_id, ()))


def _ask_about_indistinct(turn: Turn, typed: Sequence[EditedCell], other_id: str, other_typed: Sequence[EditedCell]) -> None:
    """改完跟另一首分不出來，等人選：改回原本的值，或改寫區別

    Args:
        turn: 這次收進
        typed: 人改的、分不分得出來看的格子
        other_id: 分不出來的另一首
        other_typed: 另一首也改了的（兩首改成一樣時）
    """
    def describe(content: CatalogContent) -> UndecidedChange:
        """並排寫出兩首"""
        now = turn.now(content, typed[0].row)
        rows = [row for row in turn.rows_of(content).values() if row.piece_id == now.piece_id]
        other = next(row for row in turn.rows_of(content).values() if row.piece_id == other_id)
        old = {
            (row.id, edit.column.key): row.cells[edit.column.key] for edit in typed for row in [turn.now(content, edit.row)]
        }
        return UndecidedChange(
            replace(turn.spot(now, now.id, content=content), record=""), UndecidedKind.INDISTINCT,
            phrase("decide.why.indistinct", title=content.piece_texts[other_id]),
            (
                revert([Typed(row_id, key, cell) for (row_id, key), cell in old.items()]),
                Choice(
                    phrase("decide.rewrite_distinction"),
                    tuple(Typed(row.id, "distinction", field="distinction") for row in rows), (_DISTINCTION_FIELD,),
                ),
            ),
            _compared(turn, phrase("decide.side.changed_row"), {**now.cells, **_typed_cells(typed)},
                      phrase("decide.side.other_piece"), {**other.cells, **_typed_cells(other_typed)}),
        )
    turn.undecide(describe)


def _typed_cells(edits: Sequence[EditedCell]) -> Dict[str, LinkedText]:
    """人改的格子在頁上的內容：欄的鍵 → 內容"""
    return {edit.column.key: edit.shown.cells[edit.column.key] for edit in edits}


def _compared(
    turn: Turn, one: Phrase, one_cells: Mapping[str, LinkedText], other: Phrase, other_cells: Mapping[str, LinkedText],
) -> Comparison:
    """並排比較兩列認得出是哪一首的欄（_COMPARED）"""
    return Comparison((one, other), tuple(
        (in_language(column.names, turn.content.locale), (one_cells[column.key].displayed, other_cells[column.key].displayed))
        for column in turn.page.columns if column.key in _COMPARED
    ))


def _check_edition_names(turn: Turn, groups: Groups) -> None:
    """版本的名稱改完之後，曲目有兩個以上版本時要有名稱、不同名（edition_names）；不合的從 groups 拿掉"""
    for editions in turn.content.editions_of.values():
        names = {edition.id: edition.edition_label for edition in editions}
        changed = {
            edition_id: str(groups[(edition_id, "label")][0].value) for edition_id in names if (edition_id, "label") in groups
        }
        while True:
            wrong = [edition_id for edition_id in changed if not edition_names({**names, **changed}, [edition_id]).ok]
            if not wrong:
                break
            for edition_id in wrong:
                _ask_about_edition_name(turn, groups.pop((edition_id, "label")), changed.pop(edition_id))


def _ask_about_edition_name(turn: Turn, typed: Sequence[EditedCell], name: str) -> None:
    """既有版本的名稱清空了，或改成跟別的版本同名，等人選：改回原本的名稱，或改寫"""
    def describe(content: CatalogContent) -> UndecidedChange:
        """寫出原本與改過的名稱"""
        now = turn.now(content, typed[0].row)
        old, new, column = now.cells["label"], typed[0].shown.cells["label"], typed[0].column
        return UndecidedChange(
            turn.spot(now, now.id, column, content), UndecidedKind.EDITION_NAME,
            phrase("decide.why.edition_twice", name=name) if name else phrase("decide.why.edition_blank"),
            (
                revert([Typed(now.id, "label", old)]),
                Choice(
                    phrase("decide.rewrite_edition"), (Typed(now.id, "label", field="label"),),
                    (_edition_field("label", phrase("decide.field.edition")),),
                ),
            ),
            basis=(new.displayed,),
        )
    turn.undecide(describe)


def _edition_field(key: str, label: Phrase, hint: Phrase = phrase("decide.hint.edition")) -> ChoiceField:
    """填一個版本名稱的欄位"""
    return ChoiceField(key, label, hint)


def _check_folders(turn: Turn, groups: Groups) -> None:
    """貼上的連結要是讀得到的資料夾，而且不是別的版本的；不合的從 groups 拿掉"""
    owners = {
        edition.drive_folder_id.strip(): edition.id for editions in turn.content.editions_of.values() for edition in editions
        if edition.drive_folder_id.strip()
    }
    for (owner, key), group in list(groups.items()):
        folder_id = str(group[0].value)
        if key != "folder" or not folder_id:
            continue
        used_by = owners.get(folder_id, owner)
        if used_by != owner or not turn.is_folder(folder_id):
            other = used_by if used_by != owner else ""
            turn.ask_about_link(
                groups.pop((owner, key))[0], UndecidedKind.FOLDER,
                lambda content, other=other: _folder_reason(turn, content, other), "decide.keep_folder", "decide.hint.link",
            )
        else:
            owners[folder_id] = owner


def _folder_reason(turn: Turn, content: CatalogContent, used_by: str) -> Phrase:
    """貼上的資料夾為什麼用不了：讀不到，或已經是 used_by 這個版本的"""
    owner = turn.rows_of(content).get(used_by)
    if owner is None:
        return phrase("decide.why.folder_unreadable")
    spot = turn.spot(owner, owner.id, content=content)
    return phrase(
        "decide.why.folder_used",
        owner=phrase("take_in.record", title=spot.title, record=spot.record) if spot.record else spot.title,
    )


def _write_pieces(turn: Turn, groups: Groups) -> None:
    """曲目工作表：改過的欄"""
    for row, piece in numbered_models(turn.edits.tables[SHEET_PIECES], SHEET_PIECES, Piece):
        for key, column in _PIECE_FIELDS.items():
            if (piece.id, key) in groups and groups[(piece.id, key)][0].value != getattr(piece, column):
                turn.edits.set(SHEET_PIECES, row, column, str(groups[(piece.id, key)][0].value))


def _write_editions(turn: Turn, groups: Groups) -> Dict[str, str]:
    """版本工作表：改過的欄；還沒有版本的曲目填了版本的欄時，新增它的第一個版本並設成使用中

    Returns:
        新增的第一個版本：曲目編號 → 版本編號
    """
    for row, edition in numbered_models(turn.edits.tables[SHEET_EDITIONS], SHEET_EDITIONS, Edition):
        for key, column in _EDITION_FIELDS.items():
            if (edition.id, key) in groups and groups[(edition.id, key)][0].value != getattr(edition, column):
                turn.edits.set(SHEET_EDITIONS, row, column, str(groups[(edition.id, key)][0].value))
    added = {}
    records = []
    for piece in turn.content.pieces:
        values = {
            column: str(groups[(piece.id, key)][0].value) for key, column in _EDITION_FIELDS.items() if (piece.id, key) in groups
        }
        if any(values.values()):
            added[piece.id] = turn.edits.new_id(SHEET_EDITIONS)
            records.append({**values, "id": added[piece.id], "piece_id": piece.id})
    add_editions(turn.edits, records)
    return added


def _write_durations(turn: Turn, groups: Groups) -> None:
    """時長工作表與編制寫入紀錄：整首的時長；清空的是各樂章的加總時沒有值可清，不寫"""
    durations = turn.content.durations
    for piece in turn.content.pieces:
        if (piece.id, "duration") not in groups:
            continue
        old, new = durations.whole(piece.id), groups[(piece.id, "duration")][0].value
        if old == new or (new is None and old == durations.summed(piece.id)):
            continue
        edition = active_edition(piece, turn.content.editions_of.get(piece.id, []))
        _write_duration(turn, durations, piece.id, edition.id if edition else "", old, new)


def _write_duration(
    turn: Turn, durations: PieceDurations, piece_id: str, edition_id: str, old: Optional[int], new: Optional[int],
) -> None:
    """一首曲目整首的時長與它的編制寫入紀錄"""
    write_duration(turn.edits, durations, durations.key(piece_id), piece_id, edition_id, new)
    turn.log([spreadsheet_record(edition_id, "", SyncItem(SyncField.DURATION, "", old, new))])


def _folder_renames(
    turn: Turn, pieces: Mapping[str, Piece], composers: _Composers, groups: Groups,
) -> List[FolderRename]:
    """名稱因為收進而改變的資料夾：曲目資料夾（曲名、作曲家、編曲、區別）與版本資料夾（版本名稱、出版社）"""
    locale = turn.edits.locale
    renames = []
    for piece in turn.content.pieces:
        editions = turn.content.editions_of.get(piece.id, [])
        if piece.id in pieces and any(edition.drive_folder_id.strip() for edition in editions):
            old = piece_folder_name(piece, composers.known, locale)
            if old != piece_folder_name(pieces[piece.id], composers.everyone, locale):
                renames.append(FolderRename(piece.id, piece.id, (old,)))
        for edition in editions:
            named = {
                _EDITION_FIELDS[key]: str(groups[(edition.id, key)][0].value) for key in _EDITION_NAMED_BY
                if (edition.id, key) in groups
            }
            if named and edition.drive_folder_id.strip():
                old, renamed = edition_folder_name(edition, locale), replace(edition, **named)
                if old != edition_folder_name(renamed, locale):
                    renames.append(FolderRename(edition.id, piece.id, (old,)))
    return renames


@dataclass
class _Registered:
    """登記成一個版本的一列

    Attributes:
        row: 人新增的那一列
        piece_id: 曲目的編號
        edition_id: 新版本的編號
        kind: 新曲目，或既有曲目（含同一次剛登記的）的新版本
        folder: 沿用的 Drive 資料夾；空字串時由泠靈建立
        left: 沒收的曲目的欄（鍵）與判斷不了的種類
        filled: 替曲目補上的欄（鍵）：既有的曲目原本空白，填在這一列
    """
    row: NewRow
    piece_id: str
    edition_id: str
    kind: AddedKind
    folder: str
    left: Dict[str, UndecidedKind] = field(default_factory=dict)
    filled: Set[str] = field(default_factory=set)


def _register_rows(turn: Turn, rows: Sequence[NewRow], composers: _Composers) -> List[_Registered]:
    """把人新增的列登記成新曲目或新版本，跟泠靈裡新建走同一套檢查（indistinct_piece、edition_names）；不合的整列不收

    曲名、作曲家、編曲與區別都跟一首曲目（含同一次前面登記的）相同的是它的新版本，要有不同的版本名稱；其餘是新曲目。
    寫了版本名稱的先看，同一次加的兩列才不會因為先後不同而結果不同。

    Returns:
        登記了的列；曲目、版本、作曲家與時長都放進這次寫入，沒貼資料夾的記在 TakeIn.folders
    """
    # 填的是手動加、還沒有編號的作曲家：打開譜庫時補好編號才收
    rows = [row for row in rows if is_numbered(str(row.values["composer"]))]
    if not rows:
        return []
    content = CatalogContent(turn.edits.tables, turn.edits.locale)
    pieces = read_models(turn.edits.tables[SHEET_PIECES], SHEET_PIECES, Piece)
    existing = {piece.id for piece in pieces}
    names = {piece_id: {e.id: e.edition_label for e in editions} for piece_id, editions in content.editions_of.items()}
    owners = {e.drive_folder_id.strip(): e.id for editions in content.editions_of.values() for e in editions}
    owners.pop("", None)
    registered: List[_Registered] = []
    for row in sorted(rows, key=lambda row: not row.values["label"]):
        draft = Piece(
            title=str(row.values["title"]), composer_id=str(row.values["composer"]), arranger=str(row.values["arranger"]),
            distinction=str(row.values["distinction"]),
        )
        piece = indistinct_piece(
            draft.title, composer_name(draft, composers.everyone), draft.arranger, draft.distinction, pieces, composers.everyone,
        )
        if piece is not None and not is_numbered(piece.id):
            # 跟手動加、還沒有編號的曲目是同一首：打開譜庫時補好編號才看
            continue
        label, folder = str(row.values["label"]), turn.typed_link(row, "folder")
        problem = _edition_problem(names.get(piece.id, {}), label) if piece is not None else None
        if problem is None and folder and (folder in owners or not turn.is_folder(folder)):
            problem = UndecidedKind.FOLDER
        if problem is not None:
            _ask_about_new_row(turn, row.shown, problem, piece.id if piece is not None else "", owners.get(folder, ""))
            continue
        kind = AddedKind.PIECE if piece is None else AddedKind.EDITION
        if piece is None:
            piece = replace(draft, id=turn.edits.new_id(SHEET_PIECES))
            pieces.append(piece)
        new = _Registered(row, piece.id, turn.edits.new_id(SHEET_EDITIONS), kind, folder)
        names.setdefault(piece.id, {})[new.edition_id] = label
        if folder:
            owners[folder] = new.edition_id
        registered.append(new)
    _write_new_rows(turn, content, {piece.id: piece for piece in pieces}, existing, registered)
    composers.add(str(new.row.values["composer"]) for new in registered)
    turn.edits.show_changes()
    return registered


def _ask_about_new_row(turn: Turn, shown: ShownRow, kind: UndecidedKind, piece_id: str, used_by: str) -> None:
    """新增的一列登記不了，等人選：補上缺的，或不要這一列

    Args:
        turn: 這次收進
        shown: 頁上的那一列
        kind: 為什麼登記不了
        piece_id: 分不出來、或要加版本的既有曲目（含這次剛登記的）；資料夾用不了的新曲目為空字串
        used_by: 已經用貼上的資料夾的版本；讀不到時為空字串
    """
    label = shown.cells["label"].text.strip()
    basis = tuple(shown.cells[column.key].displayed for column in editable_columns(turn.page))
    drop = Choice(phrase("decide.drop"), (Dropped(shown.id),))

    def rename_unnamed(content: CatalogContent) -> Tuple[List[Step], List[ChoiceField]]:
        """替原本沒有名稱的版本取名：補打的格子與要填的欄位"""
        unnamed = [edition.id for edition in content.editions_of.get(piece_id, []) if not edition.edition_label.strip()]
        names = [phrase("decide.field.original")] if len(unnamed) == 1 else [
            phrase("decide.field.original_of", number=number) for number in range(1, len(unnamed) + 1)
        ]
        return (
            [Typed(edition_id, "label", field=edition_id) for edition_id in unnamed],
            [_edition_field(edition_id, name) for edition_id, name in zip(unnamed, names)],
        )

    def indistinct(content: CatalogContent) -> UndecidedChange:
        """跟既有曲目完全相同、又沒有版本名稱：是另一首、另一個版本，還是重複了"""
        existing = next(row for row in turn.rows_of(content).values() if row.piece_id == piece_id)
        steps, fields = rename_unnamed(content)
        return UndecidedChange(
            turn.added_spot(shown), kind, phrase("decide.why.indistinct_new"),
            (
                Choice(
                    phrase("decide.other_piece"), (Typed(shown.id, "distinction", field="distinction"),), (_DISTINCTION_FIELD,),
                ),
                Choice(
                    phrase("decide.other_edition"), (Typed(shown.id, "label", field="label"), *steps),
                    (_edition_field("label", phrase("decide.field.new_edition"), phrase("decide.hint.new_edition")), *fields),
                ),
                drop,
            ),
            _compared(turn, phrase("decide.side.new_row"), shown.cells, phrase("decide.side.existing"), existing.cells), basis,
        )

    def same_name(content: CatalogContent) -> UndecidedChange:
        """新增的版本跟既有的同名"""
        return UndecidedChange(
            turn.added_spot(shown, turn.page.column("label")), kind, phrase("decide.why.edition_twice_new", name=label),
            (
                Choice(
                    phrase("decide.rename_new"), (Typed(shown.id, "label", field="label"),),
                    (_edition_field("label", phrase("decide.field.edition")),),
                ),
                drop,
            ),
            basis=basis,
        )

    def unnamed(content: CatalogContent) -> UndecidedChange:
        """原本的版本還沒有名稱"""
        steps, fields = rename_unnamed(content)
        return UndecidedChange(
            turn.added_spot(shown), kind, phrase("decide.why.unnamed", name=label),
            (Choice(phrase("decide.name_original"), tuple(steps), tuple(fields)), drop), basis=basis,
        )

    def folder(content: CatalogContent) -> UndecidedChange:
        """貼的資料夾用不了"""
        return UndecidedChange(
            turn.added_spot(shown, turn.page.column("folder")), kind, _folder_reason(turn, content, used_by),
            (
                Choice(phrase("decide.create_folder"), (Typed(shown.id, "folder"),)),
                relink(shown.id, "folder", "decide.hint.link"), drop,
            ),
            basis=basis,
        )
    turn.undecide({
        UndecidedKind.INDISTINCT: indistinct, UndecidedKind.EDITION_NAME: same_name, UndecidedKind.UNNAMED_EDITION: unnamed,
        UndecidedKind.FOLDER: folder,
    }[kind])


def _ask_about_left(turn: Turn, registered: Sequence[_Registered]) -> None:
    """登記了的列裡，曲目的欄填的跟既有的值不同，或同一首的幾列填的不同：一首一欄一處，等人選"""
    left: Dict[Tuple[str, str], List[_Registered]] = {}
    for new in registered:
        for key in new.left:
            left.setdefault((new.piece_id, key), []).append(new)
    for (piece_id, key), rows in left.items():
        turn.ask_which_value(
            rows[0].left[key], turn.page.column(key),
            [(PageRow(new.edition_id, piece_id), new.row.shown.cells[key]) for new in rows], shared=True,
        )


def _edition_problem(names: Mapping[str, str], label: str) -> Optional[UndecidedKind]:
    """既有曲目加一個叫 label 的版本有什麼不行；可以時為 None

    Args:
        names: 曲目現有的版本 → 名稱
        label: 新版本的名稱
    """
    if not label:
        return UndecidedKind.INDISTINCT
    after = {**names, NEW_EDITION: label}
    if edition_names(after).ok:
        return None
    return UndecidedKind.UNNAMED_EDITION if edition_names(after, [NEW_EDITION]).ok else UndecidedKind.EDITION_NAME


def _write_new_rows(
    turn: Turn, content: CatalogContent, pieces: Mapping[str, Piece], existing: Set[str], registered: Sequence[_Registered],
) -> None:
    """把登記了的列寫成曲目、版本與時長；曲目其餘的欄先跟同一首的列合成一個值（_shared_values）

    Args:
        turn: 這次收進
        content: 既有的格子改好之後的譜庫內容
        pieces: 曲目編號 → 曲目，含這次新登記的
        existing: 原本就有的曲目的編號
        registered: 登記了的列
    """
    of_piece: Dict[str, List[_Registered]] = {}
    for new in registered:
        of_piece.setdefault(new.piece_id, []).append(new)
    new_pieces = []
    durations: List[Tuple[str, str, int]] = []
    numbers = {piece.id: row for row, piece in numbered_models(turn.edits.tables[SHEET_PIECES], SHEET_PIECES, Piece)}
    for piece_id, rows in of_piece.items():
        piece = pieces[piece_id]
        values = _shared_values(turn, content, piece, piece_id in existing, rows)
        duration = values.pop("duration", None)
        columns = {_PIECE_FIELDS[key]: str(value) for key, value in values.items()}
        if piece_id in existing:
            for column, value in columns.items():
                turn.edits.set(SHEET_PIECES, numbers[piece_id], column, value)
        else:
            new_pieces.append({
                "id": piece_id, "title": piece.title, "composer_id": piece.composer_id, "arranger": piece.arranger,
                "distinction": piece.distinction, **columns,
            })
        if duration:
            edition = active_edition(piece, content.editions_of.get(piece_id, []))
            durations.append((piece_id, edition.id if edition else rows[0].edition_id, int(str(duration))))
    add_editions(turn.edits, [{
        "id": new.edition_id, "piece_id": new.piece_id, "edition_label": str(new.row.values["label"]),
        "drive_folder_id": new.folder,
        **{_EDITION_FIELDS[key]: str(new.row.values.get(key, "")) for key in ("edition_notes", "publisher", "year", "not_for_loan")},
    } for new in registered], new_pieces)
    for piece_id, edition_id, seconds in durations:
        _write_duration(turn, content.durations, piece_id, edition_id, None, seconds)
    turn.found.folders += [NewFolder(new.edition_id, new.piece_id) for new in registered if not new.folder]


def _shared_values(
    turn: Turn, content: CatalogContent, piece: Piece, exists: bool, rows: Sequence[_Registered],
) -> Dict[str, object]:
    """同一首新增的幾列在曲目其餘的欄（_SHARED）填的，合成要寫進曲目的值；判斷不了的記在那一列的 left

    空白的不看；加在既有曲目上的列，複製過來、沒改過的也不看。曲目原本有值的不改：填了不同的值時不知道是要改整首還是
    寫錯，由人選。幾列填了不同的值也一樣。

    Returns:
        欄的鍵 → 要寫的值
    """
    values: Dict[str, object] = {}
    for key in _SHARED:
        column = turn.page.column(key)
        if key == "duration":
            current: object = content.durations.whole(piece.id)
        else:
            current = str(getattr(piece, _PIECE_FIELDS[key])).strip()
        typed = [
            new for new in rows if new.row.values.get(key) and not (exists and _as_copied(turn, new.row.shown, column))
        ]
        if current:
            for new in typed:
                if new.row.values[key] != current:
                    new.left[key] = UndecidedKind.BOTH_CHANGED
        elif len({new.row.values[key] for new in typed}) > 1:
            for new in typed:
                new.left[key] = UndecidedKind.ROWS_DIFFER
        elif typed:
            values[key] = typed[0].row.values[key]
            if exists:
                typed[0].filled.add(key)
    return values


def _as_copied(turn: Turn, shown: ShownRow, column: PageColumn) -> bool:
    """這一格是不是從原本那列複製過來、沒改過的"""
    record = turn.record_of(shown.copied) if shown.copied else None
    last = record.cells.get(column.key) if record else None
    return last is not None and cell_identity(column, last) == cell_identity(column, shown.cells[column.key])


def _accept_row(turn: Turn, new: _Registered, after: CatalogContent, composers: _Composers) -> None:
    """新增的一列登記好了：新版本只列版本的欄，資料夾怎麼來的寫在連帶做的事"""
    listed = _EDITION_FIELDS if new.kind is AddedKind.EDITION else (*_PIECE_FIELDS, "duration", *_EDITION_FIELDS)
    notes = [TakenNote.COMPOSER_ADDED] if composers.is_new(str(new.row.values["composer"])) else []
    if new.folder:
        notes.append(TakenNote.FOLDER_LINKED)
    turn.accept_added(
        new.row, new.edition_id, new.kind, after, set(listed) - {"title", "folder"}, notes=tuple(notes), left=new.left,
        filled=new.filled,
    )
