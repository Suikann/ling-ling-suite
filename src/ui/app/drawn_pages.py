# -*- coding: utf-8 -*-
"""
把畫譜的行程畫好的頁貼上畫面：看譜（score_view.py）與切譜（cut_sheet.py）共用

貼上去時一個像素對一個像素才清楚，所以先以 in_pixels 讓一個單位就是一個螢幕像素；畫好的以 Pictures 留著，回頭看時馬上就有。

使用範例：
    drawer.want(view, jobs, lambda job, answer: answered.emit(job, on_screen(answer)))   # 在畫譜的執行緒換好格式
    pictures.keep(job, image)
    in_pixels(painter)
    painter.drawImage(place, pictures.get(job))
"""
from collections import OrderedDict
from typing import List, Optional, Union

from PySide6.QtCore import QPointF
from PySide6.QtGui import QImage, QPainter, QTransform

from services.page_drawer import Answer, DrawJob, HeadJob
from services.pdf_service import DrawnPart

PageJob = Union[DrawJob, HeadJob]


def on_screen(answer: Answer) -> Union[Answer, QImage]:
    """畫好的換成畫面用的格式，主執行緒只要貼上；其他的結果照原樣"""
    if not isinstance(answer, DrawnPart):
        return answer
    image = QImage(answer.pixels, answer.width, answer.height, 3 * answer.width, QImage.Format_RGB888)
    return image.convertToFormat(QImage.Format_RGB32)  # 另外一份，不靠 answer 的記憶體


def in_pixels(painter: QPainter, down: int = 0) -> None:
    """改成一個單位就是一個像素，原點也對到像素：元件的左上角在縮放 125% 的螢幕上可能落在兩個像素中間

    Args:
        painter: 還沒有動過座標的
        down: 往下捲了幾個像素；整份的位置減掉它才是畫面上的
    """
    real = painter.deviceTransform()
    corner = real.map(QPointF())
    painter.setTransform(QTransform.fromTranslate(round(corner.x()), round(corner.y()) - down) * real.inverted()[0])


class Pictures:
    """畫好的頁，最久沒用到的先丟；畫不出來的也記著，才不會一直重試。以工作（DrawJob、HeadJob）認"""

    def __init__(self, room: int):
        """
        Args:
            room: 最多留多少位元組
        """
        self._kept: "OrderedDict[PageJob, Optional[QImage]]" = OrderedDict()
        self._bytes, self._room = 0, room

    def __contains__(self, job: PageJob) -> bool:
        """這一塊有結果了"""
        return job in self._kept

    def get(self, job: PageJob) -> Optional[QImage]:
        """這一塊的圖；還沒有或畫不出來時為 None"""
        if job in self._kept:
            self._kept.move_to_end(job)
        return self._kept.get(job)

    def keep(self, job: PageJob, image: Optional[QImage]):
        """留著一塊

        Args:
            job: 哪一塊
            image: 畫好的；畫不出來時為 None
        """
        self._drop(job)
        self._kept[job] = image
        self._bytes += image.sizeInBytes() if image else 0
        while self._bytes > self._room and len(self._kept) > 1:
            self._drop(next(iter(self._kept)))

    def clear(self):
        """都不要了"""
        self._kept.clear()
        self._bytes = 0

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

    def _drop(self, job: PageJob):
        """丟掉一塊；沒有時不做什麼"""
        image = self._kept.pop(job, None)
        self._bytes -= image.sizeInBytes() if image else 0
