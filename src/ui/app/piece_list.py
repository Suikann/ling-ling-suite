# -*- coding: utf-8 -*-
"""
曲目清單：譜庫最左邊那一欄，一首一列

最上面找曲目與「匯入」，下面一排是怎麼排、要不要只看缺譜的。每一列第一行曲名、第二行作曲家，缺譜的在右下寫缺幾份；
靠樂章找到的，第一行寫到那個樂章，點了打開它。怎麼比對、怎麼排在 core/piece_search.py。

匯入頁改到一半、還沒放進譜庫的排在最前面，點了回到匯入頁；打字時跟其他的一樣要對得上才列，只看缺譜的時候照列：
還沒進譜庫，說不上缺不缺，藏起來會以為不見了。
"""
from dataclasses import dataclass
from typing import Any, Callable, List, NamedTuple, Optional, Sequence, Union
from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QFont
from core.catalog_view import CatalogView, Lendable, PieceEntry
from core.import_draft import ImportDraft
from core.locale import phrase, t, written
from core.piece_search import Found, PieceOrder, PieceSearch
from ui.app import look
from ui.app.parts import Choice, PushButton, SearchField, Switch, Text, Words, beside, open_menu, row
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState, about_and_warning, search_in, width_of
from ui.app.side_list import SideList

# 曲名與第二行，離列的上下緣多遠
_EDGE = 4
_ORDERS = tuple((order, phrase(f"library.order.{order.value}")) for order in PieceOrder)


class PieceKey(NamedTuple):
    """清單的一列打開什麼：曲目的編號；靠樂章找到的連同樂章的編號"""
    piece_id: str
    movement_id: str = ""


@dataclass(frozen=True)
class _Waiting:
    """還沒匯入的一首：曲名（連同樂章），有幾份要人看一下，是不是先建曲目，是不是沒有可以放的譜"""
    title: Words
    doubts: int = 0
    is_blank: bool = False
    is_empty: bool = False


# 第二行放不下時，作曲家至少分到幾成：同名的曲目靠它分
_COMPOSER_SHARE = 0.4


class _PiecePainter(RowPainter):
    """一首：曲名、作曲家、幾個樂章、缺幾份；還沒匯入的寫「還沒匯入」"""

    def height(self, _data: Union[Found, _Waiting]) -> int:
        """每一列都一樣高"""
        return look.PIECE_ROW

    def texts(self, data: Union[Found, _Waiting], box: QRectF, state: RowState) -> List[Drawn]:
        """第一行曲名；第二行左邊作曲家、幾個樂章（放不下就不寫）與不可外借，右邊缺幾份"""
        inside = box.adjusted(look.INSET, _EDGE, -look.INSET, -_EDGE)
        title = QRectF(inside.left(), inside.top(), inside.width(), 22)
        below = QRectF(inside.left(), inside.bottom() - 20, inside.width(), 20)
        color = "on_selected" if state.chosen else "text"
        texts = [Drawn(written(data.title), title, color, weight=QFont.Medium, short=True)]
        if isinstance(data, _Waiting):
            if data.doubts or data.is_empty:
                words = t("import.waiting.empty") if data.is_empty else t("import.waiting.doubts", count=data.doubts)
                texts.append(self._corner(words, below))
            return [*texts, Drawn(t("import.blank.waiting" if data.is_blank else "import.waiting"), below, "accent_text", look.CAPTION_SIZE, short=True)]
        if data.missing:
            texts.append(self._corner(t("library.missing", count=data.missing), below))
        composer, movements = data.piece.composer or t("library.no_composer"), len(data.piece.movements) if not data.movement else 0
        count = phrase("library.movements", count=movements) if movements > 1 else ""
        loan = {Lendable.NONE: phrase("loans.closed"), Lendable.SOME: phrase("loans.closed.some")}.get(data.piece.lendable, "")
        longer = written(beside(composer, count, loan))
        if width_of(longer, self.font(), look.CAPTION_SIZE) <= below.width():
            return [*texts, Drawn(longer, below, "muted", look.CAPTION_SIZE)]
        return [*texts, *about_and_warning(composer, written(loan), below, self.font(), _COMPOSER_SHARE, "muted")]

    def _corner(self, words: str, below: QRectF) -> Drawn:
        """第二行右邊要注意的；左邊能用的範圍跟著縮

        Args:
            words: 寫什麼
            below: 第二行的範圍，右邊縮到剩下的
        """
        width = width_of(words, self.font(), look.CAPTION_SIZE)
        corner = QRectF(below.right() - width, below.top(), width, below.height())
        below.setRight(below.right() - width - look.GAP)
        return Drawn(words, corner, "warn", look.CAPTION_SIZE, align=Qt.AlignRight)


class PieceList(SideList):
    """曲目清單那一欄"""

    opened = Signal(object)  # 人點了一首：PieceKey，還沒匯入的是它的 ImportDraft

    def __init__(
        self, choose_files: Callable[[], Any], choose_folder: Callable[[], Any], add_blank: Callable[[], Any], folded: bool = False,
    ):
        """
        Args:
            choose_files: 「匯入」選單的「選檔案…」做什麼
            choose_folder: 「選資料夾…」做什麼
            add_blank: 「還沒有譜，先建曲目」做什麼
            folded: 一開始是不是收著（SideList）
        """
        self._sources = (
            (phrase("import.files"), choose_files), (phrase("import.folder"), choose_folder), None, (phrase("import.blank"), add_blank),
        )
        self._view: Optional[CatalogView] = None
        self._pieces, self._waiting = PieceSearch(()), ()
        self._opened: Union[PieceKey, ImportDraft, None] = None
        self._import = PushButton(phrase("import.title"), self._open_sources, icon_name="plus")
        self._words = SearchField(phrase("library.find"))
        self._order = Choice(phrase("library.order"), _ORDERS, PieceOrder.TITLE, quiet=True)
        self._only_missing = Switch(phrase("library.only_missing"), lambda _on: self._write())
        self._none = Text("", "muted")
        self._list = DrawnList(phrase("library.pieces"), _PiecePainter)
        self._filters, self._more_filters = row(self._order, None, self._only_missing), row()
        self._filters.setContentsMargins(look.PAD - look.INSET, 0, look.PAD, look.FILTER_GAP)
        super().__init__(
            phrase("library.list"), self._import,
            (self._filters, self._more_filters, row(self._none, margin=look.PAD), self._list), self._words, folded,
        )
        search_in(self._words, self._list, self._write)
        self._order.chosen.connect(lambda _order: self._write())
        self._list.picked.connect(self.opened)

    # --- 內容 ---

    def show_pieces(self, view: CatalogView, waiting: Sequence[ImportDraft], opened: Union[PieceKey, ImportDraft, None]):
        """列出還沒匯入的與譜庫的每一首；打的字、怎麼排、只看缺譜的都照舊

        Args:
            view: 現在的譜庫
            waiting: 匯入頁改到一半的，依放進來的先後
            opened: 打開的是哪一首；沒有時為 None
        """
        if view is not self._view:
            self._view, self._pieces = view, PieceSearch(view.pieces)
        self._waiting, self._opened = tuple(waiting), opened
        self._write()

    def show_open(self, opened: Union[PieceKey, ImportDraft]):
        """標出打開的那一首，捲到看得到"""
        self._opened = opened
        self._list.choose(self._chosen_among([self._list.line(row) for row in range(self._list.count())]))

    def reveal(self):
        """打開的那一首剛放進來，要看得到：打的字擋住它就清掉，「缺譜的」擋住它就關掉"""
        words, only_missing = self._words.text().strip(), self._only_missing.isChecked()
        for kept, still_only in ((words, only_missing), ("", only_missing), (words, False), ("", False)):
            lines = self._lines(kept, still_only)
            if any(line.key == self._chosen_among(lines) for line in lines):
                break
        if kept != words:
            self._words.clear()
        self._only_missing.setChecked(still_only)
        self._write()
        self._list.choose(self._list.chosen())

    def set_import(self, allowed: bool, reading: bool = False):
        """「匯入」按不按得下去

        Args:
            allowed: 可以匯入
            reading: 正在讀選好的檔
        """
        self._import.setEnabled(allowed and not reading)
        self._import.set_words(phrase("import.reading" if reading else "import.title"))

    def _write(self):
        """照打的字、怎麼排與只看缺譜的，重寫每一列"""
        words, only_missing = self._words.text().strip(), self._only_missing.isChecked()
        lines = self._lines(words, only_missing)
        self._list.fill(lines, self._chosen_among(lines))
        self._none.set_words(phrase(
            "library.none_missing" if not words else "library.none_found_missing" if only_missing else "library.none_found",
        ))
        self._none.setVisible(not lines and bool(words or only_missing))

    def _lines(self, words: str, only_missing: bool) -> List[Line]:
        """打這些字、只看缺譜的或看全部時，由上到下的每一列"""
        return [*self._waiting_lines(words), *(
            Line(PieceKey(found.piece.id, found.movement.id if found.movement else ""), found, found.title)
            for found in self._pieces.found(words, self._order.value(), only_missing)
        )]

    def _waiting_lines(self, words: str) -> List[Line]:
        """還沒匯入的每一列，照放進來的先後；有打字時只列對得上的"""
        drafts = {str(place): draft for place, draft in enumerate(self._waiting)}
        search = PieceSearch([PieceEntry(place, draft.full_title, draft.composer, 0) for place, draft in drafts.items()])
        fitting = {found.piece.id for found in search.found(words)}
        titles = {place: draft.full_title or phrase("import.untitled") for place, draft in drafts.items()}
        return [
            Line(drafts[place], _Waiting(title, draft.doubts, draft.is_blank, not draft.is_blank and not draft.has_scores), title)
            for place, title in titles.items() if place in fitting for draft in [drafts[place]]
        ]

    def _chosen_among(self, lines: Sequence[Line]) -> Union[PieceKey, ImportDraft, None]:
        """這些列裡哪一列亮著（key）：打開的那個樂章，沒有它時是它所屬的那一首"""
        if not isinstance(self._opened, PieceKey) or any(line.key == self._opened for line in lines):
            return self._opened
        return PieceKey(self._opened.piece_id)

    # --- 人的操作 ---

    def _open_sources(self):
        """打開「匯入」的選單"""
        open_menu(self._import, QPoint(0, self._import.height()), self._sources)

    # --- 版面 ---

    def fit_inside(self, room: int):
        """怎麼排與「缺譜的」一排放不下時，「缺譜的」到下一排"""
        super().fit_inside(room)
        needed = self._order.sizeHint().width() - look.INSET + look.GAP + self._only_missing.sizeHint().width()
        home = self._filters if needed <= room else self._more_filters
        if home.indexOf(self._only_missing) < 0:
            home.addWidget(self._only_missing)
            below = look.FILTER_GAP if self._more_filters.count() else 0
            self._more_filters.setContentsMargins(look.PAD, 0, look.PAD, below)
