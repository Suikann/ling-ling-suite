# -*- coding: utf-8 -*-
"""
壓縮：檔案超過華夏收得下的大小時，看譜上方才有「太大，壓縮」；在背景壓，壓好了切換著比較前後，再決定用哪一份

壓縮時照樣看譜、去看別份、做別的事，回到那一份時接著看得到做到哪裡。那一份這段時間換過了、不在了就不壓了，不會蓋掉別的。
決定用壓縮的才改譜庫（CatalogCore.use_compressed），原本的在以前的譜。

使用範例：
    squeezing = Squeezing(core, window, pane, squeezer, work)
    squeezing.refresh()      # 譜庫改了
    squeezing.stop()         # 換譜庫、關視窗
"""
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Union

from PySide6.QtCore import QObject, Signal

from core.catalog_view import VoiceEntry
from core.constants import CompressionProblem, CompressionStatus
from core.disk_words import limit_text, size_text, why_not_stored
from core.locale import phrase
from core.voice_edits import NotThere
from services.catalog_core import CatalogCore
from services.compression_service import CompressionProgress, CompressionResult
from services.squeezer import Squeeze, Squeezer
from ui.app.compare_bar import CompareBar
from ui.app.parts import PushButton, Words, beside
from ui.app.score_pane import Mode, ScorePane, Tool
from ui.app.voice_rows import score_words

if TYPE_CHECKING:
    from ui.app.window import AppWindow

# 不是譜的問題，是寫不出來：說得出原因，再試一次可能就好了
_NOT_WRITTEN = (CompressionProblem.WRITE_FAILED,)


@dataclass
class _Job:
    """一份正在壓縮、排隊，或壓好了還沒決定的

    Attributes:
        name: 哪一首的哪一份；刪掉了也還說得出來
        source: 壓縮的是哪一份內容（MD5）
        squeeze: 在背後做的
        progress: 做到哪裡；還沒輪到時為 None
        result: 壓好了的；還沒好時為 None
        is_used: 按了「用壓縮的」，正在放進譜庫
    """
    name: Words
    source: str
    squeeze: Optional[Squeeze] = None
    progress: Optional[CompressionProgress] = None
    result: Optional[CompressionResult] = None
    is_used: bool = False


class Squeezing(QObject):
    """看譜那一欄的壓縮"""

    _heard = Signal(str, object, object)  # 哪一份、哪一次、做到哪裡或結果；在背後的執行緒通知，經它回到主執行緒

    def __init__(
        self, core: CatalogCore, window: "AppWindow", pane: ScorePane, squeezer: Squeezer,
        work: Callable[[Callable[[], Any], Callable[[Any], Any], Callable[[Exception], Any]], bool],
    ):
        """
        Args:
            core: 譜庫核心
            window: 主視窗；要跟人說的話經它的 say
            pane: 看譜那一欄
            squeezer: 在背後壓縮的
            work: 在背景做一件事（同 ScoreTools）
        """
        super().__init__(pane)
        self._core, self._window, self._pane, self._squeezer, self._work = core, window, pane, squeezer, work
        self._jobs: Dict[str, _Job] = {}  # 以分譜的編號，先開始的在前
        self._written: Optional[_Job] = None  # 那一條寫的是哪一份的
        self._bar = CompareBar(
            phrase("squeeze.see"), phrase("squeeze.no"), phrase("squeeze.yes"), self._turn, self._refuse, self._use, pane.seen,
            switch_moves=True,
        )
        self._mode = Mode(self._bar, self._bar.no_button, lambda: None, fit=lambda narrow, _width: self._bar.set_narrow(narrow))
        self._button = PushButton(phrase("squeeze.start"), self.start, "main")
        pane.add_tool(Tool(self._button, self._is_too_big, lambda _voice: True, waits_last=True), is_first=True)
        pane.showing.connect(self._show)
        self._heard.connect(self._take)

    def _is_too_big(self, voice: VoiceEntry) -> bool:
        """這一份超過華夏收得下的大小；還沒切的合併譜不送去華夏，切好之後每一份各自看"""
        return voice.has_score and not voice.is_combined and self._core.size_of(voice.md5) > self._squeezer.size_limit

    @property
    def _job(self) -> Optional[_Job]:
        """現在看的這一份的；沒有時為 None"""
        return self._jobs.get(self._pane.voice.part_id) if self._pane.voice is not None else None

    # --- 開始與結束 ---

    @property
    def is_waiting(self) -> bool:
        """這個寬度放不下「太大，壓縮」，收進「更多」了"""
        return self._pane.mode is not self._mode and self._is_too_big(self._pane.voice) and self._button.isHidden()

    def start(self):
        """按了「太大，壓縮」；正在旋轉的先存好，壓的才是轉好的"""
        if not self._pane.close_mode():
            return
        voice = self._pane.voice
        path = self._core.score_path(voice.md5)
        if not path or voice.part_id in self._jobs:
            return
        job = self._jobs[voice.part_id] = _Job(score_words(self._core.view, voice.part_id), voice.md5)
        job.squeeze = self._squeezer.start(path, partial(self._heard.emit, voice.part_id, job))
        self._show()

    def _refuse(self):
        """按了「不壓縮」：正在壓的停下來，壓好的不要了"""
        self._drop(self._pane.voice.part_id)

    def _drop(self, part_id: str):
        """這一份不壓了；正在看它時回到平常的樣子"""
        self._jobs.pop(part_id).squeeze.cancel()
        self._show()

    def refresh(self):
        """譜庫改了：換過了、不在了的不壓了，說一聲"""
        for part_id, job in list(self._jobs.items()):
            job.name = score_words(self._core.view, part_id) or job.name
            if not job.is_used and not self._core.is_current(part_id, job.source):
                self._drop(part_id)
                self._window.say(phrase("squeeze.changed", score=job.name))

    def stop(self):
        """不看這個譜庫了：都不壓了"""
        for job in self._jobs.values():
            job.squeeze.cancel()
        self._jobs.clear()

    # --- 做到哪裡 ---

    def _take(self, part_id: str, job: _Job, news: Union[CompressionProgress, CompressionResult]):
        """背後做到一個地方，或做完了"""
        if self._jobs.get(part_id) is not job:
            return  # 不要了之後才到的
        if isinstance(news, CompressionProgress):
            job.progress = news
        elif news.output_path is None or news.compressed_size >= news.original_size:
            self._drop(part_id)
            self._window.say(self._why_not(job, news))
            return
        else:
            job.result = news
            if job is not self._job or not self._pane.isVisible():
                self._window.say(phrase("squeeze.ready", score=job.name))
        if job is self._job:
            self._write(is_new=job.result is not None)
        elif self._pane.mode is self._mode and self._job.result is None:
            self._write(is_new=False)  # 看的這一份等的可能就是它

    def _why_not(self, job: _Job, result: CompressionResult) -> Words:
        """沒有壓成的原因"""
        if result.problem in _NOT_WRITTEN and result.detail:
            return phrase("squeeze.failed", score=job.name, error=result.detail)
        return phrase("squeeze.cannot", score=job.name)

    # --- 那一條 ---

    def _show(self, *_shown: Any):
        """看譜那一欄重寫好了，或這一份開始壓、不壓了"""
        job = self._job
        if job is not None:
            is_open = self._pane.mode is self._mode
            if not (is_open and job is self._written) and (is_open or self._pane.close_mode()):  # 正在旋轉的先收好
                self._written = job
                self._pane.enter(self._mode)
                self._write(is_new=job.result is not None)
        elif self._pane.mode is self._mode:
            self._pane.leave_mode()

    def _write(self, is_new: bool):
        """寫上做到哪裡，或壓好了多大

        Args:
            is_new: 剛壓好，或剛回到這一份：先看壓縮後的
        """
        job, result = self._job, self._job.result
        if result is None:
            self._bar.write(_progress_words(job.progress, self._is_queued(job)))
        else:
            sizes = phrase("squeeze.sizes", before=size_text(result.original_size), after=size_text(result.compressed_size))
            is_still = result.status is CompressionStatus.STILL_TOO_LARGE
            self._bar.write(beside(sizes, phrase("squeeze.still", limit=limit_text(self._squeezer.size_limit)) if is_still else ""))
        self._bar.set_ready(result is not None, is_busy=job.is_used)
        self._bar.offer_compare(result is not None, is_on=True if is_new else None)
        if is_new and not self._pane.is_old:
            self._pane.compare(result.output_path)

    def _is_queued(self, job: _Job) -> bool:
        """前面還有沒壓好的，輪到它才開始"""
        earlier = list(self._jobs.values())
        return any(each.result is None for each in earlier[:earlier.index(job)])

    def _turn(self, is_on: bool):
        """切換看壓縮後的（True）或現在的"""
        self._pane.compare(self._job.result.output_path if is_on else "")

    # --- 用壓縮的 ---

    def _use(self):
        """按了「用壓縮的」：在背景抄進譜庫，換掉現在那一份"""
        part_id, job = self._pane.voice.part_id, self._job

        def done(_result: Any):
            """換好了"""
            if self._jobs.get(part_id) is job:
                self._drop(part_id)
            self._window.say(phrase("squeeze.used", score=job.name), undoable=True)

        def failed(error: Exception):
            """沒換成，原本的不動；壓好的還在，可以再按一次"""
            job.is_used = False
            if isinstance(error, NotThere):
                self.refresh()
                return
            why = why_not_stored(error) if isinstance(error, OSError) else str(error)
            self._window.say(phrase("squeeze.failed", score=job.name, error=why))
            if job is self._job:
                self._write(is_new=False)
        job.is_used = True
        if not self._work(lambda: self._core.use_compressed(part_id, job.source, job.result.output_path), done, failed):
            job.is_used = False
            self._window.say(phrase("score.put.wait"))
        self._write(is_new=False)


def _progress_words(progress: Optional[CompressionProgress], is_queued: bool) -> Words:
    """做到哪裡：排隊、哪一級的第幾頁、檢查到第幾頁

    Args:
        progress: 做到哪裡；還沒開始時為 None
        is_queued: 前面還有沒壓好的
    """
    if progress is None:
        return phrase("squeeze.waiting" if is_queued else "squeeze.lossless")
    if progress.checking:
        doing: Words = phrase("squeeze.checking")
    else:
        doing = phrase("squeeze.lossless") if not progress.level.value else phrase("squeeze.level", dpi=progress.level.value)
    pages = phrase("squeeze.pages", page=progress.page, count=progress.page_count) if progress.page else ""
    return beside(doing, pages)
