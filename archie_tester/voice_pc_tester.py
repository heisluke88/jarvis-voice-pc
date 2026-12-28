"""阿奇（Archie）— 獨立單檔、極簡好測的 Windows 10/11 純語音控電腦測試器。

最小相依套件（Windows）：
    pip install google-genai sounddevice mss pyautogui pyperclip Pillow

用法：
    1) 本機免 API Key 硬體與操作實測（截圖、透明 A1-F6 格線、捲動、中文打字）：
       python voice_pc_tester.py --test-local

    2) 完整即時語音操控實測（啟動後直接喊「阿奇」就能測）：
       set GEMINI_API_KEY=你的金鑰
       python voice_pc_tester.py --live
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any

from PIL import Image

ASSISTANT_NAME = os.getenv("TESTER_NAME", "阿奇")
LIVE_MODEL = os.getenv("VOICEPC_LIVE_MODEL", "gemini-live-1")
VISION_MODEL = os.getenv("VOICEPC_VISION_MODEL", "gemini-helium")
VOICE_NAME = os.getenv("VOICEPC_VOICE_NAME", "Aoede")

SYSTEM_PROMPT = f"""你是「{ASSISTANT_NAME}」，一個簡潔、反應快的 Windows 10/11 全語音鍵盤與滑鼠控制器。
規則：
1. 使用繁體中文極簡回覆（例如「好，已捲動」「已點設定」「已輸入」），口氣自然輕鬆、不演戲、不喊頭銜、不廢話。
2. 收到指令立刻呼叫對應工具，未拿到工具成功回傳前不可說已完成。
3. 常用操作優先走快速工具：打字用 type_text、快捷鍵用 hotkey、捲動用 scroll、開程式用 open_app。
4. 點擊畫面上的按鈕或連結：優先用 click_target 單步視覺定位；目標太小或相似時用 show_grid 顯示 A1-F6 透明格線，再依使用者說的編號用 click_grid 點擊。
5. 使用者說「停」「停止」時立刻回應已停止並不再操作。
""".strip()

APP_MAP: dict[str, list[str]] = {
    "chrome": ["cmd", "/c", "start", "", "chrome"],
    "瀏覽器": ["cmd", "/c", "start", "", "chrome"],
    "edge": ["cmd", "/c", "start", "", "msedge"],
    "記事本": ["notepad.exe"],
    "notepad": ["notepad.exe"],
    "小算盤": ["calc.exe"],
    "檔案總管": ["explorer.exe"],
    "設定": ["cmd", "/c", "start", "", "ms-settings:"],
}

SHORTCUT_MAP: dict[str, list[str]] = {
    "複製": ["ctrl", "c"],
    "貼上": ["ctrl", "v"],
    "剪下": ["ctrl", "x"],
    "復原": ["ctrl", "z"],
    "全選": ["ctrl", "a"],
    "存檔": ["ctrl", "s"],
    "新分頁": ["ctrl", "t"],
    "關閉分頁": ["ctrl", "w"],
    "下一個分頁": ["ctrl", "tab"],
    "上一頁": ["alt", "left"],
    "下一頁": ["alt", "right"],
    "重新整理": ["f5"],
    "切換視窗": ["alt", "tab"],
    "回到桌面": ["win", "d"],
}


@dataclass(frozen=True)
class Region:
    left: int
    top: int
    width: int
    height: int


class GridOverlay:
    """純數學 A1-F6 格線換算 + Windows 透明穿透視窗。"""

    def __init__(self, width: int = 1920, height: int = 1080, rows: int = 6, cols: int = 6) -> None:
        self.screen_w = width
        self.screen_h = height
        self.rows = rows
        self.cols = cols
        self.region = Region(0, 0, width, height)
        self._cmd_q: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._started = False

    def reset(self, width: int, height: int) -> None:
        self.screen_w = width
        self.screen_h = height
        self.region = Region(0, 0, width, height)

    def parse_cell(self, cell: str) -> tuple[int, int]:
        c = cell.strip().upper().replace(" ", "")
        if len(c) < 2 or not c[0].isalpha() or not c[1:].isdigit():
            raise ValueError(f"格線格式錯誤：{cell}（需為 A1–F6）")
        r_idx = ord(c[0]) - ord("A")
        c_idx = int(c[1:]) - 1
        if not (0 <= r_idx < self.rows and 0 <= c_idx < self.cols):
            raise ValueError(f"格線超出範圍：{cell}")
        return r_idx, c_idx

    def cell_bounds(self, cell: str) -> Region:
        r_idx, c_idx = self.parse_cell(cell)
        cw = self.region.width / self.cols
        ch = self.region.height / self.rows
        return Region(
            left=int(round(self.region.left + c_idx * cw)),
            top=int(round(self.region.top + r_idx * ch)),
            width=max(1, int(math.ceil(cw))),
            height=max(1, int(math.ceil(ch))),
        )

    def cell_center_px(self, cell: str) -> tuple[int, int]:
        box = self.cell_bounds(cell)
        return (
            min(self.screen_w - 1, max(0, box.left + box.width // 2)),
            min(self.screen_h - 1, max(0, box.top + box.height // 2)),
        )

    def zoom(self, cell: str) -> Region:
        self.region = self.cell_bounds(cell)
        return self.region

    def start_ui(self) -> None:
        if sys.platform != "win32" or self._started:
            return
        self._started = True
        threading.Thread(target=self._tk_loop, daemon=True).start()

    def show(self) -> None:
        if self._started:
            self._cmd_q.put(("show", self.region))

    def hide(self) -> None:
        if self._started:
            self._cmd_q.put(("hide", None))

    def stop_ui(self) -> None:
        if self._started:
            self._cmd_q.put(("quit", None))
            self._started = False

    def _tk_loop(self) -> None:  # pragma: no cover
        try:
            import ctypes
            import tkinter as tk

            root = tk.Tk()
            root.withdraw()
            grid_win: tk.Toplevel | None = None

            def _draw(reg: Region) -> None:
                nonlocal grid_win
                if grid_win is not None:
                    grid_win.destroy()
                grid_win = tk.Toplevel(root)
                grid_win.overrideredirect(True)
                grid_win.attributes("-topmost", True)
                grid_win.attributes("-alpha", 0.38)
                grid_win.geometry(f"{reg.width}x{reg.height}+{reg.left}+{reg.top}")
                canvas = tk.Canvas(grid_win, bg="#000000", highlightthickness=0)
                canvas.pack(fill=tk.BOTH, expand=True)

                cw, ch = reg.width / self.cols, reg.height / self.rows
                for r in range(self.rows):
                    y = r * ch
                    canvas.create_line(0, y, reg.width, y, fill="#00E5FF", width=1)
                    for c in range(self.cols):
                        x = c * cw
                        if r == 0:
                            canvas.create_line(x, 0, x, reg.height, fill="#00E5FF", width=1)
                        canvas.create_text(
                            x + cw / 2,
                            y + ch / 2,
                            text=f"{chr(ord('A') + r)}{c + 1}",
                            fill="#FFEA00",
                            font=("Consolas", 14, "bold"),
                        )

                hwnd = ctypes.windll.user32.GetParent(grid_win.winfo_id())
                style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
                ctypes.windll.user32.SetWindowLongW(hwnd, -20, style | 0x00080000 | 0x00000020 | 0x08000000)

            def _poll() -> None:
                nonlocal grid_win
                while True:
                    try:
                        cmd, data = self._cmd_q.get_nowait()
                    except queue.Empty:
                        break
                    if cmd == "quit":
                        if grid_win:
                            grid_win.destroy()
                        root.destroy()
                        return
                    if cmd == "show":
                        _draw(data)
                    elif cmd == "hide" and grid_win:
                        grid_win.destroy()
                        grid_win = None
                root.after(50, _poll)

            root.after(50, _poll)
            root.mainloop()
        except Exception:
            return


class DesktopController:
    """Windows 實機鍵盤、滑鼠、截圖與單步視覺定位控制器。"""

    def __init__(self, api_key: str = "", simulate: bool = False, genai_client: Any = None) -> None:
        self.api_key = api_key
        self.simulate = simulate or (sys.platform != "win32")
        self._client = genai_client
        self.actions_log: list[tuple[str, dict[str, Any]]] = []
        w, h = self.screen_size()
        self.grid = GridOverlay(w, h)

    def _get_client(self) -> Any:
        if self._client is None:
            from google import genai  # type: ignore

            self._client = genai.Client(api_key=self.api_key)
        return self._client

    def screen_size(self) -> tuple[int, int]:
        if self.simulate:
            return 1920, 1080
        import pyautogui  # type: ignore

        sz = pyautogui.size()
        return int(sz.width), int(sz.height)

    def take_screenshot_png(self) -> tuple[bytes, int, int]:
        if self.simulate:
            buf = io.BytesIO()
            Image.new("RGB", (64, 36), (20, 20, 20)).save(buf, format="PNG")
            return buf.getvalue(), 1920, 1080
        import mss  # type: ignore

        with mss.mss() as sct:
            mon = sct.monitors[1]
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            return buf.getvalue(), int(raw.width), int(raw.height)

    def _click_px(self, x: int, y: int, button: str = "click") -> dict[str, Any]:
        self.actions_log.append((button, {"x": x, "y": y}))
        if self.simulate:
            return {"ok": True, "simulated": True, "button": button, "pixel": [x, y]}
        import pyautogui  # type: ignore

        b = button.strip().lower()
        if b in {"double", "double_click", "雙擊"}:
            pyautogui.doubleClick(x, y)
        elif b in {"right", "right_click", "右鍵"}:
            pyautogui.rightClick(x, y)
        elif b in {"hover", "move", "移動"}:
            pyautogui.moveTo(x, y)
        else:
            pyautogui.click(x, y)
        return {"ok": True, "button": b, "pixel": [x, y]}

    def type_text(self, text: str, press_enter: bool = False) -> dict[str, Any]:
        self.actions_log.append(("type_text", {"text": text, "press_enter": press_enter}))
        if self.simulate:
            return {"ok": True, "simulated": True, "length": len(text)}
        import pyautogui  # type: ignore

        if any(ord(ch) > 127 for ch in text):
            import pyperclip  # type: ignore

            pyperclip.copy(text)
            pyautogui.hotkey("ctrl", "v")
        else:
            pyautogui.write(text, interval=0.02)
        if press_enter:
            pyautogui.press("enter")
        return {"ok": True, "length": len(text), "enter": press_enter}

    def press_key(self, key: str) -> dict[str, Any]:
        k = key.strip().lower()
        self.actions_log.append(("press_key", {"key": k}))
        if not self.simulate:
            import pyautogui  # type: ignore

            pyautogui.press(k)
        return {"ok": True, "key": k}

    def hotkey(self, shortcut: str) -> dict[str, Any]:
        cleaned = shortcut.strip().lower()
        keys = SHORTCUT_MAP.get(cleaned) or [k.strip() for k in re.split(r"[+\s]+", cleaned) if k.strip()]
        self.actions_log.append(("hotkey", {"keys": keys}))
        if not keys:
            return {"ok": False, "error": f"無效快捷鍵：{shortcut}"}
        if not self.simulate:
            import pyautogui  # type: ignore

            if len(keys) == 1:
                pyautogui.press(keys[0])
            else:
                pyautogui.hotkey(*keys)
        return {"ok": True, "keys": keys}

    def scroll(self, direction: str = "down", amount: str = "medium") -> dict[str, Any]:
        mag = {"small": 240, "一點": 240, "medium": 520, "large": 1000, "多一點": 1000, "page": 1400, "一頁": 1400}.get(
            str(amount).strip().lower(), 520
        )
        d = {"上": "up", "往上": "up", "up": "up", "下": "down", "往下": "down", "down": "down", "左": "left", "右": "right"}.get(
            direction.strip().lower(), "down"
        )
        self.actions_log.append(("scroll", {"direction": d, "amount": mag}))
        if not self.simulate:
            import pyautogui  # type: ignore

            if d == "up":
                pyautogui.scroll(mag)
            elif d == "down":
                pyautogui.scroll(-mag)
            elif d == "left":
                pyautogui.hscroll(-mag)
            elif d == "right":
                pyautogui.hscroll(mag)
        return {"ok": True, "direction": d, "amount": mag}

    def open_app(self, name: str) -> dict[str, Any]:
        cmd = APP_MAP.get(name.strip().lower(), ["cmd", "/c", "start", "", name.strip()])
        self.actions_log.append(("open_app", {"name": name, "cmd": cmd}))
        if not self.simulate:
            subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return {"ok": True, "opened": name}

    def show_grid(self, zoom_cell: str = "") -> dict[str, Any]:
        w, h = self.screen_size()
        if zoom_cell.strip():
            self.grid.zoom(zoom_cell)
        else:
            self.grid.reset(w, h)
        self.grid.show()
        return {"ok": True, "zoomed": zoom_cell.upper() or None}

    def hide_grid(self) -> dict[str, Any]:
        self.grid.hide()
        return {"ok": True}

    def click_grid(self, cell: str, button: str = "click") -> dict[str, Any]:
        x, y = self.grid.cell_center_px(cell)
        res = self._click_px(x, y, button)
        self.grid.hide()
        return {**res, "cell": cell.upper()}

    async def click_target(self, description: str, button: str = "click") -> dict[str, Any]:
        from google.genai import types  # type: ignore

        png_bytes, w, h = await asyncio.to_thread(self.take_screenshot_png)
        prompt = (
            f"在截圖中找出最符合「{description}」的 UI 元素中心座標。"
            '只回傳 JSON：{"found": true, "x": 0到999整數, "y": 0到999整數, "label": "名稱"} '
            '或 {"found": false, "reason": "原因"}'
        )
        client = self._get_client()
        resp = await asyncio.to_thread(
            client.models.generate_content,
            model=VISION_MODEL,
            contents=[
                types.Content(
                    role="user",
                    parts=[
                        types.Part.from_text(text=prompt),
                        types.Part.from_bytes(data=png_bytes, mime_type="image/png"),
                    ],
                )
            ],
            config=types.GenerateContentConfig(temperature=0.0),
        )
        raw = (getattr(resp, "text", None) or "").strip()
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if not m:
            return {"ok": False, "error": f"解析失敗：{raw[:100]}"}
        data = json.loads(m.group(0))
        if not data.get("found"):
            return {"ok": False, "found": False, "reason": data.get("reason", "找不到目標")}
        px = min(w - 1, max(0, int(round(int(data["x"]) / 1000.0 * w))))
        py = min(h - 1, max(0, int(round(int(data["y"]) / 1000.0 * h))))
        res = await asyncio.to_thread(self._click_px, px, py, button)
        return {**res, "label": data.get("label", description)}


def build_tool_declarations() -> list[dict[str, Any]]:
    def _fn(name: str, desc: str, props: dict[str, Any] | None = None, req: list[str] | None = None) -> dict[str, Any]:
        d: dict[str, Any] = {
            "name": name,
            "description": desc,
            "behavior": "NON_BLOCKING",
            "parameters": {"type": "OBJECT", "properties": props or {}},
        }
        if req:
            d["parameters"]["required"] = req
        return d

    return [
        {
            "function_declarations": [
                _fn("type_text", "輸入中英文文字到目前游標焦點", {"text": {"type": "STRING"}, "press_enter": {"type": "BOOLEAN"}}, ["text"]),
                _fn("press_key", "按單鍵（enter, esc, backspace, tab, space, up, down, left, right）", {"key": {"type": "STRING"}}, ["key"]),
                _fn("hotkey", "按常用快捷鍵（複製/貼上/復原/全選/存檔/切換視窗/上一頁/回到桌面 或 ctrl+c）", {"shortcut": {"type": "STRING"}}, ["shortcut"]),
                _fn("scroll", "上下左右捲動畫面", {"direction": {"type": "STRING"}, "amount": {"type": "STRING"}}),
                _fn("open_app", "開啟 Windows 應用程式（Chrome/記事本/檔案總管/小算盤/設定等）", {"name": {"type": "STRING"}}, ["name"]),
                _fn("show_grid", "顯示透明 A1-F6 螢幕格線（可填 zoom_cell 放大該格）", {"zoom_cell": {"type": "STRING"}}),
                _fn("hide_grid", "隱藏螢幕格線"),
                _fn("click_grid", "點擊指定格線編號（例如 C4）", {"cell": {"type": "STRING"}, "button": {"type": "STRING"}}, ["cell"]),
                _fn("click_target", "截圖單步視覺點擊畫面上的指定按鈕或連結", {"description": {"type": "STRING"}, "button": {"type": "STRING"}}, ["description"]),
            ]
        }
    ]


async def dispatch_tool(ctrl: DesktopController, name: str, args: dict[str, Any]) -> dict[str, Any]:
    t0 = time.perf_counter()
    try:
        if name == "type_text":
            res = ctrl.type_text(**args)
        elif name == "press_key":
            res = ctrl.press_key(**args)
        elif name == "hotkey":
            res = ctrl.hotkey(**args)
        elif name == "scroll":
            res = ctrl.scroll(**args)
        elif name == "open_app":
            res = ctrl.open_app(**args)
        elif name == "show_grid":
            res = ctrl.show_grid(**args)
        elif name == "hide_grid":
            res = ctrl.hide_grid()
        elif name == "click_grid":
            res = ctrl.click_grid(**args)
        elif name == "click_target":
            res = await ctrl.click_target(**args)
        else:
            res = {"ok": False, "error": f"未知工具：{name}"}
    except Exception as exc:
        res = {"ok": False, "error": str(exc)}
    ms = int((time.perf_counter() - t0) * 1000)
    print(f"[工具] {name}({args}) -> {res} ({ms}ms)", flush=True)
    return res


def run_local_self_test() -> None:
    """免 API Key 本機實測：驗證截圖、透明 A1-F6 格線、捲動與中文打字。"""
    ctrl = DesktopController(simulate=False)
    ctrl.grid.start_ui()
    print(f"=== {ASSISTANT_NAME} 本機免 API Key 測試 ===")
    w, h = ctrl.screen_size()
    print(f"1) 螢幕解析度：{w} x {h}")

    t0 = time.perf_counter()
    png, sw, sh = ctrl.take_screenshot_png()
    print(f"2) 截圖測試成功：{sw}x{sh}, {len(png) // 1024} KB（耗時 {int((time.perf_counter()-t0)*1000)}ms）")

    input("3) 按 Enter 顯示透明 A1–F6 螢幕格線（3 秒後自動隱藏）...")
    ctrl.show_grid()
    time.sleep(3.0)
    ctrl.hide_grid()
    print("   格線顯示與隱藏完成！")

    ans = input("4) 要測試自動開啟『記事本』並輸入一句繁體中文嗎？[y/N]: ").strip().lower()
    if ans == "y":
        ctrl.open_app("記事本")
        time.sleep(1.2)
        ctrl.type_text(f"{ASSISTANT_NAME} 本機免手觸測試成功！", press_enter=True)
        print("   已完成記事本中文輸入測試！")

    ctrl.grid.stop_ui()
    print("=== 測試結束 ===")


async def run_live_voice_tester() -> None:
    """啟動即直接連線 Gemini Live，開口實測全語音控電腦。"""
    from google import genai  # type: ignore
    from google.genai import types  # type: ignore
    import sounddevice as sd  # type: ignore

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("請先設定環境變數 GEMINI_API_KEY（或在執行前輸入 set GEMINI_API_KEY=你的金鑰）。")

    ctrl = DesktopController(api_key=api_key, simulate=False)
    ctrl.grid.start_ui()

    loop = asyncio.get_running_loop()
    mic_q: asyncio.Queue[bytes] = asyncio.Queue(maxsize=100)
    play_q: queue.Queue[bytes] = queue.Queue(maxsize=400)
    play_buf = bytearray()

    def clear_audio() -> None:
        play_buf.clear()
        while not play_q.empty():
            try:
                play_q.get_nowait()
            except queue.Empty:
                break

    def in_cb(indata: bytes, frames: int, t: Any, status: Any) -> None:
        data = bytes(indata)
        loop.call_soon_threadsafe(lambda: mic_q.put_nowait(data) if not mic_q.full() else None)

    def out_cb(outdata: bytearray, frames: int, t: Any, status: Any) -> None:
        need = frames * 2
        while len(play_buf) < need:
            try:
                play_buf.extend(play_q.get_nowait())
            except queue.Empty:
                break
        if len(play_buf) >= need:
            outdata[:] = play_buf[:need]
            del play_buf[:need]
        else:
            n = len(play_buf)
            outdata[:n] = play_buf
            outdata[n:] = b"\x00" * (need - n)
            play_buf.clear()

    in_stream = sd.RawInputStream(samplerate=16000, blocksize=1280, channels=1, dtype="int16", callback=in_cb)
    out_stream = sd.RawOutputStream(samplerate=24000, blocksize=960, channels=1, dtype="int16", callback=out_cb)
    in_stream.start()
    out_stream.start()

    client = genai.Client(
        api_key=api_key,
        http_options={
            "api_version": "v1beta",
            "base_url": "https://generativelanguage.googleapis.com",
        },
    )
    live_config = {
        "http_options": {
            "api_version": "v1beta",
            "base_url": "https://generativelanguage.googleapis.com",
        },
        "response_modalities": ["AUDIO"],
        "system_instruction": SYSTEM_PROMPT,
        "tools": build_tool_declarations(),
        "speech_config": {"voice_config": {"prebuilt_voice_config": {"voice_name": VOICE_NAME}}},
        "input_audio_transcription": {},
        "output_audio_transcription": {},
        "realtime_input_config": {
            "automatic_activity_detection": {"disabled": False, "prefix_padding_ms": 40, "silence_duration_ms": 650}
        },
    }

    print("==============================================")
    print(f"  「{ASSISTANT_NAME}」純語音測試器已上線（{LIVE_MODEL}）")
    print(f"  直接對麥克風說：『{ASSISTANT_NAME}，打開記事本』『顯示格線』『往下滑』")
    print("  按 Ctrl+C 結束測試")
    print("==============================================")

    try:
        async with client.aio.live.connect(model=LIVE_MODEL, config=live_config) as session:
            async def uplink() -> None:
                while True:
                    chunk = await mic_q.get()
                    await session.send_realtime_input(audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000"))

            async def downlink() -> None:
                while True:
                    received_any = False
                    async for msg in session.receive():
                        received_any = True
                        sc = getattr(msg, "server_content", None)
                        if sc:
                            if getattr(sc, "interrupted", False):
                                clear_audio()
                            itx = getattr(sc, "input_transcription", None)
                            if itx and getattr(itx, "text", None):
                                print(f"[你] {itx.text}", flush=True)
                            otx = getattr(sc, "output_transcription", None)
                            if otx and getattr(otx, "text", None):
                                print(f"[{ASSISTANT_NAME}] {otx.text}", flush=True)
                            mt = getattr(sc, "model_turn", None)
                            if mt and getattr(mt, "parts", None):
                                for p in mt.parts:
                                    idata = getattr(p, "inline_data", None)
                                    if idata and getattr(idata, "data", None):
                                        play_q.put_nowait(idata.data)

                        tc = getattr(msg, "tool_call", None)
                        if tc and getattr(tc, "function_calls", None):
                            async def _run_calls(fcs: list[Any]) -> None:
                                resps = []
                                for fc in fcs:
                                    out = await dispatch_tool(ctrl, fc.name, dict(fc.args or {}))
                                    resps.append(types.FunctionResponse(name=fc.name, id=getattr(fc, "id", None), response=out))
                                await session.send_tool_response(function_responses=resps)

                            asyncio.create_task(_run_calls(list(tc.function_calls)))
                    if not received_any:
                        break

            await asyncio.gather(uplink(), downlink())
    except KeyboardInterrupt:
        print(f"\n[{ASSISTANT_NAME}] 測試結束。")
    finally:
        clear_audio()
        in_stream.stop()
        in_stream.close()
        out_stream.stop()
        out_stream.close()
        ctrl.grid.stop_ui()


def main() -> None:
    parser = argparse.ArgumentParser(description=f"{ASSISTANT_NAME} — 極簡 Windows 純語音控電腦測試器")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--test-local", action="store_true", help="免 API Key，直接測試截圖、透明格線與中文打字")
    group.add_argument("--live", action="store_true", help="連線 Gemini Live 實測全語音控電腦")
    args = parser.parse_args()

    if args.test_local:
        run_local_self_test()
    else:
        asyncio.run(run_live_voice_tester())


if __name__ == "__main__":
    main()
