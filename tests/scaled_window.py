# -*- coding: utf-8 -*-
"""
在另一個行程打開新的主視窗看一份譜：螢幕縮放只能在程式一開始決定，泠靈當掉也要另一個行程才試得出來

    python tests/scaled_window.py grab <PDF> <資料夾> <比例>   看第一頁、捲過之後各把整個視窗存成圖，寫下看譜在視窗的哪裡
    python tests/scaled_window.py hold <PDF> <資料夾>          印出畫譜的行程編號之後一直開著

螢幕縮放由環境變數 QT_SCALE_FACTOR 給；有兩個螢幕時（QT_SCREEN_SCALE_FACTORS），畫好之後把視窗移到第二個。

使用範例：
    grabbed = grab_window(pdf, "1.25", folder)
    grabbed.first, grabbed.left, grabbed.wide     # 打開時的圖，紙該在圖的哪裡、多寬
    process, drawing = hold_window(pdf, folder)
"""
import json
import math
import multiprocessing
import os
import subprocess
import sys
import time
from typing import Callable, NamedTuple, Tuple

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path[:0] = [_REPO, os.path.join(_REPO, "src")]

TIMEOUT = 60
_SCREENS, _PLACE = "screens.json", "place.json"
# 規格 #155 與原型的數字：紙離左右與上緣多遠、最寬多少（點）
_MARGIN, _WIDEST = 26, 820
# 看第二頁時，它的上緣離看譜的上緣多遠；放大時第二張圖往右下捲多遠（點）
PAGE_TOP = 103
SCROLLED = 700


class Grabbed(NamedTuple):
    """抓下來的主視窗，一個像素對一個像素

    Attributes:
        first: 打開時的圖（PNG 的路徑）
        second: 捲過之後的圖：100% 時捲到第二頁，放大時往右、往下各捲 SCROLLED
        left: 第一頁的紙左緣該在第一張圖的哪裡（像素）；照規格的數字算，不問畫面
        top: 上緣該在哪裡
        wide: 紙該多寬
    """
    first: str
    second: str
    left: int
    top: int
    wide: int


def grab_window(pdf: str, scale: str, folder: str, zoom: str = "1", from_another_screen: bool = False) -> Grabbed:
    """在這種螢幕縮放下打開英文的主視窗看這份譜，抓下打開時的樣子與捲過之後的樣子

    英文的最左欄比較寬，縮放 125% 時看譜的左緣落在兩個像素中間。

    Args:
        pdf: 當成總譜匯入，兩頁一樣大
        scale: 螢幕縮放的倍數，例如 "1.25"
        folder: 圖與臨時的譜庫放在哪裡
        zoom: 看譜的比例，1 是 100%
        from_another_screen: 先在縮放 100% 的螢幕打開，畫好之後才移到這種縮放的螢幕
    """
    inside = os.path.join(folder, f"{scale}-{zoom}-{from_another_screen}")
    os.makedirs(inside)
    environment = {**os.environ, "QT_SCALE_FACTOR": scale}
    if from_another_screen:
        screens = [
            {"name": name, "x": x, "y": 0, "width": 3000, "height": 1600, "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}
            for name, x in (("first", 0), ("second", 3000))
        ]
        with open(os.path.join(inside, _SCREENS), "w", encoding="utf-8") as f:
            json.dump({"synchronousWindowSystemEvents": False, "windowFrameMargins": False, "screens": screens}, f)
        environment.update(
            QT_SCALE_FACTOR="1", QT_SCREEN_SCALE_FACTORS=f"1;{scale}", QT_QPA_PLATFORM=f"offscreen:configfile={_SCREENS}",
        )
    subprocess.run(
        [sys.executable, os.path.abspath(__file__), "grab", pdf, inside, zoom], check=True, timeout=TIMEOUT, cwd=inside, env=environment,
    )
    with open(os.path.join(inside, _PLACE), encoding="utf-8") as f:
        place = json.load(f)
    ratio = float(scale)
    wide = round(min(place["room"] - 2 * _MARGIN, _WIDEST) * float(zoom) * ratio)
    left = max(round(_MARGIN * ratio), (math.ceil(place["seen"] * ratio) - wide) // 2)
    return Grabbed(
        os.path.join(inside, "1.png"), os.path.join(inside, "2.png"),
        round(place["left"] * ratio) + left, round(place["top"] * ratio) + round(_MARGIN * ratio), wide,
    )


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
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QApplication
    from core.catalog_import import PieceImport
    from core.locale import LOCALE_EN, set_locale
    from services.catalogs import Catalogs
    from services.file_service import FileService
    from services.preferences_service import PreferencesService
    from tests.app_window_case import FakePicker, FakeSystem
    from tests.fake_account import FakeAccount
    from tests.manual_jobs import ManualJobs
    from ui.app import look
    from ui.app.score_view import ScoreView
    from ui.app.window import AppWindow
    app = QApplication([])
    set_locale(LOCALE_EN)
    preferences = PreferencesService(os.path.join(folder, "preferences.json"))
    preferences.load()
    catalogs = Catalogs(
        os.path.join(folder, "catalogs"), FileService(), preferences, LOCALE_EN, FakeAccount(folder).sign_in_with(preferences), ManualJobs(),
    )
    catalogs.core.import_piece(PieceImport("望春風", "", pdf, ()))
    window = AppWindow(preferences, catalogs, FakeSystem(), FakePicker())
    window.open_centered(QRect(0, 0, 1920, 1080))
    window.resize(1401, 733)
    view = window.findChild(ScoreView)
    _run_until(lambda: any(label.endswith(" page(s)") for label in _labels(window)))
    if len(app.screens()) > 1:
        _run_until(view.is_drawn)
        window.move(app.screens()[1].geometry().topLeft() + QPoint(60, 60))
        _run_until(lambda: window.devicePixelRatioF() == app.screens()[1].devicePixelRatio())
    if what == "hold":
        print(multiprocessing.active_children()[0].pid, flush=True)
        app.exec()
    while view.zoom() < float(zoom):
        view.step_zoom(1)
    _run(0.2)  # 捲軸出現之後才排得定
    down, corner = view.verticalScrollBar(), view.mapTo(window, QPoint())
    with open(os.path.join(folder, _PLACE), "w", encoding="utf-8") as f:
        json.dump({
            "left": corner.x(), "top": corner.y(), "seen": view.viewport().width(), "room": view.width() - down.sizeHint().width(),
        }, f)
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
