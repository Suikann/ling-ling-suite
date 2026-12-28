# -*- coding: utf-8 -*-
"""
匯入頁：泠靈猜的曲名、哪份是總譜、每份分譜是哪個聲部，猜錯的在這裡改；譜庫已有同名的在這裡選怎麼放

一次看一首。一起放進來好幾首時寫第幾首，可以說是不是同一套的樂章：是的話曲名、作曲家與怎麼放整套共用，一次匯入整套；
不是的話一首一首匯入，或照同樣的選法一起放。沒有檔的一首（先建曲目）只有曲名與作曲家。

改的都在 ImportBatch 與 ImportDraft（core/import_draft.py）上，按「匯入譜庫」才交出去；抄檔、寫進譜庫與留著改到一半的都由譜庫那一頁做。
"""
from dataclasses import dataclass
from typing import Any, Callable, List, Optional, Sequence, Tuple
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QAbstractItemDelegate, QGridLayout, QWidget
from core.catalog_import import PieceImport, movement_of
from core.catalog_namesakes import Asks, Namesake, Question
from core.catalog_view import CatalogView
from core.constants import CompressionProblem
from core.import_draft import DraftFile, FileKind, ImportBatch, ImportDraft
from core.locale import phrase, t, written
from core.movement_guess import MovementName
from ui.app import look
from ui.app.parts import Field, PushButton, ShortText, Switch, Text, Words, band, beside, column, open_menu, panel, row
from ui.app.question_box import QuestionBox, lacking_words, namesake_words, options_of
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState, badge, button, width_of
from ui.app.seen import Seen

_KINDS = {
    FileKind.SCORE: phrase("library.score"), FileKind.COMBINED: phrase("library.combined"),
    FileKind.PART: phrase("import.kind.part"), FileKind.SKIP: phrase("import.kind.skip"),
}
# 可以直接改的聲部名稱，欄位最寬多少；說明與後面的警示隔多遠
_NAME_WIDTH = 240
_ASIDE = 12
# 沒有可以放的譜的樂章，最多寫幾個的名稱
_MOST_EMPTY = 2
# 兩行字離列的上下緣多遠
_EDGE = 6


@dataclass(frozen=True)
class _FileRow:
    """清單的一列：一份檔，聲部寫成什麼，分譜的序號（其他是 0），是不是跟別份同一個聲部"""
    file: DraftFile
    voice: str
    number: int
    repeated: bool

    @property
    def title(self) -> Words:
        """是什麼：聲部名稱，或總譜、不要"""
        return self.voice if self.file.kind is FileKind.PART else _KINDS[self.file.kind]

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
        words = written(beside(file.shown, phrase("import.pages", count=file.file.pages) if file.file.pages else ""))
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
        editor.setText(self.parent().line(index.row()).data.voice)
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
    closed = Signal()              # 名稱改好了，或不改了

    def __init__(self):
        """按 Enter 是「更改」，按 F2 或點名稱是改名稱"""
        super().__init__(phrase("import.scores"), _FilePainter)

    def finish_renaming(self):
        """名稱改到一半時照打好的收下；清單要重新填之前呼叫，不然打的字會不見"""
        for editor in self.viewport().findChildren(Field):
            self.commitData(editor)
            self.closeEditor(editor, QAbstractItemDelegate.NoHint)

    @property
    def is_renaming(self) -> bool:
        """有一列的名稱正在改"""
        return self.state() == self.State.EditingState

    def closeEditor(self, editor: QWidget, hint: QAbstractItemDelegate.EndEditHint):
        """名稱那一格收起來了，等欄位真的收好再說"""
        super().closeEditor(editor, hint)
        QTimer.singleShot(0, self, self.closed.emit)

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


@dataclass(frozen=True)
class ImportOrder:
    """按了「匯入譜庫」：要放什麼

    Attributes:
        drafts: 放的是哪幾首
        suites: 每一首的內容；同一套的樂章在同一個裡面（CatalogCore.import_pieces）。先建曲目時是空的
    """
    drafts: Tuple[ImportDraft, ...]
    suites: Tuple[Tuple[PieceImport, ...], ...] = ()


class ImportPage(QWidget):
    """匯入頁"""

    accepted = Signal(object)  # 按了「匯入譜庫」：ImportOrder
    cancelled = Signal()
    left_out = Signal()        # 人按了「不要這個樂章」
    told = Signal(object)      # 要在下方說的一句
    retitled = Signal()        # 人改了曲名、樂章，或是不是同一套

    def __init__(self, view: Callable[[], CatalogView]):
        """
        Args:
            view: 現在的譜庫，看有沒有同名的
        """
        super().__init__()
        self._view, self._draft = view, ImportDraft("", ())
        self._batch = ImportBatch("", [self._draft], [MovementName()], False)
        self._asked = Question(Asks.NOTHING)
        self._importing = self._blocked = False
        self._reason: Callable[[], Words] = lambda: ""
        self._name = Text(phrase("import.title"), "title")
        self._place = Text("", "muted")
        self._suite = Switch(phrase("import.suite"), self._take_as_suite)
        self._leave_out = PushButton(phrase("import.leave_out"), self.left_out.emit)
        self._title = Field(phrase("import.field.title"), lambda words: self._write("title", words))
        self._composer = Field(phrase("import.field.composer"), lambda words: self._write("composer", words))
        self._movement = Field(
            phrase("import.field.movement"), lambda words: self._write("movement", words), phrase("import.field.movement.hint"),
        )
        self._arranger = Field(phrase("import.arranger"), self._write_arranger)  # 先建曲目時才有，在樂章的位置
        self._question = QuestionBox()
        self._question.chosen.connect(self._show_about)
        self._question.typed.connect(self._show_about)
        self._count, self._warning = Text("", "muted"), ShortText("", "warn")
        self._files = _FileList()
        self._files.changing.connect(self._open_kinds)
        self._files.renamed.connect(self._rename)
        self._files.closed.connect(self._catch_up)
        self._is_behind = False  # 名稱改到一半時背後換了寫法，改完才重寫清單
        self._cancel = PushButton(phrase("import.cancel"), self.cancelled.emit)
        self._accept_all = PushButton("", lambda: self.accepted.emit(self._everything_like()))
        self._accept = PushButton(phrase("import.accept"), lambda: self.accepted.emit(self._one()), "main")
        self._accept_all.watch(lambda: self._sight_of(self._everything_like))
        self._accept.watch(lambda: self._sight_of(self._one))
        self._arrange()

    @property
    def draft(self) -> ImportDraft:
        """正在改的那一首"""
        return self._draft

    @property
    def batch(self) -> ImportBatch:
        """正在改的那一首跟哪幾首一起放進來"""
        return self._batch

    def show_draft(self, batch: ImportBatch, draft: ImportDraft, takes_focus: bool = True):
        """換上要匯入的一首，游標停在曲名

        Args:
            batch: 跟它一起放進來的
            draft: 看哪一首
            takes_focus: 人正在別的地方打字時不搶走游標
        """
        self._files.finish_renaming()
        self._batch, self._draft = batch, draft
        self._files.fill([])
        self._show_about()
        self._refresh()
        self._files.scrollToTop()
        self._order_tabs()
        if takes_focus:
            self._title.setFocus()

    def rewrite(self):
        """聲部名稱照新的樂器對照重寫；有一列的名稱正在改時，改完才重寫，不會把打到一半的當成聲部"""
        self._is_behind = True
        self._catch_up()

    def _catch_up(self):
        """背後換過寫法的，現在重寫"""
        if self._is_behind and not self._files.is_renaming:
            self._refresh()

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

    def set_from_list(self, reason: Optional[Callable[[], Words]]):
        """這一首是不是搬舊的譜庫時單獨看的：是的話左邊那顆不是取消，是改好的留著、回到那張清單

        Args:
            reason: 現在還為什麼要看一下，這一頁自己看不出來的那幾種；不是搬進來的時為 None
        """
        self._reason = reason or (lambda: "")
        self._cancel.set_words(phrase("import.cancel" if reason is None else "import.back"))
        self._judge()

    def set_state(self, importing: bool, blocked: bool):
        """現在能改什麼；譜庫改了之後也由這裡重新看有沒有同名的

        Args:
            importing: 正在把這一首放進譜庫：什麼都不能改
            blocked: 正在做別的事（讀檔，或匯入另一首）：可以改，但還不能匯入
        """
        self._importing, self._blocked = importing, blocked
        for part in (
            self._title, self._composer, self._movement, self._arranger, self._suite, self._leave_out, self._question, self._files,
            self._cancel,
        ):
            part.setEnabled(not importing)
        self._judge()

    def _write(self, field: str, words: str):
        """人改了曲名、作曲或樂章；改了曲名，自動填上的作曲家也跟著不算了"""
        setattr(self._draft, field, words)
        self._show_about()
        if field != "composer":
            self.retitled.emit()

    def _write_arranger(self, words: str):
        """先建曲目時，人打了編曲者"""
        self._draft.about.arranger = words
        self._judge()

    def _take_as_suite(self, on: bool):
        """人說是同一套的樂章，或各自一首"""
        if on != self._batch.is_suite:
            self._batch.set_suite(on)
            self._batch.is_decided = True
            self._show_about()
            self.retitled.emit()

    def _show_about(self):
        """寫上曲名、作曲與樂章；正在打的那一格本來就一樣，不動它"""
        draft = self._draft
        for field, words in (
            (self._title, draft.title), (self._composer, draft.composer), (self._movement, draft.movement),
            (self._arranger, draft.about.arranger),
        ):
            if field.text() != words:
                field.setText(words)
        self._judge()

    def _refresh(self):
        """照 ImportDraft 寫上每一份檔與幾份，再看能不能匯入"""
        draft, self._is_behind = self._draft, False
        parts, repeated = draft.parts, draft.repeated
        self._count.set_words(phrase("import.blank.about") if draft.is_blank else beside(
            phrase("import.parts", count=len(parts)) if parts else "",
            phrase("library.score") if draft.has_score else phrase("import.no_score"),
            phrase("import.combined") if draft.combined else "",
        ))
        rows = [
            _FileRow(file, draft.written(file), parts.index(file) + 1 if file in parts else 0, file in repeated) for file in draft.files
        ]
        self._files.fill([Line(row.file, row, row.title) for row in rows])
        self._files.setFocusPolicy(Qt.StrongFocus if rows else Qt.NoFocus)  # 先建曲目時清單是空的，按 Tab 不停在那裡
        self._judge()

    def _judge(self):
        """寫上第幾首、要問的、要注意的，與能不能匯入；不動檔案的清單，名稱改到一半也不受影響"""
        draft, batch, view = self._draft, self._batch, self._view()
        together = batch.drafts if batch.is_suite else [draft]
        if not self._importing:  # 正在放進去時留著選好的樣子：已經寫進譜庫、還沒換頁的那一下再問會看到自己
            self._asked = view.question(draft.wanted, draft.about.choice)
            self._show_question(view, together)
        self._show_place()
        self._warning.set_words(self._warnings(view, together))
        can_do = not self._blocked and not self._importing
        if draft.is_blank:
            is_ready = bool(draft.title.strip()) and not view.is_taken(draft.wanted)
        else:
            is_ready = (batch.ready if batch.is_suite else draft.ready) and self._is_answered
        self._accept.setEnabled(is_ready and can_do)
        self._accept.set_words(phrase(
            "import.accepting" if self._importing else "import.blank.accept" if draft.is_blank
            else "import.accept.suite" if batch.is_suite else "import.accept.one" if len(batch.drafts) > 1 else "import.accept",
        ))
        self._accept_all.setVisible(len(batch.drafts) > 1 and not batch.is_suite)
        if self._accept_all.isVisibleTo(self):
            going = [each for each, _answer in batch.all_like(draft.about.choice, view.question)] if is_ready and can_do else []
            is_worth = len(going) > 1 and draft in going
            self._accept_all.set_words(phrase("import.accept.all", count=len(going)) if is_worth else phrase("import.accept.alike"))
            self._accept_all.setEnabled(is_worth)
        self._fit()

    @property
    def _is_answered(self) -> bool:
        """不必問，或選好了"""
        return self._asked.answer is not None or self._asked.asks is Asks.NOTHING

    def _show_question(self, view: CatalogView, together: Sequence[ImportDraft]):
        """寫上要問的；不必問時說會放進先建好的，或譜庫有曲名差一點的

        Args:
            view: 現在的譜庫
            together: 一起放的：整套，或只有這一首
        """
        draft, asked = self._draft, self._asked
        if draft.is_blank:
            asked = Question(Asks.NOTHING)
        told: Words = ""
        alike = view.alike_pieces(draft.wanted) if asked.asks is Asks.NOTHING and not asked.pieces else ()
        if asked.asks is Asks.NOTHING and asked.pieces:
            told = phrase("import.fills", piece=namesake_words(asked.pieces[0]))
        elif alike:
            told = phrase("import.alike.same", piece=namesake_words(alike[0].piece)) if alike[0].is_same_title else phrase(
                "import.alike", title=alike[0].piece.piece.title.strip())

        full_title = one_place_title(asked.pieces[0], draft.chosen()) if asked.asks is Asks.WAY and not self._batch.is_suite else ""
        self._question.show_question(asked, draft.about, options_of(
            asked, full_title, [each.chosen() for each in together], view.book,
        ), told)

    def _show_place(self):
        """第幾首、是不是同一套；只有一首時不寫"""
        drafts, is_suite = self._batch.drafts, self._batch.is_suite
        place = drafts.index(self._draft) + 1 if self._draft in drafts else 1
        self._name.set_words(phrase("import.blank.title" if self._draft.is_blank else "import.title"))
        self._place.set_words(phrase("import.place.suite" if is_suite else "import.place", place=place, count=len(drafts)))
        self._several.setVisible(self._batch.can_be_suite)
        self._leave_out.setVisible(is_suite and len(drafts) > 1)
        self._suite.setChecked(is_suite)
        for part in (self._movement, self._movement_name):
            part.setVisible(not self._draft.is_blank)
        for part in (self._arranger, self._arranger_name):
            part.setVisible(self._draft.is_blank)

    def _warnings(self, view: CatalogView, together: Sequence[ImportDraft]) -> Words:
        """要注意的；參數同 _show_question"""
        draft = self._draft
        others = [each for each in together if each is not draft]
        doubts = sum(each.doubts for each in others)
        is_taken = draft.is_blank and view.is_taken(draft.wanted)
        return beside(
            phrase("import.same_piece", title=draft.title.strip()) if is_taken else lacking_words(self._asked, draft.title.strip()),
            phrase("import.same_movement") if self._batch.repeats_a_movement else phrase(
                "import.same_number", number=self._batch.repeated_number) if self._batch.repeated_number else "",
            _empty_words([each for each in together if not each.has_scores]) if len(together) > 1 else "",
            phrase("import.broken", count=draft.broken) if draft.broken else "",
            phrase("import.unsure_count", count=draft.unsure) if draft.unsure else "",
            phrase("import.others_doubts", count=doubts) if doubts else "",
            "" if self._importing else self._reason(),
        )

    def _one(self) -> ImportOrder:
        """「匯入譜庫」要放的：這一首，或整套"""
        draft, batch, answer = self._draft, self._batch, self._asked.answer
        if draft.is_blank:
            return ImportOrder((draft,))
        if batch.is_suite:
            return ImportOrder(tuple(batch.drafts), (tuple(batch.chosen(answer)),))
        return ImportOrder((draft,), ((draft.chosen(answer),),))

    def _everything_like(self) -> ImportOrder:
        """「都這樣放」要放的：照同樣的選法放得進去的全部；其他的留著"""
        found = list(self._batch.all_like(self._draft.about.choice, self._view().question))
        return ImportOrder(tuple(draft for draft, _answer in found), tuple((draft.chosen(answer),) for draft, answer in found))

    def _sight_of(self, order: Callable[[], ImportOrder]) -> Seen:
        """按下按鈕的時候要放的是什麼；放開時已經不是那樣（譜庫在背後變了）就說一聲，不放"""
        return Seen(order(), order, lambda _now: self.told.emit(phrase("import.changed", title=self._draft.title.strip())))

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
        """標題列，第幾首，三個欄位，要問的，幾份，清單"""
        fields = QGridLayout()
        fields.setContentsMargins(look.PAD, look.PAD, look.PAD, look.CAPTION_GAP)
        fields.setHorizontalSpacing(look.SECTION_GAP)
        fields.setVerticalSpacing(look.CAPTION_GAP)
        self._movement_name = Text(phrase("import.field.movement"), "caption")
        for place, (words, field, share) in enumerate((
            (Text(phrase("import.field.title"), "caption"), self._title, 5),
            (Text(phrase("import.field.composer"), "caption"), self._composer, 3), (self._movement_name, self._movement, 3),
        )):
            fields.addWidget(words, 0, place)
            fields.addWidget(field, 1, place)
            fields.setColumnStretch(place, share)
        self._arranger_name = Text(phrase("import.arranger"), "caption")
        fields.addWidget(self._arranger_name, 0, 2)
        fields.addWidget(self._arranger, 1, 2)
        count = row(self._count, self._warning, margin=look.PAD)
        count.setContentsMargins(look.PAD, look.PAD, look.PAD, 4)
        count.setSpacing(_ASIDE)
        count.setStretchFactor(self._warning, 1)
        self._several, several = QWidget(), row(self._place, self._suite, self._leave_out, None)
        self._several.setLayout(several)
        body = column()
        body.addLayout(fields)
        body.addWidget(self._question)
        body.addLayout(count)
        body.addWidget(self._files, 1)
        whole = column()
        whole.addWidget(self._arrange_head())
        whole.addWidget(panel("canvas", body), 1)
        self.setLayout(whole)

    def _arrange_head(self) -> QWidget:
        """標題列與它的下一排：第幾首在哪一排都放在同一個元件裡，標題列的底色墊在後面

        兩排各是一個元件的話，換排就是換上層元件，Qt 會先把它藏起來、之後才再打開：那之前排不到它，鍵盤也離開了它。
        """
        self._top = row(self._name, self._several, None, self._cancel, self._accept_all, self._accept, margin=look.PAD)
        self._below = row(margin=look.PAD)  # 標題列放不下時，第幾首換到這裡
        ground, lines = band(), QGridLayout()
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setSpacing(0)
        lines.addLayout(self._top, 0, 0)
        lines.addWidget(ground, 0, 0)
        lines.addLayout(self._below, 1, 0)
        self._head = panel("canvas", lines)
        ground.lower()
        return self._head

    def resizeEvent(self, event):
        """標題列放不下第幾首時，換到下一排"""
        super().resizeEvent(event)
        self._fit()

    def event(self, event) -> bool:
        """裡面的字變長變短（換語言、換字型）時重新看放不放得下"""
        handled = super().event(event)
        if event.type() == QEvent.LayoutRequest:
            self._fit()
        return handled

    def _fit(self):
        """第幾首放在標題列還是下一排"""
        buttons = [each for each in (self._cancel, self._accept_all, self._accept) if each.isVisibleTo(self)]
        needed = sum(each.sizeHint().width() + look.GAP for each in (self._name, self._several, *buttons)) + 2 * look.PAD
        is_wide = needed <= self.width() or not self._batch.can_be_suite  # 只有一首時不寫
        if is_wide and self._below.count():
            self._top.insertWidget(1, self._several)
        elif not is_wide and not self._below.count():
            self._below.addWidget(self._several)
        self._below.setContentsMargins(look.PAD, 0 if is_wide else look.PAD, look.PAD, 0)
        for each in (self._head, self):
            each.layout().activate()  # 馬上排好，不等下一輪：拖著視窗邊時才不會疊在一起

    def _order_tabs(self):
        """按 Tab 由上往下走，最後才是標題列的按鈕；要等這一頁放進主視窗才排得動，之前排的 Qt 不認"""
        order = (
            self._suite, self._leave_out, self._title, self._composer, self._movement, self._arranger, *self._question.tab_order, self._files, self._cancel,
            self._accept_all, self._accept,
        )
        for before, after in zip(order, order[1:]):
            self.setTabOrder(before, after)


def _empty_words(empty: Sequence[ImportDraft]) -> Words:
    """哪幾個樂章沒有可以放的譜；沒有時為空字串"""
    if not empty:
        return ""
    if len(empty) > _MOST_EMPTY:
        return phrase("import.empty.several", count=len(empty))
    return phrase("import.empty", movements=tuple(phrase("import.voice.named", name=each.place_title) for each in empty))


def one_place_title(one: Namesake, chosen: PieceImport) -> str:
    """選項裡怎麼叫譜庫的那一首：放進哪個樂章的，寫到那個樂章；譜庫還沒有那個樂章時是空字串，只寫曲名"""
    movement = movement_of(one, chosen.movement) if chosen.movement else None
    return " ".join(filter(None, (one.piece.title.strip(), movement.text))) if movement else ""
