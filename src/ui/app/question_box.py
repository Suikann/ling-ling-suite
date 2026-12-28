# -*- coding: utf-8 -*-
"""
匯入頁上「譜庫已經有同名的，這是哪一種」：一組單選，選了緊跟著它要打的字

要問什麼、答了沒有由譜庫決定（core/catalog_namesakes.py 的 Question），這裡只寫出來、把人選的記在那一首（About.choice）。
沒有預設。不必問的時候寫一句：會放進先建好的那一首，或譜庫有曲名差一點的。
"""
from dataclasses import dataclass, replace
from typing import Any, List, NamedTuple, Optional, Sequence, Tuple
from PySide6.QtCore import QRectF, QSize, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QWidget
from core.catalog_import import Changes, PieceImport, changes_of
from core.catalog_models import Edition
from core.catalog_namesakes import Asks, Choice, Lacks, Namesake, Question, Way, edition_label
from core.catalog_twins import OwnEdition
from core.catalog_voices import has_file
from core.import_draft import About
from core.instrument_book import InstrumentBook
from core.locale import Phrase, phrase, t, written
from ui.app import look
from ui.app.parts import Field, ShortText, Words, column, row
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState

# 兩行字離列的上下緣多遠
_EDGE = 6
# 留著原本的譜的，最多寫幾個聲部的名稱，再多就寫幾份
_MOST_NAMES = 3


class OptionKey(NamedTuple):
    """是哪一個選項：什麼關係（問是哪一首的時候是 None）、哪一首、哪個版本；「都不是」與「只是同名」的曲目是空字串"""
    way: Optional[Way]
    piece_id: str = ""
    edition_id: str = ""


class Option(NamedTuple):
    """一個選項：哪一個，叫什麼，說明"""
    key: OptionKey
    title: Words
    about: Words


@dataclass(frozen=True)
class _Drawn:
    """畫的一個選項：叫什麼、說明、選了沒有、底下有沒有要打的字"""
    title: Words
    about: Words
    is_chosen: bool = False
    has_fields: bool = False


class _OptionPainter(RowPainter):
    """圓圈、選項與說明；選了而要打字的多留一排"""

    pad = look.PAD - look.INSET  # 圓圈貼齊對齊線，底色往外多一點
    marks_chosen = False

    def height(self, data: _Drawn) -> int:
        """兩行字，加上要打字的那一排"""
        return look.TWO_LINE_ROW + (look.CONTROL_HEIGHT + look.GAP if data.has_fields else 0)

    def texts(self, data: _Drawn, box: QRectF, _state: RowState) -> List[Drawn]:
        """圓圈，右邊上下兩行"""
        left, top = box.left() + look.INSET, box.top()
        circle = QRectF(left, top + (look.TWO_LINE_ROW - look.OPTION) / 2, look.OPTION, look.OPTION)
        words = QRectF(left + look.BADGE_ROOM, top + _EDGE, box.right() - look.INSET - left - look.BADGE_ROOM, 22)  # 跟下面檔案清單的字對齊
        below = QRectF(words.left(), top + look.TWO_LINE_ROW - _EDGE - 20, words.width(), 20)
        color, icon, state = ("accent_text", "option_on", t("import.option.on")) if data.is_chosen else ("muted", "option", "")
        return [
            Drawn(state, circle, color, icon=icon, icon_size=look.OPTION_ICON), Drawn(written(data.title), words, weight=QFont.Medium, short=True),
            Drawn(written(data.about), below, "muted", look.CAPTION_SIZE, short=True),
        ]

    def fields_box(self, box: QRectF) -> QRectF:
        """要打的字在這一列的哪裡：對齊選項的字"""
        left = box.left() + look.INSET + look.BADGE_ROOM
        return QRectF(left, box.top() + look.TWO_LINE_ROW, box.right() - look.INSET - left, look.CONTROL_HEIGHT)


class OptionList(DrawnList):
    """全部的選項，放不下時自己捲；要打的字放在選到的那一列裡"""

    def __init__(self, name: Words):
        """按一下，或鍵盤走到按空白鍵、Enter 就選

        Args:
            name: 這份清單叫什麼（給螢幕閱讀器）
        """
        super().__init__(name, _OptionPainter)
        self._height = 0
        self._fields: Optional[QWidget] = None
        self.verticalScrollBar().valueChanged.connect(self.place_fields)

    def show_options(self, lines: Sequence[Line], chosen: Optional[OptionKey], fields: Optional[QWidget]):
        """換上選項；視窗夠高時剛好放得下全部，不夠時留得下選到的那一個

        Args:
            lines: 每一個（option_line）
            chosen: 選了哪一個；還沒選時為 None
            fields: 放在選到的那一列裡、要打的字；沒有時為 None
        """
        self._fields = fields
        self.fill(lines, chosen)
        if self.hasFocus() and lines and self.currentRow() < 0:
            self.setCurrentRow(0)  # 選了是哪一位的之後換成別的選項：鍵盤停在第一個，外框才看得到
        heights = [self._painter.height(line.data) for line in lines]
        self._height = sum(heights)
        self.setMinimumHeight(max(heights, default=0))
        self.setMaximumHeight(self._height)
        self.updateGeometry()
        self.place_fields()

    def sizeHint(self) -> QSize:
        """放得下全部"""
        return QSize(super().sizeHint().width(), self._height)

    def resizeEvent(self, event):
        """寬度變了，欄位跟著"""
        super().resizeEvent(event)
        self.place_fields()

    def place_fields(self, _scrolled: int = 0):
        """把要打的字放進選到的那一列"""
        row = next((row for row in range(self.count()) if self.line(row).data.has_fields), None)
        if self._fields is not None and row is not None:
            self._fields.setGeometry(self._painter.fields_box(self.box(self.visualItemRect(self.item(row)))).toRect())


def option_line(key: Any, title: Words, about: Words, is_chosen: bool, has_fields: bool = False) -> Line:
    """清單上的一個選項

    Args:
        key: 認得出是哪一個
        title: 叫什麼
        about: 說明
        is_chosen: 選了沒有
        has_fields: 底下有沒有要打的字
    """
    return Line(key, _Drawn(title, about, is_chosen, has_fields), title)


def lacking_words(asked: Question, title: str) -> Words:
    """選了還不能放的原因；沒有要說的為空字串

    Args:
        asked: 要問什麼
        title: 要放進來的曲名
    """
    return {
        Lacks.SAME_NAME: phrase("import.same_edition"), Lacks.SAME_PIECE: phrase("import.same_piece", title=title),
        Lacks.GONE: phrase("import.changed", title=title),
    }.get(asked.lacks, "")


class QuestionBox(QWidget):
    """要問的，與不必問時說的一句"""

    chosen = Signal()  # 人選了，或打了字：About 已經改好
    typed = Signal()

    def __init__(self):
        """一開始什麼都不問"""
        super().__init__()
        self._about, self._keys = About(""), ()
        self._pieces: Tuple[Namesake, ...] = ()
        self._told, self._options = ShortText("", "muted"), OptionList(phrase("import.question"))
        self._options.picked.connect(self._pick)
        self._name = Field(phrase("import.edition.new"), lambda _words: self._name_editions(), phrase("import.edition.new"))
        self._old_name = Field(phrase("import.edition.old"), lambda _words: self._name_editions(), phrase("import.edition.old"))
        self._composer = Field(phrase("import.composer"), lambda _words: self._say_whose(), phrase("import.composer"))
        self._arranger = Field(phrase("import.arranger"), lambda _words: self._say_whose(), phrase("import.arranger"))
        self._names = self._pair(self._name, self._old_name)
        self._whose = self._pair(self._composer, self._arranger)
        told = row(self._told, margin=look.PAD)
        told.setContentsMargins(look.PAD, look.CAPTION_GAP, look.PAD, 0)
        whole = column()
        whole.addLayout(told)
        whole.addWidget(self._options)
        self.setLayout(whole)

    @property
    def tab_order(self) -> Tuple[QWidget, ...]:
        """按 Tab 依序走到的"""
        return self._options, self._name, self._old_name, self._composer, self._arranger

    def show_question(self, asked: Question, about: About, options: Sequence[Option], told: Words = ""):
        """照現在要問的重寫；打到一半的字與鍵盤走到哪裡都留著

        Args:
            asked: 要問什麼
            about: 正在放哪一首，選了什麼記在這裡
            options: 每一個選項怎麼寫（options_of、twin_options_of）
            told: 不必問時說的一句
        """
        self._about, self._pieces = about, asked.pieces
        choice, unnamed = about.choice, len(asked.pieces) == 1 and asked.pieces[0].unnamed is not None
        key = _chosen_key(asked, choice)
        fields = {Way.EDITION: self._names, Way.NAMESAKE: self._whose}.get(key.way) if key else None
        for field, words in (
            (self._name, choice.name), (self._old_name, choice.old_name), (self._composer, about.composer), (self._arranger, about.arranger),
        ):
            if field.text() != words:
                field.setText(words)
        self._old_name.setVisible(unnamed)
        lines = [
            option_line(each, title, words, each == key, each == key and fields is not None) for each, title, words in options
        ]
        self._options.show_options(lines, key, fields)
        for each in (self._names, self._whose):
            each.setVisible(each is fields)
        self._told.set_words(told)
        self._told.setVisible(told != "")
        self._options.setVisible(bool(lines))
        self.setVisible(told != "" or bool(lines))

    def _pick(self, key: OptionKey):
        """選了一個：記下來，游標到要打的第一格"""
        about, one = self._about, next((each for each in self._pieces if each.piece.id == key.piece_id), None)
        about.pick(Choice(key.piece_id, key.way, key.edition_id), one.composer if one and key.way is None else "")
        self.chosen.emit()
        first = {Way.EDITION: self._name, Way.NAMESAKE: self._arranger if about.composer else self._composer}.get(key.way)
        if first is not None and first.isVisibleTo(self):
            first.setFocus()

    def _name_editions(self):
        """打了版本的名稱"""
        self._about.choice = replace(self._about.choice, name=self._name.text(), old_name=self._old_name.text())
        self.typed.emit()

    def _say_whose(self):
        """打了作曲家或編曲者"""
        self._about.write_composer(self._composer.text())
        self._about.arranger = self._arranger.text()
        self.typed.emit()

    def _pair(self, *fields: Field) -> QWidget:
        """並排的兩個欄位，放在選項的清單上面"""
        both, inside = QWidget(self._options.viewport()), row(*fields, None)
        for field in fields:
            field.setMaximumWidth(look.PAIRED_FIELD)
            inside.setStretchFactor(field, 1)
        both.setLayout(inside)
        both.hide()
        return both


def namesake_words(one: Namesake, title: str = "") -> Phrase:
    """譜庫裡的一首怎麼叫：「關迺忠的「望春風」」，有編曲者的寫上

    Args:
        one: 哪一首
        title: 曲名要寫成什麼（連同樂章）；省略時照譜庫的
    """
    title, arranger = title or one.piece.title.strip(), one.piece.arranger.strip()
    words = phrase("import.whose", composer=one.composer, title=title) if one.composer else phrase("import.whose.unknown", title=title)
    return phrase("import.whose.arranged", piece=words, arranger=arranger) if arranger else words


def _chosen_key(asked: Question, choice: Choice) -> Optional[OptionKey]:
    """選了哪一個選項；還沒選、選過的不算數了、不問了時為 None"""
    if not asked.pieces or asked.asks is Asks.GONE or asked.lacks in (Lacks.CHOICE, Lacks.GONE) or choice.way is None:
        return None
    if choice.way is Way.NAMESAKE:
        return OptionKey(choice.way)
    return OptionKey(choice.way, asked.pieces[0].piece.id, "" if choice.way in (Way.EDITION, Way.FILL) else choice.edition_id)


def options_of(asked: Question, full_title: str, suite: Sequence[PieceImport], book: InstrumentBook) -> List[Option]:
    """匯入時的每一個選項

    Args:
        asked: 要問什麼
        full_title: 選項裡怎麼叫它；空字串時照譜庫的曲名
        suite: 要放什麼；同一套時是每個樂章
        book: 譜庫的樂器對照
    """
    if asked.asks is not Asks.WAY:
        return _which_of(asked)
    one = asked.pieces[0]
    whose = namesake_words(one, full_title)
    replacing = [Option(
        OptionKey(Way.REPLACE, one.piece.id, edition.id),
        phrase("import.way.replace.edition", piece=whose, edition=_edition_words(edition, number))
        if len(one.editions) > 1 else phrase("import.way.replace", piece=whose),
        _changes_words(changes_of(one, edition.id, suite, book)),
    ) for number, edition in enumerate(one.editions, start=1)]
    return [
        *replacing,
        Option(OptionKey(Way.EDITION, one.piece.id), phrase("import.way.edition", piece=whose), phrase("import.way.edition.about")),
        Option(OptionKey(Way.NAMESAKE), phrase("import.way.namesake"), phrase("import.way.namesake.about")),
    ]


def twin_options_of(
    asked: Question, own: OwnEdition, book: InstrumentBook, is_arriving: bool = False, is_next: bool = False,
) -> List[Option]:
    """兩台都加了同一首，或沒登入時整理的跟譜庫同名時的每一個選項：各有幾份、用哪一邊的會怎樣；自己的還沒有譜時只問是不是同一首

    Args:
        asked: 要問什麼
        own: 自己的那一首，現在問的這個版本
        book: 譜庫的樂器對照
        is_arriving: 沒登入時整理的：另一邊是譜庫裡的，不是別台加的
        is_next: 前面的版本已經說是同一首了
    """
    if asked.asks in (Asks.WHICH, Asks.GONE):
        return _which_of(asked)
    other, there = asked.pieces[0], "twin.arriving" if is_arriving else "twin"
    differs = [] if is_next else [Option(OptionKey(Way.NAMESAKE), phrase("twin.way.namesake"), phrase("import.way.namesake.about"))]
    if asked.asks is Asks.NOTHING:  # 另一邊的還沒有譜
        return [Option(OptionKey(Way.FILL, other.piece.id), phrase("twin.way.same"), phrase("twin.count.mine", count=own.scores)), *differs]
    free = [(number, edition) for number, edition in enumerate(other.editions, start=1) if edition.id not in asked.taken]
    kept = next((edition.id for _number, edition in free if edition.id == other.active), free[0][1].id if free else None)
    keeping = [] if kept is None else [_keeping(other, kept, own, book, there)]
    if not own.scores:
        return [*keeping, *(differs if keeping else [_as_edition(other)])]
    replacing = [Option(
        OptionKey(Way.REPLACE, other.piece.id, edition.id),
        phrase("twin.way.mine.edition", edition=_edition_words(edition, number)) if len(other.editions) > 1 else phrase("twin.way.mine"),
        phrase(
            "import.changes.and", left=phrase("twin.count.mine", count=own.scores),
            right=_changes_words(changes_of(other, edition.id, own.suite, book)),
        ),
    ) for number, edition in free]
    return [*replacing, *keeping, _as_edition(other), *differs]


def _keeping(other: Namesake, edition_id: str, own: OwnEdition, book: InstrumentBook, there: str) -> Option:
    """留著另一邊的譜，缺的才補

    Args:
        other: 另一邊的那一首
        edition_id: 它的哪個版本
        own: 自己的這個版本
        book: 譜庫的樂器對照
        there: 另一邊怎麼叫（字串鍵的開頭）
    """
    count = sum(has_file(part) for part in other.parts if part.edition_id == edition_id)
    added = changes_of(other, edition_id, own.suite, book)
    more, about = added.added + added.more_combined, phrase(f"{there}.count.theirs", count=count)
    return Option(
        OptionKey(Way.KEEP, other.piece.id, edition_id), phrase(f"{there}.way.theirs" if own.scores else "twin.way.same"),
        phrase("import.changes.and", left=about, right=phrase("twin.count.more", count=more)) if more else about,
    )


def _as_edition(other: Namesake) -> Option:
    """兩個版本都留"""
    return Option(OptionKey(Way.EDITION, other.piece.id), phrase("twin.way.both"), phrase("import.way.edition.about"))


def _which_of(asked: Question) -> List[Option]:
    """是哪一首的；不必問時是空的，選過的不在了、也沒有別首時只有「當成新的一首」"""
    if asked.asks is Asks.NOTHING:
        return []
    if asked.asks is Asks.GONE:
        return [Option(OptionKey(None), phrase("import.gone.new"), phrase("import.gone.new.about"))]
    return [
        *(Option(OptionKey(None, each.piece.id), namesake_words(each), phrase("import.which.known")) for each in asked.pieces),
        Option(OptionKey(Way.NAMESAKE), phrase("import.which.none"), phrase("import.which.none.about")),
    ]


def _edition_words(edition: Edition, number: int) -> Words:
    """一個版本叫什麼；沒有名稱的寫第幾個"""
    return edition_label(edition) or phrase("import.edition.nth", number=number)


def _changes_words(changes: Changes) -> Words:
    """會換掉什麼：「換 18 份，多 1 份，曲笛留著原本的譜」；還沒切的合併譜寫出換掉的是哪一份"""
    combined = changes.combined
    line, *rest = [
        *([phrase("import.changes.combined.replaced", name=combined[0])] if len(combined) == 1 else []),
        *([phrase("import.changes.combined.several", count=len(combined))] if len(combined) > 1 else []),
        *([phrase("import.changes.combined")] if changes.is_cut_first else [
            phrase("import.changes.combined.added", count=changes.more_combined)] if changes.more_combined else []),
        *([phrase("import.changes.replaced", count=changes.replaced)] if changes.replaced else []),
        *([phrase("import.changes.added", count=changes.added)] if changes.added else []),
        *([_kept_words(changes)] if changes.kept else []),
    ] or [""]
    for words in rest:
        line = phrase("import.changes.and", left=line, right=words)
    return line


def _kept_words(changes: Changes) -> Phrase:
    """哪些留著原本的譜：「總譜、曲笛留著原本的譜」；好幾個樂章時聲部名稱會重複，寫幾份、在哪幾個樂章"""
    count, places = len(changes.kept), [_named(name) for name in changes.kept_in]
    if places and len(places) <= _MOST_NAMES:
        return phrase("import.changes.kept.in", count=count, movements=tuple(places))
    if places:
        return phrase("import.changes.kept.movements", count=count, movements=len(places))
    if count > _MOST_NAMES:
        return phrase("import.changes.kept.many", count=count)
    return phrase("import.changes.kept", names=tuple(_named(name) if name else phrase("library.score") for name in changes.kept))


def _named(name: str) -> Phrase:
    """譜庫裡寫的名稱，跟泠靈自己的字排在一起"""
    return phrase("import.voice.named", name=name)
