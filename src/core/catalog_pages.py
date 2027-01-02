# -*- coding: utf-8 -*-
"""
譜庫目錄給人看、也給人改的頁：有哪些欄、每一列寫什麼

PAGES 是全部的頁，依在試算表最前面的順序；曲目總覽、演出、外借、樂器、編制與分譜（GLOSSARY.md、ADR 0007）。每一頁是一個 Page：
欄的定義（PageColumn：欄名、寬度、怎麼呈現）與從程式用的工作表算出每一列的函式。這裡只吃資料、回傳資料：
頁上的列跟上次寫的差在哪裡、要改哪幾格在 core/catalog_page_compare.py，寫進試算表在 services/catalog_writer.py，
格式變成 Google 的請求在 services/sheet_requests.py，三處都照 PAGES 做，不認得個別的頁。

加一欄：在那一頁的 columns 加一個 PageColumn（放在備註這類最後一欄的前面，不改既有的先後），rows 算出它的內容；既有的譜庫
下次打開時自己補上（core/catalog_page_layout.py）。要讓人改得了再加收進（core/catalog_take_in.py）。
拿掉一欄：從 columns 移到 retired，rows 照樣算它的內容，人改了還沒收的收完才會真的刪掉。
加一頁：加一個 Page 放進 PAGES，既有的譜庫下次打開時自己補上；要收進時在 core/catalog_take_in.py 的 _TAKERS 換上收法，在
core/catalog_removal.py 的 REMOVALS 加上從譜庫移除一列怎麼做。
曲名的選單取自隱藏的工作表「選單」（SHEET_MENU，曲目編號與顯示文字 CatalogContent.piece_texts），曲目總覽以外的頁曲名也照它寫，
同名的曲目才分得出來。

欄名、格式說明與算出來的文字（缺譜、連結的文字）照譜庫目錄的欄位語言，不看介面語言：每台電腦寫出來的才一樣，
不會你改過來、我改回去。程式照欄的位置讀寫，不看欄名；編號欄藏在主要那一欄後面（第二欄），框選看得到的欄排序時
它也在範圍裡。

使用範例：
    from core.catalog_pages import PAGES, CatalogContent
    content = CatalogContent(tables, LOCALE_ZH_TW)        # 各工作表的列，含標題列
    for page in PAGES:
        header = page.header(LOCALE_ZH_TW)                # 每一欄的欄名與滑鼠停留時的說明
        rows = page.rows(content)                         # List[PageRow]
"""
import re
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from core.catalog_constants import (
    PERFORMANCE_STATUS_LABELS, SHEET_CLUB_SETTINGS, SHEET_COMPOSERS, SHEET_CONCERT_HEADCOUNTS, SHEET_CONCERTS, SHEET_DURATIONS,
    SHEET_EDITIONS, SHEET_INSTRUMENTS, SHEET_INSTRUMENTS_PAGE, SHEET_LOANS, SHEET_LOANS_PAGE, SHEET_MENU, SHEET_MOVEMENTS,
    SHEET_OVERVIEW, SHEET_PARTS, SHEET_PARTS_PAGE, SHEET_PERFORMANCES, SHEET_PERFORMANCES_PAGE, SHEET_PIECES, SHEET_SECTIONS,
)
from core.catalog_display import movement_text, piece_texts
from core.catalog_durations import PieceDurations
from core.catalog_headers import in_language, other_language
from core.catalog_list import edition_instrumentation, last_performed
from core.catalog_models import (
    Composer, Concert, ConcertHeadcount, Duration, Edition, Loan, Movement, Part, Performance, Piece, edition_played, is_true,
    sort_order_key,
)
from core.catalog_numbering import is_numbered
from core.catalog_performances import dated
from core.catalog_rows import numbered_models, read_models
from core.catalog_voices import EditionVoices, PlaceParts, part_headcount
from core.constants import LOCALE_EN, OrchestraType
from core.instrument_book import InstrumentBook, InstrumentEntry, book_in_tables
from core.locale import t_in
from core.models import format_duration
from core.score_order import section_names
from core.sections import section_in
from core.stage_headcounts import StageVoice, chosen_headcounts, headcounts_text, stage_voices
from core.voice_names import words_key

# 編號欄的鍵：每一頁都有，藏在主要那一欄後面
ID_COLUMN = "id"

# 頁的內容從哪些工作表算出來：寫入會動到其中任一張時，頁跟著更新。CORE_SOURCES 一定要有，其餘的舊的譜庫目錄可能還沒有
CORE_SOURCES = (SHEET_PIECES, SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS)
PAGE_SOURCES = CORE_SOURCES + (
    SHEET_PERFORMANCES, SHEET_DURATIONS, SHEET_CONCERTS, SHEET_CONCERT_HEADCOUNTS, SHEET_LOANS, SHEET_INSTRUMENTS, SHEET_SECTIONS,
    SHEET_CLUB_SETTINGS,
)

_FOLDER_URL = "https://drive.google.com/drive/folders/{}"
_FILE_URL = "https://drive.google.com/file/d/{}/view"
# 編制與分譜裡總譜那一列的編號的開頭
_SCORE_ROW = "score:"
# 樂器那一頁的聲部組：欄的鍵 → 哪種樂團
SECTION_KEYS = {"chinese": OrchestraType.CHINESE, "western": OrchestraType.WESTERN}
# Google 雲端硬碟的網址裡的檔案或資料夾 ID；網址列複製的帶 /u/4/ 一類的帳號序號
_DRIVE_ID = re.compile(r"https?://(?:drive|docs)\.google\.com/\S*?(?:/folders/|/d/|[?&]id=)([\w-]+)")


@dataclass(frozen=True)
class LinkedText:
    """一格的文字與它的連結；沒有連結時 url 為空字串，formula 是讀到的這格是不是公式（文字是算出來的結果）"""
    text: str = ""
    url: str = ""
    formula: bool = False

    @property
    def displayed(self) -> str:
        """告訴人這一格寫什麼時的寫法：連結寫網址（泠靈寫的文字每一格都一樣，看不出差別），其餘是文字"""
        return self.url or self.text.strip()


@dataclass(frozen=True)
class NotedText:
    """欄名列的一格：文字、滑鼠停留時顯示的說明（試算表的附註）與這一欄的固定選項；沒有說明、沒有固定選項時為空的"""
    text: str = ""
    note: str = ""
    choices: Tuple[str, ...] = ()


def drive_id_of(cell: LinkedText) -> str:
    """一格指到的 Drive 檔案或資料夾 ID：先看連結，再看文字本身是不是網址；都不是時為空字串"""
    found = _DRIVE_ID.search(cell.url) or _DRIVE_ID.search(cell.text)
    return found.group(1) if found else ""


@dataclass(frozen=True)
class PageColumn:
    """頁上的一欄

    Attributes:
        key: 程式用的鍵
        names: 欄名（中文、英文）
        width: 欄寬（像素）；兩種語言的欄名都放得下，改欄位語言時欄寬不變
        notes: 欄名的說明（中文、英文），格式怎麼寫；沒有時為 None
        computed: 泠靈算好的：灰底，在這裡打的字由泠靈下次寫入時改回來
        linked: 值是連結（LinkedText），文字與連結一起讀寫
        needed: 空白時標淡黃底，看得出還沒填
        required: 沒有它整列都不收；填了別的欄而它空白時標淡黃底
        centered: 內容置中
        menu: 選單取自哪張工作表的哪一欄（工作表名稱，欄位字母），選單以外的字也填得進去；沒有選單時為 None
        choices: 固定的選項（中文、英文），選單以外的字也填得進去；沒有時為空的
        alerts: 內容以其中一個開頭時標橘色粗體（各語言的寫法都列，改了欄位語言也認得）
    """
    key: str
    names: Tuple[str, str]
    width: int
    notes: Optional[Tuple[str, str]] = None
    computed: bool = False
    linked: bool = False
    needed: bool = False
    required: bool = False
    centered: bool = False
    menu: Optional[Tuple[str, str]] = None
    choices: Tuple[Tuple[str, str], ...] = ()
    alerts: Tuple[str, ...] = ()


@dataclass(frozen=True)
class PageRow:
    """頁上應該有的一列

    Attributes:
        id: 這一列的編號（寫在編號欄）
        piece_id: 這一列屬於哪首曲目
        cells: 欄的鍵 → 內容；編號欄以外每一欄都有
        translated: 欄的鍵 → 同一個內容在另一種欄位語言的寫法；只列寫法跟著語言變、人改得了的欄。頁上或上次寫的是它時不算
            不同：改了欄位語言，不等於改了內容。樂器的「譜上也會寫成」有沒有連同聲部存的名稱一起寫也是
        unshown: 欄的鍵 → 譜庫裡真的寫的；頁上只能寫成別的時才有（兩種樂器叫同一個名稱，後面那一種寫聲部存的名稱）
    """
    id: str
    piece_id: str
    cells: Dict[str, LinkedText] = field(default_factory=dict)
    translated: Dict[str, LinkedText] = field(default_factory=dict)
    unshown: Dict[str, LinkedText] = field(default_factory=dict)

    def in_catalog(self, key: str) -> LinkedText:
        """譜庫裡這一欄真的寫的"""
        return self.unshown.get(key, self.cells[key])


class CatalogContent:
    """算出各頁要的譜庫內容：程式用的工作表讀成資料模型，連同編制、時長與上次演出"""

    def __init__(self, tables: Mapping[str, Sequence[Sequence[str]]], locale: str, today: Optional[date] = None):
        """
        Args:
            tables: PAGE_SOURCES 各工作表的列（含標題列）；還沒建立的不在裡面
            locale: 譜庫目錄的欄位語言
            today: 今天，看得出哪幾場演過了；省略時照演出的狀態（last_performed）
        """
        def models(sheet: str, model_class):
            """一張工作表的資料模型"""
            return read_models(tables.get(sheet, []), sheet, model_class)
        self.locale = locale
        self.pieces: List[Piece] = [piece for piece in models(SHEET_PIECES, Piece) if is_numbered(piece.id)]
        self._known_pieces = {piece.id: piece for piece in self.pieces}
        self.composers: Dict[str, Composer] = {composer.id: composer for composer in models(SHEET_COMPOSERS, Composer)}
        # 曲目編號 → 顯示文字：曲名選單的內容，其他頁的曲名也照它寫，同名的才分得出來
        self.piece_texts = piece_texts(self.pieces, list(self.composers.values()), locale)
        # 同上，另一種欄位語言的寫法
        self.other_locale = other_language(locale)
        self.translated_texts = piece_texts(self.pieces, list(self.composers.values()), self.other_locale)
        editions = models(SHEET_EDITIONS, Edition)
        self.movements: List[Movement] = models(SHEET_MOVEMENTS, Movement)
        # 還沒有編號的列先不列：打開譜庫時補上編號之後才有
        self.editions_of: Dict[str, List[Edition]] = {}
        for edition in editions:
            if is_numbered(edition.id):
                self.editions_of.setdefault(edition.piece_id, []).append(edition)
        # 樂器對照；聲部名稱照譜庫選的語言寫
        self.book = book_in_tables(tables, locale)
        parts = _written_parts(numbered_models(tables.get(SHEET_PARTS, []), SHEET_PARTS, Part), self.book)
        self.voices = EditionVoices(parts, self.movements)
        self.edition_labels = {edition.id: edition.edition_label.strip() for edition in editions}
        self.concerts: Dict[str, Concert] = {concert.id: concert for concert in models(SHEET_CONCERTS, Concert)}
        # 日期與場地是那一場的
        performances = dated(models(SHEET_PERFORMANCES, Performance), self.concerts.values())
        self.performances = [record for record in performances if is_numbered(record.id)]
        self.last_performed = last_performed(performances, today)
        # 演出紀錄的編號 → 分譜的編號 → 這場幾個人
        self.stage_headcounts = chosen_headcounts(models(SHEET_CONCERT_HEADCOUNTS, ConcertHeadcount))
        self.loans = [loan for loan in models(SHEET_LOANS, Loan) if is_numbered(loan.id)]
        self.durations = PieceDurations(
            numbered_models(tables.get(SHEET_DURATIONS, []), SHEET_DURATIONS, Duration), self.pieces, editions, self.movements,
        )

    def edition_of(self, performance: Performance) -> str:
        """一筆演出演的是哪個版本（編號）；它的版本已經不在時是使用中的版本，沒有版本時為空字串"""
        piece = self._known_pieces.get(performance.piece_id, Piece())
        edition = edition_played(performance.edition_id, piece, self.editions_of.get(performance.piece_id, []))
        return edition.id if edition else ""

    def stage_voices(self, performance: Performance) -> Tuple[StageVoice, ...]:
        """一筆演出有哪些聲部、這場各幾個人"""
        chosen = self.stage_headcounts.get(performance.id, {})
        return stage_voices(self.voices, self.edition_of(performance), performance.movement_id, chosen)


def _written_parts(parts: Sequence[Tuple[int, Part]], book: InstrumentBook) -> List[Tuple[int, Part]]:
    """分譜的每一列，聲部名稱換成寫在頁上的（core/instrument_book.py 的 writer）"""
    editions: Dict[str, List[str]] = {}
    for _row, part in parts:
        editions.setdefault(part.edition_id, []).append(part.instrument_name)
    writers = {edition_id: book.writer(names) for edition_id, names in editions.items()}
    written = [(row, part, writers[part.edition_id](part.instrument_name)) for row, part in parts]
    return [(row, part if part.instrument_name == name else replace(part, instrument_name=name)) for row, part, name in written]


@dataclass(frozen=True)
class Page:
    """給人看、也給人改的一頁

    Attributes:
        title: 工作表的名稱，也是表格的名稱；兩種語言都一樣
        columns: 各欄，依看到的順序；第一欄是主要的那一欄（有內容才算一列資料），第二欄是編號
        rows: 從譜庫內容算出應該有的每一列，依第一次寫入時的順序
        identity: 認得出是哪一筆的欄（鍵）：複製一列來改、編號重複時，先看它們沒改的是原本那筆
        title_key: 曲名在哪一欄（鍵）
        record: （一列的格子）→ 告訴人時怎麼寫它是曲目裡的哪一筆；一列是一個版本的（曲目總覽）、不屬於哪一首的（樂器）為 None
        by_piece: 之後新的一列排在同一首曲目的列旁邊；不是時一律接在最後
        usage: 這一頁什麼時候用（中文、英文），寫在第一欄的欄名說明最前面；看欄名就懂的頁為 None
        retired: 已經拿掉、舊的譜庫可能還有的欄；rows 照樣要有它們的內容（core/catalog_page_layout.py）
    """
    title: str
    columns: Tuple[PageColumn, ...]
    rows: Callable[[CatalogContent], List[PageRow]]
    identity: Tuple[str, ...]
    title_key: str
    record: Optional[Callable[[Mapping[str, LinkedText]], str]] = None
    by_piece: bool = True
    usage: Optional[Tuple[str, str]] = None
    retired: Tuple[PageColumn, ...] = ()

    def column(self, key: str) -> PageColumn:
        """鍵是 key 的那一欄"""
        return next(column for column in self.columns if column.key == key)

    def header(self, locale: str) -> List[NotedText]:
        """欄名列：每一欄的欄名、說明與固定選項，照 locale 的語言"""
        def note(column: PageColumn) -> str:
            """一欄的說明；第一欄前面加上這一頁什麼時候用"""
            texts = (self.usage if column is self.columns[0] else None, _COMPUTED_NOTE if column.computed else column.notes)
            return "\n".join(in_language(text, locale) for text in texts if text)
        return [
            NotedText(in_language(column.names, locale), note(column), tuple(in_language(names, locale) for names in column.choices))
            for column in self.columns
        ]


def missing_text(places: Sequence[PlaceParts], locale: str) -> str:
    """一個版本缺哪些譜：「齊全」、「缺 2：中阮、大提琴」或「還沒登記編制」

    沒有譜的聲部與總譜都算一份（PlaceParts.lacking、lacks_score，譜庫核心的清單也照它算），重名的每一列都看；
    可有可無的聲部（最少 0 人）也算，另外註明。
    有樂章的寫出是哪個樂章；整首與樂章都有編制時，整首的也註明是整首。

    Args:
        places: 版本的各處（EditionVoices.places）；沒有聲部的與已經不在樂章工作表的不看
        locale: 譜庫目錄的欄位語言
    """
    places = [place for place in places if place.is_listed]
    if not places:
        return t_in(locale, "catalog_page.missing.unknown")
    lost = []
    for place in places:
        names = []
        if place.lacks_score:
            names.append(t_in(locale, "catalog_page.missing.score"))
        for part in place.lacking:
            headcount = part_headcount(part)
            optional = headcount.filled and headcount.minimum == 0
            name = part.instrument_name
            names.append(t_in(locale, "catalog_page.missing.optional", voice=name) if optional else name)
        if place.movement or len(places) > 1:
            where = movement_text(place.movement) if place.movement else t_in(locale, "catalog.link.whole")
            names = [t_in(locale, "catalog_page.missing.place", place=where, voice=name) for name in names]
        lost += names
    if not lost:
        return t_in(locale, "catalog_page.missing.none")
    return t_in(
        locale, "catalog_page.missing.some", count=len(lost), voices=t_in(locale, "catalog.list.voice_separator").join(lost),
    )


def _overview_rows(content: CatalogContent) -> List[PageRow]:
    """曲目總覽的每一列：一個版本一列，同一首的版本排在一起；沒有版本的曲目一列，編號是曲目的編號

    編制與缺譜取這一列的版本，上次演出、時長與曲目的欄各版本相同。
    """
    rows = []
    for piece in content.pieces:
        composer = content.composers.get(piece.composer_id) if piece.composer_id else None
        for edition in content.editions_of.get(piece.id) or [None]:
            version = edition or Edition()
            folder = version.drive_folder_id.strip()
            cells = {
                "title": piece.title, "arranger": piece.arranger, "distinction": piece.distinction,
                # 選單列的是全名
                "composer": (composer.name.strip() or composer.name_short) if composer else "",
                "label": version.edition_label, "genre": piece.genre, "level": piece.difficulty_level,
                "duration": format_duration(content.durations.whole(piece.id)),
                "instrumentation": edition_instrumentation(piece, content.voices.listed(version.id) if edition else [], content.locale),
                "missing": missing_text(content.voices.places(version.id) if edition else [], content.locale),
                "last_performed": content.last_performed.get(piece.id, ""), "notes": piece.notes,
                "edition_notes": version.notes, "form": piece.form, "publisher": version.publisher, "year": version.year,
                "not_for_loan": in_language(YES, content.locale) if is_true(version.not_for_loan) else "",
            }
            rows.append(PageRow(version.id or piece.id, piece.id, {
                **{key: LinkedText(value.strip()) for key, value in cells.items()},
                "folder": LinkedText(t_in(content.locale, "catalog_page.folder"), _FOLDER_URL.format(folder))
                if folder else LinkedText(),
            }, {"not_for_loan": LinkedText(in_language(YES, content.other_locale))} if cells["not_for_loan"] else {}))
    return rows


def _parts_rows(content: CatalogContent) -> List[PageRow]:
    """編制與分譜的每一列：依曲目、版本、樂章與樂器表的順序，每一處總譜在前，之後一個聲部一列

    只列編制表認得的列（EditionVoices）；樂章已經不在樂章工作表的不列，跟缺譜相同。
    """
    rows = []
    for piece in content.pieces:
        for edition in content.editions_of.get(piece.id, []):
            for place in content.voices.places(edition.id):
                if (place.movement_id and not place.movement) or not (place.voices or place.score):
                    continue
                where = {
                    "piece": LinkedText(content.piece_texts[piece.id]), "label": LinkedText(edition.edition_label.strip()),
                    "movement": LinkedText(movement_text(place.movement) if place.movement else ""),
                }
                title = {"piece": LinkedText(content.translated_texts[piece.id])}
                rows.append(PageRow(score_row_id(edition.id, place.movement_id), piece.id, {
                    **where, "voice": LinkedText(t_in(content.locale, "catalog_page.missing.score")), "headcount": LinkedText(),
                    "file": _file_link(place.score, t_in(content.locale, "catalog_page.open_score")),
                    "notes": LinkedText(place.score.notes.strip() if place.score else ""),
                }, {**title, "voice": LinkedText(t_in(content.other_locale, "catalog_page.missing.score"))}))
                rows += [
                    PageRow(part.id, piece.id, {
                        **where, "voice": LinkedText(part.instrument_name.strip()),
                        "headcount": LinkedText(part_headcount(part).stored_text()),
                        "file": _file_link(part, t_in(content.locale, "catalog_page.open_part")),
                        "notes": LinkedText(part.notes.strip()),
                    }, title)
                    for part in place.voices if is_numbered(part.id)
                ]
    return rows


def score_row_id(edition_id: str, movement_id: str) -> str:
    """編制與分譜裡一處的總譜那一列的編號：還沒登記總譜時分譜工作表沒有這一列，所以以版本與樂章認，登記前後都一樣"""
    return f"{_SCORE_ROW}{edition_id}:{movement_id}"


def is_score_row(row_id: str) -> bool:
    """編制與分譜裡的一列是不是總譜那一列"""
    return row_id.startswith(_SCORE_ROW)


def _file_link(part: Optional[Part], text: str) -> LinkedText:
    """分譜列登記的檔的連結；沒有登記時空白"""
    file_id = part.drive_file_id.strip() if part else ""
    return LinkedText(text, _FILE_URL.format(file_id)) if file_id else LinkedText()


def _performances_rows(content: CatalogContent) -> List[PageRow]:
    """演出的每一列：依日期與節目序，沒有日期的在最後；曲目已經不在曲目工作表的，照刪掉時記的寫，沒有記的空白"""
    statuses, translated = (
        {status.value: in_language(names, locale) for status, names in PERFORMANCE_STATUS_LABELS.items()}
        for locale in (content.locale, content.other_locale)
    )
    movements = {movement.id: movement_text(movement) for movement in content.movements}
    ordered = sorted(content.performances, key=lambda performance: (
        not performance.performance_date.strip(), performance.performance_date.strip(),
        sort_order_key(performance.program_order),
    ))
    names = {concert.id: concert.name for concert in content.concerts.values()}

    def headcounts(performance: Performance, locale: str) -> str:
        """這場人數，只寫跟樂譜不同的"""
        return headcounts_text(content.stage_voices(performance), locale) if performance.id in content.stage_headcounts else ""
    return [
        PageRow(performance.id, performance.piece_id, {key: LinkedText(value.strip()) for key, value in {
            "date": performance.performance_date, "piece": content.piece_texts.get(performance.piece_id, performance.piece_title),
            "label": content.edition_labels.get(performance.edition_id, ""), "venue": performance.venue,
            "conductor": performance.conductor, "ensemble": performance.ensemble,
            # 不認得的狀態照原樣
            "status": statuses.get(performance.status.strip(), performance.status),
            "order": performance.program_order, "notes": performance.notes,
            "concert": names.get(performance.concert_id, ""),
            "movement": movements.get(performance.movement_id, performance.movement_title), "soloist": performance.soloist,
            "headcount": headcounts(performance, content.locale),
        }.items()}, {
            "piece": LinkedText(content.translated_texts.get(performance.piece_id, performance.piece_title)),
            "status": LinkedText(translated.get(performance.status.strip(), performance.status.strip())),
            "headcount": LinkedText(headcounts(performance, content.other_locale)),
        })
        for performance in ordered
    ]


def _loans_rows(content: CatalogContent) -> List[PageRow]:
    """外借的每一列：借出一次一列，依記下的先後；版本、曲目已經不在的，照刪掉時記的寫，沒有記的空白"""
    pieces = {edition.id: piece_id for piece_id, editions in content.editions_of.items() for edition in editions}
    lent = [(loan, pieces.get(loan.edition_id, loan.piece_id)) for loan in content.loans]
    return [
        PageRow(loan.id, piece_id, {key: LinkedText(value.strip()) for key, value in {
            "date": loan.date, "piece": content.piece_texts.get(piece_id, loan.piece_title),
            "label": content.edition_labels.get(loan.edition_id, loan.edition_title), "borrower": loan.borrower, "items": loan.items,
            "notes": loan.notes,
        }.items()}, {"piece": LinkedText(content.translated_texts.get(piece_id, loan.piece_title))})
        for loan, piece_id in lent
    ]


def _instruments_rows(content: CatalogContent) -> List[PageRow]:
    """樂器的每一列：譜庫用到的與寫在樂器對照上的，一種一列，照總譜由上往下；空著的寫內建的，看得到現在是什麼"""
    def cells(entry: InstrumentEntry, locale: str) -> Dict[str, LinkedText]:
        """一種樂器的每一欄"""
        return {key: LinkedText(value) for key, value in {
            "name": entry.name, "english": entry.english, "aliases": "、".join(entry.aliases),
            **{key: section_in(entry.section(orchestra), locale) for key, orchestra in SECTION_KEYS.items()},
        }.items()}

    def without_or_with_stored(entry: InstrumentEntry) -> LinkedText:
        """「譜上也會寫成」另一種寫法：改了全名，聲部存的名稱自己接在後面，改回來又拿掉，都不是有人改了這一欄"""
        typed = [way for way in entry.aliases if words_key(way) != words_key(entry.stored)]
        return LinkedText("、".join(typed if len(typed) < len(entry.aliases) else (*typed, entry.stored)))
    return [
        PageRow(entry.id, "", cells(entry, content.locale), {
            **{key: cells(entry, content.other_locale)[key] for key in SECTION_KEYS}, "aliases": without_or_with_stored(entry),
        }, {"name": LinkedText(entry.unshown)} if entry.unshown else {})
        for entry in content.book.listed(part.instrument_name for place in content.voices.all_places() for part in place.voices)
    ]


def _voice_record(cells: Mapping[str, LinkedText]) -> str:
    """一首曲目的哪一個聲部：前面寫出頁上寫的版本與樂章"""
    return " › ".join(text for text in (cells[key].text.strip() for key in ("label", "movement", "voice")) if text)


def _performance_record(cells: Mapping[str, LinkedText]) -> str:
    """一首曲目的哪一場演出：日期，沒有日期時寫場地"""
    return cells["date"].displayed or cells["venue"].displayed


def _loan_record(cells: Mapping[str, LinkedText]) -> str:
    """一首曲目借出的哪一次：日期，沒有日期時寫借給誰"""
    return cells["date"].displayed or cells["borrower"].displayed


# 是非欄寫成什麼（中文、英文）；不是的空白
YES = ("是", "Yes")
# 算出來的欄，欄名的說明
_COMPUTED_NOTE = ("泠靈算好的，不在這裡改", "Worked out by Ling Ling Suite; not edited here")
_SOLE_EDITION_NOTE = ("只有一個版本時留空", "Leave blank when there is only one")
_DATE_NOTE = ("年-月-日，例如 2026-12-11", "year-month-day, e.g. 2026-12-11")
# 曲名的選單：每首曲目的顯示文字
_PIECE_MENU = (SHEET_MENU, "B")
_ID = PageColumn(ID_COLUMN, ("編號", "ID"), 60)

OVERVIEW = Page(SHEET_OVERVIEW, (
    PageColumn("title", ("曲名", "Title"), 150, ("必填", "Required"), required=True),
    _ID,
    PageColumn(
        "composer", ("作曲家", "Composer"), 120, ("可直接填新的名稱", "New names can be typed in"), needed=True,
        menu=(SHEET_COMPOSERS, "B"),
    ),
    PageColumn("arranger", ("編曲", "Arranger"), 100, ("原創作品留空", "Leave blank for original works")),
    PageColumn("distinction", ("區別", "Distinction"), 120, ("同名時才需要", "Only needed for namesakes")),
    PageColumn("form", ("體裁", "Form"), 80, ("例如組曲、套曲，寫在書名號外面", "Such as Suite; written outside the title marks")),
    PageColumn("label", ("版本", "Edition"), 100, _SOLE_EDITION_NOTE),
    PageColumn("publisher", ("出版社", "Publisher"), 110),
    PageColumn("year", ("年份", "Year"), 70, centered=True),
    PageColumn(
        "not_for_loan", ("不可外借", "Not for Loan"), 100,
        ("不能給別團的寫「是」，可以借的留空", "Yes if it can't be given to other groups; otherwise leave blank"), centered=True,
        choices=(YES,),
    ),
    PageColumn("genre", ("曲種", "Genre"), 90, needed=True),
    PageColumn("level", ("難度", "Difficulty"), 115, needed=True, centered=True),
    PageColumn(
        "duration", ("時長", "Duration"), 100,
        ("分:秒，例如 12:30；只寫 12 是 12 分鐘", "min:sec, e.g. 12:30; 12 alone means 12 minutes"), needed=True, centered=True,
    ),
    PageColumn("instrumentation", ("編制", "Instrumentation"), 300, computed=True),
    PageColumn("missing", ("缺譜", "Missing Parts"), 190, computed=True, alerts=("缺", "Missing")),
    PageColumn(
        "folder", ("樂譜", "Scores"), 90, ("貼上 Drive 資料夾的連結", "Paste the link of a Drive folder"), linked=True,
    ),
    PageColumn("last_performed", ("上次演出", "Last Performed"), 110, computed=True, centered=True),
    PageColumn("notes", ("備註", "Notes"), 150),
    PageColumn("edition_notes", ("版本備註", "Edition Notes"), 150),
), _overview_rows, ("title", "composer", "arranger", "distinction", "label"), "title")

PARTS_PAGE = Page(SHEET_PARTS_PAGE, (
    PageColumn("piece", ("曲名", "Title"), 190, ("必填", "Required"), required=True, menu=_PIECE_MENU),
    _ID,
    PageColumn("label", ("版本", "Edition"), 100, _SOLE_EDITION_NOTE),
    PageColumn("movement", ("樂章", "Movement"), 115, ("整首的留空", "Leave blank for the whole piece")),
    PageColumn("voice", ("聲部", "Voice"), 110, ("必填，一個聲部一列，例如琵琶", "Required; one row per voice, e.g. Pipa"), required=True),
    PageColumn(
        "headcount", ("人數", "Players"), 95, ("6、6-8、2↑，可有可無寫 0-1", "6, 6-8 or 2↑; 0-1 if optional"), centered=True,
    ),
    PageColumn("file", ("分譜", "Part"), 100, ("貼上 Drive 檔案的連結", "Paste the link of a Drive file"), linked=True),
    PageColumn("notes", ("備註", "Notes"), 200),
), _parts_rows, ("piece", "label", "movement", "voice"), "piece", _voice_record, usage=(
    "平常在泠靈裡改編制，不必填這一頁；泠靈打不開時才在這裡改",
    "Normally edited in Ling Ling Suite, not here; use this sheet only when it can't be opened",
))

PERFORMANCES_PAGE = Page(SHEET_PERFORMANCES_PAGE, (
    PageColumn(
        "date", ("日期", "Date"), 110, _DATE_NOTE, centered=True,
    ),
    _ID,
    PageColumn("concert", ("演出名稱", "Performance Name"), 150),
    PageColumn("piece", ("曲名", "Title"), 190, ("必填", "Required"), required=True, menu=_PIECE_MENU),
    PageColumn("label", ("版本", "Edition"), 100, _SOLE_EDITION_NOTE),
    PageColumn("movement", ("樂章", "Movement"), 115, ("整首的留空", "Leave blank for the whole piece")),
    PageColumn("venue", ("場地", "Venue"), 130),
    PageColumn("conductor", ("指揮", "Conductor"), 110),
    PageColumn("soloist", ("獨奏", "Soloist"), 110),
    PageColumn("order", ("節目序", "Program Order"), 100, ("寫數字，依先後", "A number, in playing order"), centered=True),
    PageColumn(
        "headcount", ("這場人數", "Players This Time"), 170,
        ("只寫跟樂譜不同的，例如：梆笛 不用、二胡 I 8", "Only what differs from the score, e.g. Bangdi none, Erhu I 8"),
    ),
    PageColumn("notes", ("備註", "Notes"), 200),
), _performances_rows, ("date", "piece", "label"), "piece", _performance_record, by_piece=False, retired=(
    PageColumn("ensemble", ("演出團體", "Ensemble"), 120),
    PageColumn("status", ("狀態", "Status"), 120, centered=True, choices=tuple(PERFORMANCE_STATUS_LABELS.values())),
))

LOANS_PAGE = Page(SHEET_LOANS_PAGE, (
    PageColumn("date", ("日期", "Date"), 110, _DATE_NOTE, centered=True),
    _ID,
    PageColumn("piece", ("曲名", "Title"), 190, ("必填", "Required"), required=True, menu=_PIECE_MENU),
    PageColumn("label", ("版本", "Edition"), 100, _SOLE_EDITION_NOTE),
    PageColumn("borrower", ("借給誰", "Lent To"), 150),
    PageColumn("items", ("給了什麼", "What Was Given"), 220),
    PageColumn("notes", ("備註", "Notes"), 200),
), _loans_rows, ("date", "piece", "label", "borrower"), "piece", _loan_record, by_piece=False)

def _section_choices(orchestra: OrchestraType) -> Tuple[Tuple[str, str], ...]:
    """聲部組的選項（中文、英文）"""
    return tuple((name, section_in(name, LOCALE_EN)) for name in section_names(orchestra))


INSTRUMENTS_PAGE = Page(SHEET_INSTRUMENTS_PAGE, (
    PageColumn("name", ("樂器", "Instrument"), 130, ("中文全名，必填", "Full name in Chinese; required"), required=True),
    _ID,
    PageColumn("english", ("英文", "English"), 130),
    PageColumn("aliases", ("譜上也會寫成", "Also Written As"), 220, ("以頓號或逗號分開", "Separate with commas")),
    PageColumn("chinese", ("國樂團聲部組", "Section in Chinese Orchestra"), 130, choices=_section_choices(OrchestraType.CHINESE)),
    PageColumn("western", ("西樂團聲部組", "Section in Western Orchestra"), 130, choices=_section_choices(OrchestraType.WESTERN)),
), _instruments_rows, ("name",), "name", by_piece=False)

# 全部的頁，依在試算表最前面的順序：平常會看的在前，樂器很少改，編制與分譜只在泠靈打不開時用，排在最後（ADR 0007）
PAGES: Tuple[Page, ...] = (OVERVIEW, PERFORMANCES_PAGE, LOANS_PAGE, INSTRUMENTS_PAGE, PARTS_PAGE)
