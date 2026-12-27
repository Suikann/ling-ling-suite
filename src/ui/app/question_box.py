# -*- coding: utf-8 -*-
"""
匯入頁上「譜庫已經有同名的，這是哪一種」：一組單選，選了緊跟著它要打的字

要問什麼、答了沒有由譜庫決定（core/catalog_namesakes.py 的 Question），這裡只寫出來、把人選的記在那一首（About.choice）。
沒有預設。不必問的時候寫一句：會放進先建好的那一首，或譜庫有曲名差一點的。
"""
from dataclasses import dataclass
from typing import Callable, List, NamedTuple, Optional, Sequence, Tuple
from PySide6.QtCore import QRectF, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QWidget
from core.catalog_import import Changes
from core.catalog_namesakes import Asks, Choice, Namesake, Question, Way, edition_label
from core.import_draft import About
from core.locale import Phrase, phrase, t, written
from ui.app import look
from ui.app.parts import Field, ShortText, Words, column, row
from ui.app.rows import Drawn, DrawnList, Line, RowPainter, RowState

# 圓圈與後面的字隔多遠；兩行字離列的上下緣多遠
_ASIDE = 12
_EDGE = 6
# 留著原本的譜的，最多寫幾個聲部的名稱，再多就寫幾份
_MOST_NAMES = 3


class OptionKey(NamedTuple):
    """是哪一個選項：什麼關係（問是哪一首的時候是 None）、哪一首、哪個版本；「都不是」與「只是同名」的曲目是空字串"""
    way: Optional[Way]
    piece_id: str = ""
    edition_id: str = ""


@dataclass(frozen=True)
class _Option:
    """一個選項：叫什麼、說明、選了沒有、底下有沒有要打的字"""
    title: Words
    about: Words
    is_chosen: bool = False
    has_fields: bool = False


class _OptionPainter(RowPainter):
    """圓圈、選項與說明；選了而要打字的多留一排"""

    pad = look.PAD - look.INSET  # 圓圈貼齊對齊線，底色往外多一點
    marks_chosen = False

    def height(self, data: _Option) -> int:
        """兩行字，加上要打字的那一排"""
        return look.TWO_LINE_ROW + (look.CONTROL_HEIGHT + look.GAP if data.has_fields else 0)

    def texts(self, data: _Option, box: QRectF, _state: RowState) -> List[Drawn]:
        """圓圈，右邊上下兩行"""
        left, top = box.left() + look.INSET, box.top()
        circle = QRectF(left, top + (look.TWO_LINE_ROW - look.OPTION) / 2, look.OPTION, look.OPTION)
        words = QRectF(circle.right() + _ASIDE, top + _EDGE, box.right() - look.INSET - circle.right() - _ASIDE, 22)
        below = QRectF(words.left(), top + look.TWO_LINE_ROW - _EDGE - 20, words.width(), 20)
        color, icon, state = ("accent_text", "option_on", t("import.option.on")) if data.is_chosen else ("muted", "option", "")
        return [
            Drawn(state, circle, color, icon=icon, icon_size=look.OPTION_ICON), Drawn(written(data.title), words, weight=QFont.Medium, short=True),
            Drawn(written(data.about), below, "muted", look.CAPTION_SIZE, short=True),
        ]

    def fields_box(self, box: QRectF) -> QRectF:
        """要打的字在這一列的哪裡：對齊選項的字"""
        left = box.left() + look.INSET + look.OPTION + _ASIDE
        return QRectF(left, box.top() + look.TWO_LINE_ROW, box.right() - look.INSET - left, look.CONTROL_HEIGHT)


class _Options(DrawnList):
    """全部的選項，不捲動；要打的字放在選到的那一列裡"""

    def __init__(self):
        """按一下，或鍵盤走到按空白鍵、Enter 就選"""
        super().__init__(phrase("import.question"), _OptionPainter)
        self._fields: Optional[QWidget] = None

    def show_options(self, lines: Sequence[Line], chosen: Optional[OptionKey], fields: Optional[QWidget]):
        """換上選項；高度剛好放得下全部

        Args:
            lines: 每一個，data 是 _Option
            chosen: 選了哪一個；還沒選時為 None
            fields: 放在選到的那一列裡、要打的字；沒有時為 None
        """
        self._fields = fields
        self.fill(lines, chosen)
        self.setFixedHeight(sum(self._painter.height(line.data) for line in lines))
        self.place_fields()

    def resizeEvent(self, event):
        """寬度變了，欄位跟著"""
        super().resizeEvent(event)
        self.place_fields()

    def place_fields(self):
        """把要打的字放進選到的那一列"""
        row = next((row for row in range(self.count()) if self.line(row).data.has_fields), None)
        if self._fields is not None and row is not None:
            self._fields.setGeometry(self._painter.fields_box(self.box(self.visualItemRect(self.item(row)))).toRect())


class QuestionBox(QWidget):
    """要問的，與不必問時說的一句"""

    chosen = Signal()  # 人選了，或打了字：About 已經改好
    typed = Signal()

    def __init__(self):
        """一開始什麼都不問"""
        super().__init__()
        self._about, self._keys = About(""), ()
        self._pieces: Tuple[Namesake, ...] = ()
        self._told, self._options = ShortText("", "muted"), _Options()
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

    def show_question(
        self, asked: Question, about: About, full_title: str, changes: Callable[[Namesake, str], Changes], told: Words = "",
    ):
        """照現在要問的重寫；打到一半的字與鍵盤走到哪裡都留著

        Args:
            asked: 要問什麼
            about: 正在放哪一首，選了什麼記在這裡
            full_title: 選項裡怎麼叫它；空字串時照譜庫的曲名
            changes: 換成修正過的會換掉什麼：（哪一首，哪個版本）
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
            Line(each, _Option(title, words, each == key, each == key and fields is not None), title)
            for each, title, words in _options_of(asked, full_title, changes)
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
        about, before = self._about, self._about.choice
        if key.way is None and key.piece_id:
            one = next(each for each in self._pieces if each.piece.id == key.piece_id)
            about.composer = one.composer or about.composer
            about.choice = Choice(piece_id=key.piece_id)
        elif key.way is Way.NAMESAKE:
            if before.piece_id:  # 作曲家是選了哪一首才填上的，不是這一首的
                about.composer = ""
            about.choice = Choice(piece_id="", way=Way.NAMESAKE)
        else:
            about.choice = Choice(before.piece_id, key.way, key.edition_id, before.name, before.old_name)
        self.chosen.emit()
        first = {Way.EDITION: self._name, Way.NAMESAKE: self._arranger if about.composer else self._composer}.get(key.way)
        if first is not None:
            first.setFocus()

    def _name_editions(self):
        """打了版本的名稱"""
        choice = self._about.choice
        self._about.choice = Choice(choice.piece_id, choice.way, choice.edition_id, self._name.text(), self._old_name.text())
        self.typed.emit()

    def _say_whose(self):
        """打了作曲家或編曲者"""
        self._about.composer, self._about.arranger = self._composer.text(), self._arranger.text()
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
    """選了哪一個選項；還沒選時為 None"""
    if asked.asks is Asks.WHICH:
        return OptionKey(Way.NAMESAKE) if choice.piece_id == "" else None
    if asked.asks is not Asks.WAY or choice.way is None or choice.way is Way.FILL:
        return None
    one = asked.pieces[0]
    if choice.way is Way.REPLACE:
        return OptionKey(choice.way, one.piece.id, choice.edition_id) if asked.answer else None
    return OptionKey(choice.way, one.piece.id if choice.way is Way.EDITION else "")


def _options_of(asked: Question, full_title: str, changes: Callable[[Namesake, str], Changes]) -> List[Tuple[OptionKey, Words, Words]]:
    """每一個選項：（哪一個，叫什麼，說明）；參數同 show_question"""
    if asked.asks is Asks.NOTHING:
        return []
    if asked.asks is Asks.WHICH:
        return [
            *((OptionKey(None, each.piece.id), namesake_words(each), phrase("import.which.known")) for each in asked.pieces),
            (OptionKey(Way.NAMESAKE), phrase("import.which.none"), phrase("import.which.none.about")),
        ]
    one = asked.pieces[0]
    whose, several = namesake_words(one, full_title), len(one.editions) > 1
    replacing = [(
        OptionKey(Way.REPLACE, one.piece.id, edition.id),
        phrase("import.way.replace.edition", piece=whose, edition=edition_label(edition) or phrase("import.edition.nth", number=number))
        if several else phrase("import.way.replace", piece=whose),
        _changes_words(changes(one, edition.id)),
    ) for number, edition in enumerate(one.editions, start=1)]
    return [
        *replacing,
        (OptionKey(Way.EDITION, one.piece.id), phrase("import.way.edition", piece=whose), phrase("import.way.edition.about")),
        (OptionKey(Way.NAMESAKE), phrase("import.way.namesake"), phrase("import.way.namesake.about")),
    ]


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
