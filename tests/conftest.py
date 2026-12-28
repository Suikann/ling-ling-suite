# -*- coding: utf-8 -*-
"""
pytest 共用設定

把使用者資料目錄與不漫遊的本機資料目錄導到暫存目錄，測試不會寫進真實的 ~/.config/LingLingSuite/ 與
~/.local/share/LingLingSuite/（譜庫在這裡）。
core.constants 在匯入時就決定路徑，所以必須在任何測試模組匯入前設定環境變數。

Windows 上告訴離螢幕的 Qt 字型在哪裡：它不看系統的字型，找不到時每個英文字母都量成一個中文字寬，版面測試量到的就不是
人看到的樣子。

不等寫的東西真的落到磁碟（os.fsync 不做事）：斷電之後還在不在，測試驗不出來。譜庫的測試一個就存上萬次，GitHub 的 Windows
上四個行程一起跑時每次要等 40 毫秒，全部測試有六成的時間在等它。有沒有呼叫、失敗時怎麼辦，tests/test_file_service.py 另外換上替身看。

關掉自動垃圾回收，改在主執行緒回收：自動回收在哪個執行緒配置物件時達到門檻就在那裡執行，
測試留下的 Qt 物件（沒有父物件的對話框、主視窗）若在背景執行緒（例如壓縮）被解構，
計時器不會從主執行緒取消，事件迴圈之後觸發到已釋放的物件就 segfault。

slot、事件處理、背景執行緒與 __del__ 裡丟的例外傳不到測試：收集起來（stray_errors.py），有就算那個測試失敗。

給了 --part 2/3 時只跑全部的三份裡的第二份（suite_parts.py）。
"""
import atexit
import gc
import os
import shutil
import sys
import tempfile

import pytest

from tests.stray_errors import StrayErrors
from tests.suite_parts import share

_data_dir = tempfile.mkdtemp(prefix="lingling-test-")
os.environ["XDG_CONFIG_HOME"] = os.environ["APPDATA"] = os.path.join(_data_dir, "roaming")
os.environ["XDG_DATA_HOME"] = os.environ["LOCALAPPDATA"] = os.path.join(_data_dir, "local")
atexit.register(shutil.rmtree, _data_dir, True)

if sys.platform == "win32":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ["SYSTEMROOT"], "Fonts"))

os.fsync = lambda _fd: None

gc.disable()

_stray = StrayErrors()


def pytest_addoption(parser):
    """--part：分成幾份跑的時候，這次跑哪一份"""
    parser.addoption("--part", metavar="第幾份/共幾份", help="只跑其中一份，例如 2/3；省略時跑全部")


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    """給了 --part 時只留下那一份"""
    part = config.getoption("--part")
    if part is None:
        return
    try:
        items[:], others = share(items, part)
    except ValueError as error:
        raise pytest.UsageError(str(error)) from error
    config.hook.pytest_deselected(items=others)


@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    """開始看有沒有沒人接住的例外；排在 pytest 自己的（只寫成警告）之後，由這裡接"""
    _stray.watch()
    config.add_cleanup(_stray.stop)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup():
    """準備時有沒人接住的例外就算失敗"""
    yield
    _fail_if_stray()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call():
    """測試與它自己的收拾做完，有沒人接住的例外就算失敗；測試自己已經失敗的，原因照舊"""
    yield
    _fail_if_stray()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item):
    """測試收尾（含釋放測試案例）之後，在主執行緒回收它留下的循環參照，有沒人接住的例外就算失敗

    自動回收關著，測試期間新建的物件都還在最年輕的一代，只回收這一代就夠，也比完整回收快得多。
    """
    try:
        yield
    finally:
        gc.collect(0)
        _stray.leave(item.nodeid)
    _fail_if_stray()


def _fail_if_stray():
    """有沒人接住的例外就失敗，寫出是哪裡丟的"""
    told = _stray.take()
    if told:
        pytest.fail(told, pytrace=False)


def pytest_sessionfinish(session, exitstatus):
    """全部測試跑完、QApplication 還在時，在主執行緒做一次完整回收"""
    gc.collect()
