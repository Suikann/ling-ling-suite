# -*- coding: utf-8 -*-
"""
要匯入的一首，還沒放進譜庫之前：泠靈猜的，加上人改過的

每份檔是總譜、一個聲部的分譜、還沒切的合併譜，或不要；總譜最多一份。頁數多又只有一兩份、看不出是哪種樂器的先當合併譜。檔名有編號的照編號排，沒有的照總譜的順序，改了聲部名稱跟著重排。
打不開的檔放不進去，但它的聲部留在樂器表上，標缺。之後再放進來的檔以 add 併進同一首，人改過的都留著。

使用範例：
    draft = ImportDraft.guessed([ScoreFile("/u/00-望春風-總譜.pdf", 15), ScoreFile("/u/01-望春風-高笙.pdf", 2)], "0312")
    draft.rename(draft.parts[0], "高音笙")
    draft.title = "望春風"
    if draft.ready: core.import_piece(draft.chosen())
"""
import os
from dataclasses import dataclass, replace
from enum import Enum
from typing import List, Optional, Sequence

from core.catalog_import import PieceImport, VoiceImport
from core.constants import CompressionProblem
from core.import_guess import FileGuess, Number, guess
from core.paths import exact_path_key
from core.score_order import names_an_instrument, orchestra_of, placement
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
    """
    path: str
    pages: int
    defect: Optional[CompressionProblem] = None


@dataclass(eq=False)
class DraftFile:
    """要匯入的一首裡的一份檔

    Attributes:
        file: 使用者電腦上的檔
        kind: 是什麼
        voice: 聲部名稱；看不出來的先拿檔名剩下的字，不會是空的
        certain: voice 是檔名寫的，或人改過的；不是時要請人看一下
        number: 檔名開頭的編號；沒有時為 None
    """
    file: ScoreFile
    kind: FileKind
    voice: str
    certain: bool
    number: Optional[Number]

    @property
    def name(self) -> str:
        """檔名"""
        return os.path.basename(self.file.path)


class ImportDraft:
    """要匯入的一首；title、composer 直接改，檔案經 set_kind 與 rename 改"""

    def __init__(self, title: str, files: Sequence[DraftFile], skipped: int = 0):
        """
        Args:
            title: 曲名
            files: 每一份檔
            skipped: 一起放進來、不是 PDF 而略過的有幾個
        """
        self.title = title
        self.composer = ""
        self.skipped = skipped
        self._files = list(files)

    @classmethod
    def guessed(cls, files: Sequence[ScoreFile], folder: str, skipped: int = 0) -> "ImportDraft":
        """從檔名猜好的一首；打不開、又看不出是哪個聲部的檔先當成不要

        Args:
            files: 每一份 PDF
            folder: 它們所在的資料夾名稱
            skipped: 不是 PDF 而略過的有幾個
        """
        found = guess([os.path.basename(file.path) for file in files], folder)
        few = sum(not each.is_score for each in found.files) <= _MOST_COMBINED
        return cls(found.title, [
            DraftFile(file, _kind_of(file, each, few), each.voice, each.certain, each.number)
            for file, each in zip(files, found.files)
        ], skipped)

    @property
    def files(self) -> List[DraftFile]:
        """全部的檔，依匯入後的先後：總譜、合併譜、分譜、不要的"""
        orchestra = orchestra_of(file.voice for file in self._files if file.kind is FileKind.PART)

        def place(file: DraftFile):
            """排序鍵：有編號的照編號，在沒有編號的前面"""
            order = (0, *file.number, 0) if file.number else (1, *placement(file.voice, orchestra))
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
    def ready(self) -> bool:
        """可以匯入：有曲名，也有放得進去的譜"""
        return bool(self.title.strip()) and any(
            file.kind is not FileKind.SKIP and file.file.defect is None for file in self._files
        )

    def set_kind(self, file: DraftFile, kind: FileKind) -> None:
        """改成是總譜、分譜、合併譜或不要；原本另有總譜時，那份改成不要"""
        old = self.score
        if kind is FileKind.SCORE and old is not None and old is not file:
            old.kind = FileKind.SKIP
        file.kind = kind

    def rename(self, file: DraftFile, voice: str) -> None:
        """改這份分譜是哪個聲部"""
        file.voice, file.certain = voice.strip(), True

    def add(self, other: "ImportDraft") -> int:
        """把之後再放進來的檔併進這一首；原本的檔、曲名與作曲家都照人改過的

        同一個位置的檔不重複列，只換成現在的樣子（打不開的可能換好了）。原本打不開的總譜或聲部，新的那份打得開時換成新的。

        Args:
            other: 剛讀進來、還沒改過的

        Returns:
            多了幾份，連同換好了的
        """
        here = {exact_path_key(file.file.path): file for file in self._files}
        new, repaired = [], 0
        for each in other._files:
            known = here.get(exact_path_key(each.file.path))
            if known is None:
                new.append(each)
                continue
            if known.file.defect and not each.file.defect:
                repaired += 1
                known.kind = FileKind.PART if known.kind is FileKind.SKIP else known.kind
            known.file = each.file
        # 連同原本的一起猜：只有一兩份時看不出哪一段是曲名
        found = guess([file.name for file in (*self._files, *new)], "").files[len(self._files):]
        few = sum(file.kind in (FileKind.PART, FileKind.COMBINED) for file in (*self._files, *new)) <= _MOST_COMBINED
        for each, again in zip(new, found):
            self._join(each, again, few)
        self.skipped += other.skipped
        return len(new) + repaired

    def _join(self, file: DraftFile, again: FileGuess, few: bool):
        """放進一份新的檔

        Args:
            file: 它自己那一批猜的
            again: 連同原本的檔一起猜的
            few: 總譜以外只有一兩份
        """
        again = replace(again, is_score=file.kind is FileKind.SCORE and not self.has_score)
        file.voice, file.certain, file.number = again.voice, again.certain, again.number
        file.kind = _kind_of(file.file, again, few)
        if file.file.defect is None:
            for old in self._files:
                same = old.kind is file.kind and (file.kind is not FileKind.PART or same_voice(old.voice, file.voice))
                if old.file.defect and same:
                    old.kind = FileKind.SKIP
        self._files.append(file)

    def chosen(self) -> PieceImport:
        """照現在的樣子匯入要放什麼；打不開的檔不放，它的聲部是缺譜"""
        def path(file: Optional[DraftFile]) -> str:
            """放得進去的檔在哪裡"""
            return file.file.path if file is not None and file.file.defect is None else ""
        return PieceImport(
            self.title.strip(), self.composer.strip(), path(self.score),
            tuple(VoiceImport(file.voice, path(file)) for file in self.parts), tuple(filter(None, map(path, self.combined))),
        )


def _kind_of(file: ScoreFile, found: FileGuess, few: bool) -> FileKind:
    """剛讀進來的檔先當成什麼：打不開的，看得出是總譜或哪個聲部才留著

    Args:
        file: 哪一份
        found: 從檔名猜的
        few: 總譜以外只有一兩份：頁數多、看不出是哪種樂器的才像合併譜
    """
    if found.is_score:
        return FileKind.SCORE
    if few and (file.pages > 1 and found.is_set or file.pages > _LONG_PART and not names_an_instrument(found.voice)):
        return FileKind.COMBINED
    return FileKind.PART if found.certain or not file.defect else FileKind.SKIP
