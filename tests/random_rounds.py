# -*- coding: utf-8 -*-
"""
亂做一通的測試怎麼跑很多輪：每一輪有時間上限，卡死的說得出是第幾輪、卡在哪一行

一輪做不完的多半不是慢，是真的停不下來，使用者那裡就是當住。

使用範例：
    def played(seed, how):                          # 回傳哪裡不對；都對時是空字串
        with time_limit(f"{how} 第 {seed} 輪"):
            …

    if __name__ == "__main__":
        run_rounds(played, ("go", "go_over_each_other"))     # python tests/test_x.py 0 3000 [哪一種…]
"""
import ctypes
import faulthandler
import json
import subprocess
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Callable, Iterator, List, Sequence

# 一輪最多幾秒：平常不到一秒，電腦很忙時也只要幾秒
LIMIT = 90
# 丟不出來時再等幾秒
_GRACE = 15
# 同時跑幾個行程，一個行程接著做幾輪
WORKERS, _SIZE = 8, 25
# 子行程的第一個引數
_BATCH = "--batch"


class Stuck(BaseException):
    """一輪超過了時間上限；不是 Exception，被測的程式攔下什麼都攔的那種 except 也攔不到它"""


@contextmanager
def time_limit(name: str, seconds: float = LIMIT) -> Iterator[None]:
    """這一段超過 seconds 秒還沒做完就是卡死了：在正在跑的那一行丟出 Stuck，看得到是哪一輪、卡在哪一行

    丟不出來的（卡在 C 裡面、等一個鎖）再過 _GRACE 秒由 faulthandler 印出每條執行緒在哪一行，結束這個行程。只在同一個執行緒裡用。

    Args:
        name: 是哪一輪
        seconds: 最多幾秒
    """
    thread, over = threading.get_ident(), threading.Lock()
    is_done = False

    def interrupt():
        """時間到了"""
        with over:
            if not is_done:
                print(f"{name} 超過 {seconds} 秒", file=sys.__stderr__, flush=True)
                ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(thread), ctypes.py_object(Stuck))
    timer = threading.Timer(seconds, interrupt)
    timer.daemon = True
    timer.start()
    faulthandler.dump_traceback_later(seconds + _GRACE, exit=True, file=sys.__stderr__)
    try:
        yield
    except Stuck as error:
        raise Stuck(f"{name} 超過 {seconds} 秒，卡在：\n{''.join(traceback.format_tb(error.__traceback__)[-4:])}") from None
    finally:
        faulthandler.cancel_dump_traceback_later()
        with over:
            is_done = True
        timer.cancel()


def run_rounds(played: Callable[[int, str], str], ways: Sequence[str]) -> None:
    """從命令列跑很多輪：第一個到最後一個編號（不含），後面可以寫只跑哪幾種；有壞掉的時結束碼是 1

    分成一小批一小批，每一批是一個子行程（同一個檔加上 _BATCH）：卡死的那一輪結束了它的行程，其他的照跑。最後一行寫每一種壞掉幾輪，
    連同卡死的。

    Args:
        played: 做一輪（編號，哪一種），回傳哪裡不對
        ways: 有哪幾種
    """
    if sys.argv[1] == _BATCH:
        for seed in map(int, sys.argv[3:]):
            print(json.dumps([seed, None]), flush=True)
            print(json.dumps([seed, played(seed, sys.argv[2])]), flush=True)
        return
    first, last = (int(each) for each in sys.argv[1:3])
    totals: List[str] = []
    for how in sys.argv[3:] or ways:
        batches = [range(start, min(start + _SIZE, last)) for start in range(first, last, _SIZE)]
        wrong = 0
        with ThreadPoolExecutor(WORKERS) as threads:
            for told in threads.map(lambda batch: _batch(how, batch), batches):
                wrong += len(told)
                print(*told, sep="\n", end="\n" if told else "", flush=True)
        totals.append(f"{how} 壞掉 {wrong} / {last - first}")
    print("總計：" + "，".join(totals))
    sys.exit(any("壞掉 0 /" not in total for total in totals))


def _batch(how: str, seeds: Sequence[int]) -> List[str]:
    """做一小批，回傳每一輪不對的；子行程中途結束的，那一輪算壞掉，接著做它後面的"""
    wrong, left = [], list(seeds)
    while left:
        ran = subprocess.run(
            [sys.executable, sys.argv[0], _BATCH, how, *map(str, left)], capture_output=True, text=True, encoding="utf-8",
        )
        told = [json.loads(line) for line in ran.stdout.splitlines() if line.startswith("[")]
        done = {seed: words for seed, words in told if words is not None}
        wrong += filter(None, done.values())
        left = [seed for seed in left if seed not in done]
        if left:
            wrong.append(f"{how} 第 {left[0]} 輪沒有做完：{ran.stderr.strip()[-3000:]}")
            del left[0]
    return wrong
