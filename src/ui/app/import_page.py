# -*- coding: utf-8 -*-
"""
匯入頁：泠靈猜的曲名、哪份是總譜、每份分譜是哪個聲部，猜錯的在這裡改

改的都在 ImportDraft（core/import_draft.py）上，按「匯入譜庫」才交出去；抄檔、寫進譜庫與留著改到一半的都由譜庫那一頁做。
"""
from dataclasses import dataclass
from typing import Any, Callable, List, Optional, Tuple
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QAbstractItemDelegate, QGridLayout, QWidget
from core.constants import CompressionProblem
from core.import_draft import DraftFile, FileKind, ImportDraft
from core.locale import phrase, t, written
from ui.app import look
from ui.app.parts import Field, PushButton, ShortText, Text, Words, band, beside, column, open_menu, panel, row
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState, badge, button, width_of

_KINDS = {
    FileKind.SCORE: phrase("library.score"), FileKind.COMBINED: phrase("library.combined"),
    FileKind.PART: phrase("import.kind.part"), FileKind.SKIP: phrase("import.kind.skip"),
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
        return self.file.voice if self.file.kind is FileKind.PART else _KINDS[self.file.kind]

    @property
    def is_unsure(self) -> bool:
        """是分譜，但檔名看不出是哪個聲部"""
        return self.file.kind is FileKind.PART and not self.file.certain

    @property
    def warning(self) -> Words:
        """要注意的；沒有時為空字串"""
        encrypted = self.file.file.defect is CompressionProblem.ENCRYPTED
        return beside(
            phrase("import.encrypted" if encrypted else "import.unreadable") if self.file.file.defect else "",
            phrase("import.unsure") if self.is_unsure else "", phrase("import.repeated") if self.repeated else "",
        )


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
        """「更改」的範圍"""
        return self._change(box, False).box

    def _change(self, box: QRectF, lit: bool) -> Drawn:
        """「更改」，右緣貼著對齊線"""
        return button(t("import.change"), box.right() - look.INSET, box.center().y(), self.font(), lit)

    def texts(self, data: _FileRow, box: QRectF, state: RowState) -> List[Drawn]:
        """上面是什麼，下面檔名、頁數與要注意的"""
        file, name, change = data.file, self.name_box(box), self.change_box(box)
        left, right = name.left() + look.INLINE_PAD, change.left() - look.GAP
        mark = {
            FileKind.SCORE: t("library.score.badge"), FileKind.COMBINED: t("library.combined.badge"), FileKind.SKIP: "–",
        }.get(file.kind, str(data.number))
        texts = [badge(mark, box.left() + look.INSET, box.center().y())]
        is_part = file.kind is FileKind.PART
        faded = file.kind is FileKind.SKIP or file.file.defect
        color = "warn" if data.is_unsure else "muted" if faded else "text"
        lit = {"ground": "field", "radius": look.INLINE_FIELD_RADIUS} if is_part and state.lit else {}
        texts.append(Drawn(written(data.title), name, color, weight=QFont.Medium, short=True, pad=look.INLINE_PAD, **lit))
        below = QRectF(left, box.bottom() - _EDGE - 20, right - left, 20)
        words = written(beside(file.name, phrase("import.pages", count=file.file.pages) if file.file.pages else ""))
        if data.warning:
            warning = written(data.warning)
            width = width_of(warning, self.font(), look.CAPTION_SIZE)
            used = min(width_of(words, self.font(), look.CAPTION_SIZE), below.width() - width - _ASIDE)
            place = QRectF(left + used + _ASIDE, below.top(), width, below.height())
            texts.append(Drawn(warning, place, "warn", look.CAPTION_SIZE))
            below.setWidth(used)
        return [*texts, Drawn(words, below, "muted", look.CAPTION_SIZE, short=True), self._change(box, state.lit)]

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

    def finish_renaming(self):
        """名稱改到一半時照打好的收下；清單要重新填之前呼叫，不然打的字會不見"""
        for editor in self.viewport().findChildren(Field):
            self.commitData(editor)
            self.closeEditor(editor, QAbstractItemDelegate.NoHint)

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
            if change.contains(event.position()):
                shape = Qt.PointingHandCursor
            elif name.contains(event.position()) and file.kind is FileKind.PART:
                shape = Qt.IBeamCursor
        self.viewport().setCursor(shape)

    def _zones(self, row: int) -> Tuple[QRectF, QRectF]:
        """第幾列的（「更改」，名稱）在哪裡"""
        box = self.box(self.visualItemRect(self.item(row)))
        return self._painter.change_box(box), self._painter.name_box(box)

    def _change(self, row: int):
        """打開「更改」的選單"""
        self.changing.emit(self.line(row).key, self._zones(row)[0].bottomLeft().toPoint())


class ImportPage(QWidget):
    """匯入頁"""

    accepted = Signal(object)  # 按了「匯入譜庫」：PieceImport
    cancelled = Signal()
    retitled = Signal()        # 人改了曲名

    def __init__(self, known: Callable[[str, str], bool]):
        """
        Args:
            known: （曲名，作曲家）譜庫是不是已經有
        """
        super().__init__()
        self._known, self._draft = known, ImportDraft("", ())
        self._importing = self._blocked = False
        self._title = Field(phrase("import.field.title"), lambda words: self._write("title", words))
        self._composer = Field(phrase("import.field.composer"), lambda words: self._write("composer", words))
        self._count, self._warning = Text("", "muted"), ShortText("", "warn")
        self._files = _FileList()
        self._files.changing.connect(self._open_kinds)
        self._files.renamed.connect(self._rename)
        self._cancel = PushButton(phrase("import.cancel"), self.cancelled.emit)
        self._accept = PushButton(phrase("import.accept"), lambda: self.accepted.emit(self._draft.chosen()), "main")
        self._arrange()

    @property
    def draft(self) -> ImportDraft:
        """正在改的那一首"""
        return self._draft

    def show_draft(self, draft: ImportDraft):
        """換上要匯入的一首，游標停在曲名"""
        self._files.finish_renaming()
        self._draft = draft
        self._title.setText(draft.title)
        self._composer.setText(draft.composer)
        self._files.fill([])
        self._refresh()
        self._files.scrollToTop()
        self._order_tabs()
        self._title.setFocus()

    def add(self, more: ImportDraft) -> int:
        """把剛讀進來的檔併進正在改的這一首，改過的都留著

        Args:
            more: 剛讀進來的

        Returns:
            多了幾份
        """
        self._files.finish_renaming()
        added = self._draft.add(more)
        self._refresh()
        return added

    def set_state(self, importing: bool, blocked: bool):
        """現在能改什麼

        Args:
            importing: 正在把這一首放進譜庫：什麼都不能改
            blocked: 正在做別的事（讀檔，或匯入另一首）：可以改，但還不能匯入
        """
        self._importing, self._blocked = importing, blocked
        for part in (self._title, self._composer, self._files, self._cancel):
            part.setEnabled(not importing)
        self._accept.set_words(phrase("import.accepting" if importing else "import.accept"))
        self._judge()

    def _write(self, field: str, words: str):
        """人改了曲名或作曲"""
        setattr(self._draft, field, words)
        self._refresh()
        if field == "title":
            self.retitled.emit()

    def _refresh(self):
        """照 ImportDraft 寫上每一份檔與幾份，再看能不能匯入"""
        draft = self._draft
        parts, repeated = draft.parts, draft.repeated
        self._count.set_words(beside(
            phrase("import.parts", count=len(parts)) if parts else "",
            phrase("library.score") if draft.has_score else phrase("import.no_score"),
            phrase("import.combined") if draft.combined else "",
        ))
        rows = [_FileRow(file, parts.index(file) + 1 if file in parts else 0, file in repeated) for file in draft.files]
        self._files.fill([Line(row.file, row, row.title) for row in rows])
        self._judge()

    def _judge(self):
        """寫上要注意的，與能不能匯入；不動清單，名稱改到一半也不受影響"""
        draft = self._draft
        known = bool(draft.title.strip()) and not self._importing and self._known(draft.title, draft.composer)
        self._warning.set_words(beside(
            phrase("import.broken", count=draft.broken) if draft.broken else "",
            phrase("import.unsure_count", count=draft.unsure) if draft.unsure else "",
            phrase("import.exists", title=draft.title.strip()) if known else "",
        ))
        self._accept.setEnabled(draft.ready and not known and not self._blocked and not self._importing)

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
        """改成總譜、分譜、合併譜或不要；分譜看不出聲部時接著打"""
        self._draft.set_kind(file, kind)
        self._refresh()
        self._files.go_to(file)
        if kind is FileKind.PART and not file.certain:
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
        count = row(self._count, self._warning, margin=look.PAD)
        count.setContentsMargins(look.PAD, look.PAD, look.PAD, 4)
        count.setSpacing(_ASIDE)
        count.setStretchFactor(self._warning, 1)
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
