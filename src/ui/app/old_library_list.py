# -*- coding: utf-8 -*-
"""
搬舊的譜庫的那一張清單：認得出來的（勾選、全選）、要看一下的（寫出原因）、沒有讀的、已經在譜庫裡的

每一段的標題自成一列，認得出來的那一段標題就是全選。寫什麼照 Verdict（core/old_library.py）；勾了哪幾首、按了「看這首」都只送出去，由
那一頁做。讀的時候一直多出新的一列：滑鼠停著的那一列留在原地，按下與放開之間變了的不算。
"""
from dataclasses import dataclass
from typing import Any, Collection, List, Optional, Sequence, Tuple
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QFont
from core.catalog_import import PieceExists
from core.disk_words import is_full
from core.import_draft import ImportDraft
from core.locale import phrase, t, written
from core.old_library import OldLibrary, Reason, Section, Verdict
from core.voice_edits import NotThere
from services.archives import NotUnpacked
from services.import_actions import FileChanged
from services.old_library import Unread
from ui.app import look
from ui.app.parts import Words, beside
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState, about_and_warning, button, check_box, check_words

# 全選那一列的鍵；按的是哪一塊
ALL = "all"
_LOOK, _CHECK = "look", "check"
# 兩行字離列的上下緣多遠
_EDGE = 6


@dataclass(frozen=True)
class _Row:
    """清單的一列

    Attributes:
        title: 曲名，或一段的標題
        about: 有幾份；標題沒有
        warning: 為什麼要看一下，或提示
        check: 勾了沒有；沒有勾選盒時為 None
        is_partly: 全選那一列，只勾了幾首
        has_button: 有「看這首」
        is_heading: 一段的標題
        is_faded: 已經在譜庫裡、沒有讀的，變淡
        section: 在哪一段
        is_going: 正在匯入：不能看、也不能改勾
    """
    title: Words
    about: Words = ""
    warning: Words = ""
    check: Optional[bool] = None
    is_partly: bool = False
    has_button: bool = False
    is_heading: bool = False
    is_faded: bool = False
    section: Optional[Section] = None
    is_going: bool = False

    @property
    def ticked(self) -> Optional[bool]:
        """勾選盒怎麼畫（ui/app/rows.py 的 check_box）：只勾了幾首時是 None"""
        return None if self.is_partly else self.check

    def spoken(self) -> str:
        """給螢幕閱讀器的"""
        state = "" if self.check is None else check_words(self.ticked)
        return written(beside(self.title, state, self.about, self.warning))


class _OldPainter(RowPainter):
    """勾選盒、曲名、有幾份與原因，右邊「看這首」"""

    pad = look.PAD - look.INSET  # 內容自己貼齊對齊線，底色往外多一點

    def height(self, data: _Row) -> int:
        """標題一行，其他兩行"""
        return look.LINE_ROW if data.is_heading else look.TWO_LINE_ROW

    def button_box(self, box: QRectF) -> QRectF:
        """「看這首」的範圍"""
        return self._button(box, False).box

    def _button(self, box: QRectF, lit: bool) -> Drawn:
        """「看這首」，右緣貼著對齊線"""
        return button(t("old.look"), box.right() - look.INSET, box.center().y(), self.font(), lit)

    def texts(self, data: _Row, box: QRectF, state: RowState) -> List[Drawn]:
        """左邊勾選盒，中間曲名與有幾份，右邊按鈕"""
        left, right = box.left() + look.INSET, box.right() - look.INSET
        texts = [] if data.check is None else [check_box(data.ticked, left, box.center().y())]
        indent = 0 if data.is_heading and data.check is None else look.CHECK_ROOM
        place = QRectF(left + indent, box.top(), right - left - indent, box.height())
        if data.is_heading:
            return [*texts, Drawn(written(data.title), place, weight=QFont.DemiBold, short=True)]
        if data.has_button:
            texts.append(self._button(box, state.lit))
            place.setRight(texts[-1].box.left() - look.GAP)
        top, below = QRectF(place.left(), box.top() + _EDGE, place.width(), 22), QRectF(place.left(), box.bottom() - _EDGE - 20, place.width(), 20)
        texts.append(Drawn(written(data.title), top, "muted" if data.is_faded else "text", weight=QFont.Medium, short=True))
        return [*texts, *about_and_warning(written(data.about), written(data.warning), below, self.font())]


class OldList(DrawnList):
    """每一首，分成幾段"""

    checked = Signal(str, bool)  # 人勾了、拿掉了一首：哪一首，勾不勾
    all_checked = Signal(bool)   # 全勾或全不勾
    looked = Signal(str)         # 按了「看這首」

    def __init__(self):
        """按空白鍵勾選，按 Enter 是「看這首」"""
        super().__init__(phrase("old.list"), _OldPainter)

    def show_rows(self, library: OldLibrary, verdicts: Sequence[Verdict], unread: Sequence[Unread], going: Collection[str] = ()):
        """照現在的重寫；滑鼠停著的那一列（沒有時是最上面看得到的）留在原地

        Args:
            library: 勾了哪幾首
            verdicts: 每一首在哪一段
            unread: 沒有讀的
            going: 正在匯入的是哪幾首
        """
        lines = _lines_of(library, verdicts, unread, going)
        if [(line.key, line.data) for line in lines] == [(self.line(row).key, self.line(row).data) for row in range(self.count())]:
            return
        anchor = self._anchor()
        self.fill(lines)
        if anchor is None:
            return
        key, section, top = anchor
        row = self._row_of(key)
        if row >= 0 and self.line(row).data.section is section:
            self.executeDelayedItemsLayout()
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() + self.visualItemRect(self.item(row)).top() - top)

    def _anchor(self) -> Optional[Tuple[Any, Optional[Section], int]]:
        """要留在原地的那一列：（哪一列，哪一段，現在在多高）；捲在最上面、滑鼠也不在清單上時為 None"""
        place = self.viewport().mapFromGlobal(self.cursor().pos())
        is_over = self.viewport().underMouse() and self.viewport().rect().contains(place)
        item = self.itemAt(place) if is_over else self.itemAt(self.viewport().rect().topLeft())
        if item is None or not is_over and not self.verticalScrollBar().value():
            return None
        line = self.line(self.row(item))
        return line.key, line.data.section, self.visualItemRect(item).top()

    # --- 人的操作 ---

    def press(self, row: int):
        """用鍵盤按這一列（Enter）：看這首；全選那一列是全勾、全不勾"""
        line = self.line(row)
        if line.key == ALL:
            self._check(row)
        elif line.data.has_button:
            self.looked.emit(line.key)

    def click(self, row: int, place: QPointF):
        """點「看這首」，或點別處勾選"""
        if self._zone_at(row, place) == _LOOK:
            self.looked.emit(self.line(row).key)
        else:
            self._check(row)

    def keyPressEvent(self, event):
        """空白鍵勾選"""
        if event.key() == Qt.Key_Space:
            if self.currentItem() and not event.isAutoRepeat():
                self._check(self.currentRow())
        else:
            super().keyPressEvent(event)

    def mouseMoveEvent(self, event):
        """停在「看這首」上面時看得出按得到"""
        super().mouseMoveEvent(event)
        row = self._row_at(event.position())
        on_button = row >= 0 and self._zone_at(row, event.position()) == _LOOK
        self.viewport().setCursor(Qt.PointingHandCursor if on_button else Qt.ArrowCursor)

    def _check(self, row: int):
        """勾或不勾這一列；沒有勾選盒的、正在匯入的不做"""
        line = self.line(row)
        if line.data.check is None or line.data.is_going:
            return
        if line.key == ALL:
            self.all_checked.emit(not line.data.check)
        else:
            self.checked.emit(line.key, not line.data.check)

    def _zone_at(self, row: int, place: QPointF) -> str:
        """點的是「看這首」還是別處"""
        has_button = self.line(row).data.has_button
        return _LOOK if has_button and self._painter.button_box(self.box(self.visualItemRect(self.item(row)))).contains(place) else _CHECK

    def _promise(self, row: int, zone: str) -> Any:
        """「看這首」看的是那一首，別的都不必管；勾選的，按下時勾著沒有、在哪一段變了就不算"""
        data = self.line(row).data
        return None if zone == _LOOK else (data.check, data.section)


def _lines_of(library: OldLibrary, verdicts: Sequence[Verdict], unread: Sequence[Unread], going: Collection[str]) -> List[Line]:
    """由上到下的每一列；沒有東西的一段不寫"""
    found = {section: [each for each in verdicts if each.section is section] for section in Section}
    lines: List[Line] = []
    ready = found[Section.READY]
    if ready:
        checked = sum(library.is_checked(each.piece.key) for each in ready)
        lines.append(_line(ALL, _Row(
            phrase("old.ready", count=len(ready)), check=checked == len(ready), is_partly=0 < checked < len(ready), is_heading=True,
            section=Section.READY,
        )))
        lines += [_line(each.piece.key, _piece_row(each, library.is_checked(each.piece.key), each.piece.key in going)) for each in ready]
    for section, words in ((Section.LOOK, "old.to_look"), (None, "old.unread"), (Section.PLACED, "old.placed")):
        rows = [_line(("unread", each.place), _unread_row(each)) for each in unread] if section is None else [
            _line(each.piece.key, _piece_row(each, is_going=each.piece.key in going)) for each in found[section]
        ]
        if rows:
            title = phrase(words, count=len(rows))
            lines += [_line(("heading", words), _Row(title, is_heading=True, section=section), is_heading=True), *rows]
    return lines


def _line(key: Any, row: _Row, is_heading: bool = False) -> Line:
    """清單的一列；is_heading 是走不到的標題"""
    return Line(key, row, row.spoken, heading=is_heading)


def _piece_row(verdict: Verdict, check: Optional[bool] = None, is_going: bool = False) -> _Row:
    """一首

    Args:
        verdict: 哪一首，在哪一段
        check: 勾了沒有；沒有勾選盒時省略
        is_going: 正在匯入
    """
    piece, is_placed = verdict.piece, verdict.section is Section.PLACED
    drafts = piece.drafts if is_placed else piece.batch.drafts
    broken = sum(draft.broken for draft in drafts)
    warning = phrase("old.why.broken", count=broken) if is_placed and broken else reason_words(verdict)
    where = verdict.place if verdict.reason not in (Reason.SAME_HERE, Reason.EDITIONS) else ""
    facts = [phrase("import.accepting")] if is_going else [*_facts(drafts, piece.batch.is_suite), where]
    return _Row(
        piece.title or piece.plan.place[-1], beside(*facts), "" if is_going else warning, check,
        has_button=not is_placed and not is_going, is_faded=is_placed or is_going, section=verdict.section, is_going=is_going,
    )


def _facts(drafts: Sequence[ImportDraft], is_suite: bool) -> List[Words]:
    """有幾個樂章、幾份分譜、有沒有總譜"""
    parts, scores = sum(len(draft.parts) for draft in drafts), sum(draft.has_score for draft in drafts)
    every = phrase("library.score") if scores == len(drafts) else phrase("old.scores", count=scores) if scores else phrase("import.no_score")
    return [
        phrase("old.movements", count=len(drafts)) if is_suite else "", phrase("import.parts", count=parts) if parts else "",
        every, phrase("import.combined") if any(draft.combined for draft in drafts) else "",
    ]


def _unread_row(unread: Unread) -> _Row:
    """沒有讀的一處：叫什麼，放在哪裡，為什麼"""
    return _Row(unread.place[-1], "/".join(unread.place[:-1]), phrase(f"old.unread.{unread.kind.value}"), is_faded=True)


def reason_words(verdict: Verdict) -> Words:
    """為什麼要看一下；可以直接放的是譜庫、資料夾裡有沒有曲名差一點的。都沒有時為空字串"""
    if verdict.reason is None:
        if verdict.alike:
            return phrase("old.alike", title=verdict.alike)
        return phrase("old.near", title=verdict.near) if verdict.near else ""
    if verdict.reason is Reason.NOT_PLACED:
        return phrase("old.why.not_placed", why=_failure_words(verdict.piece.failure))
    return phrase(f"old.why.{verdict.reason.value}", count=verdict.count, name=verdict.name)


def _failure_words(error: Exception) -> Words:
    """一首為什麼沒有放進去"""
    if isinstance(error, (PieceExists, NotThere)):
        return phrase("old.why.taken")
    if isinstance(error, OSError) and is_full(error):
        return phrase("old.why.full")
    known = {FileNotFoundError: "gone_file", PermissionError: "no_permission", FileChanged: "changed_file", NotUnpacked: "changed_file"}
    return phrase(f"old.why.{next((key for kind, key in known.items() if isinstance(error, kind)), 'unreadable')}")
