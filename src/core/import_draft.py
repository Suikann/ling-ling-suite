# -*- coding: utf-8 -*-
"""
要匯入的一首，還沒放進譜庫之前：泠靈猜的，加上人改過的

每份檔是總譜、一個聲部的分譜，或不要；總譜最多一份。檔名有編號的照編號排，沒有的照總譜的順序，改了聲部名稱跟著重排。

使用範例：
    draft = ImportDraft.guessed([ScoreFile("/u/00-望春風-總譜.pdf", 15), ScoreFile("/u/01-望春風-高笙.pdf", 2)], "0312")
    draft.rename(draft.parts[0], "高音笙")
    draft.title = "望春風"
    if draft.ready: core.import_piece(draft.chosen())
"""
import os
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional, Sequence

from core.catalog_import import PieceImport, VoiceImport
from core.constants import CompressionProblem
from core.import_guess import Number, guess
from core.score_order import orchestra_of, placement
from core.voice_names import duplicate_rows


class FileKind(Enum):
    """一份檔是什麼"""
    SCORE = "score"
    PART = "part"
    SKIP = "skip"  # 不要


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
        voice: 聲部名稱；看不出來時為空字串
        number: 檔名開頭的編號；沒有時為 None
    """
    file: ScoreFile
    kind: FileKind
    voice: str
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
        """從檔名猜好的一首；打不開的檔先當成不要

        Args:
            files: 每一份 PDF
            folder: 它們所在的資料夾名稱
            skipped: 不是 PDF 而略過的有幾個
        """
        found = guess([os.path.basename(file.path) for file in files], folder)
        return cls(found.title, [
            DraftFile(
                file, FileKind.SKIP if file.defect else FileKind.SCORE if each.is_score else FileKind.PART, each.voice, each.number,
            )
            for file, each in zip(files, found.files)
        ], skipped)

    @property
    def files(self) -> List[DraftFile]:
        """全部的檔，依匯入後的先後：總譜、分譜、不要的"""
        orchestra = orchestra_of(file.voice for file in self._files if file.kind is FileKind.PART)

        def place(file: DraftFile):
            """排序鍵：有編號的照編號，在沒有編號的前面"""
            order = (0, *file.number, 0) if file.number else (1, *placement(file.voice, orchestra))
            return (FileKind.SCORE, FileKind.PART, FileKind.SKIP).index(file.kind), order
        return sorted(self._files, key=place)

    @property
    def score(self) -> Optional[DraftFile]:
        """總譜；沒有時為 None"""
        return next((file for file in self._files if file.kind is FileKind.SCORE), None)

    @property
    def parts(self) -> List[DraftFile]:
        """分譜，依樂器表的順序"""
        return [file for file in self.files if file.kind is FileKind.PART]

    @property
    def unnamed(self) -> int:
        """幾份分譜還沒有聲部名稱"""
        return sum(not file.voice for file in self.parts)

    @property
    def repeated(self) -> List[DraftFile]:
        """跟別份是同一個聲部的分譜"""
        parts = [file for file in self.parts if file.voice]
        return [parts[row] for row in duplicate_rows(file.voice for file in parts)]

    @property
    def ready(self) -> bool:
        """可以匯入：有曲名、有譜，每份分譜都有聲部名稱"""
        return bool(self.title.strip()) and bool(self.score or self.parts) and not self.unnamed

    def set_kind(self, file: DraftFile, kind: FileKind) -> None:
        """改成是總譜、分譜或不要；原本另有總譜時，那份改成不要"""
        old = self.score
        if kind is FileKind.SCORE and old is not None and old is not file:
            old.kind = FileKind.SKIP
        file.kind = kind

    def rename(self, file: DraftFile, voice: str) -> None:
        """改這份分譜是哪個聲部"""
        file.voice = voice.strip()

    def chosen(self) -> PieceImport:
        """照現在的樣子匯入要放什麼"""
        return PieceImport(
            self.title.strip(), self.composer.strip(), self.score.file.path if self.score else "",
            tuple(VoiceImport(file.voice, file.file.path) for file in self.parts),
        )
