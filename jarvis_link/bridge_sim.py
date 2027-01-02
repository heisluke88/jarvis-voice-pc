"""22 句測試專用：1.6 原封不動，只把「目前開著的視窗」換成假的，讓關閉和確認有東西可以測。一定是模擬，不碰真的視窗。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "jarvis_brain"))
import jarvis.control.windows_sys as W

WINS = [
    {"title": "*測試記事本 - 記事本", "process_name": "notepad.exe", "hwnd": 101, "saved": False},
    {"title": "小算盤", "process_name": "CalculatorApp.exe", "hwnd": 102, "saved": True},
    {"title": "雷電模擬器", "process_name": "dnplayer.exe", "hwnd": 103},
]


def _close(self, target):
    WINS[:] = [w for w in WINS if w["title"] != target["title"]]
    print("SIM_CLOSE", target["title"], file=sys.stderr, flush=True)
    return {"ok": True, "closed": target["title"]}


W.WindowsSystemController._enumerate_window_dicts = lambda self: [dict(w) for w in WINS]
W.WindowsSystemController._send_wm_close = _close
if "--dry-run" not in sys.argv:
    sys.argv.append("--dry-run")
import archie_exe_entry

archie_exe_entry.main()
