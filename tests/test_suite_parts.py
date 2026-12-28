# -*- coding: utf-8 -*-
"""
把測試分成幾份跑：合起來就是全部，一個都不少、也不重複
"""
import unittest

from tests.suite_parts import share


class TestShare(unittest.TestCase):
    """分成幾份"""

    def test_the_parts_together_are_everything_exactly_once(self):
        for size in (0, 1, 7, 100):
            tests = [f"test_{number}" for number in range(size)]
            for count in (1, 2, 3, 8):
                with self.subTest(size=size, count=count):
                    parts = [share(tests, f"{number}/{count}") for number in range(1, count + 1)]
                    self.assertEqual(sorted(test for mine, _others in parts for test in mine), sorted(tests))
                    for mine, others in parts:
                        self.assertEqual(sorted(mine + others), sorted(tests))
                        self.assertLessEqual(abs(len(mine) - size / count), 1)

    def test_a_part_that_does_not_exist_is_refused(self):
        """寫錯了不會默默少跑"""
        for part in ("", "0/3", "4/3", "2", "2/", "a/b", "-1/3", "1/0"):
            with self.subTest(part), self.assertRaises(ValueError):
                share([], part)


if __name__ == "__main__":
    unittest.main()
