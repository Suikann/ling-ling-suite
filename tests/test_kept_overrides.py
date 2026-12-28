# -*- coding: utf-8 -*-
"""
覆寫 Qt 方法的函式丟了例外之後，程式不會當掉（ui/kept_overrides.py）

真的當掉會帶走整個測試，所以在子行程裡做。
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

SOURCE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")

# 一次 show 裡，前一個元件的覆寫丟例外，後一個的接著被叫到：PySide6 多扣一次參照。沒有多拿的時候第二輪就當掉
THROWING = """
import sys
sys.path.insert(0, sys.argv[1])
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QWidget
from ui.kept_overrides import keep_overrides


class Page(QWidget):
    def showEvent(self, event):
        raise LookupError("掉了")


def show_two():
    window = QWidget()
    pages = Page(window), Page(window)
    try:
        window.show()
    except LookupError:
        pass  # 哪一天 PySide6 改成照實丟出來


app = QApplication([])
keep_overrides()
for _time in range(30):
    QTimer.singleShot(0, show_two)
QTimer.singleShot(0, app.quit)
app.exec()
print("still here")
"""

# 跑真的 main()，只把事件迴圈換成看主視窗的覆寫多拿了沒有
STARTING = """
import sys
sys.path.insert(0, sys.argv.pop(1))
from PySide6.QtWidgets import QApplication
import main


def tell(app):
    app.processEvents()
    window = next(each for each in app.topLevelWidgets() if type(each).__name__ in ("AppWindow", "MainWindow"))
    print("kept" if sys.getrefcount(vars(type(window))["closeEvent"]) > 50 else "not kept")
    return 0


QApplication.exec = tell
main.main()
"""


class TestKeptOverrides(unittest.TestCase):
    """多拿著參照"""

    def said_by(self, script: str, *arguments: str) -> list:
        """在子行程跑這一段，印了哪幾行

        Args:
            script: 程式碼
            arguments: 啟動參數
        """
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        environment = dict(
            os.environ, QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8",
            **dict.fromkeys(("XDG_CONFIG_HOME", "APPDATA", "XDG_DATA_HOME", "LOCALAPPDATA"), folder),
        )
        done = subprocess.run(
            [sys.executable, "-c", script, SOURCE, *arguments], env=environment, capture_output=True, encoding="utf-8", timeout=120,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.splitlines()

    def test_an_override_that_throws_does_not_bring_the_program_down(self):
        self.assertIn("still here", self.said_by(THROWING))

    def test_either_window_starts_with_them_kept(self):
        for arguments in ((), ("--new-window",)):
            with self.subTest(arguments):
                self.assertIn("kept", self.said_by(STARTING, *arguments))


if __name__ == "__main__":
    unittest.main()
