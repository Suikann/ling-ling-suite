# -*- coding: utf-8 -*-
"""
匯出的那一張清單：最上面是全選；一首的一份一列，寫會存成的檔名，有好幾個樂章時各有一列勾整個樂章；整場的一首一列，寫幾份、放在哪一層

勾了什麼只送出去，由那一頁記著（ui/app/export_page.py）。同名的寫會存成什麼名稱；匯出過的寫好了沒有，只寫好一部分的寫出是哪幾份。
沒有譜的、填了借給誰而不可外借的變淡、沒有勾選盒，右邊寫為什麼；填了借給誰時，整場的每一首寫出備註與以前借給過誰。
"""
import os
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Collection, List, Mapping, Optional, Sequence, Tuple

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QFont

from core.disk_words import why_not_stored
from core.locale import Phrase, phrase, written
from core.score_export import ExportItem, ExportList, ExportScore, LoanNote, still_to_write
from services.exporter import Failure, NotWritten
from services.score_supply import NoScore
from ui.app import look
from ui.app.parts import Words, beside
from ui.app.place_menus import place_words
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState, about_and_warning, check_box, check_words, two_lines, width_of

# 全選那一列的鍵；整個樂章的是（_PLACE，樂章的編號）
ALL = "all"
_PLACE = "place"
# 寫好的與沒寫的都列出名稱時，寫好的至少分到一行的幾成
_SHARE = 0.4


@dataclass(frozen=True)
class Outcome:
    """匯出過之後每一份怎麼樣了

    Attributes:
        written: 寫好的
        left: 上一次要寫、沒有寫好的
        failed: 其中寫不出去的，與原因；不在裡面的是還沒寫到就停了
    """
    written: Collection[ExportScore] = ()
    left: Collection[ExportScore] = ()
    failed: Mapping[ExportScore, Failure] = MappingProxyType({})


@dataclass(frozen=True)
class _Row:
    """清單的一列

    Attributes:
        title: 檔名、曲名或樂章；沒有譜的是聲部名稱
        check: 勾了（True）、沒有勾（False）、底下的只勾了一部分（None）
        about: 第二行的說明
        warning: 第二行的警示
        tail: 右邊的字
        is_warned: 右邊的字是警示
        is_able: 勾得到
        is_heading: 全選，或整個樂章
        is_inside: 在一個樂章底下
        shares: 說明也是一串名稱，放不下時要跟警示各分一些
    """
    title: Words
    check: Optional[bool] = False
    about: Words = ""
    warning: Words = ""
    tail: Words = ""
    is_warned: bool = False
    is_able: bool = True
    is_heading: bool = False
    is_inside: bool = False
    shares: bool = False

    def spoken(self) -> str:
        """給螢幕閱讀器"""
        state = check_words(self.check) if self.is_able else ""
        return written(beside(self.title, state, self.about, self.warning, self.tail))


class _ExportPainter(RowPainter):
    """勾選盒、名稱、第二行，與右邊的字"""

    marks_chosen = False
    pad = look.PAD - look.INSET  # 勾選盒貼齊對齊線，底色往外多一點

    def height(self, data: _Row) -> int:
        """沒有第二行的矮一點"""
        return look.TWO_LINE_ROW if data.about or data.warning else look.LINE_ROW

    def texts(self, data: _Row, box: QRectF, _state: RowState) -> List[Drawn]:
        """由左到右：勾選盒、名稱與第二行、右邊的字"""
        left, right = box.left() + look.INSET + (look.MOVEMENT_INDENT if data.is_inside else 0), box.right() - look.INSET
        texts = [check_box(data.check, left, box.center().y())] if data.is_able else []
        left += look.CHECK_ROOM
        tail = written(data.tail)
        if tail:
            width = width_of(tail, self.font(), look.CAPTION_SIZE)
            place = QRectF(right - width, box.top(), width, box.height())
            texts.append(Drawn(tail, place, "warn" if data.is_warned else "muted", look.CAPTION_SIZE, align=Qt.AlignRight))
            right -= width + look.GAP
        title, below = QRectF(left, box.top(), right - left, box.height()), None
        if data.about or data.warning:
            title, below = two_lines(left, right, box)
        weight = QFont.DemiBold if data.is_heading else QFont.Medium
        texts.append(Drawn(written(data.title), title, "text" if data.is_able else "muted", weight=weight, short=True))
        if below is not None:
            texts += about_and_warning(
                written(data.about), written(data.warning), below, self.font(), _SHARE if data.shares else 0,
            )
        return texts


class ExportRows(DrawnList):
    """要匯出哪些；點哪裡都是勾"""

    checked = Signal(object, bool)  # 人勾了、拿掉了哪幾列（ExportItem 的 key），勾不勾

    def __init__(self):
        """還沒有東西"""
        super().__init__(phrase("export.list"), _ExportPainter)
        self._items: Sequence[ExportItem] = ()
        self._able: Collection[str] = ()  # 勾得了的（key）

    def show_list(
        self, found: ExportList, ticked: Collection[str], names: Mapping[ExportScore, str], outcome: Outcome, is_lending: bool = False,
    ):
        """照現在的重寫

        Args:
            found: 有哪些
            ticked: 勾了哪幾列（key）
            names: 實際會存成什麼名稱；還不知道的不在裡面
            outcome: 匯出過之後每一份怎麼樣了
            is_lending: 填了借給誰：整場的每一首寫出借不借得出去，不可外借的勾不了
        """
        self._items, self._able = found.items, {item.key for item in found.items if is_able(item, is_lending)}
        lines = [self._heading(ALL, phrase("export.all"), found.items, ticked)]
        for place in found.places or (None,):
            items = [item for item in found.items if place is None or item.place == place.id]
            if place is not None and items:
                lines.append(self._heading((_PLACE, place.id), place_words(place), items, ticked))
            lines += [_line(item.key, _row_of(item, found, item.key in ticked, names, outcome, is_lending)) for item in items]
        if [(line.key, line.data) for line in lines] != [(self.line(row).key, self.line(row).data) for row in range(self.count())]:
            self.fill(lines)

    def _heading(self, key: Any, title: Words, items: Sequence[ExportItem], ticked: Collection[str]) -> Line:
        """全選，或整個樂章"""
        able = [item.key in ticked for item in items if item.key in self._able]
        return _line(key, _Row(title, all(able) if all(able) or not any(able) else None, is_able=bool(able), is_heading=True))

    # --- 人的操作 ---

    def pick(self, row: int):
        """勾或不勾這一列；全選、整個樂章的是底下的每一列，只勾了一部分時是全勾"""
        line = self.line(row)
        if not line.data.is_able:
            return
        place = line.key[1] if isinstance(line.key, tuple) else None
        items = [item for item in self._items if line.key == ALL or item.place == place or item.key == line.key]
        self.checked.emit(tuple(item.key for item in items if item.key in self._able), line.data.check is not True)

    def mouseDoubleClickEvent(self, event):
        """連按兩下就是勾了又不勾；中間換成別列的不算"""
        if self._is_at(self._last, event.position()):
            self.mousePressEvent(event)

    def _promise(self, row: int, _zone: str) -> Any:
        """按下時勾著沒有；放開時已經變了就不算"""
        return self.line(row).data.check


def _line(key: Any, row: _Row) -> Line:
    """清單的一列"""
    return Line(key, row, row.spoken)


def is_able(item: ExportItem, is_lending: bool) -> bool:
    """勾得了：有譜，借給別團時也要能外借"""
    return bool(item.scores) and not (is_lending and item.loan.closed)


def _row_of(
    item: ExportItem, found: ExportList, is_ticked: bool, names: Mapping[ExportScore, str], outcome: Outcome, is_lending: bool,
) -> _Row:
    """一份譜，或整場的一首"""
    is_whole = bool(found.folder)
    if not item.scores:
        title = item.title if is_whole else item.title or phrase("library.score")
        tail = phrase(f"concerts.{item.gone.value}.gone") if item.gone else phrase("export.missing")
        return _Row(title, tail=tail, is_able=False, is_inside=bool(found.places))
    written_ones = [score for score in item.scores if score in outcome.written]
    is_done = len(written_ones) == len(item.scores)
    size = phrase("export.count", count=len(item.scores)), os.sep.join((*_shared_folders(item.scores), ""))
    if not is_able(item, is_lending):  # 已經在資料夾裡的，要看得出來
        return _Row(
            item.title, about=phrase("export.written.these", names=_names_of(written_ones, item)) if written_ones and not is_done else beside(*size),
            tail=beside(phrase("export.written") if is_done else "", phrase("loans.closed")), is_warned=bool(written_ones), is_able=False,
        )
    left = [score for score in item.scores if score in outcome.left and score not in outcome.written]
    tail = phrase("export.written") if is_done else phrase("export.left") if left else ""
    wanted = still_to_write(item, outcome.written) if is_ticked or not is_done else ()
    renamed = [names[score] for score in wanted if names.get(score, score.name) != score.name]
    failures = [outcome.failed[score] for score in left if score in outcome.failed]
    if not is_whole:
        warning = failure_words(failures[0]) if failures else phrase("export.same", name=renamed[0]) if renamed else ""
        return _Row(item.title, is_ticked, warning=warning, tail=tail, is_warned=bool(left), is_inside=bool(found.places))
    if written_ones and left:
        return _Row(
            item.title, is_ticked, phrase("export.written.these", names=_names_of(written_ones, item)), _left_words(left, item, outcome),
            shares=True,
        )
    whys = {failure.why: failure_words(failure) for failure in failures}
    warnings = [next(iter(whys.values())) if len(whys) == 1 else _left_words(left, item, outcome) if whys else "", _same_words(renamed)]
    if item.missing:
        warnings.append(phrase("export.missing.these", names=tuple(map(_voice_words, dict.fromkeys(item.missing)))))
    about = beside(size[0], before_words(item.loan) if is_lending else "", size[1])
    return _Row(item.title, is_ticked, about, beside(*warnings), tail, bool(left))


def before_words(loan: LoanNote) -> Words:
    """要不要先問過別人看的：備註，與以前借給過誰"""
    if not loan.loans:
        return beside(*loan.notes)
    last, count = loan.loans[0].borrower, len(loan.loans)
    if not last:
        words = phrase("loans.before.count", count=count)
    else:
        words = phrase("loans.before.several", count=count, name=last) if count > 1 else phrase("loans.before.once", name=last)
    return beside(*loan.notes, words)


def _same_words(renamed: Sequence[str]) -> Words:
    """整場的一首有幾份同名，會存成什麼名稱"""
    if not renamed:
        return ""
    if len(renamed) == 1:
        return phrase("export.same", name=renamed[0])
    return phrase("export.same.several", count=len(renamed), name=renamed[0])


def _left_words(left: Sequence[ExportScore], item: ExportItem, outcome: Outcome) -> Words:
    """整場的一首沒有寫好的是哪幾份，為什麼；原因都一樣的只寫一次，還沒寫到就停了的不寫原因"""
    groups: List[Tuple[Optional[Failure], List[ExportScore]]] = []
    for score in left:
        failure = outcome.failed.get(score)
        same = next((scores for each, scores in groups if (each and each.why) == (failure and failure.why)), None)
        if same is None:
            groups.append((failure, [score]))
        else:
            same.append(score)
    return beside(*(
        phrase("export.left.why", names=_names_of(scores, item), why=failure_words(failure)) if failure else
        phrase("export.left.these", names=_names_of(scores, item)) for failure, scores in groups
    ))


def _names_of(scores: Sequence[ExportScore], item: ExportItem) -> Tuple[Phrase, ...]:
    """這幾份是哪些聲部；整套一起演、一列有好幾個樂章的，連同是哪個樂章"""
    if len({score.folders for score in item.scores}) == 1:
        return tuple(map(_score_words, scores))
    return tuple(phrase("window.beside", left=score.folders[-1], right=_score_words(score)) for score in scores)


def _score_words(score: ExportScore) -> Phrase:
    """一份譜是哪個聲部"""
    return phrase("library.combined") if score.is_combined else _voice_words(score.voice)


def _voice_words(name: str) -> Phrase:
    """聲部名稱；總譜是空字串"""
    return phrase("import.voice.named", name=name) if name else phrase("library.score")


def _shared_folders(scores: Sequence[ExportScore]) -> Tuple[str, ...]:
    """這幾份都在的那一層資料夾"""
    shared = scores[0].folders
    while any(score.folders[:len(shared)] != shared for score in scores):
        shared = shared[:-1]
    return shared


def failure_words(failure: Failure, folder: Words = "") -> Words:
    """為什麼沒有寫出去

    Args:
        failure: 原因
        folder: 選的資料夾叫什麼；寫在清單上、旁邊就看得到的不必給
    """
    if failure.why is NoScore.NOT_STORED:
        return phrase("export.why.not_stored", error=why_not_stored(failure.error) if failure.error else phrase("disk.full"))
    if failure.why is NotWritten.OTHER:
        return str(failure.error)
    if folder and failure.why in (NotWritten.GONE, NotWritten.NO_PERMISSION):
        return phrase(f"export.why.{failure.why.value}.named", folder=folder)
    return phrase(f"export.why.{failure.why.value}")
