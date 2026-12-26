# -*- coding: utf-8 -*-
"""
匯入頁：泠靈猜的曲名、哪份是總譜、每份分譜是哪個聲部，猜錯的在這裡改

改的都在 ImportDraft（core/import_draft.py）上，按「匯入譜庫」才交出去；抄檔與寫進譜庫由譜庫那一頁做。
"""
from dataclasses import dataclass
from typing import Any, Callable, List, Optional, Tuple
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QGridLayout, QWidget
from core.constants import CompressionProblem
from core.import_draft import DraftFile, FileKind, ImportDraft
from core.locale import phrase, t, written
from ui.app import look
from ui.app.parts import Field, PushButton, Text, Words, band, beside, column, open_menu, panel, row
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState, badge, width_of

_KINDS = {
    FileKind.SCORE: phrase("library.score"), FileKind.PART: phrase("import.kind.part"), FileKind.SKIP: phrase("import.kind.skip"),
}
# 可以直接改的聲部名稱，欄位最寬多少；說明與後面的警示隔多遠
_NAME_WIDTH = 240
_ASIDE = 12
# 兩行字離列的上下緣多遠
_EDGE = 6


@dataclass(frozen=True)
class _FileRow:
    """清單的一列：一份檔，分譜的序號（其他是 0），是不是跟別份同一個聲部"""
    file: DraftFile
    number: int
    repeated: bool

    @property
    def title(self) -> Words:
        """是什麼：聲部名稱，或總譜、不要"""
        if self.file.kind is FileKind.PART:
            return self.file.voice or phrase("import.no_voice")
        return _KINDS[self.file.kind]

    @property
    def warning(self) -> Words:
        """要注意的；沒有時為空字串"""
        if self.file.file.defect:
            encrypted = self.file.file.defect is CompressionProblem.ENCRYPTED
            return phrase("import.encrypted" if encrypted else "import.unreadable")
        return phrase("import.repeated") if self.repeated else ""


class _FilePainter(RowPainter):
    """一份檔：編號、是什麼、檔名與頁數，右邊「更改」；名稱點了就能改"""

    pad = look.PAD - look.INSET  # 內容自己貼齊對齊線，底色往外多一點

    def height(self, _data: _FileRow) -> int:
        """每一列都有兩行"""
        return look.TWO_LINE_ROW

    def name_box(self, box: QRectF) -> QRectF:
        """聲部名稱那一格的範圍"""
        left = box.left() + look.INSET + look.BADGE_ROOM - look.INLINE_PAD
        width = min(_NAME_WIDTH, self.change_box(box).left() - look.GAP - left)
        return QRectF(left, box.top() + _EDGE - 2, width, look.INLINE_FIELD_HEIGHT)

    def change_box(self, box: QRectF) -> QRectF:
        """「更改」的範圍：跟一般的按鈕一樣大，右緣貼著對齊線"""
        width = width_of(t("import.change"), self.font()) + 2 * look.BUTTON_PAD
        top = box.center().y() - look.CONTROL_HEIGHT / 2
        return QRectF(box.right() - look.INSET - width, top, width, look.CONTROL_HEIGHT)

    def texts(self, data: _FileRow, box: QRectF, state: RowState) -> List[Drawn]:
        """上面是什麼，下面檔名、頁數與要注意的"""
        file, name, change = data.file, self.name_box(box), self.change_box(box)
        left, right = name.left() + look.INLINE_PAD, change.left() - look.GAP
        mark = {FileKind.SCORE: t("library.score.badge"), FileKind.SKIP: "–"}.get(file.kind, str(data.number))
        texts = [badge(mark, box.left() + look.INSET, box.center().y())]
        is_part = file.kind is FileKind.PART
        color = "warn" if is_part and not file.voice else "muted" if file.kind is FileKind.SKIP else "text"
        lit = {"ground": "field", "radius": look.INLINE_FIELD_RADIUS} if is_part and state.lit else {}
        texts.append(Drawn(written(data.title), name, color, weight=QFont.Medium, short=True, pad=look.INLINE_PAD, **lit))
        below = QRectF(left, box.bottom() - _EDGE - 20, right - left, 20)
        words = written(beside(file.name, phrase("import.pages", count=file.file.pages) if file.file.pages else ""))
        if data.warning:
            warning = written(data.warning)
            width = width_of(warning, self.font(), look.CAPTION_SIZE)
            used = min(width_of(words, self.font(), look.CAPTION_SIZE), below.width() - width - _ASIDE)
            texts.append(Drawn(warning, QRectF(left + used + _ASIDE, below.top(), width, below.height()), "warn", look.CAPTION_SIZE))
            below.setWidth(used)
        texts.append(Drawn(words, below, "muted", look.CAPTION_SIZE, short=True))
        if not file.file.defect:
            texts.append(Drawn(
                t("import.change"), change, align=Qt.AlignHCenter, ground="button_hover" if state.lit else "button",
                radius=look.CONTROL_RADIUS,
            ))
        return texts

    # --- 改名稱：在原地變成欄位 ---

    def createEditor(self, parent: QWidget, _option, _index) -> Field:
        """改名稱的欄位"""
        editor = Field(phrase("import.voice"), lambda _words: None)
        editor.setProperty("inline", True)
        editor.setParent(parent)
        return editor

    def setEditorData(self, editor: Field, index):
        """填上現在的名稱，全選"""
        editor.setText(self.parent().line(index.row()).data.file.voice)
        editor.selectAll()

    def setModelData(self, editor: Field, _model, index):
        """按 Enter 或點別處：交出打的名稱；沒打字就不改"""
        if editor.text().strip():
            self.parent().renamed.emit(self.parent().line(index.row()).key, editor.text().strip())

    def updateEditorGeometry(self, editor: Field, option, _index):
        """欄位就在名稱的位置"""
        editor.setGeometry(self.name_box(self.parent().box(option.rect)).toRect())


class _FileList(DrawnList):
    """每一份檔"""

    renamed = Signal(object, str)  # 人改了一份分譜的聲部名稱：DraftFile，名稱
    changing = Signal(object, QPoint)  # 人按了「更改」：DraftFile，選單開在清單的哪裡

    def __init__(self):
        """按 Enter 是「更改」，按 F2 或點名稱是改名稱"""
        super().__init__(phrase("import.scores"), _FilePainter)

    def rename(self, file: DraftFile):
        """打開這一列的名稱來改；不是分譜時不做"""
        self.go_to(file)
        if self.currentItem() and file.kind is FileKind.PART:
            self.editItem(self.currentItem())

    def press(self, row: int):
        """用鍵盤按這一列"""
        self._change(row)

    def click(self, row: int, place: QPointF):
        """點「更改」開選單，點名稱就改"""
        change, name = self._zones(row)
        if change.contains(place):
            self._change(row)
        elif name.contains(place):
            self.rename(self.line(row).key)

    def keyPressEvent(self, event):
        """F2 改名稱"""
        if event.key() == Qt.Key_F2 and self.currentItem():
            self.rename(self.current_key())
        else:
            super().keyPressEvent(event)

    def mouseMoveEvent(self, event):
        """游標看得出哪裡按得到"""
        super().mouseMoveEvent(event)
        item, shape = self.itemAt(event.position().toPoint()), Qt.ArrowCursor
        if item:
            change, name = self._zones(self.row(item))
            file = self.line(self.row(item)).key
            if change.contains(event.position()) and not file.file.defect:
                shape = Qt.PointingHandCursor
            elif name.contains(event.position()) and file.kind is FileKind.PART:
                shape = Qt.IBeamCursor
        self.viewport().setCursor(shape)

    def _zones(self, row: int) -> Tuple[QRectF, QRectF]:
        """第幾列的（「更改」，名稱）在哪裡"""
        box = self.box(self.visualItemRect(self.item(row)))
        return self._painter.change_box(box), self._painter.name_box(box)

    def _change(self, row: int):
        """打開「更改」的選單；打不開的檔不能改"""
        file: DraftFile = self.line(row).key
        if not file.file.defect:
            self.changing.emit(file, self._zones(row)[0].bottomLeft().toPoint())


class ImportPage(QWidget):
    """匯入頁"""

    accepted = Signal(object)  # 按了「匯入譜庫」：PieceImport
    cancelled = Signal()

    def __init__(self, known: Callable[[str, str], bool]):
        """
        Args:
            known: （曲名，作曲家）譜庫是不是已經有
        """
        super().__init__()
        self._known, self._draft, self._busy = known, ImportDraft("", ()), False
        self._title = Field(phrase("import.field.title"), lambda words: self._write("title", words))
        self._composer = Field(phrase("import.field.composer"), lambda words: self._write("composer", words))
        self._count, self._exists = Text("", "muted"), Text("", "warn")
        self._files = _FileList()
        self._files.changing.connect(self._open_kinds)
        self._files.renamed.connect(self._rename)
        self._cancel = PushButton(phrase("import.cancel"), self.cancelled.emit)
        self._accept = PushButton(phrase("import.accept"), lambda: self.accepted.emit(self._draft.chosen()), "main")
        self._arrange()

    def show_draft(self, draft: ImportDraft):
        """換上要匯入的一首，游標停在曲名"""
        self._draft = draft
        self._title.setText(draft.title)
        self._composer.setText(draft.composer)
        self._files.fill([])
        self.set_busy(False)
        self._files.scrollToTop()
        self._order_tabs()
        self._title.setFocus()

    def set_busy(self, busy: bool):
        """正在放進譜庫：這段期間什麼都不能改"""
        self._busy = busy
        for part in (self._title, self._composer, self._files, self._cancel):
            part.setEnabled(not busy)
        self._accept.set_words(phrase("import.accepting" if busy else "import.accept"))
        self._refresh()

    def _write(self, field: str, words: str):
        """人改了曲名或作曲"""
        setattr(self._draft, field, words)
        self._refresh()

    def _refresh(self):
        """照 ImportDraft 寫上幾份、每一份檔，與能不能匯入"""
        draft = self._draft
        parts, repeated = draft.parts, draft.repeated
        known = bool(draft.title.strip()) and not self._busy and self._known(draft.title, draft.composer)
        self._count.set_words(beside(
            phrase("import.parts", count=len(parts)) if parts else "",
            phrase("library.score") if draft.score else phrase("import.no_score"),
            phrase("import.unnamed", count=draft.unnamed) if draft.unnamed else "",
        ))
        self._exists.set_words(phrase("import.exists", title=draft.title.strip()) if known else "")
        self._exists.setVisible(known)
        rows = [_FileRow(file, parts.index(file) + 1 if file in parts else 0, file in repeated) for file in draft.files]
        self._files.fill([Line(row.file, row, row.title) for row in rows])
        self._accept.setEnabled(draft.ready and not known and not self._busy)

    def _open_kinds(self, file: DraftFile, place: QPoint):
        """「更改」的選單：改聲部名稱，或其實是別的"""
        entries: List[Optional[Tuple[Words, Callable[[], Any]]]] = []
        if file.kind is FileKind.PART:
            entries.append((phrase("import.rename"), lambda: self._files.rename(file)))
        entries += [
            (words, lambda kind=kind: self._set_kind(file, kind)) for kind, words in _KINDS.items() if kind is not file.kind
        ]
        open_menu(self._files, place, entries)

    def _set_kind(self, file: DraftFile, kind: FileKind):
        """改成總譜、分譜或不要；分譜還沒有名稱時接著打"""
        self._draft.set_kind(file, kind)
        self._refresh()
        self._files.go_to(file)
        if kind is FileKind.PART and not file.voice:
            self._files.rename(file)

    def _rename(self, file: DraftFile, voice: str):
        """改這份是哪個聲部；等欄位收起來才重排"""
        self._draft.rename(file, voice)
        QTimer.singleShot(0, self, lambda: (self._refresh(), self._files.go_to(file)))

    def _arrange(self):
        """標題列，兩個欄位，幾份，清單"""
        fields = QGridLayout()
        fields.setContentsMargins(look.PAD, look.PAD, look.PAD, look.CAPTION_GAP)
        fields.setHorizontalSpacing(look.SECTION_GAP)
        fields.setVerticalSpacing(look.CAPTION_GAP)
        for place, (words, field, share) in enumerate((
            ("import.field.title", self._title, 5), ("import.field.composer", self._composer, 3),
        )):
            fields.addWidget(Text(phrase(words), "caption"), 0, place)
            fields.addWidget(field, 1, place)
            fields.setColumnStretch(place, share)
        count = row(self._count, self._exists, None, margin=look.PAD)
        count.setContentsMargins(look.PAD, look.PAD, look.PAD, 4)
        body = column()
        body.addLayout(fields)
        body.addLayout(count)
        body.addWidget(self._files, 1)
        whole = column()
        whole.addWidget(band(Text(phrase("import.title"), "title"), None, self._cancel, self._accept))
        whole.addWidget(panel("canvas", body), 1)
        self.setLayout(whole)

    def _order_tabs(self):
        """按 Tab 由曲名往下走，最後才是標題列的按鈕；要等這一頁放進主視窗才排得動，之前排的 Qt 不認"""
        order = (self._title, self._composer, self._files, self._cancel, self._accept)
        for before, after in zip(order, order[1:]):
            self.setTabOrder(before, after)
