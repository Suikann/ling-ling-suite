# -*- coding: utf-8 -*-
"""
人在編制與分譜、演出、外借三頁填的曲名與版本是哪一首、哪個版本（Titles），既有的列改了這兩欄時改成指著哪裡（repointed）

先照人打字時看到的寫法（工作表「選單」），再照曲名與現在的顯示文字，都不看前後空白與大小寫；剛好一首才算對到，
其餘等人選。曲目總覽先收，同一次新登記的曲目與改了名稱的版本也對得到。

使用範例：
    from core.catalog_take_in_titles import Titles
    titles = Titles(turn)
    piece_id = titles.piece(row.shown, "花好月圓")          # 對不到時為 None，已經記成等人選
    edition_id = titles.edition(row.shown, piece_id, "甲版")
"""
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from core.catalog_constants import SHEET_MENU, SHEET_OVERVIEW
from core.catalog_decisions import Choice, Typed, UndecidedChange, UndecidedKind
from core.catalog_display import piece_folder_name, text_key
from core.catalog_models import Edition, Piece
from core.catalog_page_compare import ShownRow
from core.catalog_pages import CatalogContent, LinkedText, PageRow
from core.catalog_take_in_turn import EditedCell, Turn, pick_one
from core.constants import LOCALE_EN, LOCALE_ZH_TW
from core.locale import phrase, t, t_in


def _with_origin(piece: Piece, content: CatalogContent, locale: str) -> str:
    """一首曲目一定帶著編曲者、作曲家或區別的寫法；都沒有時寫明沒寫作曲家"""
    text = piece_folder_name(piece, list(content.composers.values()), locale)
    return t_in(locale, "take_in.no_composer", title=text) if text_key(text) == text_key(piece.title) else text


@dataclass(frozen=True)
class Pointed:
    """頁上一列（一場演出、一筆外借）指著哪一首的哪個版本"""
    piece_id: str
    edition_id: str


class Titles:
    """把人在「曲名」「版本」欄打的字對到譜庫裡的曲目與版本，先照人打字時看到的寫法"""

    def __init__(self, turn: Turn):
        """
        Args:
            turn: 這次收進；曲目總覽已經收好了
        """
        content = turn.content
        self._turn = turn
        self._content = content
        self._editions_of = {piece_id: list(editions) for piece_id, editions in content.editions_of.items()}
        # 曲名；選單寫著的（上次寫的，人挑的時候看到的），與現在的顯示文字、等人選時的寫法（兩種欄位語言的都認）
        self._bare: Dict[str, List[str]] = {}
        self._seen: Dict[str, List[str]] = {}
        self._texts: Dict[str, List[str]] = {}
        pieces = {piece.id for piece in content.pieces}
        for row in turn.edits.tables.get(SHEET_MENU, [])[1:]:
            if len(row) > 1 and row[0] in pieces:
                self._seen.setdefault(text_key(row[1]), []).append(row[0])
        for piece in content.pieces:
            self._bare.setdefault(text_key(piece.title), []).append(piece.id)
            texts = {content.piece_texts[piece.id], content.translated_texts[piece.id]}
            texts |= {_with_origin(piece, content, locale) for locale in (LOCALE_ZH_TW, LOCALE_EN)}
            for text in {text_key(text) for text in texts}:
                self._texts.setdefault(text, []).append(piece.id)
        # 同一次在曲目總覽改了名稱的版本，改之前的名稱
        self._former_labels = {
            cell.spot.row_id: cell.old for cell in turn.found.taken
            if cell.spot.page == SHEET_OVERVIEW and cell.spot.key == "label"
        }

    def piece(self, shown: ShownRow, text: str, row: Optional[PageRow] = None) -> Optional[str]:
        """頁上一列填的曲名是哪一首（編號）；對不到，或分不出是哪一首時為 None，等人選

        Args:
            shown: 頁上的那一列
            text: 填的曲名
            row: 既有的那一列；新增的為 None
        """
        found = self._pieces(text)
        if len(found) == 1:
            return found[0]
        self._ask_which_piece(shown, text, found, row)
        return None

    def edition(
        self, shown: ShownRow, piece_id: str, label: str, row: Optional[PageRow] = None, needed: bool = False,
    ) -> Optional[str]:
        """頁上一列填的版本是哪一個（編號）；沒填時是不寫版本（空字串），對不到或有幾個同名的時為 None，等人選

        Args:
            shown: 頁上的那一列
            piece_id: 哪首曲目
            label: 填的版本
            row: 既有的那一列；新增的為 None
            needed: 一定要知道是哪個版本（編制與分譜）：沒填時是唯一的那個，有兩個以上版本時要問
        """
        if needed and not text_key(label):
            editions = self.editions_of(piece_id)
            found = [editions[0].id] if len(editions) == 1 else []
        else:
            found = self._editions(piece_id, label)
        if len(found) == 1:
            return found[0]
        self._ask_which_edition(shown, piece_id, label, len(found), row, needed)
        return None

    def still_there(self, piece_id: str, text: str) -> Optional[str]:
        """一列指著的曲目現在是哪一首（編號）：還在的就是它，已經刪掉的照頁上寫的曲名找剛好一首還在的；找不到時為 None

        Args:
            piece_id: 指著的曲目；指著的版本已經刪掉、不知道是哪一首的是空字串
            text: 頁上寫的曲名
        """
        if piece_id in self._content.piece_texts:
            return piece_id
        found = self._pieces(text)
        return found[0] if len(found) == 1 else None

    def editions_of(self, piece_id: str) -> List[Edition]:
        """一首曲目的版本，含 add_edition 加的"""
        return self._editions_of.get(piece_id, [])

    def add_edition(self, edition: Edition) -> None:
        """這次新增的版本，之後的列也對得到"""
        self._editions_of.setdefault(edition.piece_id, []).append(edition)

    def _pieces(self, text: str) -> List[str]:
        """叫 text 的曲目（編號）；對不到時為空的，分不出是哪一首時有好幾首

        只寫曲名、而有兩首以上叫這個曲名的一律分不出來，選單上有一首剛好就這樣寫也一樣：人不一定是從選單挑的。選單上這樣寫的
        那首改了名稱、又有另一首叫這個曲名時也是。
        """
        key = text_key(text)
        bare, seen = self._bare.get(key, []), self._seen.get(key, [])
        return bare if len(bare) > 1 else list(dict.fromkeys(seen + bare)) or self._texts.get(key, [])

    def _option(self, piece: Piece) -> str:
        """等人選是哪一首時，選單列的一首曲目的寫法：顯示文字；只這樣寫還分不出來時寫明編曲者或作曲家，都沒有時寫明沒有"""
        text = self._content.piece_texts[piece.id]
        return text if self._pieces(text) in ([], [piece.id]) else _with_origin(piece, self._content, self._content.locale)

    def _editions(self, piece_id: str, label: str) -> List[str]:
        """曲目的版本裡叫 label 的（編號）；沒填時是不寫版本（空字串）"""
        if not text_key(label):
            return [""]
        labels = {edition.id: edition.edition_label for edition in self.editions_of(piece_id)}
        for names in ({**labels, **{key: old for key, old in self._former_labels.items() if key in labels}}, labels):
            found = [edition_id for edition_id, name in names.items() if text_key(name) == text_key(label)]
            if found:
                return found
        return []

    def clash(self, edit: EditedCell, pointed: Pointed, last: Optional[LinkedText]) -> bool:
        """一列（一場演出、一筆外借）的曲名或版本，譜庫是不是真的也改成別的了；只是那首曲目或那個版本改了名稱、寫法跟著變的不算

        Args:
            edit: 人改的那一格
            pointed: 譜庫裡的那一列指著哪一首、哪個版本
            last: 上次寫進頁的內容；不知道時為 None
        """
        if not edit.clash:
            return False
        if edit.column.key == "piece":
            now, named = pointed.piece_id, self._pieces
        else:
            now, named = pointed.edition_id, lambda text: self._editions(pointed.piece_id, text)
        return named(str(edit.value)) != [now] and (last is None or now not in named(last.text))

    def _ask_which_piece(self, shown: ShownRow, text: str, pieces: Sequence[str], row: Optional[PageRow]) -> None:
        """曲名對不到，或對到兩首以上，等人選：是哪一首，或不要這一列（既有的改回原本的）

        Args:
            shown: 頁上的那一列
            text: 填的曲名
            pieces: 對到的曲目；對不到時為空的
            row: 既有的那一列；新增的為 None
        """
        typed = text.strip()
        # 選單上這樣寫的先不改寫：選之前再打開，這樣寫仍是同一個意思
        self._turn.found.menu_kept.update(self._seen.get(text_key(typed), []))

        def describe(content: CatalogContent) -> UndecidedChange:
            """選單列對到的那幾首，對不到時列全部；寫法完全相同、挑了也分不出來的不列"""
            texts = [self._option(piece) for piece in content.pieces]
            keys = [text_key(text) for text in texts]
            options = tuple(
                text for piece, text, key in zip(content.pieces, texts, keys)
                if key and keys.count(key) == 1 and (piece.id in pieces or not pieces)
            )
            same = all(text_key(piece.title) == text_key(typed) for piece in content.pieces if piece.id in pieces)
            reason = phrase("decide.why.title_unknown", title=typed) if not pieces else phrase(
                "decide.why.title_shared" if same else "decide.why.title_moved", count=len(pieces), title=typed,
            )
            return self._turn.unplaced(
                shown, row, content, UndecidedKind.UNKNOWN_PIECE, "piece", reason,
                pick_one(shown.id, "piece", phrase("decide.this_piece"), phrase("decide.field.piece"), options), ("piece",),
            )
        self._turn.undecide(describe)

    def _ask_which_edition(
        self, shown: ShownRow, piece_id: str, label: str, count: int, row: Optional[PageRow], needed: bool,
    ) -> None:
        """版本對不到，或那首有幾個同名的，等人選：是哪個版本、留空，或不要這一列（既有的改回原本的）

        Args:
            shown: 頁上的那一列
            piece_id: 對到的曲目
            label: 填的版本
            count: 對到幾個版本
            row: 既有的那一列；新增的為 None
            needed: 同 edition；有兩個以上版本時不能選留空
        """
        typed = label.strip()

        def describe(content: CatalogContent) -> UndecidedChange:
            """選單列那首有名稱的版本"""
            labels = [edition.edition_label.strip() for edition in content.editions_of.get(piece_id, [])]
            keys = [text_key(label) for label in labels]
            blank = [] if needed and len(labels) > 1 else [Choice(phrase("decide.no_edition"), (Typed(shown.id, "label"),))]
            options = tuple(label for label, key in zip(labels, keys) if key and keys.count(key) == 1)
            this_edition = pick_one(
                shown.id, "label", phrase("decide.this_edition"), phrase("decide.field.this_edition"), options,
            )
            return self._turn.unplaced(
                shown, row, content, UndecidedKind.UNKNOWN_EDITION, "label",
                phrase("decide.why.edition_shared" if count else "decide.why.edition_unknown",
                       title=content.piece_texts.get(piece_id, ""), name=typed) if typed else phrase("decide.why.edition_unsaid"),
                [*this_edition, *blank], ("piece", "label"),
            )
        self._turn.undecide(describe)


def repointed(
    turn: Turn, titles: Titles, edits: Iterable[EditedCell], now: Mapping[str, Pointed],
    edition_of: Callable[[ShownRow, str, str, PageRow], Optional[str]],
) -> Dict[str, Tuple[Pointed, Tuple[EditedCell, ...]]]:
    """既有的列改了曲名或版本的，改成哪一首的哪個版本；對不上的等人選，曲名與版本都先不收

    改了曲名、沒改版本時，版本照頁上寫的在新的曲目裡找。沒改曲名、而原本的那一首已經刪掉時，照頁上寫的曲名找還在的；接不上的
    當成看不懂，打的字留著。

    Args:
        turn: 這次收進
        titles: 對曲名與版本的
        edits: 改了的曲名與版本
        now: 頁上每一列的編號 → 譜庫裡現在指著的
        edition_of: 填的版本是哪一個，引數與回傳同 Titles.edition

    Returns:
        對得上的列的編號 → 改成指著哪裡，與改了的格子
    """
    of_row: Dict[str, Dict[str, EditedCell]] = {}
    for edit in edits:
        of_row.setdefault(edit.row.id, {})[edit.column.key] = edit
    found = {}
    for row_id, typed in of_row.items():
        before, first = now[row_id], next(iter(typed.values()))
        piece_id: Optional[str]
        record = turn.record_of(first.shown.id)
        last = record.cells if record else {}
        clashing = [edit for edit in typed.values() if titles.clash(edit, before, last.get(edit.column.key))]
        for edit in clashing:
            turn.ask_which_value(
                UndecidedKind.BOTH_CHANGED, edit.column, [(edit.row, edit.shown.cells[edit.column.key])], shared=False,
            )
        if clashing:
            continue
        if "piece" in typed:
            piece_id = titles.piece(first.shown, str(typed["piece"].value), first.row)
        else:
            piece_id = titles.still_there(before.piece_id, first.shown.cells["piece"].text)
            if piece_id is None:
                turn.refuse(first, t("take_in.no_piece"))
        if piece_id is None:
            continue
        edition_id: Optional[str] = before.edition_id
        if "label" in typed or piece_id != before.piece_id:
            label = first.shown.cells["label"]
            edition_id = edition_of(first.shown, piece_id, "" if label.formula else label.text, first.row)
        if edition_id is not None:
            found[row_id] = Pointed(piece_id, edition_id), tuple(typed.values())
    return found
