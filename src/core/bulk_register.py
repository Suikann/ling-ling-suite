# -*- coding: utf-8 -*-
"""
舊譜批次登記的計畫

選一個公演資料夾（例如「113-1公演樂譜」），底下每個子資料夾是一首曲目（BulkSong）：曲名取自資料夾名稱、去掉書名號
（song_title）；資料夾裡（含各層子資料夾）的 PDF 以現行的擷取規則認出總譜與聲部（recognize_files：檔名含總譜關鍵字的
第一份是總譜，其餘以 extract_instruments_from_filenames 取出聲部名稱），聲部名稱看得出是樂器（聲部組的關鍵字認得、或譜庫
用過這個樂器）才算認出，同一聲部第二份以後與認不出的列出來、照樣複製但不登記。人數不從檔名猜。不是 PDF 的檔只列出、不複製。

計畫是純資料：畫面只顯示、勾選與改曲名、作曲家、編曲者、區別；照計畫複製與登記在譜庫服務的 bulk_register。
從這個公演資料夾登記過的曲目（版本記著複製來源資料夾）在計畫裡帶著那個版本：全部複製好的標成做完，
還沒做完的接著補（中途斷線或取消後再按一次）。

使用範例：
    from core.bulk_register import BulkPlan, song_title, recognize_files, song_clash, song_key
    song_title("《花好月圓》")                                  # 花好月圓
    recognize_files(["花好月圓 總譜.pdf", "花好月圓 梆笛.pdf"], [])  # [(SCORE, ""), (VOICE, "梆笛")]
    clash = song_clash(plan, song)                              # 跟譜庫或計畫裡另一首分不出來時為 True
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Iterable, List, Sequence, Tuple

from core.catalog_display import indistinct_piece
from core.catalog_models import Composer, DriveFile, Piece
from core.constants import OTHER_SECTION, OrchestraType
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
    """
    file: DriveFile
    path: Tuple[str, ...]
    role: FileRole
    voice: str = ""
    target_id: str = ""
    done: bool = False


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

    @property
    def registered(self) -> bool:
        """上一次已經登記（曲目、版本與分譜列都寫了）"""
        return bool(self.edition_id)

    @property
    def done(self) -> bool:
        """上一次已經登記，複本也都在譜庫裡"""
        return self.registered and all(f.done for f in self.files)

    @property
    def remaining(self) -> List[BulkFile]:
        """還要複製的檔"""
        return [f for f in self.files if not f.done]

    @property
    def recognised(self) -> List[BulkFile]:
        """認出的總譜與聲部，依檔案順序"""
        return [f for f in self.files if f.role is not FileRole.UNRECOGNISED]

    @property
    def unrecognised(self) -> List[BulkFile]:
        """認不出的 PDF（照樣複製，不登記）"""
        return [f for f in self.files if f.role is FileRole.UNRECOGNISED]


@dataclass
class BulkPlan:
    """舊譜批次登記的計畫：公演資料夾、每首曲目，與畫面檢查分不分得出來要的曲目與作曲家"""
    folder: DriveFile
    songs: List[BulkSong] = field(default_factory=list)
    pieces: List[Piece] = field(default_factory=list)
    composers: List[Composer] = field(default_factory=list)

    @property
    def chosen(self) -> List[BulkSong]:
        """勾選、而且還沒做完的曲目"""
        return [song for song in self.songs if song.selected and not song.done]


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


def _key(text: str) -> str:
    """比對用的寫法：去掉前後空白、不分大小寫"""
    return text.strip().casefold()


def song_clash(plan: BulkPlan, song: BulkSong) -> bool:
    """要登記的曲目跟譜庫裡已有的、或計畫裡前面另一首要登記的分不出來（曲名、作曲家、編曲者與區別都相同）

    上一次已經登記的曲目（只補複製）不算。
    """
    if song.registered:
        return False
    if indistinct_piece(song.title, song.composer, song.arranger, song.distinction, plan.pieces, plan.composers):
        return True
    wanted = song_key(song)
    for other in plan.chosen:
        if other is song:
            return False
        if not other.registered and song_key(other) == wanted:
            return True
    return False


def song_key(song: BulkSong) -> Tuple[str, str, str, str]:
    """兩首要登記的曲目分不分得出來的比對鍵：曲名、作曲家、編曲者與區別（不看前後空白與大小寫）"""
    return _key(song.title), _key(song.composer), _key(song.arranger), _key(song.distinction)
