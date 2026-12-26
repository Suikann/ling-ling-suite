# -*- coding: utf-8 -*-
"""
曲目清單：譜庫最左邊那一欄，一首一列

第一行曲名、第二行作曲家，缺譜的在右下寫缺幾份。最上面一排是「匯入」；匯入頁改到一半、還沒放進譜庫的排在最前面，
點了回到匯入頁。
"""
from dataclasses import dataclass
from typing import Any, Callable, List, Sequence, Union
from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QWidget
from core.catalog_view import CatalogView, PieceEntry
from core.import_draft import ImportDraft
from core.locale import phrase, t, written
from ui.app import look
from ui.app.parts import PushButton, Text, Words, band, column, open_menu, panel
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState, width_of

# 曲名與第二行，離列的上下緣多遠
_EDGE = 4


@dataclass(frozen=True)
class _Waiting:
    """還沒匯入的一首：曲名"""
    title: Words


class _PiecePainter(RowPainter):
    """一首：曲名、作曲家、缺幾份；還沒匯入的寫「還沒匯入」"""

    def height(self, _piece: Union[PieceEntry, _Waiting]) -> int:
        """每一列都一樣高"""
        return look.PIECE_ROW

    def texts(self, piece: Union[PieceEntry, _Waiting], box: QRectF, state: RowState) -> List[Drawn]:
        """第一行曲名；第二行左邊作曲家、右邊缺幾份"""
        inside = box.adjusted(look.INSET, _EDGE, -look.INSET, -_EDGE)
        title = QRectF(inside.left(), inside.top(), inside.width(), 22)
        below = QRectF(inside.left(), inside.bottom() - 20, inside.width(), 20)
        color = "on_selected" if state.chosen else "text"
        texts = [Drawn(written(piece.title), title, color, weight=QFont.Medium, short=True)]
        if isinstance(piece, _Waiting):
            return [*texts, Drawn(t("import.waiting"), below, "accent_text", look.CAPTION_SIZE)]
        if piece.missing:
            words = t("library.missing", count=piece.missing)
            width = width_of(words, self.font(), look.CAPTION_SIZE)
            corner = QRectF(below.right() - width, below.top(), width, below.height())
            texts.append(Drawn(words, corner, "warn", look.CAPTION_SIZE, align=Qt.AlignRight))
            below.setRight(below.right() - width - look.GAP)
        return [*texts, Drawn(piece.composer or t("library.no_composer"), below, "muted", look.CAPTION_SIZE, short=True)]


class PieceList(QWidget):
    """曲目清單那一欄"""

    opened = Signal(object)  # 人點了一首：曲目的編號，還沒匯入的是它的 ImportDraft

    def __init__(self, choose_files: Callable[[], Any], choose_folder: Callable[[], Any]):
        """
        Args:
            choose_files: 「匯入」選單的「選檔案…」做什麼
            choose_folder: 「選資料夾…」做什麼
        """
        super().__init__()
        self._sources = ((phrase("import.files"), choose_files), (phrase("import.folder"), choose_folder))
        self._import = PushButton(phrase("import.title"), self._open_sources, icon_name="plus")
        self._list = DrawnList(phrase("library.pieces"), _PiecePainter)
        self._list.picked.connect(self.opened)
        inside = column()
        inside.addWidget(band(Text(phrase("library.pieces"), "strong"), None, self._import, ground="list"))
        inside.addWidget(self._list, 1)
        whole = column()
        whole.addWidget(panel("list", inside))
        self.setLayout(whole)

    def show_pieces(self, view: CatalogView, waiting: Sequence[ImportDraft], opened: Any):
        """列出還沒匯入的與譜庫的每一首

        Args:
            view: 現在的譜庫
            waiting: 匯入頁改到一半的，依放進來的先後
            opened: 打開的是哪一首（編號，或還沒匯入的那一首）；沒有時為 None
        """
        titles = [draft.title.strip() or phrase("import.untitled") for draft in waiting]
        self._list.fill([
            *(Line(draft, _Waiting(title), title) for draft, title in zip(waiting, titles)),
            *(Line(piece.id, piece, piece.title) for piece in view.pieces),
        ], opened)

    def show_open(self, key: Any):
        """標出打開的那一首（同 show_pieces 的 opened），捲到看得到"""
        self._list.choose(key)

    def set_import(self, allowed: bool, reading: bool = False):
        """「匯入」按不按得下去

        Args:
            allowed: 可以匯入
            reading: 正在讀選好的檔
        """
        self._import.setEnabled(allowed and not reading)
        self._import.set_words(phrase("import.reading" if reading else "import.title"))

    def _open_sources(self):
        """打開「匯入」的選單"""
        open_menu(self._import, QPoint(0, self._import.height()), self._sources)
