# -*- coding: utf-8 -*-
"""
看一份譜：每一頁由上往下排，放大縮小在右下角

給一個 PDF 就看得到，不管它是譜庫裡的哪一份；頁由 services/page_drawer.py 在另一個行程畫，這裡只排位置、貼上畫好的。

- 清楚：每一頁畫成剛好是螢幕像素的大小，位置也落在整數像素，貼上去時一個像素對一個像素。所以這裡的位置與大小都以螢幕像素計，
  不是 Qt 的點；螢幕縮放 125% 時一點是 1.25 個像素
- 換大小時先拿舊的圖撐著，停手才重畫。放得很大時一頁切成好幾塊，只畫看得到的
- 畫好的留著，換回看過的那一份馬上就有；換一份時維持同樣的比例

使用範例：
    view = ScoreView(phrase("score.view"), drawer)
    view.opened.connect(show_page_count)
    view.failed.connect(show_reason)              # PdfDefect；畫譜的行程有問題時是 Stopped
    view.show_score(path, skip_cover=True)
"""
import math
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, NamedTuple, Optional, Tuple, Union
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QNativeGestureEvent, QPainter, QPen, QShortcut, QTransform
from PySide6.QtWidgets import QAbstractScrollArea, QFrame, QLayout
from core.locale import phrase, t, written
from core.score_page import COVER_PAGES
from services.page_drawer import Answer, DrawJob, Job, MusicJob, Opened, OpenJob, PageDrawer
from services.pdf_service import DrawnPart
from ui.app import look
from ui.app.parts import PushButton, Words, panel, row

# 放大縮小的每一格；按鈕與鍵盤走格，滾輪與兩指開合是連續的
STEPS = (0.5, 0.67, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 4.0)
# 滾輪每一單位放大幾倍（一格是 120）；離 100% 這麼近就停在 100%
_WHEEL, _SNAP = 1.0015, 0.02
# 按著不放，每隔幾毫秒一格；停手幾毫秒才重畫
_REPEAT, _SETTLED = 160, 140
# 看得到的上下各多畫多少（點），捲過去時已經有了
_AHEAD = 200
# 一頁超過這麼多像素就切成邊長 _TILE 的塊，只畫看得到的
_WHOLE_PAGE, _TILE = 6_000_000, 1024
# 畫好的最多留多少位元組
_KEPT_BYTES = 200_000_000
# 視窗再窄，紙也有這麼寬（點）
_NARROWEST = 120
# 找總譜第一頁有樂譜的：前幾頁找過了才畫看得到的，封面多半只有一頁，不會先閃過；其他的邊畫邊找
_LOOK_FIRST = 2


class _Place(NamedTuple):
    """譜上的一點：第幾頁，離那一頁左上角多遠（占寬與高的比例）；換了大小還找得回來"""
    page: int
    across: float
    down: float


@dataclass
class _Known:
    """打開過的一份

    Attributes:
        sizes: 每一頁的寬與高（點）
        start: 當成總譜時從第幾頁看起（從 0 起算）；還沒找到，或前幾頁都沒有樂譜時是 0
        unsure: 還沒看過有沒有樂譜的頁；找到之後是空的
    """
    sizes: Tuple[Tuple[float, float], ...]
    start: int = 0
    unsure: List[int] = field(init=False)

    def __post_init__(self):
        """前幾頁都還沒看"""
        self.unsure = list(range(min(COVER_PAGES, len(self.sizes))))

    def learn(self, page: int, has_music: bool):
        """看過一頁了；由前往後一頁一頁看，第一頁有樂譜的就是"""
        if page in self.unsure:
            self.unsure.remove(page)
            if has_music:
                self.start, self.unsure = page, []


class _Hold(NamedTuple):
    """連續放大縮小時抓著的那一點：譜上的哪裡、畫面上的哪裡，與那時捲到哪裡"""
    place: _Place
    at: QPointF
    scrolled: Tuple[int, int]


class _Pictures:
    """畫好的頁，最久沒用到的先丟；畫不出來的也記著，才不會一直重試"""

    def __init__(self):
        """一開始是空的"""
        self._kept: "OrderedDict[DrawJob, Optional[QImage]]" = OrderedDict()
        self._bytes = 0

    def __contains__(self, job: DrawJob) -> bool:
        """這一塊有結果了"""
        return job in self._kept

    def get(self, job: DrawJob) -> Optional[QImage]:
        """這一塊的圖；還沒有或畫不出來時為 None"""
        if job in self._kept:
            self._kept.move_to_end(job)
        return self._kept.get(job)

    def keep(self, job: DrawJob, image: Optional[QImage]):
        """留著一塊

        Args:
            job: 哪一塊
            image: 畫好的；畫不出來時為 None
        """
        self._drop(job)
        self._kept[job] = image
        self._bytes += image.sizeInBytes() if image else 0
        while self._bytes > _KEPT_BYTES and len(self._kept) > 1:
            self._drop(next(iter(self._kept)))

    def forget_failures(self, path: str):
        """這一份畫不出來的再試一次"""
        for job in [job for job, image in self._kept.items() if job.path == path and image is None]:
            self._drop(job)

    def older(self, path: str, page: int, wide: int) -> List[DrawJob]:
        """同一頁畫過的別的大小，用來先撐著：最接近的整頁在前，最接近的一塊一塊的在後"""
        others = [job for job, image in self._kept.items() if job[:2] == (path, page) and job.wide != wide and image]
        found = []
        for in_parts in (False, True):
            same = [job for job in others if (job.part is not None) == in_parts]
            nearest = min((job.wide for job in same), key=lambda other: abs(other - wide), default=0)
            found += [job for job in same if job.wide == nearest]
        return found

    def _drop(self, job: DrawJob):
        """丟掉一塊；沒有時不做什麼"""
        image = self._kept.pop(job, None)
        self._bytes -= image.sizeInBytes() if image else 0


class ScoreView(QAbstractScrollArea):
    """看一份譜"""

    opened = Signal(int)            # 打開了，有幾頁
    failed = Signal(object)         # 打不開：PdfDefect，或畫譜的行程有問題（Stopped）
    _answered = Signal(object, object)  # 畫譜的行程做好一件；在它的執行緒通知，經這裡回到主執行緒

    def __init__(self, name: Words, drawer: PageDrawer):
        """
        Args:
            name: 這一塊叫什麼（給螢幕閱讀器）
            drawer: 畫譜的行程
        """
        super().__init__()
        self._name, self._drawer = name, drawer
        self._path, self._skip_cover = "", False  # 看的是哪個檔，是不是總譜；沒有時是空字串
        self._known: Dict[str, _Known] = {}
        self._pictures = _Pictures()
        self._pages: List[QRect] = []   # 每一頁在整份裡的位置（像素）
        self._ratio = 1.0               # 一點是幾個像素；排位置時記下，移到別的螢幕時才知道原本在哪裡
        self._zoom = self._raw = 1.0    # 比例；_raw 是還沒停到 100% 的，一次動一點點才離得開 100%
        self._hold: Optional[_Hold] = None
        self._untouched = True          # 打開之後還沒捲過
        self._drag: Optional[Tuple[QPointF, int, int]] = None
        self._scrolling = False         # 是程式在捲，不是人
        self.setFrameShape(QFrame.NoFrame)
        self.setFocusPolicy(Qt.TabFocus)  # 用鍵盤移得到，再用上下鍵捲；滑鼠點了不搶，同右下角的按鈕
        self.setAccessibleName(written(name))
        self.verticalScrollBar().setSingleStep(20)
        self.horizontalScrollBar().setSingleStep(20)
        self._buttons = self._zoom_buttons()
        self._settled = QTimer(self)
        self._settled.setSingleShot(True)
        self._settled.setInterval(_SETTLED)
        self._settled.timeout.connect(self._ask)
        self._answered.connect(self._take)
        for keys, action in (
            (("Ctrl+0",), self.reset_zoom), (("Ctrl+-",), lambda: self.step_zoom(-1)),
            (("Ctrl++", "Ctrl+="), lambda: self.step_zoom(1)),
        ):
            for key in keys:
                QShortcut(QKeySequence(key), self, action)

    # --- 看哪一份 ---

    def show_score(self, path: str, skip_cover: bool = False):
        """換成這一份，從頭看起；看過的馬上就有

        Args:
            path: PDF 檔案路徑
            skip_cover: 是總譜，從第一頁有樂譜的看起；封面往上捲得到
        """
        self._pictures.forget_failures(path)
        self._change(path, skip_cover)
        if self._opened:
            self.opened.emit(len(self._pages))

    def clear(self):
        """不看哪一份了；之後不再有 opened 與 failed"""
        self._change("", False)

    def _change(self, path: str, skip_cover: bool):
        """換成這一份，從頭看起

        Args:
            path: 哪個檔；沒有時為空字串
            skip_cover: 同 show_score
        """
        self._path, self._skip_cover = path, skip_cover
        self._untouched, self._drag, self._hold = True, None, None
        self._lay_out()
        self._to_start()
        self._ask()

    @property
    def _opened(self) -> Optional[_Known]:
        """現在這一份；還沒打開時為 None"""
        return self._known.get(self._path)

    def _take(self, job: Job, answer: Union[Answer, QImage]):
        """做好了一件：打開的排出每一頁，找到第一頁有樂譜的就到那裡，畫好的貼上"""
        if isinstance(job, DrawJob):
            self._pictures.keep(job, answer if isinstance(answer, QImage) else None)
            self.viewport().update()
        elif isinstance(job, MusicJob):
            self._known[job.path].learn(job.page, answer is True)
            if job.path == self._path:
                if self._untouched:
                    self._to_start()
                self._ask()
        elif isinstance(answer, Opened):
            self._known[job.path] = _Known(answer.sizes)
            if job.path == self._path:
                self._lay_out()
                self._ask()
                self.opened.emit(len(self._pages))
        elif job.path == self._path:
            self.failed.emit(answer)

    def _hear(self, job: Job, answer: Answer):
        """畫譜的行程做好一件（在它的執行緒呼叫）：先換成畫面用的格式，主執行緒只要貼上"""
        if isinstance(answer, DrawnPart):
            image = QImage(answer.pixels, answer.width, answer.height, 3 * answer.width, QImage.Format_RGB888)
            answer = image.convertToFormat(QImage.Format_RGB32)  # 另外一份，不靠 answer 的記憶體
        self._answered.emit(job, answer)

    # --- 要畫哪些 ---

    def _ask(self):
        """跟畫譜的行程要現在看得到、還沒有的；看不到這一塊時不要"""
        jobs: List[Job] = []
        if self._path and self.isVisible():
            if self._opened:
                looking = [MusicJob(self._path, page) for page in self._unsure()]
                jobs = [job for job in looking if job.page < _LOOK_FIRST]
                jobs += [*self._lacking(_AHEAD), *(job for job in looking if job.page >= _LOOK_FIRST)]
            else:
                jobs = [OpenJob(self._path)]
        self._drawer.want(self, jobs, self._hear)

    def _unsure(self) -> List[int]:
        """總譜還要看哪幾頁才知道從哪裡看起；人已經捲過就不必找了"""
        return self._opened.unsure if self._opened and self._skip_cover and self._untouched else []

    def is_drawn(self) -> bool:
        """停在該停的地方，看得到的每一頁都照現在的大小畫好了（或畫不出來），不是還空著、或拿舊的圖撐著"""
        ready = bool(self._pages) and not self._unsure() and not self._settled.isActive()
        return ready and not self._lacking(ahead=0)

    def _lacking(self, ahead: int) -> List[DrawJob]:
        """看得到的與上下各多少裡還沒畫的，看得到的排前面

        Args:
            ahead: 上下各多看多少（點）
        """
        shown = QRect(self._offset(), self._size())
        around = shown.adjusted(0, -round(ahead * self._ratio), 0, round(ahead * self._ratio))
        near = [
            (not spot.intersects(shown), job) for number, page in enumerate(self._pages) if page.intersects(around)
            for job, spot in self._parts(number, page) if spot.intersects(around)
        ]
        return [job for _later, job in sorted(near, key=lambda each: each[0]) if job not in self._pictures]

    def _parts(self, number: int, page: QRect) -> Iterator[Tuple[DrawJob, QRect]]:
        """一頁分成哪幾塊畫，各在整份的哪裡；不大的整頁一塊

        Args:
            number: 第幾頁（從 0 起算）
            page: 那一頁在整份的哪裡
        """
        if page.width() * page.height() <= _WHOLE_PAGE:
            yield DrawJob(self._path, number, page.width()), page
            return
        for top in range(0, page.height(), _TILE):
            for left in range(0, page.width(), _TILE):
                part = (left, top, min(_TILE, page.width() - left), min(_TILE, page.height() - top))
                yield DrawJob(self._path, number, page.width(), part), QRect(*part).translated(page.topLeft())

    # --- 排位置，都以螢幕像素計 ---

    def _size(self) -> QSize:
        """看得到的範圍多大"""
        return QSize(math.ceil(self.viewport().width() * self._ratio), math.ceil(self.viewport().height() * self._ratio))

    def _offset(self) -> QPoint:
        """捲到整份的哪裡"""
        return QPoint(
            round(self.horizontalScrollBar().value() * self._ratio), round(self.verticalScrollBar().value() * self._ratio),
        )

    def _lay_out(self):
        """照現在的大小與比例排出每一頁，算出可以捲多遠"""
        ratio = self._ratio = self.viewport().devicePixelRatioF()
        opened = self._opened
        # 不管現在有沒有捲軸都先扣掉它，捲軸出現時紙才不會變窄、又讓捲軸消失
        room = self.width() - self.verticalScrollBar().sizeHint().width() - 2 * look.PAPER_MARGIN
        wide = round(max(_NARROWEST, min(room, look.PAPER_WIDTH)) * self._zoom * ratio)
        margin, gap = round(look.PAPER_MARGIN * ratio), round(look.PAPER_GAP * ratio)
        left, top = max(margin, (self._size().width() - wide) // 2), margin
        self._pages = []
        for width, height in opened.sizes if opened else ():
            self._pages.append(QRect(left, top, wide, max(1, math.ceil(wide * height / width - 0.001))))
            top = self._pages[-1].bottom() + 1 + gap
        # 還沒打開時也有寬度：放大著換下一份，左右還是看著同一個地方
        whole = QSize(wide + 2 * margin, top - gap + margin if self._pages else 0)
        across, down = self.horizontalScrollBar(), self.verticalScrollBar()
        before, self._scrolling = self._scrolling, True  # 捲軸出現時會再排一次，裡面那次做完還沒算完
        across.setRange(0, max(0, math.ceil(whole.width() / ratio) - self.viewport().width()))
        down.setRange(0, max(0, math.ceil(whole.height() / ratio) - self.viewport().height()))
        across.setPageStep(self.viewport().width())
        down.setPageStep(self.viewport().height())
        self._scrolling = before
        self.viewport().update()

    def _to_start(self):
        """捲到打開時該停的高度：總譜是第一頁有樂譜的，其他是最上面"""
        start = self._opened.start if self._opened and self._skip_cover else 0
        top = self._pages[start].top() - self._pages[0].top() if self._pages else 0
        self._scroll_to(self.horizontalScrollBar().value(), math.floor(top / self._ratio))

    def _place_at(self, at: QPointF) -> Optional[_Place]:
        """看得到的範圍裡這一點是譜的哪裡；沒有譜時為 None"""
        point = QPointF(self._offset()) + at * self._ratio
        if not self._pages:
            return None
        number = min(
            range(len(self._pages)),
            key=lambda n: max(self._pages[n].top() - point.y(), point.y() - self._pages[n].bottom(), 0),
        )
        page = self._pages[number]
        return _Place(number, (point.x() - page.left()) / page.width(), (point.y() - page.top()) / page.height())

    def _bring(self, place: Optional[_Place], at: QPointF):
        """捲到譜的這一點在畫面的 at"""
        if place is not None:
            page, ratio = self._pages[place.page], self._ratio
            self._scroll_to(
                round((page.left() + place.across * page.width()) / ratio - at.x()),
                round((page.top() + place.down * page.height()) / ratio - at.y()),
            )

    def _scroll_to(self, across: int, down: int):
        """程式捲到這裡，不算人捲的"""
        before, self._scrolling = self._scrolling, True
        self.horizontalScrollBar().setValue(across)
        self.verticalScrollBar().setValue(down)
        self._scrolling = before

    def scrollContentsBy(self, _across: int, _down: int):
        """捲動了：整塊重貼（縮放 125% 時一點不是整數像素，搬移畫面會糊），再要新露出來的"""
        if not self._scrolling:
            self._untouched = False
        self.viewport().update()
        if not self._settled.isActive():
            self._ask()

    # --- 放大縮小 ---

    def zoom(self) -> float:
        """現在的比例；1 是 100%"""
        return self._zoom

    def reset_zoom(self):
        """回到 100%"""
        self._zoom_to(1.0)

    def step_zoom(self, by: int):
        """放大（1）或縮小（-1）一格"""
        if by > 0:
            self._zoom_to(next((step for step in STEPS if step > self._zoom + 0.01), STEPS[-1]))
        else:
            self._zoom_to(next((step for step in reversed(STEPS) if step < self._zoom - 0.01), STEPS[0]))

    def _zoom_to(self, zoom: float, at: Optional[QPointF] = None):
        """換成這個比例

        Args:
            zoom: 比例；超出範圍時停在最大或最小，很接近 100% 時停在 100%
            at: 畫面上哪一點底下的譜留在原處；省略時是正中間
        """
        self._raw = max(STEPS[0], min(STEPS[-1], zoom))
        zoom = 1.0 if abs(self._raw - 1) < _SNAP else self._raw
        if zoom == self._zoom:
            return
        at = at or QPointF(self.viewport().width() / 2, self.height() / 2)  # 連下面的捲軸一起算，它出現時正中間才不會移
        scrolled = (self.horizontalScrollBar().value(), self.verticalScrollBar().value())
        kept = self._hold and self._hold.at == at and self._hold.scrolled == scrolled
        place = self._hold.place if kept else self._place_at(at)  # 連續放大時抓著同一點，不會一次偏一點
        self._zoom = zoom
        self._percent.set_words(f"{zoom:.0%}")
        self._lay_out()
        self._bring(place, at)
        if place is not None:
            self._untouched = False
            self._hold = _Hold(place, at, (self.horizontalScrollBar().value(), self.verticalScrollBar().value()))
        self._settled.start()

    def _zoom_buttons(self) -> QFrame:
        """右下角的減號、比例、加號；比例的寬固定，數字變長兩邊的按鈕也不動，才能連續按"""
        smaller = PushButton("", lambda: self.step_zoom(-1), "zoom", "minus", phrase("score.zoom_out"))
        self._percent = PushButton("100%", self.reset_zoom, "zoom", tip=phrase("score.zoom_reset"))
        larger = PushButton("", lambda: self.step_zoom(1), "zoom", "plus", phrase("score.zoom_in"))
        for button in (smaller, larger):
            button.setFixedWidth(look.ZOOM_WIDTH)
            button.setAutoRepeat(True)
            button.setAutoRepeatInterval(_REPEAT)
        self._percent.setFixedWidth(look.ZOOM_VALUE_WIDTH)
        for button in (smaller, self._percent, larger):
            button.setFocusPolicy(Qt.TabFocus)  # 滑鼠點了不搶，樂器表的上下鍵照樣能用
        line = row(smaller, self._percent, larger)
        line.setSpacing(look.ZOOM_GAP)
        line.setContentsMargins(*(look.ZOOM_PAD,) * 4)
        line.setSizeConstraint(QLayout.SetFixedSize)
        frame = panel("zoom", line)
        frame.setParent(self)
        return frame

    # --- 滑鼠、觸控板 ---

    def wheelEvent(self, event):
        """Ctrl 加滾輪放大縮小，滑鼠底下那一點留在原處；其他照捲"""
        if event.modifiers() & Qt.ControlModifier:
            turned = event.angleDelta().y() or 3 * event.pixelDelta().y()
            self._zoom_to(self._raw * _WHEEL ** turned, event.position())
            event.accept()
        else:
            super().wheelEvent(event)

    def viewportEvent(self, event) -> bool:
        """觸控板兩指開合"""
        if isinstance(event, QNativeGestureEvent) and event.gestureType() == Qt.ZoomNativeGesture:
            self._zoom_to(self._raw * (1 + event.value()), event.position())
            return True
        return super().viewportEvent(event)

    def mousePressEvent(self, event):
        """按住就抓著譜"""
        if event.button() == Qt.LeftButton and self._pages:
            self._drag = event.position(), self.horizontalScrollBar().value(), self.verticalScrollBar().value()
            self.viewport().setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        """拖著走"""
        if self._drag is not None:
            start, across, down = self._drag
            gone = event.position() - start
            self.horizontalScrollBar().setValue(across - round(gone.x()))
            self.verticalScrollBar().setValue(down - round(gone.y()))

    def mouseReleaseEvent(self, event):
        """放開"""
        if event.button() == Qt.LeftButton:
            self._drag = None
            self.viewport().unsetCursor()

    # --- 大小、外觀與語言改了 ---

    def resizeEvent(self, event):
        """譜的大小跟著變，還是看著原本的地方；沒捲過的停在開頭"""
        super().resizeEvent(event)
        place = self._place_at(QPointF(event.oldSize().width() / 2, 0))
        self._lay_out()
        self._bring(place, QPointF(event.size().width() / 2, 0))
        if self._untouched:
            self._to_start()
        corner = QPoint(self.width() - look.PAD, self.height() - look.PAD)
        self._buttons.move(corner - QPoint(self._buttons.sizeHint().width(), self._buttons.sizeHint().height()))
        self._settled.start()

    def showEvent(self, event):
        """看得到了才畫"""
        super().showEvent(event)
        self._ask()

    def hideEvent(self, event):
        """看不到了，還沒畫的不必畫"""
        super().hideEvent(event)
        self._ask()

    def event(self, event) -> bool:
        """鍵盤外框出現與消失時重畫；移到縮放不同的螢幕時重排"""
        handled = super().event(event)
        if event.type() == QEvent.DynamicPropertyChange:
            self.viewport().update()
        elif event.type() == QEvent.DevicePixelRatioChange:
            place = self._place_at(QPointF())
            self._lay_out()
            self._bring(place, QPointF())
            self._settled.start()
        return handled

    def changeEvent(self, event):
        """換語言時重寫名稱；換外觀時重畫"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange:
            self.setAccessibleName(written(self._name))
        self.viewport().update()

    # --- 畫 ---

    def paintEvent(self, _event):
        """貼上看得到的每一頁"""
        painter = QPainter(self.viewport())
        painter.fillRect(self.viewport().rect(), QColor(look.colors().canvas))
        painter.save()
        # 改成一個單位就是一個像素，原點也對到像素：這一塊的左上角在縮放 125% 的螢幕上可能落在兩個像素中間
        real = painter.deviceTransform()
        corner = real.map(QPointF())
        painter.setTransform(QTransform.fromTranslate(round(corner.x()), round(corner.y())) * real.inverted()[0])
        shown, spread = QRect(QPoint(), self._size()), round((look.SHADOW_SPREAD + look.SHADOW_DROP) * self._ratio)
        for number, page in enumerate(self._pages):
            place = page.translated(-self._offset())
            if place.adjusted(-spread, -spread, spread, spread).intersects(shown):
                self._paint_page(painter, number, page, shown.translated(self._offset()))
        painter.restore()
        if self.property("tabbed"):
            inside, pen = look.FOCUS_WIDTH / 2, QPen(QColor(look.colors().accent_text), look.FOCUS_WIDTH)
            pen.setJoinStyle(Qt.MiterJoin)
            painter.setPen(pen)
            painter.drawRect(QRectF(self.viewport().rect()).adjusted(inside, inside, -inside, -inside))

    def _paint_page(self, painter: QPainter, number: int, page: QRect, shown: QRect):
        """影子、紙、畫好的每一塊；還沒畫好的先拿別的大小的撐著

        Args:
            painter: 一個單位是一個像素
            number: 第幾頁（從 0 起算）
            page: 那一頁在整份的哪裡
            shown: 整份的哪裡看得到
        """
        colors, ratio, offset = look.colors(), self._ratio, self._offset()
        place = page.translated(-offset)
        painter.setPen(Qt.NoPen)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(colors.shadow))
        for step in range(look.SHADOW_SPREAD, 0, -2):
            spread, drop = step * ratio, look.SHADOW_DROP * ratio
            painter.drawRoundedRect(QRectF(place).adjusted(-spread, drop - spread, spread, drop + spread), spread, spread)
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.fillRect(place, QColor(colors.paper))
        parts = [(job, spot) for job, spot in self._parts(number, page) if spot.intersects(shown)]
        if any(job not in self._pictures for job, _spot in parts):
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            for job in self._pictures.older(self._path, number, page.width()):
                self._stretch(painter, job, place)
        for job, spot in parts:
            image = self._pictures.get(job)
            if image is not None:
                painter.drawImage(spot.topLeft() - offset, image)
            elif job in self._pictures:
                painter.setPen(QColor(colors.ink))
                painter.setFont(self._paper_font())
                painter.drawText(spot.translated(-offset), Qt.AlignCenter | Qt.TextWordWrap, t("score.page_failed"))
        painter.fillRect(place, QColor(colors.veil))

    def _stretch(self, painter: QPainter, job: DrawJob, place: QRect):
        """把別的大小的一塊拉成現在的大小

        Args:
            painter: 一個單位是一個像素
            job: 畫過的那一塊
            place: 那一頁現在在畫面的哪裡
        """
        image, scale = self._pictures.get(job), place.width() / job.wide
        left, top = job.part[:2] if job.part else (0, 0)
        painter.drawImage(
            QRectF(place.left() + left * scale, place.top() + top * scale, image.width() * scale, image.height() * scale), image,
        )

    def _paper_font(self):
        """寫在紙上的字；這裡一個單位是一個像素，字級要乘上去"""
        font = self.font()
        font.setPixelSize(round(look.SMALL_SIZE * self._ratio))
        return font
