# -*- coding: utf-8 -*-
"""
畫譜：在另一個行程打開 PDF、一頁一頁畫好，畫面不會頓

PyMuPDF 畫圖時不放開 Python 的全域鎖，在背景執行緒畫，主執行緒照樣停住：量過 600 dpi 的彩色掃描譜，畫一頁停 260 毫秒，
放大後停 700 毫秒。所以由另一個行程畫，做好的像素傳回來。它當掉時再開一個、重做一次，還是不行才算那一件做不成。

一個 PageDrawer 一個行程，要畫第一頁時才開。要畫什麼由各個畫面以 want 交出整份清單，最想看的排最前面；再交一次就換掉還沒畫的，
捲過去的、換掉的不會白畫。做好了在這裡的執行緒通知，畫面自己轉回主執行緒。

行程只讀，不留東西：關視窗時 close 直接結束它；泠靈當掉時它讀不到下一件事，畫完手上這一頁就自己結束。
打包版由 main.py 最前面的 multiprocessing.freeze_support 接手跑起來。

使用範例：
    drawer = PageDrawer()
    drawer.want(view, [OpenJob(path, skip_cover=True)], arrived)     # arrived(工作, Opened 或 PdfDefect)
    drawer.want(view, [DrawJob(path, 0, 1230)], arrived)             # arrived(工作, DrawnPart 或 PdfDefect)
    drawer.close()
"""
import atexit
import multiprocessing
import signal
import threading
from multiprocessing.connection import Connection, wait
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple, Union

from core.constants import CompressionProblem
from services.pdf_service import DefectivePdf, DrawnPart, OpenedPdf, PdfDefect


class OpenJob(NamedTuple):
    """打開一份譜，問出每一頁多大

    Attributes:
        path: PDF 檔案路徑
        skip_cover: 是總譜，要找出第一頁有樂譜的
    """
    path: str
    skip_cover: bool = False


class DrawJob(NamedTuple):
    """畫一頁，或其中一塊

    Attributes:
        path: PDF 檔案路徑
        page: 第幾頁（從 0 起算）
        wide: 整頁畫成幾個像素寬
        part: 只畫哪一塊：左、上、寬、高（像素）；整頁時為 None
    """
    path: str
    page: int
    wide: int
    part: Optional[Tuple[int, int, int, int]] = None


class Opened(NamedTuple):
    """打開了

    Attributes:
        sizes: 每一頁的寬與高（點）
        start: 從第幾頁看起（從 0 起算）；總譜略過封面，其他是 0
    """
    sizes: Tuple[Tuple[float, float], ...]
    start: int


Job = Union[OpenJob, DrawJob]
Answer = Union[Opened, DrawnPart, PdfDefect]
Listener = Callable[[Job, Answer], Any]


class PageDrawer:
    """在另一個行程畫譜；want 與 close 在主執行緒呼叫"""

    def __init__(self):
        """還不開行程，等到要畫的時候"""
        self._news = threading.Condition()  # 底下三項改了
        self._wanted: Dict[Any, Tuple[List[Job], Listener]] = {}
        self._doing: Optional[Tuple[Any, Job]] = None
        self._closed = False
        self._starting = threading.Lock()   # 開行程與關掉不同時做
        self._process, self._pipe = None, None
        self._thread: Optional[threading.Thread] = None

    def want(self, who: Any, jobs: Sequence[Job], listener: Listener) -> None:
        """現在要這些，最想看的排最前面；換掉這個畫面上次要的裡還沒做的

        Args:
            who: 哪個畫面要的；各個畫面的清單分開
            jobs: 要做的；空的就是都不要了
            listener: 每做好一件，以（工作, 結果）呼叫，在這裡的執行緒；做不成時結果是 PdfDefect
        """
        with self._news:
            if jobs:
                self._wanted[who] = ([job for job in jobs if (who, job) != self._doing], listener)
            else:
                self._wanted.pop(who, None)
            if self._thread is None and jobs and not self._closed:
                atexit.register(self.close)  # 沒有 close 就要結束時，行程也不會留著、不會又開一個
                self._thread = threading.Thread(target=self._work, daemon=True)
                self._thread.start()
            self._news.notify()

    def close(self) -> None:
        """不畫了：結束行程，回來之後不再通知；正在畫的不等它畫完"""
        with self._news:
            self._closed = True
            self._news.notify()
        with self._starting:
            if self._process is not None:
                self._process.terminate()
        if self._thread is not None:
            self._thread.join()
        self._clear_away()
        atexit.unregister(self.close)

    # --- 這裡的執行緒 ---

    def _work(self) -> None:
        """一件一件交給行程做"""
        while True:
            with self._news:
                self._news.wait_for(lambda: self._closed or self._next() is not None)
                if self._closed:
                    return
                who, job = self._doing = self._next()
                self._wanted[who][0].remove(job)
            try:
                answer = self._ask(job)
            except (EOFError, OSError):  # 行程當掉了：可能是記憶體不夠被系統結束的，再試一次
                answer = self._ask_again(job)
            with self._news:
                self._doing = None
                if self._closed:
                    return
                _jobs, listener = self._wanted.get(who, ((), None))
            if listener is not None:
                listener(job, answer)

    def _next(self) -> Optional[Tuple[Any, Job]]:
        """下一件要做的，與哪個畫面要的；沒有時為 None"""
        return next(((who, jobs[0]) for who, (jobs, _listener) in self._wanted.items() if jobs), None)

    def _ask(self, job: Job) -> Answer:
        """交給行程做，等它做好

        Raises:
            OSError: 行程開不起來或當掉了
            EOFError: 行程當掉了，或已經關了
        """
        self._start()
        self._pipe.send(job)
        # 也等行程本身：它還沒接過管子就結束時，Windows 上只等管子會等不到
        if self._pipe not in wait([self._pipe, self._process.sentinel]):
            raise EOFError
        return self._pipe.recv()

    def _ask_again(self, job: Job) -> Answer:
        """行程當掉之後再開一個，重做一次；還是不行就算做不成"""
        try:
            self._clear_away()
            return self._ask(job)
        except (EOFError, OSError) as e:
            self._clear_away()
            return PdfDefect(CompressionProblem.UNREADABLE, str(e))

    def _start(self) -> None:
        """行程還沒開時開一個

        Raises:
            OSError: 開不起來
            EOFError: 已經關了
        """
        with self._starting:
            if self._closed:
                raise EOFError
            if self._process is not None:
                return
            # spawn：每個平台都從頭跑起，不帶著主視窗的執行緒與檔案
            context = multiprocessing.get_context("spawn")
            self._pipe, theirs = context.Pipe()
            process = context.Process(target=_draw_pages, args=(theirs,), daemon=True)
            process.start()
            self._process = process
            theirs.close()  # 只剩行程那一頭拿著，它結束時這裡才讀得出來

    def _clear_away(self) -> None:
        """收掉結束了的行程；還沒結束的（例如管子斷了）直接結束它"""
        with self._starting:
            if self._process is not None:
                self._process.kill()
                self._process.join()
                self._process.close()
                self._pipe.close()
                self._process = self._pipe = None


# --- 畫譜的行程 ---


def _draw_pages(pipe: Connection) -> None:
    """畫譜的行程：收一件、做一件，直到主視窗那一頭關了

    Args:
        pipe: 收工作、交結果的地方
    """
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # 在終端機按 Ctrl+C 由主視窗決定怎麼結束
    desk = _Desk()
    while True:
        try:
            job = pipe.recv()
        except (EOFError, OSError):
            return
        answer = desk.do(job)
        try:
            pipe.send(answer)
        except OSError:
            return


class _Desk:
    """畫譜的行程手上打開著的那一份"""

    def __init__(self):
        """一開始沒有打開的"""
        self._path, self._score = "", None

    def do(self, job: Job) -> Answer:
        """做一件；做不成時交出原因"""
        try:
            if isinstance(job, OpenJob):
                score = self._open(job.path)
                return Opened(tuple(score.sizes()), score.first_music() if job.skip_cover else 0)
            score = self._score if self._path == job.path else self._open(job.path)
            return score.draw(job.page, job.wide, job.part)
        except DefectivePdf as e:
            return e.defect
        except OSError as e:
            return PdfDefect(CompressionProblem.UNREADABLE, e.strerror or str(e))
        except Exception as e:
            return PdfDefect(CompressionProblem.UNREADABLE, str(e))

    def _open(self, path: str) -> OpenedPdf:
        """換成另一份；前一份放掉，記憶體裡只留一份"""
        if self._score is not None:
            self._score.close()
            self._path, self._score = "", None
        self._score, self._path = OpenedPdf(path), path
        return self._score
