# -*- coding: utf-8 -*-
"""
一份譜的每一頁排在一起，每頁下面是左轉、頁碼與右轉，按了馬上看到

只排、只畫、說人按了哪裡；轉幾度由外面給（show_score 的 angles），所以復原時也是同一條路。頁由 services/page_drawer.py 在另一個
行程照原本的方向畫，轉是這裡轉的：按下去不必等它重畫。

每一格的高度照直的與橫的兩種方向裡比較高的留，轉了之後按鈕不會跑掉，連按兩下才不會按到別頁。

使用範例：
    sheet = TurnSheet(drawer, pane.seen)
    sheet.turned.connect(press)                      # （哪幾頁，順時針幾度）
    sheet.show_score(("t3", md5), path, {0: 270})
"""
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple, Union

from PySide6.QtCore import QEvent, QRect, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import QFrame, QGridLayout, QScrollArea, QWidget

from core.locale import phrase, t
from core.score_turns import TURN_LEFT, TURN_RIGHT
from services.page_drawer import Answer, DrawJob, Job, Opened, OpenJob, PageDrawer
from ui.app import look
from ui.app.drawn_pages import Pictures, in_pixels, on_screen
from ui.app.parts import PushButton, Text, column, row
from ui.app.seen import Seen

# 看得到的上下各多畫多少（點），捲過去時已經有了
_AHEAD = 300
# 右邊剩不到這麼多時，分給頁與頁之間
_NEARLY_FULL = 40
# 畫好的最多留多少位元組
_KEPT_BYTES = 60_000_000


class _Paper(QWidget):
    """一頁，照轉好的方向畫"""

    def __init__(self, size: Tuple[float, float], tall: int):
        """
        Args:
            size: 沒有轉的寬與高（點）
            tall: 這一格留多高
        """
        super().__init__()
        self._size, self._angle = size, 0
        self._image: Optional[QImage] = None  # 沒有轉的；還沒畫好時是 None
        self._turned: Optional[QPixmap] = None  # 轉好、縮成剛好的
        self.is_failed = False
        self.setFixedSize(look.TURN_WIDTH, tall)

    def turn_to(self, angle: int):
        """換一個方向，順時針幾度"""
        if angle != self._angle:
            self._angle, self._turned = angle, None
            self.update()

    def show_picture(self, image: Optional[QImage], is_failed: bool):
        """換上畫好的

        Args:
            image: 沒有轉的那一頁；還沒畫好時為 None
            is_failed: 畫不出來
        """
        if image is not self._image or is_failed != self.is_failed:
            self._image, self.is_failed, self._turned = image, is_failed, None
            self.update()

    def _shown(self) -> Tuple[int, int]:
        """轉好之後的寬與高（像素）：放得進這一格的最大"""
        ratio = self.devicePixelRatioF()
        wide, tall = self._size[::-1] if self._angle % 180 else self._size
        zoom = min(self.width() * ratio / wide, self.height() * ratio / tall)
        return max(1, round(wide * zoom)), max(1, round(tall * zoom))

    def wanted_width(self) -> int:
        """沒有轉的那一頁要畫成幾個像素寬，轉過來才剛好"""
        return self._shown()[1 if self._angle % 180 else 0]

    def paintEvent(self, event):
        """白紙與上面的譜；一個像素對一個像素"""
        painter, ratio, (wide, tall) = QPainter(self), self.devicePixelRatioF(), self._shown()
        in_pixels(painter)
        spot = QRect(round(self.width() * ratio - wide) // 2, round(self.height() * ratio - tall) // 2, wide, tall)
        painter.fillRect(spot, QColor(look.colors().paper))
        if self._image is not None:
            if self._turned is None or (self._turned.width(), self._turned.height()) != (wide, tall):
                image = self._image.transformed(QTransform().rotate(self._angle))
                if (image.width(), image.height()) != (wide, tall):
                    image = image.scaled(wide, tall, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                self._turned = QPixmap.fromImage(image)
            painter.drawPixmap(spot.topLeft(), self._turned)
        elif self.is_failed:
            painter.setPen(QColor(look.colors().ink))
            font = self.font()
            font.setPixelSize(round(look.CAPTION_SIZE * ratio))
            painter.setFont(font)
            painter.drawText(spot, Qt.AlignCenter | Qt.TextWordWrap, t("score.page_failed"))


class _Cell(QWidget):
    """一頁：紙，下面左轉、頁碼、右轉"""

    def __init__(self, number: int, size: Tuple[float, float], tall: int, turned: Callable[[int], Any], seen: Callable[[], Seen]):
        """
        Args:
            number: 第幾頁（從 1 起算）
            size: 沒有轉的寬與高（點）
            tall: 紙的那一格多高
            turned: 按了轉，傳順時針幾度
            seen: 記下人看到的是哪一份
        """
        super().__init__()
        self.paper = _Paper(size, tall)
        left = PushButton(
            phrase("turn.left"), lambda: turned(TURN_LEFT), icon_name="turn_left", spoken=phrase("turn.page.left", page=number),
        )
        right = PushButton(
            phrase("turn.right"), lambda: turned(TURN_RIGHT), icon_name="turn_right", spoken=phrase("turn.page.right", page=number),
        )
        for button in (left, right):
            button.watch(seen)
        whole = column(look.GAP)
        whole.addWidget(self.paper)
        whole.addLayout(row(left, None, Text(str(number)), None, right))
        self.setLayout(whole)
        self.setFixedWidth(look.TURN_WIDTH)


class TurnSheet(QScrollArea):
    """排好的每一頁"""

    turned = Signal(object, int)  # 人按了轉：哪幾頁（從 0 起算）、順時針幾度
    opened = Signal(int)          # 打開了，有幾頁
    failed = Signal()             # 打不開
    _answered = Signal(object, object)  # 畫譜的行程做好一件；在它的執行緒通知，經這裡回到主執行緒

    def __init__(self, drawer: PageDrawer, seen: Callable[[], Seen]):
        """
        Args:
            drawer: 畫譜的行程
            seen: 記下人看到的是哪一份；按著時換成別份了，放開就不算
        """
        super().__init__()
        self._drawer, self._seen = drawer, seen
        self._key: Any = None
        self._path, self._angles, self._columns = "", {}, 0
        self._cells: List[_Cell] = []
        self._sizes: Dict[str, Tuple[Tuple[float, float], ...]] = {}
        self._pictures = Pictures(_KEPT_BYTES)
        self.setFrameShape(QFrame.NoFrame)
        self.setProperty("ground", "canvas")
        self.setWidgetResizable(True)
        self.setFocusPolicy(Qt.NoFocus)  # 用鍵盤移到裡面的按鈕時自己會捲過去
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._answered.connect(self._take)
        self.verticalScrollBar().valueChanged.connect(self._ask)

    @property
    def pages(self) -> range:
        """有哪幾頁（從 0 起算）；還沒打開時是空的"""
        return range(len(self._cells))

    def show_score(self, key: Any, path: str, angles: Mapping[int, int]):
        """換成這一份，或同一份換了方向；同一份時捲到哪裡、焦點在哪裡都不動

        Args:
            key: 是哪一份；一樣的就是同一份
            path: 沒有轉的在這台電腦的哪裡
            angles: 每一頁順時針轉了幾度；沒轉的不列
        """
        self._angles = dict(angles)
        if key != self._key:
            self._key, self._path = key, path
            self._pictures.forget_failures(path)
            self._build()
        for number, cell in enumerate(self._cells):
            cell.paper.turn_to(self._angles.get(number, 0))
        self._ask()

    def clear(self):
        """不看哪一份了"""
        self._key, self._path = None, ""
        self._build()
        self._drawer.want(self, (), self._hear)

    def is_drawn(self) -> bool:
        """看得到的每一頁都照現在的方向與大小畫好了"""
        return bool(self._cells) and not self._lacking(0)

    # --- 排 ---

    def _build(self):
        """重新排每一頁；還不知道有幾頁時是空的"""
        sizes = self._sizes.get(self._path, ())
        tallest = max((max(wide / tall, tall / wide) for wide, tall in sizes), default=1.0)
        tall = round(look.TURN_WIDTH * min(tallest, look.TURN_TALL))
        self._cells = [
            _Cell(number + 1, size, tall, lambda angle, page=number: self.turned.emit([page], angle), self._seen)
            for number, size in enumerate(sizes)
        ]
        self._columns = 0
        body, grid = QFrame(), QGridLayout()
        body.setProperty("ground", "canvas")
        bar = self.verticalScrollBar().sizeHint().width()
        grid.setContentsMargins(look.PAD, look.PAD, max(look.PAD - bar, 0), look.PAD)
        grid.setSpacing(look.TURN_GAP)
        body.setLayout(grid)
        gone = self.takeWidget()
        if gone is not None:  # 可能正在它裡面的按鈕按下去的那一刻，不能當場刪掉
            gone.hide()
            gone.deleteLater()
        self.setWidget(body)
        self._arrange()
        if self._cells:
            self.opened.emit(len(self._cells))

    def _arrange(self):
        """照現在的寬度一排放幾頁；捲軸佔的是右邊的空白，出現時不會重排。右邊只差一點點就放滿的，分給頁與頁之間，右緣才對得齊"""
        if not self._cells:
            return
        bar = self.verticalScrollBar().sizeHint().width()
        room = self.width() - look.PAD - max(look.PAD, bar)
        columns = max(1, (room + look.TURN_GAP) // (look.TURN_WIDTH + look.TURN_GAP))
        spare = room - columns * (look.TURN_WIDTH + look.TURN_GAP) + look.TURN_GAP
        grid, spread = self.widget().layout(), columns - 1
        for column in range(max(columns, self._columns)):
            share = 0
            if column < spread and 0 < spare <= _NEARLY_FULL:
                share = spare // spread + (column < spare % spread)
            grid.setColumnMinimumWidth(column, look.TURN_WIDTH + share if column < columns else 0)
        if columns != self._columns:
            grid.setColumnStretch(self._columns, 0)
            self._columns = columns
            for place, cell in enumerate(self._cells):
                grid.addWidget(cell, place // columns, place % columns, Qt.AlignTop | Qt.AlignLeft)
                cell.show()  # 不然 Qt 下一輪才顯示，現在還量不到多高
            grid.setColumnStretch(columns, 1)
            grid.setRowStretch(len(self._cells), 1)
        grid.activate()
        self._decide_scrolling()

    def _decide_scrolling(self):
        """要不要捲自己馬上決定：交給 Qt 的話下一輪才收起捲軸，剛拉到一個寬度的那一刻右邊會被它蓋住"""
        is_tall = bool(self._cells) and self.widget().layout().minimumSize().height() > self.height()
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn if is_tall else Qt.ScrollBarAlwaysOff)

    def event(self, event) -> bool:
        """按鈕的字高變了（換字型、換語言），重新看要不要捲"""
        handled = super().event(event)
        if event.type() == QEvent.LayoutRequest:
            self._decide_scrolling()
        return handled

    def resizeEvent(self, event):
        """一排放得下幾頁可能不一樣了；先排好，捲得到哪裡才算得對"""
        self._arrange()
        super().resizeEvent(event)
        self._ask()

    def showEvent(self, event):
        """看得到了才畫"""
        super().showEvent(event)
        self._ask()

    def hideEvent(self, event):
        """看不到時不畫"""
        super().hideEvent(event)
        self._drawer.want(self, (), self._hear)

    # --- 畫 ---

    def _ask(self, *_moved: Any):
        """跟畫譜的行程要現在看得到、還沒有的；已經有的貼上"""
        for number, cell in enumerate(self._cells):
            self._paste(number, cell)
        jobs: List[Job] = []
        if self._path and self.isVisible():
            jobs = self._lacking(_AHEAD) if self._path in self._sizes else [OpenJob(self._path)]
        self._drawer.want(self, jobs, self._hear)

    def _lacking(self, ahead: int) -> List[Job]:
        """看得到的與上下各多少裡還沒畫的，看得到的排前面

        Args:
            ahead: 上下各多看多少（點）
        """
        top, body = self.verticalScrollBar().value(), self.widget()
        shown = (top, top + self.viewport().height())
        near = []
        for number, cell in enumerate(self._cells):
            above = cell.mapTo(body, cell.paper.pos()).y()
            below = above + cell.paper.height()
            if below > shown[0] - ahead and above < shown[1] + ahead:
                near.append((not (below > shown[0] and above < shown[1]), DrawJob(self._path, number, cell.paper.wanted_width())))
        return [job for _later, job in sorted(near, key=lambda each: each[0]) if job not in self._pictures]

    def _paste(self, number: int, cell: _Cell):
        """貼上這一頁：剛好這麼大的；還沒畫好時先拿別的大小撐著"""
        job = DrawJob(self._path, number, cell.paper.wanted_width())
        if job in self._pictures:
            image = self._pictures.get(job)
            cell.paper.show_picture(image, image is None)
        else:
            older = self._pictures.older(self._path, number, job.wide)
            cell.paper.show_picture(self._pictures.get(older[0]) if older else None, False)

    def _hear(self, job: Job, answer: Answer):
        """畫譜的行程做好一件（在它的執行緒呼叫）"""
        self._answered.emit(job, on_screen(answer))

    def _take(self, job: Job, answer: Union[Answer, QImage]):
        """做好了一件：打開的排出每一頁，畫好的貼上"""
        if isinstance(job, DrawJob):
            self._pictures.keep(job, answer if isinstance(answer, QImage) else None)
            if job.path == self._path and job.page < len(self._cells):
                self._paste(job.page, self._cells[job.page])
        elif isinstance(answer, Opened):
            self._sizes[job.path] = answer.sizes
            if job.path == self._path:
                self._build()
                for number, cell in enumerate(self._cells):
                    cell.paper.turn_to(self._angles.get(number, 0))
                self._ask()
        elif job.path == self._path:
            self.failed.emit()
