# -*- coding: utf-8 -*-
"""
把全部測試分成幾份，在幾台機器上同時跑：一台跑全部太久，Windows 的測試機尤其慢（.github/workflows/tests.yml）

照收集到的先後輪流發：同一個檔的分到每一份，特別久的那幾個排在一起，也就不會都落在同一份。

使用範例：
    python -m pytest tests/ --part 2/3
"""
import re
from typing import Any, List, Sequence, Tuple


def share(tests: Sequence[Any], part: str) -> Tuple[List[Any], List[Any]]:
    """分出其中一份

    Args:
        tests: 全部的測試
        part: 「第幾份/共幾份」，從 1 起算，例如 2/3

    Returns:
        （這一份的，其他份的），都照原本的先後

    Raises:
        ValueError: 寫法不對，或沒有那一份
    """
    found = re.fullmatch(r"([1-9]\d*)/([1-9]\d*)", part)
    number, count = map(int, found.groups()) if found else (0, 0)
    if not 1 <= number <= count:
        raise ValueError(f"「{part}」不是第幾份/共幾份，例如 2/3")
    mine, others = [], []
    for at, test in enumerate(tests):
        (mine if at % count == number - 1 else others).append(test)
    return mine, others
