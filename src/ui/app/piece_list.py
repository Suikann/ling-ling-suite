# -*- coding: utf-8 -*-
"""
曲目清單：譜庫最左邊那一欄，一首一列

最上面找曲目與「匯入」，下面一排是怎麼排、要不要只看缺譜的。每一列第一行曲名、第二行作曲家，缺譜的在右下寫缺幾份；
靠樂章找到的，第一行寫到那個樂章，點了打開它。怎麼比對、怎麼排在 core/piece_search.py。

匯入頁改到一半、還沒放進譜庫的排在最前面，點了回到匯入頁；打字時跟其他的一樣要對得上才列，只看缺譜的時候照列：
還沒進譜庫，說不上缺不缺，藏起來會以為不見了。
"""
from dataclasses import dataclass
from typing import Any, Callable, List, NamedTuple, Optional, Sequence, Set, Union
from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QFont
from core.catalog_view import CatalogView, PieceEntry
from core.import_draft import ImportDraft
from core.locale import phrase, t, written
from core.piece_search import Found, PieceOrder, PieceSearch
from ui.app import look
from ui.app.parts import Choice, Field, PushButton, Switch, Text, Words, beside, open_menu, row
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState, width_of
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
    """還沒匯入的一首：曲名"""
    title: Words


class _PiecePainter(RowPainter):
    """一首：曲名、作曲家、幾個樂章、缺幾份；還沒匯入的寫「還沒匯入」"""

    def height(self, _data: Union[Found, _Waiting]) -> int:
        """每一列都一樣高"""
        return look.PIECE_ROW

    def texts(self, data: Union[Found, _Waiting], box: QRectF, state: RowState) -> List[Drawn]:
        """第一行曲名；第二行左邊作曲家、右邊缺幾份"""
        inside = box.adjusted(look.INSET, _EDGE, -look.INSET, -_EDGE)
        title = QRectF(inside.left(), inside.top(), inside.width(), 22)
        below = QRectF(inside.left(), inside.bottom() - 20, inside.width(), 20)
        color = "on_selected" if state.chosen else "text"
        texts = [Drawn(written(data.title), title, color, weight=QFont.Medium, short=True)]
        if isinstance(data, _Waiting):
            return [*texts, Drawn(t("import.waiting"), below, "accent_text", look.CAPTION_SIZE)]
        piece = data.piece
        if piece.missing:
            words = t("library.missing", count=piece.missing)
            width = width_of(words, self.font(), look.CAPTION_SIZE)
            corner = QRectF(below.right() - width, below.top(), width, below.height())
            texts.append(Drawn(words, corner, "warn", look.CAPTION_SIZE, align=Qt.AlignRight))
            below.setRight(below.right() - width - look.GAP)
        movements = len(piece.movements) if not data.movement else 0
        about = beside(
            piece.composer or phrase("library.no_composer"),
            phrase("library.movements", count=movements) if movements > 1 else "",
        )
        return [*texts, Drawn(written(about), below, "muted", look.CAPTION_SIZE, short=True)]


class _SearchField(Field):
    """找曲目：按下鍵到清單"""

    left = Signal()

    def keyPressEvent(self, event):
        """下鍵離開欄位"""
        if event.key() == Qt.Key_Down:
            self.left.emit()
        else:
            super().keyPressEvent(event)


class PieceList(SideList):
    """曲目清單那一欄"""

    opened = Signal(object)  # 人點了一首：PieceKey，還沒匯入的是它的 ImportDraft

    def __init__(self, choose_files: Callable[[], Any], choose_folder: Callable[[], Any], folded: bool = False):
        """
        Args:
            choose_files: 「匯入」選單的「選檔案…」做什麼
            choose_folder: 「選資料夾…」做什麼
            folded: 一開始是不是收著（SideList）
        """
        self._sources = ((phrase("import.files"), choose_files), (phrase("import.folder"), choose_folder))
        self._view: Optional[CatalogView] = None
        self._pieces, self._waiting = PieceSearch(()), ()
        self._opened: Union[PieceKey, ImportDraft, None] = None
        self._keys: Set[PieceKey] = set()  # 現在列出來的曲目與樂章
        self._import = PushButton(phrase("import.title"), self._open_sources, icon_name="plus")
        self._words = _SearchField(phrase("library.find"), self._typed, phrase("library.find"))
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
        self._words.left.connect(self._go_to_list)
        self._words.returnPressed.connect(self._open_first)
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
        self._list.choose(self._chosen())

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
        lines = [*self._waiting_lines(words), *(
            Line(PieceKey(found.piece.id, found.movement.id if found.movement else ""), found, found.title)
            for found in self._pieces.found(words, self._order.value(), only_missing)
        )]
        self._keys = {line.key for line in lines if isinstance(line.key, PieceKey)}
        self._list.fill(lines, self._chosen())
        self._none.set_words(phrase("library.none_found" if words else "library.none_missing"))
        self._none.setVisible(not lines and bool(words or only_missing))

    def _waiting_lines(self, words: str) -> List[Line]:
        """還沒匯入的每一列，照放進來的先後；有打字時只列對得上的"""
        drafts = {str(place): draft for place, draft in enumerate(self._waiting)}
        search = PieceSearch([PieceEntry(place, draft.title, draft.composer, 0) for place, draft in drafts.items()])
        fitting = {found.piece.id for found in search.found(words)}
        titles = {place: draft.title.strip() or phrase("import.untitled") for place, draft in drafts.items()}
        return [Line(drafts[place], _Waiting(title), title) for place, title in titles.items() if place in fitting]

    def _chosen(self) -> Union[PieceKey, ImportDraft, None]:
        """哪一列亮著：打開的那個樂章，或它所屬的那一首；清單上是別的樂章時沒有"""
        if not isinstance(self._opened, PieceKey) or self._opened in self._keys:
            return self._opened
        return PieceKey(self._opened.piece_id)

    # --- 人的操作 ---

    def _typed(self, words: str):
        """打了一個字：最像的在最上面；清掉就捲回打開的那一首"""
        self._write()
        if words.strip():
            self._list.scrollToTop()
        else:
            self._list.choose(self._chosen())

    def _open_first(self):
        """打字之後按 Enter：打開最像的那一首"""
        if self._words.text().strip() and self._list.count():
            self._list.pick(0)

    def _go_to_list(self):
        """按下鍵：打字之後到最像的那一首，沒打字時到打開的那一首"""
        if self._list.count():
            self._list.go_to(self._list.line(0).key if self._words.text().strip() else self._chosen())
            self._list.setFocus(Qt.TabFocusReason)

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
