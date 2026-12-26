# -*- coding: utf-8 -*-
"""
在另一個行程打開新的主視窗看一份譜：螢幕縮放只能在程式一開始決定，泠靈當掉也要另一個行程才試得出來

    python tests/scaled_window.py grab <PDF> <資料夾> <比例>   看第一頁、捲過之後各把整個視窗存成圖
    python tests/scaled_window.py hold <PDF> <資料夾>          印出畫譜的行程編號之後一直開著

螢幕縮放由環境變數 QT_SCALE_FACTOR 給。

使用範例：
    first, second = grab_window(pdf, "1.25", folder)
    process, drawing = hold_window(pdf, folder)
"""
import multiprocessing
import os
import subprocess
import sys
import time
from typing import Callable, List, Tuple

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path[:0] = [_REPO, os.path.join(_REPO, "src")]

TIMEOUT = 60
# 看第二頁時，它的上緣離看譜的上緣多遠；放大時第二張圖往右下捲多遠（點）
PAGE_TOP = 103
SCROLLED = 700


def grab_window(pdf: str, scale: str, folder: str, zoom: str = "1") -> List[str]:
    """在這種螢幕縮放下打開英文的主視窗看這份譜，抓下打開時的樣子與捲過之後的樣子

    英文的最左欄比較寬，縮放 125% 時看譜的左緣落在兩個像素中間。

    Args:
        pdf: 當成總譜匯入，兩頁一樣大
        scale: 螢幕縮放的倍數，例如 "1.25"
        folder: 圖與臨時的譜庫放在哪裡
        zoom: 看譜的比例，1 是 100%

    Returns:
        兩張圖（PNG）的路徑，一個像素對一個像素；第二張在 100% 時是捲到第二頁，放大時往右、往下各捲 SCROLLED
    """
    inside = os.path.join(folder, f"{scale}-{zoom}")
    os.makedirs(inside)
    subprocess.run(
        [sys.executable, os.path.abspath(__file__), "grab", pdf, inside, zoom], check=True, timeout=TIMEOUT,
        env={**os.environ, "QT_SCALE_FACTOR": scale},
    )
    return [os.path.join(inside, f"{number}.png") for number in (1, 2)]


def on_screen(picture: str) -> str:
    """跟 grab_window 的圖一起存的另一張：螢幕上真的顯示的，不是重畫一次的；離螢幕時縮放過的只抓得到左上角那一塊"""
    return f"{picture}.screen.png"


def hold_window(pdf: str, folder: str) -> Tuple[subprocess.Popen, int]:
    """打開主視窗看這份譜，留著不關

    Args:
        pdf: 當成總譜匯入
        folder: 臨時的譜庫放在哪裡

    Returns:
        主視窗的行程，與它畫譜的行程的編號
    """
    process = subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "hold", pdf, folder], stdout=subprocess.PIPE, text=True,
    )
    return process, int(process.stdout.readline())


def _main(what: str, pdf: str, folder: str, zoom: str = "1") -> None:
    """打開主視窗，做完要做的事"""
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QApplication
    from core.catalog_import import PieceImport
    from core.locale import LOCALE_EN, set_locale
    from services.catalog_core import CatalogCore
    from services.file_service import FileService
    from services.preferences_service import PreferencesService
    from tests.app_window_case import FakePicker, FakeSystem
    from ui.app import look
    from ui.app.score_view import ScoreView
    from ui.app.window import AppWindow
    app = QApplication([])
    set_locale(LOCALE_EN)
    core = CatalogCore(os.path.join(folder, "catalog"), FileService(), LOCALE_EN)
    core.import_piece(PieceImport("望春風", "", pdf, ()))
    preferences = PreferencesService(os.path.join(folder, "preferences.json"))
    preferences.load()
    window = AppWindow(preferences, core, FakeSystem(), FakePicker())
    window.open_centered(QRect(0, 0, 1920, 1080))
    window.resize(1401, 733)
    view = window.findChild(ScoreView)
    _run_until(lambda: any(label.endswith(" page(s)") for label in _labels(window)))
    if what == "hold":
        print(multiprocessing.active_children()[0].pid, flush=True)
        app.exec()
    while view.zoom() < float(zoom):
        view.step_zoom(1)
    _run(0.2)  # 捲軸出現之後才排得定
    down = view.verticalScrollBar()
    second = (down.maximum() + view.viewport().height() + look.PAPER_GAP) // 2  # 兩頁一樣高
    moved = (SCROLLED, SCROLLED) if view.zoom() > 1 else (0, second - PAGE_TOP)
    for number, (left, top) in enumerate(((0, 0), moved), start=1):
        view.horizontalScrollBar().setValue(left)
        down.setValue(top)
        _run_until(view.is_drawn)
        _run(0.1)
        picture = os.path.join(folder, f"{number}.png")
        window.screen().grabWindow(window.winId()).save(on_screen(picture))
        window.grab().save(picture)
    window.close()


def _run(seconds: float) -> None:
    """讓畫面跑一陣子；QTest.qWait 不讓別的執行緒動，畫好的頁會送不進來"""
    from PySide6.QtWidgets import QApplication
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def _run_until(happened: Callable[[], bool]) -> None:
    """讓畫面跑到這件事發生；太久時以錯誤結束，不讓測試一直等"""
    end = time.monotonic() + TIMEOUT
    while not happened():
        if time.monotonic() > end:
            sys.exit("等不到")
        _run(0.02)


def _labels(window) -> list:
    """畫面上的字"""
    from PySide6.QtWidgets import QLabel
    return [label.text() for label in window.findChildren(QLabel) if label.isVisible()]


if __name__ == "__main__":
    _main(*sys.argv[1:])
