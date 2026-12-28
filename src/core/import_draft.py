# -*- coding: utf-8 -*-
"""
要匯入的一首（ImportDraft），還沒放進譜庫之前：泠靈猜的，加上人改過的；一起放進來的好幾首是一批（ImportBatch）

每份檔是總譜、一個聲部的分譜、還沒切的合併譜，或不要；總譜最多一份。頁數多又只有一兩份、看不出是哪種樂器的先當合併譜。檔名有編號的照編號排，沒有的照總譜的順序，改了聲部名稱跟著重排。
打不開的檔放不進去，但它的聲部留在樂器表上，標缺。之後再放進來的檔以 add 併進同一首，人改過的都留著。

一批是同一套的樂章時，曲名、作曲家與跟譜庫裡同名的怎麼放是整套共用的一份（About），改一次就都改了；各自一首時各有各的。

使用範例：
    draft = ImportDraft.guessed([ScoreFile("/u/00-望春風-總譜.pdf", 15), ScoreFile("/u/01-望春風-高笙.pdf", 2)], "0312")
    draft.rename(draft.parts[0], "高音笙")
    draft.title = "望春風"
    if draft.ready: core.import_piece(draft.chosen())

    batch = ImportBatch.guessed("四季", [(draft, movement_from("春")), (other, movement_from("夏"))], are_movements=True)
    batch.drafts[0].composer = "彭修文"              # 整套都是
    core.import_pieces([batch.chosen(answer)])
"""
import os
from dataclasses import dataclass, replace
from enum import Enum
from typing import Callable, Collection, Iterator, List, Optional, Sequence, Tuple

from core.catalog_display import text_key
from core.catalog_import import PieceImport, VoiceImport
from core.catalog_namesakes import Answer, Asks, Choice, Question, Wanted, Way
from core.constants import CompressionProblem
from core.folder_roles import is_occasion, split_version
from core.import_folders import FolderBatch, FolderGroup, FoundFile
from core.import_guess import FileGuess, Number, guess, split_form
from core.instrument_book import InstrumentBook
from core.movement_guess import MovementName, movement_from
from core.paths import exact_path_key
from core.score_order import names_an_instrument
from core.voice_names import duplicate_rows, same_voice


class FileKind(Enum):
    """一份檔是什麼"""
    SCORE = "score"
    COMBINED = "combined"  # 還沒切的合併譜
    PART = "part"
    SKIP = "skip"  # 不要


# 合併譜最多幾份、一份分譜不太會超過幾頁
_MOST_COMBINED, _LONG_PART = 2, 8


@dataclass(frozen=True)
class ScoreFile:
    """使用者電腦上的一份 PDF

    Attributes:
        path: 在哪裡
        pages: 頁數；打不開時為 0
        defect: 打不開的原因（ENCRYPTED 是要密碼，其他是壞掉）；打得開時為 None
        folders: 放在這一首的哪一層層子資料夾裡；直接放著的是空的
        origin: 使用者看得到的來源；從壓縮檔解開的跟 path 不同，省略時就是 path
        content: 內容的 MD5，搬舊的譜庫時才算；沒有算、讀不到的是空字串
        named: 猜的時候當成檔名叫什麼（FoundFile.named）；省略時就是檔名
    """
    path: str
    pages: int
    defect: Optional[CompressionProblem] = None
    folders: Tuple[str, ...] = ()
    origin: str = ""
    content: str = ""
    named: str = ""

    @property
    def key(self) -> str:
        """同一份檔的比對鍵"""
        return exact_path_key(self.origin or self.path)

    @property
    def guessed_name(self) -> str:
        """猜曲名與聲部時看的檔名"""
        return self.named or os.path.basename(self.path)


@dataclass(eq=False)
class DraftFile:
    """要匯入的一首裡的一份檔

    Attributes:
        file: 使用者電腦上的檔
        kind: 是什麼
        voice: 聲部名稱，存進譜庫的寫法（core/instrument_book.py 的 full）；看不出來的先拿檔名剩下的字，不會是空的
        certain: voice 是檔名寫的，或人改過的；不是時要請人看一下
        number: 檔名開頭的編號；沒有時為 None
        is_decided: 是什麼、是哪個聲部，人說過了
    """
    file: ScoreFile
    kind: FileKind
    voice: str
    certain: bool
    number: Optional[Number]
    is_decided: bool = False

    @property
    def name(self) -> str:
        """檔名"""
        return os.path.basename(self.file.path)

    @property
    def shown(self) -> str:
        """清單上寫的：檔名，放在子資料夾裡的連同它：「總譜/春江花月夜.pdf」"""
        return "/".join((*self.file.folders, self.name))


@dataclass(eq=False)
class About:
    """是哪一首；同一套的樂章共用一份

    選了「只是同名」才打的作曲家與編曲者只屬於那個選項，改選別的就收起來，不會寫進譜庫原本那一首；選回來還在。選了是哪一首而自動
    填上的作曲家也只屬於那個選擇，改了曲名就換回人自己打的。

    Attributes:
        title: 曲名
        composer: 作曲家，照畫面上現在寫的；不知道時為空字串
        arranger: 編曲者；只在先建曲目、跟譜庫裡的同名時問
        form: 體裁（組曲、套曲）；從資料夾名稱認出來的
        choice: 跟譜庫裡同名的是什麼關係，人選到哪裡了
    """
    title: str
    composer: str = ""
    arranger: str = ""
    form: str = ""
    choice: Choice = Choice()
    _own: Optional[Tuple[str, str]] = None     # 還沒選的時候的作曲家與編曲者；沒選過時是 None
    _signed: Optional[Tuple[str, str]] = None  # 選了「只是同名」打的
    _filled: str = ""                          # 說了是哪一位的那一首，自動填上的作曲家

    @property
    def is_namesake(self) -> bool:
        """選了只是同名"""
        return self.choice.way is Way.NAMESAKE

    def pick(self, choice: Choice, composer: str = "") -> None:
        """選了一個

        Args:
            choice: 選了什麼；打過的版本名稱留著，不必給
            composer: 說的是哪一位的那一首時（還沒說是什麼關係），那一位；沒寫的是空字串
        """
        written = self.composer, self.arranger
        if self._own is None:
            self._own = written
        if self.is_namesake:
            self._signed = written
        if choice.way in (None, Way.NAMESAKE):
            self._filled = composer
        if choice.way is Way.NAMESAKE:
            self.composer, self.arranger = self._signed or self._own
        else:
            self.composer, self.arranger = self._filled or self._own[0], ""
        old = self.choice
        self.choice = replace(choice, name=old.name, old_name=old.old_name, composer=self.composer)

    def write_composer(self, words: str) -> None:
        """人改寫了作曲家；選的還算不算數看是不是同一首（core/catalog_namesakes.py）"""
        self.composer = words
        if self._own is not None and not self.is_namesake:
            self._own, self._filled = (words, self._own[1]), ""

    def rename(self, title: str) -> None:
        """人改了曲名：是別首了，跟哪一首同名要重新選，從資料夾認出來的體裁、選了才填上的作曲家也不算了；人打的留著"""
        if self._own is not None:  # 編曲者那一格跟著選項收起來了
            self.composer, self.arranger = self.composer if self.is_namesake else self._own[0], ""
        self.title, self.form, self.choice = title, "", Choice(name=self.choice.name)  # 是哪一個版本照樣是它
        self._own = self._signed = None
        self._filled = ""


class ImportDraft:
    """要匯入的一首，或一套裡的一個樂章；曲名、作曲家在 about，檔案經 set_kind 與 rename 改

    Attributes:
        about: 是哪一首
        movement: 哪個樂章，照人打的；整首時為空字串
        folder: 資料夾寫的曲名
        guessed_title: 泠靈猜的曲名，人改過也還是它
        doubt: 檔名裡說不準是曲名還是聲部的那一段（core/import_guess.py 的 Guess）；沒有時為空字串
    """

    def __init__(self, title: str, files: Sequence[DraftFile], folder: str = "", book: Optional[InstrumentBook] = None):
        """
        Args:
            title: 曲名
            files: 每一份檔
            folder: 資料夾寫的曲名
            book: 譜庫的樂器對照；省略時是內建的
        """
        self.about = About(title)
        self.movement = ""
        self.folder, self.guessed_title, self.doubt = folder, title, ""
        self._files = list(files)
        self._book = book or InstrumentBook()

    @classmethod
    def guessed(
        cls, files: Sequence[ScoreFile], folder: str, scores: Collection[int] = (), book: Optional[InstrumentBook] = None,
    ) -> "ImportDraft":
        """從檔名猜好的一首；打不開、又看不出是哪個聲部的檔先當成不要

        Args:
            files: 每一份 PDF
            folder: 它們所在的資料夾名稱
            scores: 哪幾份放在「總譜」資料夾裡
            book: 譜庫的樂器對照；省略時是內建的
        """
        book = book or InstrumentBook()
        found = guess([file.guessed_name for file in files], folder, scores, book.knows)
        few, voices = sum(not each.is_score for each in found.files) <= _MOST_COMBINED, [each.voice for each in found.files]
        draft = cls(found.title, [
            DraftFile(file, _kind_of(file, each, few, book), _full(book, each, voices), each.certain, each.number)
            for file, each in zip(files, found.files)
        ], folder, book)
        draft.doubt = found.doubt
        return draft

    @property
    def book(self) -> InstrumentBook:
        """照哪一份樂器對照認聲部（follow 換）"""
        return self._book

    @property
    def title(self) -> str:
        """曲名"""
        return self.about.title

    @title.setter
    def title(self, words: str):
        """改曲名（About.rename）"""
        if words != self.about.title:
            self.about.rename(words)

    @property
    def composer(self) -> str:
        """作曲家"""
        return self.about.composer

    @composer.setter
    def composer(self, words: str):
        """改作曲家（About.write_composer）"""
        self.about.write_composer(words)

    @property
    def is_blank(self) -> bool:
        """一份檔都沒有：先建曲目，之後才有譜"""
        return not self._files

    @property
    def wanted(self) -> Wanted:
        """要放進來的是哪一首，跟譜庫裡的比"""
        return Wanted(self.title, self.composer, self.about.arranger, form=self.about.form)

    @property
    def full_title(self) -> str:
        """曲名，連同樂章：「四季 Ⅰ 春」"""
        return " ".join(filter(None, (self.title.strip(), movement_from(self.movement).text)))

    @property
    def place_title(self) -> str:
        """一套裡是哪一個：樂章，沒寫時是曲名"""
        return movement_from(self.movement).text or self.title.strip()

    @property
    def files(self) -> List[DraftFile]:
        """全部的檔，依匯入後的先後：總譜、合併譜、分譜、不要的"""
        orchestra = self._book.orchestra_of(file.voice for file in self._files if file.kind is FileKind.PART)

        def place(file: DraftFile):
            """排序鍵：有編號的照編號，在沒有編號的前面"""
            order = (0, *file.number, 0) if file.number else (1, *self._book.placement(file.voice, orchestra))
            return list(FileKind).index(file.kind), order
        return sorted(self._files, key=place)

    @property
    def score(self) -> Optional[DraftFile]:
        """總譜，可能是打不開的；沒有時為 None"""
        return next((file for file in self._files if file.kind is FileKind.SCORE), None)

    @property
    def has_score(self) -> bool:
        """有放得進去的總譜"""
        return self.score is not None and self.score.file.defect is None

    @property
    def parts(self) -> List[DraftFile]:
        """分譜，依樂器表的順序"""
        return [file for file in self.files if file.kind is FileKind.PART]

    @property
    def combined(self) -> List[DraftFile]:
        """還沒切的合併譜"""
        return [file for file in self.files if file.kind is FileKind.COMBINED]

    @property
    def doubts(self) -> int:
        """幾份要人看一下：看不出聲部的，與打不開而還沒說不要的"""
        return sum(
            file.kind is not FileKind.SKIP and (file.file.defect is not None or file.kind is FileKind.PART and not file.certain)
            for file in self._files
        )

    @property
    def unsure(self) -> int:
        """幾份分譜看不出是哪個聲部"""
        return sum(not file.certain for file in self.parts)

    @property
    def broken(self) -> int:
        """幾份檔打不開，連同不要的"""
        return sum(file.file.defect is not None for file in self._files)

    @property
    def repeated(self) -> List[DraftFile]:
        """跟別份是同一個聲部的分譜"""
        parts = self.parts
        return [parts[row] for row in duplicate_rows(file.voice for file in parts)]

    @property
    def has_scores(self) -> bool:
        """有放得進去的譜"""
        return any(file.kind is not FileKind.SKIP and file.file.defect is None for file in self._files)

    @property
    def ready(self) -> bool:
        """可以匯入：有曲名，也有放得進去的譜"""
        return bool(self.title.strip()) and self.has_scores

    def set_kind(self, file: DraftFile, kind: FileKind) -> None:
        """改成是總譜、分譜、合併譜或不要；原本另有總譜時，那份改成不要"""
        old = self.score
        if kind is FileKind.SCORE and old is not None and old is not file:
            old.kind, old.is_decided = FileKind.SKIP, True
        file.kind, file.is_decided = kind, True

    def rename(self, file: DraftFile, voice: str) -> None:
        """改這份分譜是哪個聲部；打的換成全名，編號寫羅馬數字"""
        file.voice = self._book.full(voice, [each.voice for each in self._files if each is not file])
        file.certain = file.is_decided = True

    def follow(self, book: InstrumentBook) -> bool:
        """樂器對照換了（改全名、多一個寫法、換語言）：同一種樂器的才看得出重複；回傳有沒有換"""
        if book is self._book:
            return False
        self._book, voices = book, [file.voice for file in self._files]
        for file in self._files:
            if file.certain or book.knows(file.voice):
                file.voice, file.certain = book.full(file.voice, voices), True
        return True

    def written(self, file: DraftFile) -> str:
        """這份分譜的聲部寫成什麼，照譜庫選的語言；看不出來的是檔名剩下的字"""
        return self.write(file.voice)

    def write(self, voice: str) -> str:
        """這一首的一個聲部寫成什麼，照譜庫選的語言"""
        return self._book.writer(each.voice for each in self.parts)(voice)

    def add(self, other: "ImportDraft") -> int:
        """把之後再放進來的檔併進這一首；原本的檔、曲名與作曲家都照人改過的

        同一個位置的檔不重複列，只換成現在的樣子（打不開的可能換好了）。原本打不開的總譜或聲部，新的那份打得開時換成新的。

        Args:
            other: 剛讀進來、還沒改過的

        Returns:
            多了幾份，連同換好了的
        """
        here = {file.file.key: file for file in self._files}
        new, repaired = [], 0
        for each in other._files:
            known = here.get(each.file.key)
            if known is None:
                new.append(each)
                continue
            if known.file.defect and not each.file.defect:
                repaired += 1
                known.kind = FileKind.PART if known.kind is FileKind.SKIP else known.kind
            known.file = each.file
        # 連同原本的一起猜：只有一兩份時看不出哪一段是曲名
        found = guess([file.file.guessed_name for file in (*self._files, *new)], "", knows=self._book.knows).files[len(self._files):]
        few = sum(file.kind in (FileKind.PART, FileKind.COMBINED) for file in (*self._files, *new)) <= _MOST_COMBINED
        voices = [*(file.voice for file in self._files), *(again.voice for again in found)]
        for each, again in zip(new, found):
            self._join(each, again, few, voices)
        return len(new) + repaired

    def _join(self, file: DraftFile, again: FileGuess, few: bool, voices: Sequence[str]):
        """放進一份新的檔

        Args:
            file: 它自己那一批猜的
            again: 連同原本的檔一起猜的
            few: 總譜以外只有一兩份
            voices: 連同它，這一首的每一個聲部
        """
        again = replace(again, is_score=file.kind is FileKind.SCORE and not self.has_score)
        file.voice, file.certain, file.number = _full(self._book, again, voices), again.certain, again.number
        file.kind = _kind_of(file.file, again, few, self._book)
        if file.file.defect is None:
            for old in self._files:
                same = old.kind is file.kind and (file.kind is not FileKind.PART or same_voice(old.voice, file.voice))
                if old.file.defect and same:
                    old.kind = FileKind.SKIP
        self._files.append(file)

    def chosen(self, answer: Optional[Answer] = None) -> PieceImport:
        """照現在的樣子匯入要放什麼；打不開的檔不放，它的聲部是缺譜

        Args:
            answer: 跟譜庫裡同名的怎麼放（Question.answer）
        """
        def path(file: Optional[DraftFile]) -> str:
            """放得進去的檔在哪裡"""
            return file.file.path if file is not None and file.file.defect is None else ""
        return PieceImport(
            self.title.strip(), self.composer.strip(), path(self.score),
            tuple(VoiceImport(file.voice, path(file)) for file in self.parts), tuple(filter(None, map(path, self.combined))),
            self.about.arranger.strip(), self.about.form, movement_from(self.movement) if self.movement.strip() else None, answer,
        )


class ImportBatch:
    """一起放進來的好幾首：同一套的樂章，或各自一首；只有一首的也是一批"""

    def __init__(self, title: str, drafts: Sequence[ImportDraft], movements: Sequence[MovementName], is_suite: bool):
        """
        Args:
            title: 是同一套時的曲名
            drafts: 每一首
            movements: 資料夾寫的各是哪個樂章；看不出來時整個是樂章名稱
            is_suite: 先當成同一套
        """
        self.drafts, self._movements = list(drafts), {id(draft): movement for draft, movement in zip(drafts, movements)}
        self._own = {id(draft): draft.about for draft in drafts}
        whole, form = split_form(title)
        self._whole, self.is_suite = About(whole, form=form, choice=drafts[0].about.choice if drafts else Choice()), False
        self.set_suite(is_suite)
        self.is_decided = False  # 是不是同一套，人說過了

    @classmethod
    def read(
        cls, batch: FolderBatch, look: Callable[[FoundFile], ScoreFile], book: Optional[InstrumentBook] = None,
    ) -> "ImportBatch":
        """放在同一層的幾首，猜好每一首

        Args:
            batch: 哪幾首
            look: 看一份有幾頁、打不打得開
            book: 譜庫的樂器對照；省略時是內建的
        """
        def drafted(group: FolderGroup) -> ImportDraft:
            """一首；資料夾說是哪一個版本的，選「另一個版本」時名稱先填好"""
            files = [replace(look(file), named=file.named) for file in group.files]
            draft = ImportDraft.guessed(files, group.title, group.scores, book)
            is_other = draft.title != group.title  # 曲名是檔名寫的，資料夾說的是哪一場、哪一版
            version = group.version or (group.title if is_other and is_occasion(group.title) else split_version(group.title)[1] if is_other else "")
            draft.about.choice = Choice(name=version)
            return draft
        return cls.guessed(batch.title, [(drafted(group), group.movement) for group in batch.groups], batch.are_movements)

    @classmethod
    def guessed(cls, title: str, drafts: Sequence[Tuple[ImportDraft, MovementName]], are_movements: bool) -> "ImportBatch":
        """讀進來的一批；資料夾名稱看得出是樂章，或每個資料夾的檔名都寫同一首的，先當成同一套

        Args:
            title: 上一層資料夾寫的曲名
            drafts: 每一首，與它的資料夾寫的是哪個樂章
            are_movements: 從資料夾名稱就看得出是同一套
        """
        titles = {draft.title for draft, _movement in drafts}
        # 「舊版」「2018公演」裡都寫著同一首的，是那一首的好幾個版本
        in_files = len(titles) == 1 and all(
            draft.title != draft.folder and movement.text and not is_occasion(draft.folder) and not split_version(draft.folder)[1]
            for draft, movement in drafts
        )
        if in_files or len(titles) == 1 and len(drafts) == 1 and not are_movements:
            title, = titles
        return cls(
            title, [draft for draft, _movement in drafts], [movement for _draft, movement in drafts],
            are_movements or in_files and len(drafts) > 1,
        )

    @property
    def can_be_suite(self) -> bool:
        """有好幾首，或已經當成一套：可以說是不是同一套"""
        return len(self.drafts) > 1 or self.is_suite

    @property
    def ready(self) -> bool:
        """每一首都有放得進去的譜，也沒有兩個同一個樂章的"""
        return all(draft.ready for draft in self.drafts) and not self.repeats_a_movement

    @property
    def repeats_a_movement(self) -> bool:
        """有兩個是同一個樂章的，或都沒寫樂章"""
        movements = [movement_from(draft.movement).text for draft in self.drafts]
        return self.is_suite and len(set(movements)) < len(movements)

    @property
    def repeated_number(self) -> str:
        """有兩個樂章寫著同樣的編號、名稱不同時是哪個編號：照樣放得進去，但多半是寫錯了；沒有時為空字串"""
        numbers = [movement_from(draft.movement).number for draft in self.drafts] if self.is_suite else []
        return next((number for place, number in enumerate(numbers) if number and number in numbers[:place]), "")

    def set_suite(self, on: bool) -> None:
        """當成同一套的樂章，或各自一首；人打過的作曲家帶過去"""
        composer = self.drafts[0].composer if self.drafts else ""
        self.is_suite = on
        self._whole.composer = self._whole.composer or composer
        for draft in self.drafts:
            folder = self._movements[id(draft)].text
            draft.about = self._whole if on else self._own[id(draft)]
            draft.composer = draft.composer or composer
            draft.movement = (draft.movement or folder) if on else "" if draft.movement == folder else draft.movement

    def adopt(self, old: "ImportBatch", drafts: Sequence[ImportDraft], before: Sequence[ImportDraft]) -> List[Tuple[ImportDraft, ImportDraft]]:
        """同一批檔又讀了一次：人改過的（是不是一套、曲名、作曲家、選了什麼、樂章，每一份是什麼）都照舊

        Args:
            old: 上一次讀的
            drafts: 這次讀到的每一首
            before: 上一次讀到的每一首，連同已經不在 old 裡的；更早讀到、上一次讀不到的在前面，後面的蓋過它

        Returns:
            before 的每一首現在是哪一首：（那時的，現在的）；檔都不在了的不在裡面
        """
        here = {file.file.key: (draft, file) for draft in drafts for file in draft.files}
        found = []
        for past in before:
            self._own[id(past)] = old._own[id(past)]  # 這次讀不到的，下次讀到了還要用
            draft = next((here[file.file.key][0] for file in past.files if file.file.key in here), None)
            if draft is None:
                continue
            found.append((past, draft))
            self._own[id(draft)], draft.about, draft.movement = old._own[id(past)], past.about, past.movement
            for file in past.files:
                now = here.get(file.file.key, (None, None))[1]
                if now is not None and file.is_decided:
                    now.kind, now.voice, now.certain, now.is_decided = file.kind, file.voice, file.certain, True
        self._whole, self.is_suite, self.is_decided = old._whole, old.is_suite, old.is_decided
        return found

    def remove(self, draft: ImportDraft) -> None:
        """不匯入這一首，或它匯入好了"""
        self.drafts.remove(draft)

    def put_back(self, gone: Collection[ImportDraft], before: Sequence[ImportDraft]) -> None:
        """拿掉的幾首放回來，照原本的先後

        Args:
            gone: 放回哪幾首
            before: 拿掉之前的每一首
        """
        self.drafts = [each for each in before if each in self.drafts or each in gone]

    def all_like(self, choice: Choice, ask: Callable[[Wanted, Choice], Question]) -> Iterator[Tuple[ImportDraft, Optional[Answer]]]:
        """各自一首時，哪幾首可以照同樣的選法一起放；要另外取名、寫作曲家或選是哪一首的不在裡面，留著一首一首看

        Args:
            choice: 正在看的那一首選了什麼
            ask: 問譜庫（CatalogView.question）

        Yields:
            每一首，與它怎麼放（沒有同名的是 None）
        """
        titles = set()
        for draft in self.drafts:
            asked = ask(draft.wanted, draft.about.choice)
            one = asked.pieces[0] if len(asked.pieces) == 1 else None
            if asked.asks is Asks.WAY and asked.answer is None and choice.way is Way.REPLACE and len(one.editions) == 1:
                asked = ask(draft.wanted, Choice(way=Way.REPLACE, edition_id=one.editions[0].id))
            is_decided = asked.answer is not None or asked.asks is Asks.NOTHING
            if draft.ready and is_decided and text_key(draft.title) not in titles:  # 曲名一樣的，第二首要等第一首放好再問
                titles.add(text_key(draft.title))
                yield draft, asked.answer

    def chosen(self, answer: Optional[Answer] = None) -> List[PieceImport]:
        """整套要放什麼（ImportDraft.chosen）"""
        return [draft.chosen(answer) for draft in self.drafts]


def more_of(draft: ImportDraft, read: Sequence[ImportBatch], is_loose: bool) -> Optional[ImportDraft]:
    """正在改一首時又讀進來的，是不是那一首的：只有一首，而且是幾份散的檔，或檔名寫的是同一個曲名；不是時為 None，另開一批

    Args:
        draft: 正在改的那一首
        read: 又讀進來的
        is_loose: 放進來的只有幾份散的檔，不是資料夾也不是壓縮檔
    """
    drafts = [each for batch in read for each in batch.drafts]
    is_same = len(drafts) == 1 and (is_loose or bool(draft.title.strip()) and text_key(drafts[0].title) == text_key(draft.title))
    return drafts[0] if is_same else None


def _full(book: InstrumentBook, found: FileGuess, among: Sequence[str]) -> str:
    """檔名寫的聲部換成全名；看不出來的照原樣。among 是一起的每一個聲部"""
    return book.full(found.voice, among) if found.certain else found.voice


def _kind_of(file: ScoreFile, found: FileGuess, few: bool, book: InstrumentBook) -> FileKind:
    """剛讀進來的檔先當成什麼：打不開的，看得出是總譜或哪個聲部才留著

    Args:
        file: 哪一份
        found: 從檔名猜的
        few: 總譜以外只有一兩份：頁數多、看不出是哪種樂器的才像合併譜
        book: 譜庫的樂器對照
    """
    if found.is_score:
        return FileKind.SCORE
    is_named = names_an_instrument(found.voice) or book.knows(found.voice)
    if few and (file.pages > 1 and found.is_set or file.pages > _LONG_PART and not is_named):
        return FileKind.COMBINED
    return FileKind.PART if found.certain or not file.defect else FileKind.SKIP
