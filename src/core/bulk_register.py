# -*- coding: utf-8 -*-
"""
舊譜批次登記的計畫

選一個公演資料夾（例如「113-1公演樂譜」），底下每個子資料夾是一首曲目（BulkSong）：曲名取自資料夾名稱、去掉書名號
（song_title）；資料夾裡（含各層子資料夾）的 PDF 以現行的擷取規則認出總譜與聲部（recognize_files：檔名含總譜關鍵字的
第一份是總譜，其餘以 extract_instruments_from_filenames 取出聲部名稱），聲部名稱看得出是樂器（聲部組的關鍵字認得、或譜庫
用過這個樂器）才算認出，同一聲部第二份以後與認不出的列出來、照樣複製但不登記。人數不從檔名猜。不是 PDF 的檔只列出、不複製。

計畫是純資料：畫面只顯示、勾選與改曲名、作曲家、編曲者、區別、「有弓法」；照計畫複製與登記在譜庫服務的 bulk_register。
從這個公演資料夾登記過的曲目（版本記著複製來源資料夾）在計畫裡帶著那個版本：全部複製好的標成做完，
還沒做完的接著補（中途斷線或取消後再按一次）。

同一份譜在譜庫裡只有一個位置：內容（MD5）跟譜庫裡的檔（BulkFile.in_catalog）或這次前面勾選的曲目裡要收的檔相同的
跳過，不複製、不登記（mark_twins 依目前的勾選算出 BulkFile.twin）；每份都相同的曲目整首跳過（BulkSong.identical）。
看起來跟譜庫裡的同一首而內容不同的（BulkSong.alike）由譜務挑：不勾（留譜庫裡那份），或收成新的曲目，或收成那首的
另一個版本（BulkSong.edition_of；名稱規則同新建版本，song_edition_names），或取代那首某個版本的譜（BulkSong.replaces：
同聲部的換成新收的複本、版本沒有的聲部新增、其餘不動，replacement 列出哪些換掉、新增、不動）。泠靈不判斷哪份有弓法。

使用範例：
    from core.bulk_register import BulkPlan, mark_twins, recognize_files, song_clash, song_edition_names, song_title
    song_title("《花好月圓》")                                  # 花好月圓
    recognize_files(["花好月圓 總譜.pdf", "花好月圓 梆笛.pdf"], [])  # [(SCORE, ""), (VOICE, "梆笛")]
    clash = song_clash(plan, song)                              # 跟譜庫或計畫裡另一首分不出來時為 True
    mark_twins(plan)                                            # 勾選改了：重算要跳過的檔
    song_edition_names(plan, song).ok                           # 收成另一個版本時名稱合不合
    replacement(plan, song).swapped                             # 取代版本的譜時換掉哪些登記

譜庫服務讀計畫與寫入時用的純計算也在這裡：看起來同一首的譜庫曲目（alike_pieces）、資料夾的各層上層（folders_above）、
寫入前一刻檢查收成另一個版本的名稱（bulk_named_editions）。
"""
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Dict, Iterable, List, Mapping, Sequence, Set, Tuple

from core.catalog_constants import SHEET_PIECES
from core.catalog_display import (
    NEW_EDITION, EditionNames, current_edition_names, edition_names, indistinct_piece, text_key,
)
from core.catalog_errors import CatalogError, CatalogErrorKind
from core.catalog_models import (
    Composer, DriveFile, Edition, EditionFields, Movement, Part, Piece, is_true, sort_order_key,
)
from core.constants import OTHER_SECTION, OrchestraType
from core.locale import get_available_locales, t_in
from core.sections import detect_section
from core.template_engine import detect_score_index, extract_instruments_from_filenames
from core.voice_names import instrument_key, voice_key

# 資料夾名稱裡去掉的書名號
BOOK_TITLE_MARKS = "《》〈〉"


class FileRole(Enum):
    """公演資料夾裡一份 PDF 認出來是什麼"""
    SCORE = "score"                # 總譜：登記在總譜列
    VOICE = "voice"                # 一個聲部的分譜：登記在那個聲部
    UNRECOGNISED = "unrecognised"  # 認不出：照樣複製，不登記


@dataclass
class BulkFile:
    """曲目資料夾裡的一份 PDF

    Attributes:
        file: 原檔（公演資料夾裡的，不動它）
        path: 在曲目資料夾裡的子資料夾路徑，由外而內；直接放在曲目資料夾裡為空的
        role: 認出來是總譜、聲部或認不出
        voice: 認出的聲部名稱（總譜與認不出時為空字串）
        target_id: 複本要用的 Drive ID；上一次已登記時是登記的那個，否則執行時預先要
        done: 複本已經在譜庫裡（上一次已複製）
        in_catalog: 譜庫裡內容（MD5）相同的檔的 ID（計畫讀出時填，不含這首自己上一次的複本）；沒有時為空字串
        twin: 內容相同、所以跳過時，相同的那份的 ID（譜庫裡的，或這次前面要收的原檔）；要收時為空字串（mark_twins 算）
        copied: 版本 ID → 那個版本資料夾裡檔名與內容都相同、沒登記的檔（上一次取代那個版本的譜、複製了還沒登記）；
            取代那個版本時當成已複製，登記它，不再複製
    """
    file: DriveFile
    path: Tuple[str, ...]
    role: FileRole
    voice: str = ""
    target_id: str = ""
    done: bool = False
    in_catalog: str = ""
    twin: str = ""
    copied: Dict[str, str] = field(default_factory=dict)

    @property
    def as_copied(self) -> DriveFile:
        """複製進譜庫的那份：名稱與內容跟原檔相同，登記用它"""
        return replace(self.file, id=self.target_id)


@dataclass
class BulkSong:
    """公演資料夾裡的一個子資料夾：登記成一首曲目

    Attributes:
        folder: 子資料夾（原處不動）
        title: 曲名（必填），預設取自資料夾名稱
        files: 資料夾裡（含各層子資料夾）的 PDF，依路徑與名稱排序
        others: 不是 PDF 的檔名（不複製）
        composer: 作曲家的名稱（以全名或簡稱找已有的作曲家，沒有就新增）
        arranger: 編曲者
        distinction: 區別（跟另一首分不出來時填）
        selected: 要不要登記
        edition_id: 上一次已從這個資料夾登記的版本；還沒登記時為空字串
        target_folder_id: 上一次登記的曲目資料夾（版本記的資料夾）；還沒登記時為空字串
        target_folders: 曲目資料夾裡已有的子資料夾：路徑 → ID
        alike: 看起來是同一首的譜庫曲目 ID（曲名相同，或有內容相同的檔），依曲目工作表的順序；計畫讀出時填
        edition_of: 登記成這首譜庫曲目的另一個版本（曲目 ID）；空字串時登記成新的曲目
        edition: 登記成另一個版本時新版本的名稱、出版社、年份（名稱必填）
        named: 登記成另一個版本時，那首曲目原本沒有名稱的版本要補上的：版本 ID → 欄位
        bowings: 備註「有弓法」（寫進新版本的備註欄；取代版本的譜時加進或拿掉那個版本備註欄的「有弓法」）
        replaces: 取代這個譜庫版本（整首）登記的譜（版本 ID）；空字串時不取代
    """
    folder: DriveFile
    title: str
    files: List[BulkFile] = field(default_factory=list)
    others: List[str] = field(default_factory=list)
    composer: str = ""
    arranger: str = ""
    distinction: str = ""
    selected: bool = True
    edition_id: str = ""
    target_folder_id: str = ""
    target_folders: Dict[Tuple[str, ...], str] = field(default_factory=dict)
    alike: List[str] = field(default_factory=list)
    edition_of: str = ""
    edition: EditionFields = field(default_factory=EditionFields)
    named: Dict[str, EditionFields] = field(default_factory=dict)
    bowings: bool = False
    replaces: str = ""

    @property
    def registered(self) -> bool:
        """上一次已經登記（曲目、版本與分譜列都寫了）"""
        return bool(self.edition_id)

    @property
    def done(self) -> bool:
        """上一次已經登記，複本也都在譜庫裡（內容相同而跳過的不算）"""
        return self.registered and all(f.done or f.twin for f in self.files)

    @property
    def remaining(self) -> List[BulkFile]:
        """還要複製的檔（內容相同而跳過的、取代版本的譜時上一次已複製的不算）"""
        return [f for f in self.files if not f.done and not f.twin and not (self.replaces and self.replaces in f.copied)]

    @property
    def recognised(self) -> List[BulkFile]:
        """要登記的總譜與聲部，依檔案順序（內容相同而跳過的不算）"""
        return [f for f in self.files if f.role is not FileRole.UNRECOGNISED and not f.twin]

    @property
    def unrecognised(self) -> List[BulkFile]:
        """認不出的 PDF（照樣複製，不登記；內容相同而跳過的不算）"""
        return [f for f in self.files if f.role is FileRole.UNRECOGNISED and not f.twin]

    @property
    def identical(self) -> bool:
        """還沒登記，每份 PDF 都跟譜庫裡或這次前面要收的相同：整首跳過，不登記"""
        return not self.registered and bool(self.files) and all(f.twin for f in self.files)

    @property
    def twins(self) -> List[BulkFile]:
        """內容跟譜庫裡或這次前面要收的相同，跳過（不複製、不登記）的檔"""
        return [f for f in self.files if f.twin]


@dataclass
class BulkPlan:
    """舊譜批次登記的計畫：公演資料夾、每首曲目，與畫面檢查分不分得出來、版本名稱、取代版本的譜要的曲目、作曲家、
    版本、分譜與樂章"""
    folder: DriveFile
    songs: List[BulkSong] = field(default_factory=list)
    pieces: List[Piece] = field(default_factory=list)
    composers: List[Composer] = field(default_factory=list)
    editions: List[Edition] = field(default_factory=list)
    parts: List[Part] = field(default_factory=list)
    movements: List[Movement] = field(default_factory=list)

    @property
    def chosen(self) -> List[BulkSong]:
        """勾選、還沒做完，而且不是整首都跟譜庫裡相同的曲目（先以 mark_twins 標出相同的檔）"""
        return [song for song in self.songs if song.selected and not song.done and not song.identical]


@dataclass(frozen=True)
class BulkResult:
    """一次照計畫登記的結果：做完了幾首、這次複製了幾份，與是否被取消而停在中途（再按一次接著做）"""
    songs: int
    copied: int
    stopped: bool = False


def song_title(folder_name: str) -> str:
    """子資料夾名稱去掉書名號與前後空白，當成曲名：「《花好月圓》」→「花好月圓」"""
    return "".join(char for char in folder_name if char not in BOOK_TITLE_MARKS).strip()


def recognize_files(names: Sequence[str], known_voices: Iterable[str]) -> List[Tuple[FileRole, str]]:
    """以現行的擷取規則認出每份 PDF 是總譜、哪個聲部或認不出

    檔名含總譜關鍵字的第一份是總譜；其餘以 extract_instruments_from_filenames 取出聲部名稱（去掉開頭的序號與各檔共同的
    前後段，例如曲名）。聲部名稱裡有聲部組的關鍵字（國樂團或管弦樂團）、或跟譜庫用過的聲部同一樂器才算認出；
    同一聲部（core/voice_names.py）第二份以後也算認不出。

    Args:
        names: 檔名，依計畫的順序
        known_voices: 譜庫分譜工作表用過的聲部名稱

    Returns:
        每份檔（同 names 的順序）的（認出來是什麼，聲部名稱；不是聲部時為空字串）
    """
    known = {instrument_key(name) for name in known_voices if name.strip()}
    score = detect_score_index(list(names))
    others = [i for i in range(len(names)) if i != score]
    extracted = dict(zip(others, extract_instruments_from_filenames([names[i] for i in others])))
    seen = set()
    roles: List[Tuple[FileRole, str]] = []
    for i in range(len(names)):
        if i == score:
            roles.append((FileRole.SCORE, ""))
            continue
        voice = extracted[i].strip()
        if voice and voice_key(voice) not in seen and _looks_like_voice(voice, known):
            seen.add(voice_key(voice))
            roles.append((FileRole.VOICE, voice))
        else:
            roles.append((FileRole.UNRECOGNISED, ""))
    return roles


def _looks_like_voice(voice: str, known: Iterable[str]) -> bool:
    """聲部名稱看得出是樂器：聲部組的關鍵字認得，或譜庫用過同一樂器"""
    if instrument_key(voice) in known:
        return True
    return any(detect_section(voice, orchestra) != OTHER_SECTION for orchestra in OrchestraType)


def mark_twins(plan: BulkPlan) -> None:
    """依目前的勾選標出每份檔要不要跳過（BulkFile.twin）：同一份譜在譜庫裡只有一個位置

    依計畫的順序，內容跟譜庫裡的檔相同（in_catalog）、或跟前面勾選（或上一次已登記）的曲目裡要收的檔相同的跳過。
    已經複製好的檔、上一次已登記成分譜的檔（登記指向它的複本）、取代版本的譜時上一次已複製到那個版本資料夾的檔不跳過。
    勾選或欄位改了之後再算一次。
    """
    kept: Dict[str, str] = {}
    for song in plan.songs:
        counted = song.selected or song.registered
        for file in song.files:
            if file.done or (song.registered and file.target_id) or (song.replaces and song.replaces in file.copied):
                file.twin = ""
            else:
                file.twin = file.in_catalog or (kept.get(file.file.md5, "") if file.file.md5 else "")
            if counted and not file.twin and file.file.md5:
                kept.setdefault(file.file.md5, file.file.id)


def song_clash(plan: BulkPlan, song: BulkSong) -> bool:
    """要登記的曲目跟譜庫裡已有的、或計畫裡前面另一首要登記的分不出來（曲名、作曲家、編曲者與區別都相同）；
    取代版本的譜時，計畫裡前面另一首要取代同一個版本

    上一次已經登記的曲目（只補複製）與登記成譜庫曲目另一個版本的不算。
    """
    if song.replaces:
        return any(
            other.replaces == song.replaces for other in plan.chosen[:_index(plan.chosen, song)] if other is not song
        )
    if song.registered or song.edition_of:
        return False
    if indistinct_piece(song.title, song.composer, song.arranger, song.distinction, plan.pieces, plan.composers):
        return True
    wanted = song_key(song)
    for other in plan.chosen:
        if other is song:
            return False
        if not other.registered and not other.edition_of and not other.replaces and song_key(other) == wanted:
            return True
    return False


def song_edition_names(plan: BulkPlan, song: BulkSong) -> EditionNames:
    """登記成譜庫曲目另一個版本時檢查名稱（core/catalog_display.py 的 edition_names，同新建版本）

    那首曲目原本的版本（song.named 補上的名稱優先）、計畫裡前後也登記成它的版本的其他曲目，與這個新版本
    都要有名稱、彼此不能同名；只看這首的新版本與它要補名稱的原本的版本有沒有缺。不是登記成另一個版本時都合格。
    """
    if not song.edition_of:
        return EditionNames()
    existing = [e for e in plan.editions if e.piece_id == song.edition_of]
    names = current_edition_names(existing, song.named)
    names.update(_batch_names(
        other for other in plan.chosen if other is not song and other.edition_of == song.edition_of
    ))
    names[NEW_EDITION] = song.edition.name
    return edition_names(names, {NEW_EDITION, *(e.id for e in existing)})


def _index(songs: Sequence[BulkSong], song: BulkSong) -> int:
    """song 在 songs 裡的位置（以物件認）；不在裡面時為 songs 的長度"""
    return next((i for i, other in enumerate(songs) if other is song), len(songs))


@dataclass(frozen=True)
class Replacement:
    """取代一個版本（整首）的譜時登記怎麼變

    Attributes:
        swapped: 換掉：新收的檔與它要換掉登記的分譜列（那列原本登記了檔，舊檔丟進 Drive 垃圾桶）
        added: 新增：新收的檔，版本整首沒有這個聲部（或總譜列）時新增一列，有列而沒登記檔時登記上去
        kept: 不動：版本整首沒對到新收的檔的列，與各樂章的列（樂章的列一律不換），依整首在前、排序欄的順序
    """
    swapped: List[Tuple[BulkFile, Part]] = field(default_factory=list)
    added: List[BulkFile] = field(default_factory=list)
    kept: List[Part] = field(default_factory=list)


def replacement(plan: BulkPlan, song: BulkSong) -> Replacement:
    """取代 song.replaces 那個版本的譜時，每份要登記的檔（song.recognised）對到版本整首的哪一列

    總譜對總譜列，聲部以同一聲部的規則（core/voice_names.py）對分譜列（同一聲部有幾列時認排在前面那一列）。
    內容相同而跳過的檔不登記，它的聲部那列不動。換掉與新增都是總譜在前、其餘依檔案順序。不是取代時為空的。
    """
    if not song.replaces:
        return Replacement()
    rows = sorted(
        (p for p in plan.parts if p.edition_id == song.replaces),
        key=lambda p: (bool(p.movement_id), sort_order_key(p.sort_order)),
    )
    whole = [p for p in rows if not p.movement_id]
    score = next((p for p in whole if is_true(p.is_score)), None)
    voices: Dict[str, Part] = {}
    for part in whole:
        if not is_true(part.is_score) and part.instrument_name.strip():
            voices.setdefault(voice_key(part.instrument_name), part)
    result = Replacement()
    matched: Set[int] = set()
    for file in sorted(song.recognised, key=lambda f: f.role is not FileRole.SCORE):
        part = score if file.role is FileRole.SCORE else voices.get(voice_key(file.voice))
        if part is not None:
            matched.add(id(part))
        if part is not None and part.drive_file_id.strip():
            result.swapped.append((file, part))
        else:
            result.added.append(file)
    result.kept.extend(p for p in rows if id(p) not in matched)
    return result


def bowings_marked(notes: str) -> bool:
    """版本的備註欄有沒有「有弓法」（任一種介面語言的寫法，以頓號或逗號隔開的一項）"""
    remarks = {t_in(locale, "bulk.bowings") for locale in get_available_locales()}
    return any(item in remarks for item in _note_items(notes))


def with_bowings(notes: str, locale: str, marked: bool) -> str:
    """備註欄加上或拿掉「有弓法」（照譜庫目錄的語言 locale 寫；拿掉時各語言的寫法都拿掉），其餘的備註照舊"""
    remarks = {t_in(code, "bulk.bowings") for code in get_available_locales()}
    items = [item for item in _note_items(notes) if item not in remarks]
    if marked:
        items.append(t_in(locale, "bulk.bowings"))
    return t_in(locale, "bulk.list_separator").join(items)


def _note_items(notes: str) -> List[str]:
    """備註欄以頓號或逗號隔開的各項（去掉前後空白與空的）"""
    return [item.strip() for item in notes.replace("、", ",").split(",") if item.strip()]


def _batch_names(songs: Iterable[BulkSong]) -> Dict[str, str]:
    """同一次收成同一首另一個版本的曲目，各自新版本的名稱（鍵是「batch:」加公演裡的子資料夾 ID，不跟版本 ID 撞）"""
    return {f"batch:{song.folder.id}": song.edition.name for song in songs}


def song_key(song: BulkSong) -> Tuple[str, str, str, str]:
    """兩首要登記的曲目分不分得出來的比對鍵：曲名、作曲家、編曲者與區別（不看前後空白與大小寫）"""
    return text_key(song.title), text_key(song.composer), text_key(song.arranger), text_key(song.distinction)


def bulk_named_editions(
    songs: Sequence[BulkSong], pieces: Sequence[Piece], editions: Sequence[Edition],
) -> Dict[str, EditionFields]:
    """檢查登記成譜庫曲目另一個版本的名稱（同新建版本，core/catalog_display.py 的 edition_names），回傳原本沒有名稱的
    版本要補上的欄位（版本 ID → 欄位；幾首都補同一個時取後面的）

    Raises:
        CatalogError: 那首曲目已不在譜庫時為已經不在譜庫；名稱不合時為版本要有不同的名稱
    """
    named: Dict[str, EditionFields] = {}
    ids = {piece.id for piece in pieces}
    for piece_id in dict.fromkeys(song.edition_of for song in songs if song.edition_of):
        if piece_id not in ids:
            raise CatalogError(CatalogErrorKind.GONE, f"{piece_id} is no longer in sheet {SHEET_PIECES}")
        existing = [e for e in editions if e.piece_id == piece_id]
        targeting = [song for song in songs if song.edition_of == piece_id]
        for song in targeting:
            named.update({e.id: song.named[e.id] for e in existing if e.id in song.named})
        names = current_edition_names(existing, named)
        names.update(_batch_names(targeting))
        if not edition_names(names).ok:
            raise CatalogError(CatalogErrorKind.EDITION_NAME, f"editions of {piece_id} need distinct names")
    return named


def alike_pieces(
    song: BulkSong, pieces: Sequence[Piece], editions: Sequence[Edition], parts: Sequence[Part],
    stored: Mapping[str, Sequence[Tuple[DriveFile, Set[str]]]],
) -> List[str]:
    """看起來跟 song 是同一首的譜庫曲目 ID：曲名相同（不看前後空白與大小寫），或有一份檔跟它內容相同
    （那份檔登記在這首曲目的版本、或放在它的版本資料夾底下）"""
    piece_of = {e.id: e.piece_id for e in editions}
    folder_piece = {e.drive_folder_id: e.piece_id for e in editions if e.drive_folder_id}
    file_piece = {p.drive_file_id: piece_of.get(p.edition_id, "") for p in parts if p.drive_file_id}
    above = {copy.id: folders for group in stored.values() for copy, folders in group}
    owners: Set[str] = set()
    for file in song.files:
        if file.in_catalog:
            owners.add(file_piece.get(file.in_catalog, ""))
            owners |= {folder_piece[f] for f in above.get(file.in_catalog, ()) if f in folder_piece}
    title = text_key(song.title)
    return [p.id for p in pieces if p.id in owners or (title and text_key(p.title) == title)]


def folders_above(parents: Sequence[str], folders: Mapping[str, Sequence[str]]) -> Set[str]:
    """parents 與它們上面各層資料夾的 ID（folders：列得到的資料夾 → 它的上層）"""
    found: Set[str] = set()
    waiting = list(parents)
    while waiting:
        current = waiting.pop()
        if current not in found:
            found.add(current)
            waiting += folders.get(current, ())
    return found
