# -*- coding: utf-8 -*-
"""
匯出時有哪些譜、叫什麼、放在哪一層資料夾：一首的每一份，或整場的每一首

只讀某一刻的檢視，交出來的都不會變：畫面照它列、照它寫檔，背後之後怎麼改，寫出去的都是人看到的那一份。檔名照譜庫的檔名格式。一首的直接
放在選的資料夾；整場的一首一個資料夾，樂章再分一層：「夏季公演 臺北場/春天組曲/Ⅳ 水鄉綠野/」，這場不用的聲部不在裡面。資料夾裡已經有
同名的時候另外取什麼名稱是 free_names。寫檔是 services/exporter.py。

使用範例：
    found = piece_export(view, piece_id, edition_id)
    [item.title for item in found.items if item.scores]        # ["00-望春風-總譜.pdf", "01-望春風-梆笛.pdf"]
    concert_export(view, concert_id).items[0].scores[0].folders
    free_names(found.scores, {(): ["01-望春風-梆笛.pdf"]})      # 那一份改叫 "01-望春風-梆笛 (2).pdf"
"""
import unicodedata
from dataclasses import dataclass
from itertools import count
from typing import Collection, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

from core.catalog_constants import SHEET_COMPOSERS, SHEET_EDITIONS, SHEET_MOVEMENTS, SHEET_PARTS, SHEET_PIECES
from core.catalog_display import edition_folder_name, piece_folder_name
from core.catalog_drive_names import movement_folder
from core.catalog_models import Composer, Edition, Piece
from core.catalog_rows import as_model, models_of
from core.catalog_view import CatalogView, EditionEntry, MovementEntry, PieceView, VoiceEntry
from core.concert_view import ConcertView, Gone, ProgramRow
from core.filename import numbered, portable_name
from core.loan_view import LoanEntry
from core.locale import t_in
from core.paths import name_key

# 選的資料夾底下的一層一層；直接放在選的資料夾裡時是空的
Folders = Tuple[str, ...]


@dataclass(frozen=True)
class ExportScore:
    """要寫出去的一份譜

    Attributes:
        part_id: 分譜的編號
        voice: 聲部名稱；總譜是空字串，合併譜有好幾份時是分得出哪一份的字
        is_combined: 是還沒切的合併譜
        md5: 內容
        file_id: Drive 上的檔；還沒傳上去時是空字串
        name: 照譜庫的檔名格式叫什麼
        folders: 放在哪一層資料夾
    """
    part_id: str
    voice: str
    is_combined: bool
    md5: str
    file_id: str
    name: str
    folders: Folders = ()


@dataclass(frozen=True)
class LoanNote:
    """一個版本能不能借給別團、要不要先問過別人，看的是這些

    Attributes:
        closed: 不可外借
        notes: 曲目的備註與版本的備註，沒寫的不在裡面
        loans: 借出過的，新的在前
    """
    closed: bool = False
    notes: Tuple[str, ...] = ()
    loans: Tuple[LoanEntry, ...] = ()


@dataclass(frozen=True)
class ExportItem:
    """清單的一列：一首的一份譜，或整場的一首

    Attributes:
        key: 認得出是哪一列：分譜，或演出紀錄的編號
        title: 會存成的檔名；缺譜的是聲部名稱（總譜是空字串），整場的是曲名
        scores: 要寫出去的；一份都沒有時勾不了
        missing: 缺譜的聲部；總譜是空字串
        place: 一首的，在哪個樂章（編號）；整首的是空字串
        gone: 整場的，演的曲目、樂章或版本已經從譜庫刪掉；都在時為 None
        loan: 整場的，這一首借不借得出去
    """
    key: str
    title: str
    scores: Tuple[ExportScore, ...] = ()
    missing: Tuple[str, ...] = ()
    place: str = ""
    gone: Optional[Gone] = None
    loan: LoanNote = LoanNote()


@dataclass(frozen=True)
class ExportList:
    """一次匯出可以選的

    Attributes:
        title: 曲名，或演出名稱；還沒取名的演出是空字串
        items: 由上到下的每一列
        places: 一首有好幾個樂章時，依順序的每一個；整首也有自己的樂器表時最前面多一個編號空白的
        folder: 整場的資料夾叫什麼；一首的是空字串
        edition: 一首有好幾個版本時是哪一個；只有一個的、整場的為 None
        loan: 一首的，這個版本借不借得出去；整場的為 None，看每一列的
    """
    title: str
    items: Tuple[ExportItem, ...]
    places: Tuple[MovementEntry, ...] = ()
    folder: str = ""
    edition: Optional[EditionEntry] = None
    loan: Optional[LoanNote] = None


def still_to_write(item: ExportItem, done: Collection[ExportScore]) -> Tuple[ExportScore, ...]:
    """勾著的一列還要寫哪幾份：上一次寫好的不再寫；整列都寫好了又勾起來的，是全部再寫一次

    Args:
        item: 哪一列
        done: 已經寫好的
    """
    return tuple(score for score in item.scores if score not in done) or item.scores


# --- 有哪些 ---

def piece_export(view: CatalogView, piece_id: str, edition_id: str = "") -> Optional[ExportList]:
    """一首的一個版本，每個樂章的每一份；那一首或那個版本已經不在譜庫時為 None

    Args:
        view: 譜庫
        piece_id: 曲目的編號
        edition_id: 哪個版本；省略時是使用中的
    """
    piece = view.piece(piece_id, "", edition_id)
    if piece is None or edition_id not in ("", piece.edition_id):  # 版本不在時 view.piece 打開的是使用中的
        return None
    items = []
    for each in _every_place(view, piece):
        names = _names(view, each)
        items += (
            ExportItem(voice.part_id, names[voice.part_id], (_score(view, voice, names),), place=_movement_of(each)) if voice.has_score
            else ExportItem(voice.part_id or f"score/{_movement_of(each)}", voice.name, missing=(voice.name,), place=_movement_of(each))
            for voice in _voices(each) if voice.has_score or voice.missing
        )
    edition = next((each for each in piece.all_editions if each.id == piece.edition_id), None)
    return ExportList(
        piece.title, tuple(items), piece.places if len(piece.places) > 1 else (), edition=edition if piece.editions > 1 else None,
        loan=_loan_note(view, piece),
    )


def concert_export(view: CatalogView, concert_id: str) -> Optional[ExportList]:
    """整場的每一首；同一個樂章演兩次的是一列，演的已經從譜庫刪掉的也在。那一場已經不在時為 None"""
    concert = view.concerts.concert(concert_id)
    if concert is None:
        return None
    entry = concert.entry
    folder = portable_name(entry.name or entry.date or t_in(view.locale, "concerts.unnamed"))
    rows: Dict[Tuple[str, str, str, Optional[Gone]], List[ProgramRow]] = {}
    for row in concert.rows:
        rows.setdefault((row.piece_id, row.edition_id, row.movement_id, row.gone), []).append(row)
    folders = _piece_folders(view, concert)
    return ExportList(entry.name, tuple(
        _concert_item(view, same, (folder, folders.get((same[0].piece_id, same[0].edition_id), ""))) for same in rows.values()
    ), folder=folder)


def _concert_item(view: CatalogView, rows: Sequence[ProgramRow], above: Folders) -> ExportItem:
    """整場的一首

    Args:
        view: 譜庫
        rows: 曲目單上演它的每一列
        above: 這一首的資料夾；已經刪掉的用不到
    """
    row = rows[0]
    if row.is_gone:
        return ExportItem(row.id, row.full_title, gone=row.gone)
    piece = view.piece(row.piece_id, row.movement_id, row.edition_id)
    unused = set.intersection(*(_unused(view, each.id) for each in rows))
    scores, missing = [], []
    for place in [piece] if row.movement_id else _every_place(view, piece, only_whole=True):
        names, movement = _names(view, place), view.rows[SHEET_MOVEMENTS].get(_movement_of(place))
        folders = (*above, portable_name(movement_folder(movement))) if movement is not None else above
        used = [voice for voice in _voices(place) if voice.part_id not in unused]
        scores += [_score(view, voice, names, folders) for voice in used if voice.has_score]
        missing += [voice.name for voice in used if voice.missing]
    return ExportItem(row.id, row.full_title, tuple(scores), tuple(missing), loan=_loan_note(view, piece))


def _loan_note(view: CatalogView, piece: PieceView) -> LoanNote:
    """打開的這個版本借不借得出去"""
    notes = (view.rows[SHEET_PIECES][piece.id]["notes"], view.rows[SHEET_EDITIONS].get(piece.edition_id, {}).get("notes", ""))
    return LoanNote(piece.not_for_loan, tuple(note.strip() for note in notes if note.strip()), view.loans.of(piece.edition_id))


def _unused(view: CatalogView, performance_id: str) -> Set[str]:
    """這一次演，不用的聲部"""
    stage = view.concerts.stage(performance_id)
    return {voice.part_id for voice in stage.voices if voice.is_unused} if stage else set()


def _every_place(view: CatalogView, piece: PieceView, only_whole: bool = False) -> List[PieceView]:
    """一個版本的整首與每個樂章，各自的樂器表

    Args:
        view: 譜庫
        piece: 打開的那一首
        only_whole: 整首有自己的樂器表時只要它：整首一起演的，看的就是它（core/stage_headcounts.py）
    """
    places = [view.piece(piece.id, place.id, piece.edition_id) for place in piece.places] or [piece]
    whole = places[0]
    return [whole] if only_whole and whole.movement is None and whole.voices else places


def _voices(piece: PieceView) -> Tuple[VoiceEntry, ...]:
    """一處的總譜、還沒切的合併譜與每個聲部，先後同樂器表"""
    return (piece.score, *piece.combined, *piece.voices)


def _movement_of(piece: PieceView) -> str:
    """打開的是哪個樂章；整首的是空字串"""
    return piece.movement.id if piece.movement else ""


def _names(view: CatalogView, piece: PieceView) -> Mapping[str, str]:
    """一處每一份譜的檔名"""
    names = view.file_names([voice.part_id for voice in _voices(piece) if voice.has_score])
    return {part_id: portable_name(name) for part_id, name in names.items()}


def _score(view: CatalogView, voice: VoiceEntry, names: Mapping[str, str], folders: Folders = ()) -> ExportScore:
    """樂器表的一列"""
    file_id = view.rows[SHEET_PARTS][voice.part_id]["drive_file_id"].strip()
    return ExportScore(voice.part_id, voice.name, voice.is_combined, voice.md5, file_id, names[voice.part_id], folders)


def _piece_folders(view: CatalogView, concert: ConcertView) -> Dict[Tuple[str, str], str]:
    """整場的每一首（曲目，版本）的資料夾：曲名接體裁。同名的兩首照譜庫在 Drive 上的資料夾名稱，寫得出是誰的；同一首的兩個版本接版本"""
    rows = {(row.piece_id, row.edition_id): row for row in concert.rows if not row.is_gone}
    composers = models_of(view.rows[SHEET_COMPOSERS].values(), Composer)
    names: Dict[Tuple[str, str], str] = {}
    for (piece_id, edition_id), row in rows.items():
        name = row.title if row.title.endswith(row.form) else row.title + row.form
        if any(other.piece_id != piece_id and same_name(other.title) == same_name(row.title) for other in rows.values()):
            name = piece_folder_name(as_model(view.rows[SHEET_PIECES][piece_id], Piece), composers, view.locale)
        if any(other.piece_id == piece_id and other.edition_id != edition_id for other in rows.values()):
            edition = edition_folder_name(as_model(view.rows[SHEET_EDITIONS][edition_id], Edition), view.locale)
            name = t_in(view.locale, "catalog.piece.display", title=name, detail=edition)
        names[piece_id, edition_id] = next(_free(portable_name(name), {same_name(each) for each in names.values()}))
    return names


# --- 不跟資料夾裡的同名 ---

def free_names(
    scores: Iterable[ExportScore], there: Mapping[Folders, Collection[str]], others: Iterable[ExportScore] = (),
) -> Dict[ExportScore, str]:
    """每一份實際存成什麼名稱：資料夾裡已經有同名的、這次前面的一份也叫這個的，後面加「 (2)」「 (3)」；不分大小寫

    Args:
        scores: 要寫的，依先後；同一份列兩次的只算一次
        there: 每一層資料夾裡現在有什麼
        others: 列在畫面上、這次不寫的：不佔名稱，各自只看資料夾裡有沒有同名的
    """
    taken = {folders: {same_name(name) for name in names} for folders, names in there.items()}
    found = {score: next(_free(score.name, taken.get(score.folders, ()))) for score in others}
    for score in dict.fromkeys(scores):
        names = taken.setdefault(score.folders, set())
        found[score] = next(_free(score.name, names))
        names.add(same_name(found[score]))
    return found


def other_names(score: ExportScore, tried: str) -> Iterator[str]:
    """寫的那一刻又有同名的，接著試的每一個名稱

    Args:
        score: 要寫的那一份
        tried: 剛試過、已經有的
    """
    return _free(score.name, {same_name(score.name), same_name(tried)})


def still_there(item: ExportItem, written: Mapping[ExportScore, str], there: Mapping[Folders, Collection[str]]) -> bool:
    """這一列寫好的，那個資料夾裡還有；引數同 all_gone"""
    return any(same_name(written[score]) in map(same_name, there.get(score.folders, ())) for score in item.scores if score in written)


def all_gone(written: Mapping[ExportScore, str], there: Mapping[Folders, Collection[str]]) -> bool:
    """之前寫好的，那個資料夾裡一份都沒有了：同一個路徑換了一支隨身碟，或整個清掉了

    Args:
        written: 寫好的，實際叫什麼；一份都還沒寫好時不算
        there: 每一層資料夾裡現在有什麼
    """
    return bool(written) and not any(
        same_name(name) in map(same_name, there.get(score.folders, ())) for score, name in written.items()
    )


def same_name(name: str) -> str:
    """兩個檔名在同一個資料夾裡算不算同名：不分大小寫，也不管注音、重音是合成一個字還是分開寫（macOS 的磁碟）"""
    return name_key(unicodedata.normalize("NFC", name))


def _free(name: str, taken: Collection[str]) -> Iterator[str]:
    """沒有人用的名稱，從本來的開始，接著「 (2)」「 (3)」"""
    return (each for each in (name if number == 1 else numbered(name, number) for number in count(1)) if same_name(each) not in taken)
