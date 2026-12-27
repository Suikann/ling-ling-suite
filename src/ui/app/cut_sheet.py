# -*- coding: utf-8 -*-
"""
切譜右邊的每一頁：一份一張卡片，左邊是哪個聲部，右邊是它的頁

平常一頁只看頁首一條，看得到第一行五線譜與它上面的聲部名稱；也可以看整頁。點某頁就從那頁切開，已經切開的點了接回去；滑過一頁時
右上角可以丟掉它。鍵盤：上下鍵走一頁，空白鍵或 Enter 切開、接回，Delete 丟掉、拿回來，選單鍵或 F2 選這一份是哪個聲部。

只排位置、畫、送出人做了什麼；切法由 cut_page.py 改好再交回來（show_segments）。頁由 services/page_drawer.py 在另一個行程畫，
看得到的先畫。位置與大小都以螢幕像素計，跟看譜（score_view.py）一樣貼上去時一個像素對一個像素。

使用範例：
    sheet = CutSheet(drawer)
    sheet.toggled.connect(cut_or_join)                  # 第幾頁
    sheet.show_score(path, sizes)
    sheet.show_segments(segments, labels, current=0)
"""
from collections import OrderedDict
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Sequence, Tuple, Union

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QContextMenuEvent, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPen, QTransform
from PySide6.QtWidgets import QAbstractScrollArea, QFrame

from core.cutting import Segment
from core.locale import phrase, t, written
from core.score_page import HEAD_TALL
from services.page_drawer import Answer, DrawJob, HeadJob, Job, PageDrawer
from services.pdf_service import DrawnPart
from ui.app import look
from ui.app.icons import pixmap
from ui.app.parts import Words, beside

PageJob = Union[HeadJob, DrawJob]
# 畫好的最多留多少位元組：一百頁的頁首，螢幕縮放 200% 也放得下
_KEPT_BYTES = 250_000_000
# 畫好的那一頁淡到多少，看得出是丟掉的
_DROPPED = 0.18
# 名稱最多幾行
_NAME_LINES = 2


@dataclass(frozen=True)
class CardLabel:
    """一張卡片左邊寫什麼

    Attributes:
        badge: 方塊裡的序號；總譜是「總」，沒有聲部的是「–」
        name: 聲部名稱、「選聲部」或「不要」
        color: 名稱的顏色的用途（look.Colors 的欄位）
    """
    badge: Words
    name: Words
    color: str


class CutSheet(QAbstractScrollArea):
    """切譜的每一頁"""

    toggled = Signal(int)          # 切開或接回：第幾頁（從 0 起算）
    dropped = Signal(int)          # 丟掉或拿回來：第幾頁
    naming = Signal(int, QPoint)   # 選這一份是哪個聲部：它的第一頁，選單開在這裡面的哪裡
    walked = Signal(int)           # 走到第幾頁
    _answered = Signal(object, object)  # 畫譜的行程做好一件；在它的執行緒通知，經這裡回到主執行緒

    def __init__(self, drawer: PageDrawer):
        """
        Args:
            drawer: 畫譜的行程
        """
        super().__init__()
        self._drawer = drawer
        self._path, self._sizes = "", ()
        self._segments: Tuple[Segment, ...] = ()
        self._labels: Mapping[int, CardLabel] = {}
        self._current, self._is_whole = 0, False
        self._boxes: Dict[int, QRect] = {}   # 每一頁在整份的哪裡；螢幕像素
        self._cards: Dict[int, QRect] = {}   # 每一份的卡片：它的第一頁 → 在哪裡
        self._names: Dict[int, QRect] = {}   # 畫在畫面哪裡的名稱
        self._tall = 0
        self._images: "OrderedDict[PageJob, Optional[QImage]]" = OrderedDict()
        self._page, self._hover = 0, -1      # 走到第幾頁；滑鼠在第幾頁上，都不在時是 -1
        self._by_keyboard = False
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(written(phrase("cut.sheet")))
        self.viewport().setMouseTracking(True)
        self._answered.connect(self._take)

    # --- 內容 ---

    def show_score(self, path: str, sizes: Sequence[Tuple[float, float]]):
        """換成另一份

        Args:
            path: 要切的那一份在這台電腦的哪裡；空字串是不看了
            sizes: 每一頁的寬與高（點）
        """
        self._path, self._sizes, self._segments = path, tuple(sizes), ()
        self._images.clear()
        self._page, self._hover, self._by_keyboard = 0, -1, False
        self._lay_out()

    def show_segments(self, segments: Sequence[Segment], labels: Mapping[int, CardLabel], current: int, held: int = -1):
        """照切法重排

        Args:
            segments: 每一份
            labels: 每一份左邊寫什麼：它的第一頁 → 寫什麼
            current: 正在切的那一份的第一頁
            held: 這一頁留在畫面上原本的地方，人才找得到剛點的那頁；不必時是 -1
        """
        before = self._boxes[held].top() - self._offset() if held in self._boxes else None
        self._segments, self._labels, self._current = tuple(segments), labels, current
        self._lay_out()
        if before is not None:
            self.verticalScrollBar().setValue(self._boxes[held].top() - before)
        self._tell_page()

    def show_whole(self, is_whole: bool):
        """看整頁，或只看頁首；停在同一頁"""
        if is_whole != self._is_whole:
            self._is_whole = is_whole
            self._lay_out()
            self.go_to(self._page)

    def go_to(self, page: int):
        """走到這一頁，捲到看得到，上面留一點看得到前一份"""
        self._page = page
        if page in self._boxes:
            self.verticalScrollBar().setValue(self._boxes[page].top() - self._px(look.CUT_TOP + look.CUT_PAD))
        self._tell_page()

    @property
    def page(self) -> int:
        """走到第幾頁"""
        return self._page

    def page_box(self, page: int) -> QRectF:
        """一頁在畫面的哪裡（點），捲到看不到的在外面；測試與開選單用"""
        return self._on_screen(self._boxes[page])

    def name_box(self, start: int) -> QRectF:
        """一份的名稱在畫面的哪裡（點）；還沒畫出來時照沒有捲動的"""
        return self._on_screen(self._name_box(self._cards[start]))

    def trash_box(self, page: int) -> QRectF:
        """一頁的垃圾桶在畫面的哪裡（點）"""
        return self._on_screen(self._trash(self._boxes[page]))

    def name_lines(self, start: int) -> List[str]:
        """一份的名稱寫成哪幾行；放不下的最後一行有刪節號"""
        room = self._px(look.CUT_NAME - look.CUT_PAD - look.CUT_PAGE_GAP - look.CUT_BADGE - look.GAP - 1 - look.ICON)
        return self._lines(QFontMetrics(self._font(look.CUT_NAME_SIZE, QFont.DemiBold)), written(self._labels[start].name), room)

    def is_drawn(self) -> bool:
        """看得到的每一頁都畫好了，或畫不出來"""
        shown = QRect(0, self._offset(), self._wide(), self._high())
        seen = [page for page, box in self._boxes.items() if box.intersects(shown)]
        return bool(seen) and all(self._job(page) in self._images for page in seen)

    def _on_screen(self, box: QRect) -> QRectF:
        """整份的一塊（像素）在畫面的哪裡（點）"""
        ratio = self._ratio
        return QRectF(box.left() / ratio, (box.top() - self._offset()) / ratio, box.width() / ratio, box.height() / ratio)

    # --- 排位置，都以螢幕像素計 ---

    @property
    def _ratio(self) -> float:
        """螢幕縮放的倍數"""
        return self.viewport().devicePixelRatioF()

    def _px(self, points: float) -> int:
        """幾點是幾個像素"""
        return round(points * self._ratio)

    def _wide(self) -> int:
        """畫面多寬"""
        return round(self.viewport().width() * self._ratio)

    def _high(self) -> int:
        """畫面多高"""
        return round(self.viewport().height() * self._ratio)

    def _offset(self) -> int:
        """捲到哪裡"""
        return self.verticalScrollBar().value()

    def _lay_out(self):
        """重排每一張卡片與每一頁"""
        px, wide = self._px, self._wide()
        card = min(wide - 2 * px(look.CUT_EDGE), px(look.CUT_CARD))
        left, top = (wide - card) // 2, px(look.CUT_TOP)
        room, gap, pad = card - px(look.CUT_NAME) - px(look.CUT_PAD), px(look.CUT_PAGE_GAP), px(look.CUT_PAD)
        columns = max(2, (room + gap) // px(look.CUT_PAGE_WIDTH)) if self._is_whole else 1
        page_wide = max(1, (room - gap * (columns - 1)) // columns)
        page_tall = max(1, round(page_wide * (look.CUT_PAGE_TALL if self._is_whole else HEAD_TALL)))
        self._boxes, self._cards = {}, {}
        ends = [*(each.start for each in self._segments[1:]), len(self._sizes)]
        for segment, end in zip(self._segments, ends):
            for number, page in enumerate(range(segment.start, end)):
                down, across = divmod(number, columns)
                corner = QPoint(left + px(look.CUT_NAME) + across * (page_wide + gap), top + pad + down * (page_tall + gap))
                self._boxes[page] = QRect(corner.x(), corner.y(), page_wide, page_tall)
            tall = 2 * pad + (down + 1) * (page_tall + gap) - gap
            self._cards[segment.start] = QRect(left, top, card, max(tall, px(look.CUT_SHORTEST)))
            top += self._cards[segment.start].height() + px(look.CUT_BETWEEN)
        self._tall = top + px(look.CUT_TOP) if self._segments else 0
        bar = self.verticalScrollBar()
        bar.setRange(0, max(0, self._tall - self._high()))
        bar.setPageStep(self._high())
        bar.setSingleStep(px(look.CUT_SHORTEST) // 2)
        self._hover = self._hover if self._hover in self._boxes else -1
        self._ask()
        self.viewport().update()

    def _name_box(self, card: QRect) -> QRect:
        """名稱寫在卡片的哪裡（整份的位置）：貼著看得到的上緣，一份很長時捲到哪都看得到是誰"""
        px = self._px
        tall = px(look.CUT_BADGE) * _NAME_LINES + px(look.CUT_BADGE)
        top = max(card.top() + px(look.CUT_PAD), min(self._offset() + px(look.CUT_PAD), card.bottom() - px(look.CUT_PAD) - tall))
        return QRect(card.left() + px(look.CUT_PAD), top, px(look.CUT_NAME - look.CUT_PAD - look.CUT_PAGE_GAP), tall)

    def _trash(self, box: QRect) -> QRect:
        """一頁的垃圾桶在哪裡"""
        side, edge = self._px(look.CUT_TRASH), self._px(look.CUT_PAGE_GAP)
        return QRect(box.right() + 1 - edge - side, box.top() + edge, side, side)

    # --- 要畫哪些 ---

    def _job(self, page: int) -> PageJob:
        """這一頁現在要畫成什麼樣子"""
        box = self._boxes[page]
        if not self._is_whole:
            return HeadJob(self._path, page, box.width(), box.height())
        wide, tall = self._sizes[page]
        return DrawJob(self._path, page, min(box.width(), max(1, int(box.height() * wide / tall))))

    def _ask(self):
        """跟畫譜的行程要還沒有的：離看得到的地方越近越先，留得下多少就要多少；看不到這一塊時不要"""
        jobs: List[PageJob] = []
        if self._path and self._boxes and self.isVisible():
            middle = self._offset() + self._high() / 2
            near = sorted(self._boxes, key=lambda page: abs(self._boxes[page].center().y() - middle))
            box = self._boxes[near[0]]
            room = max(1, _KEPT_BYTES // (4 * box.width() * box.height()))
            jobs = [self._job(page) for page in near[:room]]
        self._drawer.want(self, [job for job in jobs if job not in self._images], self._hear)

    def _hear(self, job: Job, answer: Answer):
        """畫譜的行程做好一件（在它的執行緒呼叫）：先換成畫面用的格式"""
        image = None
        if isinstance(answer, DrawnPart):
            image = QImage(answer.pixels, answer.width, answer.height, 3 * answer.width, QImage.Format_RGB888)
            image = image.convertToFormat(QImage.Format_RGB32)  # 另外一份，不靠 answer 的記憶體
        self._answered.emit(job, image)

    def _take(self, job: PageJob, image: Optional[QImage]):
        """收下畫好的一頁；最久沒用到的先丟"""
        if job.path != self._path:
            return
        self._images[job] = image
        kept = sum(each.sizeInBytes() for each in self._images.values() if each)
        while kept > _KEPT_BYTES:
            _job, oldest = self._images.popitem(last=False)
            kept -= oldest.sizeInBytes() if oldest else 0
        if job.page in self._boxes and self._job(job.page) == job:
            self.viewport().update(self.page_box(job.page).toAlignedRect())

    def _picture(self, page: int) -> Tuple[bool, Optional[QImage]]:
        """這一頁有沒有結果，與它的圖；畫不出來時是 None"""
        job = self._job(page)
        if job in self._images:
            self._images.move_to_end(job)
        return job in self._images, self._images.get(job)

    # --- 畫 ---

    def paintEvent(self, _event):
        """看得到的每一張卡片與每一頁"""
        colors, painter = look.colors(), QPainter(self.viewport())
        painter.fillRect(self.viewport().rect(), QColor(colors.canvas))
        # 一個單位就是一個像素，原點也對到像素（同 score_view.py）
        real = painter.deviceTransform()
        corner = real.map(QPointF())
        start = QTransform.fromTranslate(round(corner.x()), round(corner.y()) - self._offset())
        painter.setTransform(start * real.inverted()[0])
        painter.setRenderHint(QPainter.Antialiasing)
        around = QRect(0, self._offset(), self._wide(), self._high()).adjusted(0, -self._px(look.CUT_TOP), 0, self._px(look.CUT_TOP))
        self._names = {}
        dropped = set(self._boxes) - {page for segment in self._segments for page in segment.pages}
        for segment in self._segments:
            card = self._cards[segment.start]
            if card.intersects(around):
                self._round(painter, card, look.CUT_RADIUS, colors.selected if segment.start == self._current else colors.base)
                self._paint_name(painter, segment, card)
        for page, box in self._boxes.items():
            if box.intersects(around):
                self._paint_page(painter, page, box, page in dropped)
        if self._hover > 0:
            self._paint_cut(painter, self._hover)

    def _round(self, painter: QPainter, box: QRect, radius: float, color: str):
        """一塊圓角的底"""
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(box, self._px(radius), self._px(radius))

    def _font(self, size: int, weight: QFont.Weight = QFont.Normal) -> QFont:
        """這裡一個單位是一個像素，字級要乘上去"""
        font = QFont(self.font())
        font.setPixelSize(self._px(size))
        font.setWeight(weight)
        return font

    def _paint_name(self, painter: QPainter, segment: Segment, card: QRect):
        """編號方塊、名稱與向下的箭頭、幾頁"""
        px, colors, label = self._px, look.colors(), self._labels[segment.start]
        area = self._names[segment.start] = self._name_box(card)
        ground = "on_selected" if segment.start == self._current and label.color == "text" else label.color
        badge = QRect(area.left(), area.top(), px(look.CUT_BADGE), px(look.CUT_BADGE))
        self._round(painter, badge, look.BADGE_RADIUS, colors.field)
        painter.setPen(QColor(colors.muted))
        painter.setFont(self._font(look.BADGE_SIZE, QFont.DemiBold))
        painter.drawText(badge, Qt.AlignCenter, written(label.badge))
        painter.setFont(self._font(look.CUT_NAME_SIZE, QFont.DemiBold))
        painter.setPen(QColor(getattr(colors, ground)))
        left, arrow = badge.right() + px(look.GAP + 1), px(look.ICON)
        words, line = self.name_lines(segment.start), painter.fontMetrics().height()
        first = QRect(left, badge.top(), area.right() - left - arrow, badge.height())
        for number, text in enumerate(words):
            painter.drawText(first.translated(0, number * line), Qt.AlignLeft | Qt.AlignVCenter, text)
        end = painter.fontMetrics().horizontalAdvance(words[-1])
        below = first.translated(0, (len(words) - 1) * line)
        drawn = pixmap("down", look.ICON, colors.muted, self._ratio)
        painter.drawPixmap(QRect(left + end + px(2), below.center().y() - arrow // 2 + px(1), arrow, arrow), drawn)
        painter.setPen(QColor(colors.muted))
        painter.setFont(self._font(look.CAPTION_SIZE))
        painter.drawText(
            QRect(left, below.bottom(), first.width() + arrow, painter.fontMetrics().height()), Qt.AlignLeft | Qt.AlignVCenter,
            t("cut.pages", count=len(segment.pages)),
        )

    @staticmethod
    def _lines(metrics: QFontMetrics, words: str, room: int) -> List[str]:
        """名稱分成幾行；放不下的最後一行截短，全文在樂器表與選單裡看得到"""
        lines: List[str] = []
        while words and len(lines) < _NAME_LINES - 1 and metrics.horizontalAdvance(words) > room:
            fits = next((end for end in range(len(words), 1, -1) if metrics.horizontalAdvance(words[:end]) <= room), 1)
            space = words.rfind(" ", 1, fits + 1)
            fits = space if words.isascii() and space > 0 else fits
            lines.append(words[:fits].rstrip())
            words = words[fits:].lstrip()
        return [*lines, metrics.elidedText(words, Qt.ElideRight, room)]

    def _paint_page(self, painter: QPainter, page: int, box: QRect, is_dropped: bool):
        """一頁：紙、畫好的、頁碼、一點寬的線；丟掉的變淡，走到的加外框，滑過的加垃圾桶"""
        px, colors, radius = self._px, look.colors(), self._px(look.CUT_PAGE_RADIUS)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(box), radius, radius)
        painter.save()
        painter.setClipPath(shape)
        painter.fillRect(box, QColor(colors.field if is_dropped else colors.paper))
        is_done, image = self._picture(page)
        if image is not None:
            painter.setOpacity(_DROPPED if is_dropped else 1)
            painter.drawImage(QPoint(box.left() + (box.width() - image.width()) // 2, box.top()), image)
            painter.setOpacity(1)
        if not is_dropped:
            painter.fillRect(box, QColor(colors.veil))
        ground, ink = QColor(colors.field if is_dropped else colors.paper), QColor(colors.muted if is_dropped else colors.ink)
        if is_done and image is None:
            painter.setPen(ink)
            painter.setFont(self._font(look.SMALL_SIZE))
            painter.drawText(box, Qt.AlignCenter | Qt.TextWordWrap, t("score.page_failed"))
        painter.setFont(self._font(look.BADGE_SIZE))
        metrics = painter.fontMetrics()  # 頁碼底下墊一塊紙，不跟印在那裡的字疊在一起
        number = QRect(0, 0, metrics.horizontalAdvance(str(page + 1)) + 2 * px(4), metrics.height())
        number.moveBottomRight(box.bottomRight() - QPoint(px(5), px(4)))
        painter.fillRect(number, ground)
        painter.setPen(ink)
        painter.drawText(number, Qt.AlignCenter, str(page + 1))
        painter.restore()
        is_here = page == self._page and self._by_keyboard and self.hasFocus()
        line = px(look.FOCUS_WIDTH) if is_here else px(1)
        painter.setPen(QPen(QColor(colors.accent_text if is_here else colors.line), line))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(box).adjusted(line / 2, line / 2, -line / 2, -line / 2), radius, radius)
        if page == self._hover:
            trash = self._trash(box)
            self._round(painter, trash, look.CUT_TAG_RADIUS, colors.toast)
            self._draw_icon(painter, "undo" if is_dropped else "trash", trash, colors.on_toast)

    def _draw_icon(self, painter: QPainter, name: str, box: QRect, color: str):
        """圖示畫在一塊的正中間"""
        side = self._px(look.ICON)
        place = QRect(0, 0, side, side)
        place.moveCenter(box.center())
        painter.drawPixmap(place, pixmap(name, look.ICON, color, self._ratio))

    def _paint_cut(self, painter: QPainter, page: int):
        """滑到的那頁前面一條剪線：虛線是要從這裡切開，實線是要接回去"""
        px, colors, box = self._px, look.colors(), self._boxes[page]
        is_cut = page in self._cards
        painter.setPen(QPen(QColor(colors.accent), px(2), Qt.SolidLine if is_cut else Qt.DashLine))
        if is_cut or not self._is_whole:
            line = self._cards[page] if is_cut else box
            y = line.top() - px(look.CUT_BETWEEN if is_cut else look.CUT_PAGE_GAP) / 2
            painter.drawLine(QPointF(line.left(), y), QPointF(line.right(), y))
            middle = QPointF(line.center().x(), y)
        else:
            x = box.left() - px(look.CUT_PAGE_GAP) / 2
            painter.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
            middle = QPointF(x, box.center().y())
        words, icon, gap = t("cut.join" if is_cut else "cut.split"), px(look.ICON), px(4)
        painter.setFont(self._font(look.SMALL_SIZE, QFont.DemiBold))
        across = painter.fontMetrics().horizontalAdvance(words)
        tag = QRect(0, 0, across + icon + gap + 2 * px(11), px(look.CUT_TAG))
        tag.moveCenter(middle.toPoint())
        self._round(painter, tag, look.CUT_TAG_RADIUS, colors.accent)
        place = QRect(tag.left() + px(11), tag.top(), icon, tag.height())
        self._draw_icon(painter, "join" if is_cut else "cut", place, colors.on_accent)
        painter.setPen(QColor(colors.on_accent))
        painter.drawText(tag.adjusted(px(11) + icon + gap, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, words)

    # --- 滑鼠 ---

    def _at(self, point: QPointF) -> QPoint:
        """畫面上的一點（點）在整份的哪裡（像素）"""
        return QPoint(int(point.x() * self._ratio), int(point.y() * self._ratio) + self._offset())

    def _page_at(self, place: QPoint) -> int:
        """整份的這一點在第幾頁上；都不在時是 -1"""
        return next((page for page, box in self._boxes.items() if box.contains(place)), -1)

    def _name_at(self, place: QPoint) -> int:
        """這一點在哪一份的名稱上（它的第一頁）；都不在時是 -1"""
        return next((start for start, box in self._names.items() if box.contains(place)), -1)

    def mouseMoveEvent(self, event):
        """滑到的那頁寫出切開或接回，與垃圾桶"""
        place = self._at(event.position())
        page = self._page_at(place)
        self.viewport().setCursor(Qt.PointingHandCursor if page >= 0 or self._name_at(place) >= 0 else Qt.ArrowCursor)
        if page != self._hover:
            self._hover = page
            self.viewport().update()

    def leaveEvent(self, event):
        """滑鼠離開了"""
        super().leaveEvent(event)
        self._hover = -1
        self.viewport().update()

    def mousePressEvent(self, event):
        """點頁是切開或接回，點垃圾桶是丟掉，點名稱是選聲部"""
        if event.button() != Qt.LeftButton:
            return
        place = self._at(event.position())
        page, start = self._page_at(place), self._name_at(place)
        self._by_keyboard = False
        if page >= 0:
            self._page = page
            (self.dropped if self._trash(self._boxes[page]).contains(place) else self.toggled).emit(page)
        elif start >= 0:
            self._name(start)

    def contextMenuEvent(self, event: QContextMenuEvent):
        """右鍵與選單鍵：選這一份是哪個聲部"""
        if event.reason() == QContextMenuEvent.Keyboard:
            self._name(self._start_of(self._page))
            return
        place = self._at(QPointF(self.viewport().mapFromGlobal(event.globalPos())))
        start = next((start for start, card in self._cards.items() if card.contains(place)), -1)
        if start >= 0:
            self._name(start)

    def _name(self, start: int):
        """選一份是哪個聲部，選單開在名稱底下"""
        card, view = self._cards[start], self._high()
        if card.bottom() < self._offset() or card.top() > self._offset() + view:
            self.go_to(start)
        box = self.name_box(start)
        self.naming.emit(start, QPoint(round(box.left()), round(box.top()) + 2 * look.CUT_BADGE))

    def _start_of(self, page: int) -> int:
        """這一頁在哪一份（它的第一頁）"""
        return max((start for start in self._cards if start <= page), default=0)

    # --- 鍵盤 ---

    def keyPressEvent(self, event):
        """上下鍵走一頁，空白鍵或 Enter 切開、接回，Delete 丟掉，F2 選聲部；其他的（翻頁）照捲動區本來的"""
        key = event.key()
        steps = {Qt.Key_Up: -1, Qt.Key_Left: -1, Qt.Key_Down: 1, Qt.Key_Right: 1}
        if not self._boxes:
            super().keyPressEvent(event)
        elif key in steps:
            self._walk(max(0, min(len(self._boxes) - 1, self._page + steps[key])))
        elif key in (Qt.Key_Home, Qt.Key_End):
            self._walk(0 if key == Qt.Key_Home else len(self._boxes) - 1)
        elif key in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Delete, Qt.Key_Backspace, Qt.Key_F2):
            if not event.isAutoRepeat():
                self._walk(self._page)
                if key == Qt.Key_F2:
                    self._name(self._start_of(self._page))
                else:
                    (self.dropped if key in (Qt.Key_Delete, Qt.Key_Backspace) else self.toggled).emit(self._page)
        else:
            super().keyPressEvent(event)

    def _walk(self, page: int):
        """用鍵盤走到這一頁，捲到整頁看得到"""
        self._page, self._by_keyboard, self._hover = page, True, -1
        box, edge = self._boxes[page], self._px(look.CUT_BETWEEN + look.CUT_PAD)
        bar, high = self.verticalScrollBar(), self._high()
        if box.top() - edge < bar.value():
            bar.setValue(box.top() - edge)
        elif box.bottom() + edge > bar.value() + high:
            bar.setValue(min(box.top() - edge, box.bottom() + edge - high))
        self._tell_page()
        self.viewport().update()

    def _tell_page(self):
        """給螢幕閱讀器：走到第幾頁、在哪一份"""
        label = self._labels.get(self._start_of(self._page))
        where = beside(str(self._page + 1), label.name) if label else ""
        self.setAccessibleDescription(str(written(where)))
        self.walked.emit(self._page)

    # --- 視窗 ---

    def scrollContentsBy(self, _across: int, _down: int):
        """捲動：重畫，看得到的先畫"""
        self._ask()
        self.viewport().update()

    def resizeEvent(self, event):
        """寬度變了重排，停在看得到的第一頁"""
        super().resizeEvent(event)
        first = next((page for page, box in self._boxes.items() if box.bottom() > self._offset()), -1)
        before = self._boxes[first].top() - self._offset() if first >= 0 else 0
        self._lay_out()
        if first > 0:
            self.verticalScrollBar().setValue(self._boxes[first].top() - before)

    def showEvent(self, event):
        """看得到了才畫"""
        super().showEvent(event)
        self._ask()

    def hideEvent(self, event):
        """看不到了，還沒畫的不必畫"""
        super().hideEvent(event)
        self._ask()

    def focusInEvent(self, event):
        """用鍵盤移到這裡時，看得出走到哪一頁"""
        super().focusInEvent(event)
        self._by_keyboard = event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason) or self._by_keyboard
        self.viewport().update()

    def focusOutEvent(self, event):
        """離開了，外框不畫"""
        super().focusOutEvent(event)
        self.viewport().update()

    def event(self, event) -> bool:
        """移到縮放不同的螢幕時重排"""
        handled = super().event(event)
        if event.type() == QEvent.DevicePixelRatioChange:
            self._lay_out()
        return handled

    def changeEvent(self, event):
        """換語言時重寫名稱；換外觀時重畫"""
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange:
            self.setAccessibleName(written(phrase("cut.sheet")))
        self.viewport().update()
