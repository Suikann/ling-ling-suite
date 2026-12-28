# -*- coding: utf-8 -*-
"""
搬舊的譜庫：一首自己的檔看得出什麼不確定，先勾好會放錯、會少的都要人看一下

單獨匯入一首時每一份都在畫面上，人看過才按；一次放幾十首時沒有人看，所以這裡比匯入頁嚴。人在匯入頁說過的（DraftFile.is_decided）就照他的。

使用範例：
    leave_out_copies(draft)                          # 一模一樣的只留一份
    versions_in(draft)                               # "二胡"：有「二胡」與「二胡（新）」
    is_strange("0312"), is_strange("高音笙")          # (True, False)
"""
import os
import re
from typing import Collection, Dict, List, Optional, Sequence, Set, Tuple

from core.catalog_display import text_key
from core.constants import OTHER_SECTION, OrchestraType
from core.folder_roles import is_a_name, is_occasion, is_version, split_copy, split_version
from core.import_draft import DraftFile, FileKind, ImportBatch, ImportDraft
from core.import_folders import is_merged
from core.import_guess import (
    Knows, folder_title, holds_score, names_a_voice, names_only_a_voice, says_which_scores, split_form, title_in_name,
)
from core.loose_words import loose_key
from core.movement_guess import movement_in_name, names_a_part, places_of
from core.old_plans import title_key
from core.score_order import is_instrument, names_an_instrument
from core.sections import detect_section
from core.voice_spelling import split_numbers

# 寫法不同、是兩份譜的，不是新舊版本：「揚琴（線譜）」與「揚琴（簡譜）」
_NOTATIONS = re.compile("(?:五線|線|簡)譜版?")
# 檔名最後連著一串數字的：「二胡 1120」；版本寫在前面的：「新梆笛」「舊版梆笛」
_LAST_DIGITS = re.compile(r"(.+?)[\s_\-]*(\d{3,})")
_BEFORE = re.compile(r"(最新|新|舊|原)(?:版|的)?\s*(.+)")
# 同一個檔又下載、又複製了一次時，系統加在檔名最後的
_AGAIN = re.compile(r"[（(](\d+)[）)]\s*$")
# 檔名說裡面是全部的分譜
_SAYS_ALL = re.compile(r"全|合併|合輯|(?<![a-z])(?:all|set|parts)(?![a-z])", re.IGNORECASE)
# 名稱裡斷得很開的地方：「1春-二胡」
_APART = re.compile(r"\s*[-－–—_]+\s*")


def leave_out_copies(draft: ImportDraft) -> None:
    """同一個聲部有兩份、內容一模一樣的（資料夾旁邊還放著它的壓縮檔、「二胡 (1)」），只留一份，不必問人

    內容一樣、聲部不同的都留著：「二胡（一）」與「二胡（二）」看同一份譜很常見。
    """
    kept = {(draft.score.file.content, "")} if draft.score is not None else set()
    names = _names_in(draft)
    for file in draft.parts:
        what = file.file.content, "" if holds_score(file.voice) else loose_key(_voice_version(file, names, draft.book.knows)[0])
        if file.file.content and what in kept:
            file.kind = FileKind.SKIP
        kept.add(what)


def versions_in(draft: ImportDraft) -> Optional[str]:
    """哪個聲部看起來有不同的版本：「二胡」與「二胡（新）」「新梆笛」與「梆笛」；沒有時為 None。照譜庫選的語言寫"""
    parts = draft.parts
    if draft.score is not None and any(holds_score(file.voice) for file in parts):
        return draft.score.voice
    names = _names_in(draft)
    groups: Dict[str, List[Tuple[str, str]]] = {}
    for file in parts:
        name, version = _voice_version(file, names, draft.book.knows)
        groups.setdefault(loose_key(name), []).append((name, version))
    found = next((group[0][0] for group in groups.values() if len(group) > 1 and any(version for _name, version in group)), None)
    return draft.write(found) if found else None


def titles_in(draft: ImportDraft, batch: ImportBatch) -> int:
    """檔名寫著幾個不同的曲名。「望春風」與「望春風幻想曲」是兩首；一套裡寫整套的曲名、寫樂章的都算自己的，跟資料夾寫的差一點的也算不同"""
    title = draft.title if batch.is_suite else draft.guessed_title
    own = [split_version(words)[0] for words in (title, title + draft.about.form, split_form(draft.folder)[0], draft.folder)]
    names = [os.path.splitext(file.file.guessed_name)[0] for file in draft.files]
    found = {title_key(title) for title in (
        title_in_name(name, draft.book.knows) for name in names if not _starts_with_title(name, own, draft.book.knows)) if title}
    if batch.is_suite:
        name = loose_key(draft.place_title)
        found = {title for title in found if title not in name and name not in title}
        return 1 + len(found)
    if text_key(draft.title) not in (text_key(title), text_key(split_version(title)[0])):
        return len(found) or 1  # 人改過曲名了
    folder, title = title_key(draft.folder), title_key(split_version(title)[0])
    is_other = is_a_name(draft.folder) and folder != title and (folder in title or title in folder) and not is_version(split_version(draft.folder)[1])
    return len(found | {title}) + is_other


def _starts_with_title(name: str, titles: Sequence[str], knows: Knows) -> bool:
    """檔名開頭寫的就是這個曲名，後面斷得開，或接著就是聲部、總譜：「望春風幻想曲-梆笛」不是「望春風」。knows 看一段字整個是不是一種樂器"""
    plain = loose_key(name)
    for title in filter(None, titles):
        for start in range(len(name)):
            rest = name[start:]
            if loose_key(name[:start]).lstrip("0123456789") == loose_key(title) and (
                not rest[0].isalnum() or names_a_voice(re.split(r"[\s\-_－–—]", rest, maxsplit=1)[0], knows)
            ):
                return True
        if plain.lstrip("0123456789") == loose_key(title):
            return True
    return False


def strange_folder(draft: ImportDraft) -> str:
    """樂章裡面另外分出來、看不出是哪一種譜的資料夾：「第一樂章/舊版」；沒有時為空字串"""
    return next((
        name for file in draft.files if file.kind is not FileKind.SKIP
        for name in file.file.folders if not is_merged(name, draft.book.knows) and (not says_which_scores(name) or is_version(folder_title(name)))
    ), "")


def is_kind_unsure(file: DraftFile) -> bool:
    """先當成合併譜，但檔名沒有說是總譜還是分譜：「scan0001」「望春風」"""
    name = file.file.guessed_name
    return file.kind is FileKind.COMBINED and not file.is_decided and not says_which_scores(name) and not _SAYS_ALL.search(name)


def title_or_voice(draft: ImportDraft, batch: ImportBatch) -> str:
    """說不準是曲名還是聲部的那一段：曲名叫「笛」的，檔名都寫著「琵琶-」、資料夾寫的是別的；沒有、人改過曲名、資料夾也這樣寫的是空字串"""
    if batch.is_suite:
        title = draft.title.strip()
        return title if names_only_a_voice(title, draft.book.knows) else ""
    is_guessed = text_key(draft.title) == text_key(draft.guessed_title)
    is_folder = draft.doubt == draft.guessed_title and all(draft.doubt in map(folder_title, file.file.folders) for file in draft.files)
    return draft.doubt if is_guessed and not is_folder else ""


def is_odd_title(title: str) -> bool:
    """看起來不是曲名：編號、掃描取的、第幾樂章、第幾部分、哪一場、哪一版"""
    (kind, place), = places_of([title])
    is_letter = len(title.strip()) == 1 and title.strip().isascii()
    is_movement = kind in ("numbered", "letters", "month") and place is not None
    return is_letter or is_movement or not is_a_name(title) or is_version(title) or is_occasion(title) or names_a_part(title)


def is_strange(voice: str, knows: Knows = is_instrument, known: Collection[str] = (), instrument: str = "") -> bool:
    """檔名寫了，但不像聲部的名稱：「0312」「scan001」「第一樂章-二胡」；或不是認得的樂器，也沒有別處用到

    Args:
        voice: 聲部名稱
        knows: 一段字整個是不是一種樂器（core/instrument_book.py 的 knows）
        known: 別處用到的聲部，不分第幾部（core/old_plans.py 的 instrument_of）
        instrument: voice 不分第幾部的寫法
    """
    if not is_a_name(voice) or movement_in_name(voice, "", knows) is not None:
        return True
    words = [word for word in _APART.split(voice) if word]
    if len(words) > 1 and not all(
        names_a_voice(word, knows) or names_only_a_voice(word, knows) or not is_a_name(word) for word in words
    ):
        return True
    if names_an_instrument(voice) or knows(voice) or any(detect_section(voice, each) != OTHER_SECTION for each in OrchestraType):
        return False
    return instrument not in known


def _names_in(draft: ImportDraft) -> Set[str]:
    """這一首有哪些聲部，比對用的寫法"""
    return {loose_key(file.voice) for file in draft.parts}


def _voice_version(file: DraftFile, names: Set[str], knows: Knows) -> Tuple[str, str]:
    """聲部名稱與它說的版本分開：「二胡（新）」是（「二胡」，「新」）；沒有說的版本是空字串

    Args:
        file: 哪一份；聲部已經換成存進譜庫的寫法，「二胡 (1)」成了「二胡 I」，是不是又複製了一次要看檔名
        names: 這一首有哪些聲部（_names_in）：另外有「二胡」時「二胡 (1)」才是又放了一次，不然是第一部
        knows: 一段字整個是不是一種樂器
    """
    voice, again = file.voice.strip(), _AGAIN.search(os.path.splitext(file.file.guessed_name)[0])
    if again and split_numbers(voice).numbers == (int(again[1]),):
        name = split_numbers(voice).words.strip()
        return (name, again[1]) if loose_key(name) in names else (voice, "")
    name, version = split_version(voice)
    if version:
        return (voice, "") if _NOTATIONS.fullmatch(version) else (name, version)
    name, version = split_copy(voice)
    if version and loose_key(name) in names or voice != name and not version:
        return name, version or voice[len(name):]
    match = _LAST_DIGITS.fullmatch(voice)
    if match:
        return match[1], match[2]
    match = _BEFORE.fullmatch(voice)
    return (match[2], match[1]) if match and knows(match[2]) and not knows(voice) else (voice, "")


def doubtful_files(files: Sequence[DraftFile]) -> int:
    """幾份打不開；人說過不要的不算"""
    return sum(file.file.defect is not None and not (file.kind is FileKind.SKIP and file.is_decided) for file in files)
