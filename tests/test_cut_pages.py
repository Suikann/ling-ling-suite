# -*- coding: utf-8 -*-
"""
切譜碰 PDF 的那一段：切出幾頁（PageCutter），與只看頁首時抓第一行五線譜（OpenedPdf.draw_head）
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pymupdf

from core.score_page import HEAD_PAGE_WIDTH, HEAD_TALL, first_staff, head_top
from services.pdf_service import DefectivePdf, OpenedPdf, PageCutter
from tests.synthetic_pdfs import HeadedPage, headed_pdf, numbered_pdf, scanned_pdf, shared_pdf


def drawn(content: bytes) -> list:
    """每一頁畫出來的樣子"""
    with pymupdf.open(stream=content, filetype="pdf") as doc:
        return [page.get_pixmap(dpi=150).samples for page in doc]


class InFolder(unittest.TestCase):
    """放合成 PDF 的臨時資料夾"""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.path = os.path.join(self.folder, "a.pdf")

    def content(self) -> bytes:
        """合成的那一份"""
        with open(self.path, "rb") as f:
            return f.read()


class TestCutOut(InFolder):
    """切出幾頁"""

    def test_the_pages_are_exactly_the_same(self):
        numbered_pdf(self.path, "A", pages=5)
        whole = drawn(self.content())
        self.assertEqual(drawn(PageCutter(self.content()).cut((1, 2, 4))), [whole[1], whole[2], whole[4]])

    def test_the_same_cut_gives_the_same_bytes(self):
        scanned_pdf(self.path, 72, pages=4)
        self.assertEqual(PageCutter(self.content()).cut((1, 2)), PageCutter(self.content()).cut((1, 2)))

    def test_pages_sharing_one_set_of_images_do_not_carry_all_of_them(self):
        shared_pdf(self.path, pages=12)
        content = self.content()
        whole, cutter = drawn(content), PageCutter(content)
        cut = cutter.cut((3, 4))
        self.assertLess(len(cut), len(content) / 12 * 2.5)
        self.assertEqual(drawn(cut), whole[3:5])
        others = PageCutter(content)
        others.cut((0,))
        self.assertEqual(cut, others.cut((3, 4)))  # 不管前面切過哪幾份

    def test_what_cannot_be_cut_is_said_so(self):
        numbered_pdf(self.path, "A", pages=2)
        for content, pages in ((b"%PDF-1.4 broken", (0,)), (self.content(), (5,))):
            with self.subTest(pages=pages), self.assertRaises(DefectivePdf):
                PageCutter(content).cut(pages)


class TestFirstStaff(InFolder):
    """只看頁首：第一行五線譜在哪裡"""

    def found(self, *pages: HeadedPage) -> list:
        """每一頁找到的第一行五線譜在頁面多低的地方（高的比例）"""
        headed_pdf(self.path, *pages)
        zoom, tops = HEAD_PAGE_WIDTH / 595, []
        with pymupdf.open(self.path) as doc:
            for page in doc:
                pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY, alpha=False)
                staff = first_staff(pix.samples, pix.width)
                tops.append(None if staff is None else staff / pix.height)
        return tops

    def test_the_first_staff_is_found_below_the_title_and_its_underlines(self):
        pages = [
            HeadedPage(0.2), HeadedPage(0.33), HeadedPage(0.2, paper=205), HeadedPage(0.25, skew=0.6), HeadedPage(0.25, skew=-0.6),
            HeadedPage(0.2, spacing=0.0055), HeadedPage(0.2, spacing=0.011),
        ]
        for page, top in zip(pages, self.found(*pages)):
            with self.subTest(page=page):
                self.assertIsNotNone(top)
                self.assertAlmostEqual(top, page.staff, delta=0.012)

    def test_a_cover_and_a_blank_page_have_none(self):
        self.assertEqual(self.found(HeadedPage(is_cover=True), HeadedPage(), HeadedPage(paper=205)), [None, None, None])

    def test_the_strip_shows_the_staff_with_room_for_the_name_above_it(self):
        headed_pdf(self.path, HeadedPage(0.33), HeadedPage(is_cover=True), HeadedPage())
        score, wide = OpenedPdf(self.path), 800
        self.addCleanup(score.close)
        tall = round(wide * HEAD_TALL)
        strips = [score.draw_head(page, wide, tall) for page in range(3)]
        self.assertEqual([(strip.width, strip.height, len(strip.pixels)) for strip in strips], [(wide, tall, wide * tall * 3)] * 3)
        lines = [row for row in range(tall) if strips[0].pixels[row * wide * 3 + 100 * 3] < 128]
        self.assertGreater(min(lines), tall * 0.6)

    def test_the_strip_stays_on_the_page(self):
        self.assertEqual(head_top(10, 800, 120), 0)
        self.assertEqual(head_top(790, 800, 120), 680)
        self.assertEqual(head_top(None, 100, 120), 0)

    def test_a_page_wider_than_tall_is_filled_up_with_paper(self):
        with pymupdf.open() as doc:
            doc.new_page(width=600, height=60)
            doc.save(self.path)
        score = OpenedPdf(self.path)
        self.addCleanup(score.close)
        strip = score.draw_head(0, 600, 132)
        self.assertEqual((strip.width, strip.height, len(strip.pixels)), (600, 132, 600 * 132 * 3))


if __name__ == "__main__":
    unittest.main()
