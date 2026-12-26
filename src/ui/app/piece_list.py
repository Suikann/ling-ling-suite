# -*- coding: utf-8 -*-
"""
曲目清單：譜庫最左邊那一欄，一首一列

第一行曲名、第二行作曲家，缺譜的在右下寫缺幾份。最上面一排是「匯入」。
"""
from typing import Any, Callable, List
from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QWidget
from core.catalog_view import CatalogView, PieceEntry
from core.locale import phrase, t
from ui.app import look
from ui.app.parts import PushButton, Text, band, column, open_menu, panel
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState, width_of

# 曲名與第二行，離列的上下緣多遠
_EDGE = 4


class _PiecePainter(RowPainter):
    """一首：曲名、作曲家、缺幾份"""

    def height(self, _piece: PieceEntry) -> int:
        """每一列都一樣高"""
        return look.PIECE_ROW

    def texts(self, piece: PieceEntry, box: QRectF, state: RowState) -> List[Drawn]:
        """第一行曲名；第二行左邊作曲家、右邊缺幾份"""
        inside = box.adjusted(look.INSET, _EDGE, -look.INSET, -_EDGE)
        title = QRectF(inside.left(), inside.top(), inside.width(), 22)
        below = QRectF(inside.left(), inside.bottom() - 20, inside.width(), 20)
        texts = [Drawn(piece.title, title, "on_selected" if state.chosen else "text", weight=QFont.Medium, short=True)]
        if piece.missing:
            words = t("library.missing", count=piece.missing)
            width = width_of(words, self.font(), look.CAPTION_SIZE)
            corner = QRectF(below.right() - width, below.top(), width, below.height())
            texts.append(Drawn(words, corner, "warn", look.CAPTION_SIZE, align=Qt.AlignRight))
            below.setRight(below.right() - width - look.GAP)
        return [*texts, Drawn(piece.composer or t("library.no_composer"), below, "muted", look.CAPTION_SIZE, short=True)]


class PieceList(QWidget):
    """曲目清單那一欄"""

    opened = Signal(object)  # 人點了一首：曲目的編號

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

    def show_pieces(self, view: CatalogView, opened: Any):
        """列出譜庫的每一首

        Args:
            view: 現在的譜庫
            opened: 打開的是哪一首（編號）；沒有時為 None
        """
        self._list.fill([Line(piece.id, piece, piece.title) for piece in view.pieces], opened)

    def show_open(self, piece_id: Any):
        """標出打開的那一首，捲到看得到"""
        self._list.choose(piece_id)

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
