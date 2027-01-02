# -*- coding: utf-8 -*-
"""
收進一頁時共用的部分（Turn）與一次收進的結果（TakeIn）

Turn 讀出人改過的格子（edited）與新增的列（added），把同一筆在幾列的改動合成一個（agreed），收好之後記下頁怎麼更新、
要讓人看到什麼（accept、accept_added）。看不懂的值、少了的列、分不出來的列與值不同的，問法都在這裡，不管是哪一頁；
一頁自己的規則在 catalog_take_in_overview.py、catalog_take_in_voices.py、catalog_take_in_performances.py。

一頁的收法依序是：edited → agreed → 檢查、把改動放進 edits → edits.show_changes → added、登記 → ask_about_missing →
accept、accept_added（以收進之後的 CatalogContent）。

TakeIn 裡：report 是要讓人看到的；accepted 與 registered 交給 PageReading.changes 更新頁與頁面紀錄；renames、folders 是還要
做的資料夾（core/catalog_folder_todo.py）。

使用範例：
    from core.catalog_take_in_turn import Turn, required_text
    def take_page(turn: Turn) -> None:
        cells = turn.edited({"title": required_text})
"""
from copy import copy
from dataclasses import dataclass, field, fields, replace
from typing import Callable, Collection, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_constants import CATALOG_TRUE, DRIVE_FOLDER_MIME, DRIVE_PDF_MIME, SHEET_INSTRUMENTATION_LOG
from core.catalog_decisions import (
    Choice, ChoiceField, Comparison, Dropped, Original, PageSpot, Pick, Picked, PutBack, Removed, Settled, Typed,
    UndecidedChange, UndecidedKind,
)
from core.catalog_display import link_edition_text
from core.catalog_edits import SheetEdits
from core.catalog_folder_todo import FolderRename, NewFolder
from core.catalog_headers import in_language
from core.catalog_models import DriveFile, is_true
from core.catalog_page_compare import (
    CellChange, CellKey, LostCell, PageReading, PageRecord, RegisteredRow, ShownRow, as_added, cell_identity, compare_cell,
    editable_columns,
)
from core.catalog_pages import CatalogContent, LinkedText, Page, PageColumn, PageRow, drive_id_of
from core.catalog_removal import REMOVALS
from core.catalog_take_in_report import (
    AddedKind, AddedRow, BlockedPage, DiscardedCell, FailedPage, RestoredRow, TakeInReport, TakenCell, TakenNote, UnreadCell,
)
from core.locale import Phrase, phrase, t, t_in

# 是非欄除了 CATALOG_TRUE_VALUES 之外，人打勾的寫法；與「不是」的寫法
_TICKS = frozenset({"V", "✓", "\u2714"})
_NO = frozenset({"否", "不是", "N", "NO", "FALSE", "0", "X"})
# 按鈕上寫出一格的內容時，最多幾個字
_QUOTED = 24


@dataclass
class TakeIn:
    """一次寫入裡收進的全部，各頁依序加進來（見模組說明）"""
    taken: List[TakenCell] = field(default_factory=list)
    added: List[AddedRow] = field(default_factory=list)
    unread: List[UnreadCell] = field(default_factory=list)
    undecided: List[UndecidedChange] = field(default_factory=list)
    blocked: List[BlockedPage] = field(default_factory=list)
    restored: List[RestoredRow] = field(default_factory=list)
    failed: List[FailedPage] = field(default_factory=list)
    discarded: List[DiscardedCell] = field(default_factory=list)
    # 由譜庫核心收進（新視窗）：少了的那一列有譜時也由人選，不直接放回；在泠靈裡刪掉的那一筆上打的字，也說出來
    by_core: bool = False
    # 頁的名稱 → 收進時在譜庫裡的每一列（編號）
    known: Dict[str, Set[str]] = field(default_factory=dict)
    # 「選單」裡先不改寫的曲目：人照原本的寫法填了曲名，還分不出是哪一首
    menu_kept: Set[str] = field(default_factory=set)
    accepted: Dict[str, Dict[CellKey, LinkedText]] = field(default_factory=dict)
    registered: Dict[str, Dict[str, RegisteredRow]] = field(default_factory=dict)
    renames: List[FolderRename] = field(default_factory=list)
    folders: List[NewFolder] = field(default_factory=list)
    # 判斷不了的（哪一頁，怎麼寫），等全部的頁都收完才寫（照收進之後的譜庫內容）：下次比對時內容沒變，寫出來的才相同。
    # 只有打開譜庫時才寫，那時每一筆都有編號了
    waiting: List[Tuple[str, Callable[[CatalogContent], UndecidedChange]]] = field(default_factory=list)

    def copy(self) -> "TakeIn":
        """現在收進的這些的另一份：之後加進來的不影響它"""
        return replace(self, **{each.name: copy(getattr(self, each.name)) for each in fields(self)})

    @property
    def changes_page(self) -> bool:
        """頁要不要跟著改：有收進的、要放回的，或有還沒標紅底的看不懂的值"""
        return bool(any(self.accepted.values()) or self.restored or any(cell.new for cell in self.unread))

    def accepted_on(self, page: Page) -> Dict[CellKey, LinkedText]:
        """一頁裡收進的格子（編號是頁上讀到的）與收進之後譜庫的內容"""
        return self.accepted.setdefault(page.title, {})

    def registered_on(self, page: Page) -> Dict[str, RegisteredRow]:
        """一頁裡登記了的、人新增的列：登記好的編號 → 哪一列"""
        return self.registered.setdefault(page.title, {})

    def unread_on(self, page: Page) -> Set[CellKey]:
        """一頁裡看不懂的格子"""
        return {(cell.spot.row_id, cell.spot.key) for cell in self.unread if cell.spot.page == page.title}

    def restored_on(self, page: Page) -> Set[str]:
        """一頁裡直接放回的列（編號）"""
        return {row.spot.row_id for row in self.restored if row.spot.page == page.title}

    def settle(self, page: Page, settled: Set[CellKey], row_ids: Set[str]) -> None:
        """只留下真的收進了的：同一次寫入裡又被泠靈改成別的值的（不在 settled 裡）或刪掉的（不在 row_ids 裡），不說收進了"""
        self.restored = [row for row in self.restored if row.spot.page != page.title or row.spot.row_id in row_ids]
        self.added = [row for row in self.added if row.spot.page != page.title or row.spot.row_id in row_ids]
        self.taken = [
            cell for cell in self.taken
            if cell.spot.page != page.title or (cell.spot.row_id, cell.spot.key) in settled
        ]

    def discard(self, page: Page, lost: Sequence[LostCell], wanted: Sequence[PageRow], locale: str) -> None:
        """記下一頁裡沒有地方收的格子；那一筆已經不在譜庫，所以照上次寫進頁的內容寫是哪一筆

        收進時還在、在同一次寫入裡被泠靈刪掉的不算：人自己刪的；由譜庫核心收進的照列，可能是早就在這台電腦刪掉的。還沒有版本的曲目那一列換成第一個版本的那一列時，
        曲目還在，沒收進的照樣列。

        Args:
            page: 哪一頁
            lost: 要刪掉的列裡沒收進的格子
            wanted: 這次寫入之後頁上應該有的每一列
            locale: 譜庫目錄的欄位語言
        """
        pieces = {row.piece_id for row in wanted}
        lost = [
            cell for cell in lost
            if self.by_core or cell.record.id not in self.known.get(page.title, ()) or cell.record.id == cell.record.piece_id in pieces
        ]
        for cell in lost:
            last = {column.key: cell.record.cells.get(column.key) or LinkedText() for column in page.columns}
            self.discarded.append(DiscardedCell(
                PageSpot(
                    page.title, cell.record.id, cell.column.key, cell.record.piece_id,
                    last[page.title_key].displayed, page.record(last) if page.record else last.get("label", LinkedText()).displayed,
                    in_language(cell.column.names, locale),
                ),
                cell.typed.displayed, last[cell.column.key].displayed,
            ))

    def list_undecided(self, after: CatalogContent) -> None:
        """全部的頁都收完了：寫出判斷不了的每一處；after 是收進之後的譜庫內容"""
        for page, describe in self.waiting:
            try:
                self.undecided.append(describe(after))
            except Exception as error:
                self.failed.append(FailedPage.of(page, error))

    def report(self, stale: Sequence[Pick] = ()) -> TakeInReport:
        """要讓人看到的；stale 是人選了、沒有照做的"""
        places = {change.place for change in self.undecided}
        return TakeInReport(
            tuple(self.taken), tuple(self.added), tuple(self.unread), tuple(self.undecided), tuple(self.blocked),
            tuple(self.restored), tuple({page.page: page for page in self.failed}.values()),
            tuple(self.discarded),
            sum(isinstance(decision, Picked) and decision.change.place in places for decision in stale),
        )


@dataclass(frozen=True)
class EditedCell:
    """人改過、看得懂的一格：頁上應該有的那一列、頁上讀到的那一列、哪一欄、讀出的值，與譜庫是不是也改過"""
    row: PageRow
    shown: ShownRow
    column: PageColumn
    value: object
    clash: bool


# 合成一個之後的改動：（曲目或版本的編號，欄的鍵）→ 改了它的每一格
Groups = Dict[Tuple[str, str], List[EditedCell]]


@dataclass(frozen=True)
class NewRow:
    """人新增的一列

    Attributes:
        shown: 頁上讀到的那一列
        values: 欄的鍵 → 讀出的值；看不懂的欄不在裡面
        unread: 看不懂的欄
    """
    shown: ShownRow
    values: Mapping[str, object]
    unread: Tuple[PageColumn, ...] = ()


class Turn:
    """收進一頁時共用的部分：讀出人改過的格子與新增的列、同一筆在幾列的改動合成一個，與記下結果"""

    def __init__(
        self, page: Page, reading: PageReading, edits: SheetEdits, look_up: Callable[[str], Optional[DriveFile]],
        found: TakeIn,
    ):
        """參數同 take_in_page"""
        self.page = page
        self.edits = edits
        self._look_up = look_up
        self.found = found
        self.content = CatalogContent(edits.tables, edits.locale)
        # 收進之前頁上應該有的每一列，依譜庫的順序
        self.before: List[PageRow] = page.rows(self.content)
        self._reading = reading
        reading.drop_contested(self.before)
        shown = reading.shown_for(self.before)
        self._shown = {row.id: shown[row.id] or reading.typed_missing(row) for row in self.before}
        # 頁上少了的與整列清空的，列的編號
        self._gone: List[str] = []
        # 收進之後的內容與它的每一列（accept 用；每一處修改都是同一份內容，只算一次）
        self._after: Optional[Tuple[CatalogContent, Dict[str, PageRow]]] = None

    def is_folder(self, file_id: str) -> bool:
        """一個 Drive ID 是不是讀得到的資料夾"""
        file = self._look_up(file_id)
        return file is not None and file.mime_type == DRIVE_FOLDER_MIME

    def pdf(self, file_id: str) -> Optional[DriveFile]:
        """一個 Drive ID 指到的 PDF；讀不到或不是 PDF 時為 None"""
        file = self._look_up(file_id)
        return file if file is not None and file.mime_type == DRIVE_PDF_MIME else None

    def edited(
        self, readers: Mapping[str, Callable[[LinkedText], object]],
        locked: Callable[[PageRow, PageColumn], str] = lambda row, column: "",
    ) -> List[EditedCell]:
        """人改過、看得懂的格子，依譜庫的順序；看不懂的記進結果，整列的內容都清掉的那一列等人選

        Args:
            readers: 欄的鍵 → 把一格讀成值的函式，看不懂時丟出 ValueError；沒給的欄是去掉前後空白的文字
            locked: （哪一列，哪一欄）→ 不能在這一頁改的原因，可以改時為空字串；改了的當成看不懂的值
        """
        found: List[EditedCell] = []
        columns = editable_columns(self.page)
        for row in self.before:
            shown = self._shown[row.id]
            if shown is None:
                continue
            if all(shown.cells[column.key] == LinkedText() for column in columns):
                self._ask_about_gone(UndecidedKind.EMPTIED, row)
                continue
            record = self.record_of(shown.id)
            for column in columns:
                cell = shown.cells[column.key]
                last = record.cells.get(column.key) if record else None
                change = compare_cell(column, cell, last, row)
                if change in (CellChange.NONE, CellChange.CATALOG):
                    continue
                reason = locked(row, column)
                reader = _same_as(row.cells[column.key]) if reason else readers.get(column.key, _text)
                try:
                    value = _read(cell, reader)
                except ValueError:
                    self.unreadable(
                        self.spot(row, shown.id, column), cell, row.cells[column.key].displayed, column,
                        new=record is None or column.key not in record.marked, hint=reason,
                    )
                    continue
                # 兩邊改成同一個值、只是寫法不同的（5 與 5:00）不必問
                clash = change is CellChange.BOTH and not _means(row.in_catalog(column.key), reader, value)
                found.append(EditedCell(row, shown, column, value, clash))
        return found

    def ask_about_originals(self) -> None:
        """編號重複、分不出哪一列是原本的（PageReading.contested）等人選，那幾列都不收"""
        contested = self._reading.contested_for(self.before)
        for row in self.before:
            if row.id in contested:
                self._ask_about_original(row, contested[row.id])

    def _ask_about_original(self, row: PageRow, row_id: str) -> None:
        """編號重複的幾列等人選哪一列是原本的，並排寫出跟上次寫的不同的欄；row_id 是頁上寫的編號"""
        record, contested = self.record_of(row_id), self._reading.contested[row_id]
        columns = [
            column for column in editable_columns(self.page)
            if len({cell_identity(column, shown.cells[column.key]) for shown in contested}) > 1
        ]
        last = {column.key: (record.cells.get(column.key) if record else None) or LinkedText() for column in columns}
        names = [phrase("take_in.row", number=shown.number) for shown in contested]

        def describe(content: CatalogContent) -> UndecidedChange:
            """每一列一個選擇"""
            now = self.now(content, row)
            return UndecidedChange(
                self.spot(now, now.id, content=content), UndecidedKind.ORIGINAL, phrase("decide.why.original"),
                tuple(
                    Choice(phrase("decide.is_original", row=name), (Original(row_id, shown.number),))
                    for name, shown in zip(names, contested)
                ),
                Comparison((phrase("decide.side.original"), *names), tuple(
                    (in_language(column.names, content.locale),
                     (last[column.key].displayed, *(shown.cells[column.key].displayed for shown in contested)))
                    for column in columns
                )),
            )
        self.undecide(describe)

    def ask_about_missing(self) -> None:
        """頁上少了的列都等人選：放回或從譜庫移除；不能移除的直接放回"""
        for row in self._reading.missing_rows(self.before):
            self._ask_about_gone(UndecidedKind.MISSING, row)

    def _ask_about_gone(self, kind: UndecidedKind, row: PageRow) -> None:
        """少了或清空的一列等人選，放回時照譜庫現在的內容；不能移除的（Removal.kept）沒有選擇，直接放回"""
        reason = REMOVALS[self.page.title].kept(self.content, row, self.found.by_core)
        if reason is not None:
            self.found.restored.append(RestoredRow(self.spot(row, row.id), reason))
            if kind is UndecidedKind.EMPTIED:
                accepted = self.found.accepted_on(self.page)
                accepted.update({(row.id, column.key): row.cells[column.key] for column in editable_columns(self.page)})
            return
        self._gone.append(row.id)

        def describe(content: CatalogContent) -> UndecidedChange:
            """放回，或從譜庫移除"""
            now = self.now(content, row)
            emptied = kind is UndecidedKind.EMPTIED
            restored = [Typed(now.id, column.key, now.cells[column.key]) for column in editable_columns(self.page)]
            return UndecidedChange(
                self.spot(now, now.id, content=content), kind,
                phrase("decide.why.emptied") if emptied else phrase("decide.why.missing"),
                (
                    Choice(phrase("decide.put_back"), (*(restored if emptied else ()), PutBack(now.id))),
                    Choice(
                        phrase("decide.remove"), (Removed(now.id),),
                        note=REMOVALS[self.page.title].note(content, now.id, self._gone, self.found.by_core), danger=True,
                    ),
                ),
                basis=tuple(now.cells[column.key].displayed for column in self.page.columns if column.key in now.cells),
            )
        self.undecide(describe)

    def added(
        self, readers: Mapping[str, Callable[[LinkedText], object]], deciding: Collection[str],
    ) -> List[NewRow]:
        """人新增的列，依頁上的順序；決定它是哪一筆的欄看不懂時整列不收，記進結果

        編號空白或跟原本那列重複的是新增的；編號不在譜庫、泠靈也沒寫過的（人自己編的）也是。

        Args:
            readers: 同 edited
            deciding: 看不懂時整列不收的欄（鍵）
        """
        placed = {shown.number for shown in self._shown.values() if shown is not None}
        invented = [
            as_added(row) for row in self._reading.rows.values()
            if row.number not in placed and self.record_of(row.id) is None
        ]
        columns = editable_columns(self.page)
        rows = []
        for shown in sorted((*self._reading.added, *invented), key=lambda row: row.number):
            if all(shown.cells[column.key] == LinkedText() for column in columns):
                continue
            values, wrong = {}, []
            for column in columns:
                try:
                    values[column.key] = _read(shown.cells[column.key], readers.get(column.key, _text))
                except ValueError:
                    wrong.append(column)
            if any(column.key in deciding for column in wrong):
                for column in wrong:
                    self.unreadable(self.added_spot(shown, column), shown.cells[column.key], "", column, new=False)
                continue
            rows.append(NewRow(shown, values, tuple(wrong)))
        return rows

    def typed_link(self, new: NewRow, key: str) -> str:
        """人新增的列在一個連結欄貼的 Drive ID；複製一列來改時跟著複製過來的、原本那一列的（頁上或譜庫的）不當成人貼上的，
        同 catalog_numbering 的 copied_references"""
        original = self._reading.rows.get(new.shown.copied)
        before = next((row for row in self.before if original is not None and row.id == original.id), None)
        copied = {drive_id_of(row.cells[key]) for row in (original, before) if row is not None}
        file_id = str(new.values.get(key, ""))
        return "" if file_id in copied else file_id

    def record_of(self, row_id: str) -> Optional[PageRecord]:
        """頁上一列的頁面紀錄；沒有時為 None"""
        return self._reading.record_of(row_id)

    def refuse(self, edit: EditedCell, hint: str = "") -> None:
        """人改過的一格後來才知道看不懂（要對著那一首的樂章、聲部看）；hint 同 unreadable"""
        record, key = self.record_of(edit.shown.id), edit.column.key
        self.unreadable(
            self.spot(edit.row, edit.shown.id, edit.column), edit.shown.cells[key], edit.row.cells[key].displayed, edit.column,
            new=record is None or key not in record.marked, hint=hint,
        )

    def unreadable(
        self, spot: PageSpot, cell: LinkedText, kept: str, column: PageColumn, new: bool, hint: str = "",
    ) -> None:
        """記下看不懂的一格；hint 是不能在這裡改的原因，省略時是該怎麼寫"""
        self.found.unread.append(UnreadCell(
            spot, cell.displayed, kept, hint or _how_to_write(column, self.content.locale), cell.formula, new,
        ))

    def agreed(
        self, edits: Iterable[EditedCell], owner_of: Callable[[EditedCell], str], is_one: bool = False,
    ) -> Groups:
        """同一筆的同一欄（在幾列都有）合成一個改動：（哪一筆，欄的鍵）→ 改了它的每一格，值都相同；
        譜庫也改過，或幾列改成不同的值時判斷不了

        Args:
            edits: 改了的格子
            owner_of: 這一格是哪一筆的（編號）
            is_one: 問人時照樣寫出是哪一筆：每一列寫的都是同一筆（同一場演出的日期）
        """
        groups: Groups = {}
        for edit in edits:
            groups.setdefault((owner_of(edit), edit.column.key), []).append(edit)
        agreed = {}
        for key, group in groups.items():
            clash = any(edit.clash for edit in group)
            if clash or any(edit.value != group[0].value for edit in group):
                self.ask_which_value(
                    UndecidedKind.BOTH_CHANGED if clash else UndecidedKind.ROWS_DIFFER, group[0].column,
                    [(edit.row, edit.shown.cells[edit.column.key]) for edit in group], shared=key[0] != group[0].row.id, is_one=is_one,
                )
            else:
                agreed[key] = group
        return agreed

    def ask_which_value(
        self, kind: UndecidedKind, column: PageColumn, typed: Sequence[Tuple[PageRow, LinkedText]], shared: bool,
        is_one: bool = False,
    ) -> None:
        """同一欄有幾個不同的值，等人選用哪一個

        Args:
            kind: BOTH_CHANGED（譜庫也改過，可以用譜庫的）或 ROWS_DIFFER（幾列改成不同的值）
            column: 哪一欄
            typed: 填了的每一列與填的內容
            shared: 這一欄是幾列共用的（例如曲目的欄，各版本的列都有）
            is_one: 見 agreed；幾列以曲名分
        """
        last = self.record_of(typed[0][0].id)

        def describe(content: CatalogContent) -> UndecidedChange:
            """頁上每個不同的值一個選擇，譜庫也改過時加上譜庫的"""
            order = list(self.rows_of(content))
            rows = sorted(((self.now(content, row), cell) for row, cell in typed), key=lambda pair: order.index(pair[0].id))
            catalog = rows[0][0].in_catalog(column.key)
            both = kind is UndecidedKind.BOTH_CHANGED
            original = (last.cells.get(column.key) if last else None) if both else catalog
            differing: Dict[str, Tuple[PageRow, LinkedText]] = {}
            for row, cell in rows:
                differing.setdefault(cell_identity(column, cell), (row, cell))
            spots = [self.spot(row, row.id, content=content) for row, _ in differing.values()]
            records = [each.record for each in spots]
            if is_one:
                records = [each.title for each in spots]  # 同一場的幾首，日期都一樣
            told = [bool(record) and (not is_one or records.count(record) == 1) for record in records]
            names = [
                phrase("decide.side.page") if len(differing) == 1 else
                phrase("decide.text", text=record) if is_told else phrase("take_in.row", number=index)
                for index, (record, is_told) in enumerate(zip(records, told), start=1)
            ]
            sides = [
                *([(phrase("decide.side.original"), original)] if original is not None else []),
                *zip(names, (cell for _, cell in differing.values())),
                *([(phrase("decide.side.catalog"), catalog)] if both else []),
            ]
            settled = [Settled(row.id, column.key, catalog) for row, _ in rows]
            choices = [
                Choice(
                    phrase("decide.use.page", value=_quoted(cell)) if len(differing) == 1 else phrase("decide.use.row", row=name),
                    (*(Typed(row.id, column.key, cell) for row, _ in rows), *settled),
                )
                for name, (_, cell) in zip(names, differing.values())
            ]
            if both:
                choices.append(Choice(
                    phrase("decide.use.catalog", value=_quoted(catalog)),
                    tuple(Typed(row.id, column.key, row.cells[column.key]) for row, _ in rows),
                ))
            spot = self.spot(rows[0][0], rows[0][0].id, column, content)
            return UndecidedChange(
                replace(spot, record="") if shared and not is_one else spot, kind,
                phrase("decide.why.rows_differ") if not both else
                phrase("decide.why.both_changed") if original is not None else phrase("decide.why.not_the_same"),
                tuple(choices),
                Comparison(tuple(name for name, _ in sides), ((spot.column, tuple(cell.displayed for _, cell in sides)),)),
            )
        self.undecide(describe)

    def ask_about_link(
        self, typed: EditedCell, kind: UndecidedKind, reason: Callable[[CatalogContent], Phrase], keep: str, hint: str,
    ) -> None:
        """既有的列貼的連結用不了，等人選：用原本的（沒有時清空），或換一個

        Args:
            typed: 貼了連結的那一格
            kind: 哪一種
            reason: 為什麼用不了
            keep: 「用原本的」寫什麼（字串鍵）
            hint: 換一個連結時欄位的提示（字串鍵）
        """
        def describe(content: CatalogContent) -> UndecidedChange:
            """寫出原本有沒有"""
            now, key = self.now(content, typed.row), typed.column.key
            original = now.cells[key]
            return UndecidedChange(
                self.spot(now, now.id, typed.column, content), kind, reason(content),
                (
                    Choice(phrase(keep) if original.displayed else phrase("decide.no_link"), (Typed(now.id, key, original),)),
                    relink(now.id, key, hint),
                ),
                basis=(original.displayed, typed.shown.cells[key].displayed),
            )
        self.undecide(describe)

    def unplaced(
        self, shown: ShownRow, row: Optional[PageRow], content: CatalogContent, kind: UndecidedKind, key: str, reason: Phrase,
        choices: Sequence[Choice], undone: Sequence[str] = (),
    ) -> UndecidedChange:
        """對不上的一列：choices 之外，新增的可以不要，既有的可以改回原本的

        Args:
            shown: 頁上的那一列
            row: 既有的那一列；新增的為 None
            content: 收進之後的譜庫內容
            kind: 種類
            key: 對不上的那一欄
            reason: 怎麼了
            choices: 是哪一個
            undone: 改回原本的時要改回的欄
        """
        column = self.page.column(key)
        basis = tuple(shown.cells[column.key].displayed for column in editable_columns(self.page))
        if row is None:
            last = Choice(phrase("decide.drop"), (Dropped(shown.id),))
            return UndecidedChange(self.added_spot(shown, column), kind, reason, (*choices, last), basis=basis)
        now = self.now(content, row)
        last = revert([Typed(shown.id, each, now.cells[each]) for each in undone])
        return UndecidedChange(
            self.spot(now, shown.id, column, content), kind, reason, (*choices, last),
            basis=(*basis, *(now.cells[each].displayed for each in ("piece", "label"))),
        )

    def log(self, records: Iterable[Mapping[str, str]]) -> None:
        """編制寫入紀錄加幾列（core/catalog_sync.py 的 spreadsheet_record）"""
        for record in records:
            self.edits.add(SHEET_INSTRUMENTATION_LOG, record)

    def undecide(self, describe: Callable[[CatalogContent], UndecidedChange]) -> None:
        """判斷不了的一處，頁上原樣留著；describe 等全部的頁都收完，以收進之後的譜庫內容寫出怎麼了、有哪些選擇"""
        self.found.waiting.append((self.page.title, describe))

    def now(self, content: CatalogContent, row: PageRow) -> PageRow:
        """一列在 content 裡的樣子；還沒有版本的曲目有了第一個版本時是那個版本的列"""
        rows = self.rows_of(content)
        return rows.get(row.id) or next((other for other in rows.values() if other.piece_id == row.piece_id), row)

    def accept(
        self, group: Sequence[EditedCell], after: CatalogContent, now_ids: Mapping[str, str],
        notes: Tuple[TakenNote, ...] = (), folder_of: str = "",
    ) -> None:
        """這一個改動收進了：記下每一格收進之後的內容；譜庫的值真的變了才算一處修改（例如「4.5」寫成「4:30」不算）

        Args:
            group: 改了它的每一格
            after: 收進之後的譜庫內容
            now_ids: 收進之後編號換了的列（還沒有版本的曲目收進第一個版本時）：原本的編號 → 現在的
            notes: 連帶做的事
            folder_of: 見 TakenCell
        """
        rows = self.rows_of(after)
        accepted = self.found.accepted_on(self.page)
        for edit in group:
            accepted[(edit.shown.id, edit.column.key)] = rows[now_ids.get(edit.row.id, edit.row.id)].cells[edit.column.key]
        first = group[0]
        old, new = first.row.cells[first.column.key], accepted[(first.shown.id, first.column.key)]
        if cell_identity(first.column, old) != cell_identity(first.column, new):
            spot = self.spot(first.row, first.shown.id, first.column, after)
            now = rows[now_ids.get(first.row.id, first.row.id)].piece_id
            self.found.taken.append(TakenCell(
                spot, old.displayed, new.displayed, notes, folder_of, now if now != first.row.piece_id else "",
            ))

    def accept_added(
        self, new: NewRow, row_id: str, kind: AddedKind, after: CatalogContent, listed: Collection[str],
        texts: Mapping[str, str] = {}, notes: Tuple[TakenNote, ...] = (), left: Mapping[str, UndecidedKind] = {},
        filled: Collection[str] = (), ignored: Mapping[str, str] = {},
    ) -> None:
        """人新增的一列登記好了：記下它的每一格收進之後的內容、看不懂的格子，與要讓人看到的

        Args:
            new: 人新增的那一列
            row_id: 登記好的那一筆在頁上的編號
            kind: 登記成什麼
            after: 收進之後的譜庫內容
            listed: 「查看」裡寫出來的欄（鍵），空白的不寫
            texts: 欄的鍵 → 「查看」裡的寫法跟頁上不同的
            notes: 連帶做的事
            left: 沒收、等人選的欄 → 為什麼；跟譜庫的值不同的當成不知道上次寫的是什麼，下次才不會被當成人改的
            filled: 替既有的那一筆補上的欄：各算一處修改
            ignored: 這一筆沒有的欄 → 原因：當成看不懂
        """
        row, shown = self.rows_of(after)[row_id], replace(new.shown, id=row_id)
        disputed = frozenset(key for key, why in left.items() if why is UndecidedKind.BOTH_CHANGED)
        self.found.registered_on(self.page)[row_id] = RegisteredRow(shown, disputed)
        accepted = self.found.accepted_on(self.page)
        fields = []
        for column in editable_columns(self.page):
            key, value = column.key, row.cells[column.key].displayed
            if column in new.unread or key in ignored:
                self.unreadable(
                    self.spot(row, row_id, column, after), shown.cells[key], value, column, new=True, hint=ignored.get(key, ""),
                )
            elif key not in left:
                accepted[(row_id, key)] = row.cells[key]
                if key in filled:
                    self.found.taken.append(TakenCell(self.spot(row, row_id, column, after), "", value))
                elif key in listed and value:
                    fields.append((in_language(column.names, after.locale), texts.get(key, value)))
        self.found.added.append(AddedRow(
            self.spot(row, row_id, content=after), kind, tuple(fields), notes, new.shown.id,
        ))

    def rows_of(self, after: CatalogContent) -> Dict[str, PageRow]:
        """收進之後頁上應該有的每一列（編號 → 列）"""
        if self._after is None or self._after[0] is not after:
            self._after = (after, {row.id: row for row in self.page.rows(after)})
        return self._after[1]

    def added_spot(self, shown: ShownRow, column: Optional[PageColumn] = None) -> PageSpot:
        """人新增、還沒登記的一列：哪一筆寫填的曲名，沒填時寫第幾列"""
        return PageSpot(
            self.page.title, shown.id, column.key if column else "", "",
            shown.cells[self.page.title_key].text.strip() or t("take_in.row", number=shown.number),
            self.page.record(shown.cells) if self.page.record else "",
            column=in_language(column.names, self.content.locale) if column else "",
        )

    def spot(
        self, row: PageRow, row_id: str, column: Optional[PageColumn] = None, content: Optional[CatalogContent] = None,
    ) -> PageSpot:
        """頁上的一處，row_id 是那一列在頁上的編號；曲目總覽的列在曲目有兩個以上版本時寫出是哪個版本。
        content 是照哪一份譜庫內容寫，省略時是收進之前的"""
        if self.page.record is not None:
            record = self.page.record((self.rows_of(content).get(row.id, row) if content else row).cells)
        else:
            editions = (content or self.content).editions_of.get(row.piece_id, [])
            edition = next((edition for edition in editions if edition.id == row.id), None)
            record = link_edition_text(edition, editions, (content or self.content).locale) if edition else ""
        content = content or self.content
        # 不屬於哪一首的（樂器）寫它自己的名稱，那一首已經刪掉的照頁上寫的
        title = content.piece_texts.get(row.piece_id) or row.cells[self.page.title_key].displayed
        return PageSpot(
            self.page.title, row_id, column.key if column else "", row.piece_id,
            title, record, in_language(column.names, content.locale) if column else "",
        )


def _how_to_write(column: PageColumn, locale: str) -> str:
    """一欄該怎麼寫：欄名的說明，沒有說明時是固定的選項；都沒有時為空字串"""
    return in_language(column.notes, locale) if column.notes else t_in(locale, "take_in.separator").join(
        in_language(names, locale) for names in column.choices
    )


def _read(cell: LinkedText, reader: Callable[[LinkedText], object]) -> object:
    """以 reader 讀一格；公式一律看不懂

    Raises:
        ValueError: 看不懂
    """
    if cell.formula:
        raise ValueError(f"a formula: {cell.text}")
    return reader(cell)


def _means(cell: LinkedText, reader: Callable[[LinkedText], object], value: object) -> bool:
    """譜庫的一格讀出來是不是 value；譜庫裡的也看不懂時（例如在泠靈裡填的日期）不是"""
    try:
        return _read(cell, reader) == value
    except ValueError:
        return False


def _same_as(kept: LinkedText) -> Callable[[LinkedText], str]:
    """不能在頁上改的欄：只有前後空白不同時算沒改，其餘看不懂"""
    def read(cell: LinkedText) -> str:
        """跟 kept 相同時交回文字"""
        if cell.text.strip() != kept.text:
            raise ValueError(f"not changed here: {cell.text}")
        return kept.text
    return read


def _text(cell: LinkedText) -> str:
    """一般的欄：去掉前後空白的文字"""
    return cell.text.strip()


def required_text(cell: LinkedText) -> str:
    """必填的欄：空白時看不懂"""
    if not cell.text.strip():
        raise ValueError("a required cell is blank")
    return cell.text.strip()


def yes_or_no(cell: LinkedText) -> str:
    """是非欄：是存成 CATALOG_TRUE，不是與空白存成空字串；兩種都不是時看不懂"""
    typed = cell.text.strip()
    if is_true(typed) or typed.upper() in _TICKS:
        return CATALOG_TRUE
    if typed and typed.upper() not in _NO:
        raise ValueError(f"neither yes nor no: {typed}")
    return ""


def drive_link(cell: LinkedText) -> str:
    """連結欄：指到的 Drive ID，清空時為空字串；有字卻不是 Drive 的連結時看不懂"""
    folder_id = drive_id_of(cell)
    if not folder_id and (cell.text.strip() or cell.url):
        raise ValueError(f"not a Drive link: {cell.text}")
    return folder_id


def revert(cells: Sequence[Typed]) -> Choice:
    """改回原本的：補打原本的內容；只有一欄、有內容時按鈕上寫出來"""
    single = cells[0].cell if len({cell.key for cell in cells}) == 1 else LinkedText()
    text = phrase("decide.revert_to", value=_quoted(single)) if single.displayed else phrase("decide.revert")
    return Choice(text, tuple(cells))


def relink(row_id: str, key: str, hint: str) -> Choice:
    """換一個連結；hint 是欄位的提示（字串鍵）"""
    return Choice(
        phrase("decide.relink"), (Typed(row_id, key, field=key),),
        (ChoiceField(key, phrase("decide.field.link"), phrase(hint), link=True),),
    )


def pick_one(row_id: str, key: str, text: Phrase, label: Phrase, options: Tuple[str, ...]) -> List[Choice]:
    """從選單挑一個、補打在那一格的選擇；沒有可以挑的時沒有這個選擇"""
    if not options:
        return []
    return [Choice(text, (Typed(row_id, key, field=key),), (ChoiceField(key, label, phrase("decide.hint.pick"), options),))]


def _quoted(cell: LinkedText) -> Phrase:
    """按鈕上寫出一格的內容：加引號，太長時只寫開頭"""
    text = cell.displayed
    if not text:
        return phrase("catalog.list.blank")
    return phrase("decide.quoted", text=text if len(text) <= _QUOTED else text[:_QUOTED] + "…")
