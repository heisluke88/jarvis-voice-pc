"""Hands-free voice mouse & keyboard direct controller + single-shot visual click.

Eliminates the need to ever touch a physical keyboard or mouse:
- Instant voice dictation typing (CJK-safe via clipboard) & text editing shortcuts
- Instant scrolling, navigation, window switching, and hotkeys
- Precision grid clicking ('顯示格線' -> '點 C4' / '放大 C4' / '從 A2 拖到 D5')
- Fast single-shot semantic visual clicking ('點右上角的設定按鈕') without slow multi-step loops
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from jarvis.config import JarvisConfig
from jarvis.control.desktop_driver import DesktopDriver
from jarvis.control.screen_grid import HandsFreeOverlay, ScreenGridMapper

# Friendly voice command shortcuts -> Windows key combinations.
VOICE_SHORTCUTS: dict[str, list[str]] = {
    "copy": ["ctrl", "c"],
    "複製": ["ctrl", "c"],
    "paste": ["ctrl", "v"],
    "貼上": ["ctrl", "v"],
    "cut": ["ctrl", "x"],
    "剪下": ["ctrl", "x"],
    "undo": ["ctrl", "z"],
    "復原": ["ctrl", "z"],
    "redo": ["ctrl", "y"],
    "重做": ["ctrl", "y"],
    "select_all": ["ctrl", "a"],
    "全選": ["ctrl", "a"],
    "save": ["ctrl", "s"],
    "存檔": ["ctrl", "s"],
    "find": ["ctrl", "f"],
    "搜尋": ["ctrl", "f"],
    "new_tab": ["ctrl", "t"],
    "新分頁": ["ctrl", "t"],
    "close_tab": ["ctrl", "w"],
    "關閉分頁": ["ctrl", "w"],
    "reopen_tab": ["ctrl", "shift", "t"],
    "還原分頁": ["ctrl", "shift", "t"],
    "next_tab": ["ctrl", "tab"],
    "下一個分頁": ["ctrl", "tab"],
    "prev_tab": ["ctrl", "shift", "tab"],
    "上一個分頁": ["ctrl", "shift", "tab"],
    "back": ["alt", "left"],
    "上一頁": ["alt", "left"],
    "forward": ["alt", "right"],
    "下一頁": ["alt", "right"],
    "refresh": ["f5"],
    "重新整理": ["f5"],
    "switch_window": ["alt", "tab"],
    "切換視窗": ["alt", "tab"],
    "close_window": ["alt", "f4"],
    "關閉視窗": ["alt", "f4"],
    "show_desktop": ["win", "d"],
    "回到桌面": ["win", "d"],
    "lock_screen": ["win", "l"],
    "鎖定電腦": ["win", "l"],
    "task_view": ["win", "tab"],
    "工作檢視": ["win", "tab"],
    "screenshot": ["win", "shift", "s"],
    "截圖": ["win", "shift", "s"],
    "delete_line": ["ctrl", "a", "backspace"],
}


class HandsFreeInputController:
    """Provides low-latency voice replacements for every keyboard and mouse action."""

    def __init__(
        self,
        config: JarvisConfig,
        driver: DesktopDriver,
        overlay: HandsFreeOverlay | None = None,
        genai_client: Any | None = None,
        guardrails: Any | None = None,
    ) -> None:
        self.config = config
        self.driver = driver
        width, height = driver.screen_size()
        self.grid = ScreenGridMapper(screen_width=width, screen_height=height, rows=6, cols=6)
        self.overlay = overlay or HandsFreeOverlay(self.grid, enabled=True)
        self._client = genai_client
        self.guardrails = guardrails

    def _get_client(self) -> Any:
        if self._client is None:
            from google import genai  # type: ignore

            self._client = genai.Client(
                api_key=self.config.gemini_api_key,
                http_options={"api_version": "v1beta"},
            )
        return self._client

    # --- Voice Keyboard Replacement ---

    def voice_type_text(self, text: str, press_enter: bool = False) -> dict[str, Any]:
        """Type dictated text (including Traditional Chinese) directly into the focused input."""
        return self.driver.execute_action(
            "type_text",
            {"text": text, "press_enter": press_enter},
        )

    def press_key_action(self, key: str, repeat: int = 1) -> dict[str, Any]:
        """Press a single key (enter, esc, backspace, tab, space, up, down, left, right, etc.)."""
        times = max(1, min(20, int(repeat)))
        last_res: dict[str, Any] = {}
        for _ in range(times):
            last_res = self.driver.execute_action("press_key", {"key": key})
        return {"ok": True, "key": key, "repeat": times, "last": last_res}

    def run_shortcut(self, shortcut: str) -> dict[str, Any]:
        """Trigger a named shortcut ('複製', '貼上', '切換視窗', '上一頁') or raw combo ('ctrl+shift+n')."""
        cleaned = shortcut.strip().lower()
        if cleaned in VOICE_SHORTCUTS:
            keys = VOICE_SHORTCUTS[cleaned]
        else:
            keys = [k.strip() for k in re.split(r"[+\s]+", cleaned) if k.strip()]
        if not keys:
            return {"ok": False, "error": f"無法辨識快捷鍵：{shortcut}"}
        if len(keys) == 1:
            return self.driver.execute_action("press_key", {"key": keys[0]})
        return self.driver.execute_action("hotkey", {"keys": keys})

    # --- Voice Mouse Scrolling & Grid Precision Control ---

    def scroll_screen(self, direction: str = "down", amount: str = "medium") -> dict[str, Any]:
        """Scroll up/down/left/right smoothly by natural magnitude (small/medium/large/page)."""
        magnitude_map = {
            "small": 220,
            "一點": 220,
            "medium": 520,
            "中等": 520,
            "large": 1000,
            "多一點": 1000,
            "page": 1400,
            "一頁": 1400,
        }
        pixels = magnitude_map.get(str(amount).strip().lower(), 520)
        if str(amount).isdigit():
            pixels = max(50, min(3000, int(amount)))

        dir_map = {
            "上": "up",
            "往上": "up",
            "up": "up",
            "下": "down",
            "往下": "down",
            "down": "down",
            "左": "left",
            "往左": "left",
            "left": "left",
            "右": "right",
            "往右": "right",
            "right": "right",
        }
        norm_dir = dir_map.get(direction.strip().lower(), "down")
        return self.driver.execute_action(
            "scroll",
            {"x": 500, "y": 500, "direction": norm_dir, "amount": pixels},
        )

    def show_screen_grid(self, zoom_cell: str = "") -> dict[str, Any]:
        """Show the translucent A1..F6 overlay grid (or zoom deeper into a specific cell)."""
        width, height = self.driver.screen_size()
        if zoom_cell.strip():
            region = self.grid.zoom_into(zoom_cell)
            self.overlay.show_grid(region)
            return {
                "ok": True,
                "zoomed_cell": zoom_cell.upper(),
                "message": f"已放大 {zoom_cell.upper()} 區域並重新劃分 A1–F6 細格，請說出要點的格線編號。",
            }
        self.grid.reset(width, height)
        self.overlay.show_grid(self.grid.active_region)
        return {
            "ok": True,
            "rows": self.grid.rows,
            "cols": self.grid.cols,
            "message": "已顯示 A1–F6 螢幕格線，直接說出編號即可點擊、右鍵、拖曳或放大。",
        }

    def hide_screen_grid(self) -> dict[str, Any]:
        self.overlay.hide_grid()
        return {"ok": True, "message": "已隱藏螢幕格線。"}

    def click_grid_cell(self, cell: str, button: str = "click", hide_after: bool = True) -> dict[str, Any]:
        """Click, double-click, right-click, or hover the exact center of a grid cell like 'C4'."""
        nx, ny = self.grid.cell_normalized_center(cell)
        action_map = {
            "click": "click",
            "left": "click",
            "左鍵": "click",
            "double": "double_click",
            "double_click": "double_click",
            "雙擊": "double_click",
            "right": "right_click",
            "right_click": "right_click",
            "右鍵": "right_click",
            "hover": "move_mouse",
            "move": "move_mouse",
            "移動": "move_mouse",
        }
        action = action_map.get(button.strip().lower(), "click")
        res = self.driver.execute_action(action, {"x": nx, "y": ny})
        if hide_after:
            self.overlay.hide_grid()
        return {**res, "cell": cell.upper(), "norm_coord": [nx, ny]}

    def drag_grid_cells(self, start_cell: str, end_cell: str, hide_after: bool = True) -> dict[str, Any]:
        """Drag from one grid cell to another hands-free (e.g., '從 A2 拖到 D5')."""
        sx, sy = self.grid.cell_normalized_center(start_cell)
        ex, ey = self.grid.cell_normalized_center(end_cell)
        res = self.driver.execute_action(
            "drag",
            {"start_x": sx, "start_y": sy, "end_x": ex, "end_y": ey},
        )
        if hide_after:
            self.overlay.hide_grid()
        return {**res, "from_cell": start_cell.upper(), "to_cell": end_cell.upper()}

    # --- Fast Single-Shot Semantic Visual Click ("點右上角那個設定齒輪") ---

    async def click_visual_target(
        self,
        target_description: str,
        button: str = "click",
    ) -> dict[str, Any]:
        """Take one screenshot, locate a described UI element via Gemini vision, and click it fast."""
        from google.genai import types  # type: ignore

        frame = await asyncio.to_thread(self.driver.take_screenshot)
        client = self._get_client()

        prompt = (
            f"請在螢幕截圖中找出最符合以下描述的 UI 元素中心位置：「{target_description}」。\n"
            "請嚴格只回傳 JSON（不要加 markdown 區塊），格式：\n"
            '{"found": true, "x": 0到999的整數, "y": 0到999的整數, "label": "找到的按鈕名稱"}\n'
            '如果畫面上找不到，請回傳：{"found": false, "reason": "簡短原因"}'
        )

        response = await asyncio.to_thread(
            client.models.generate_content,
            model=self.config.computer_use_model,
            contents=[
                types.Content(
                    role="user",
                    parts=[
                        types.Part.from_text(text=prompt),
                        types.Part.from_bytes(data=frame.png_bytes, mime_type="image/png"),
                    ],
                )
            ],
            config=types.GenerateContentConfig(temperature=0.0),
        )

        raw_text = (getattr(response, "text", None) or "").strip()
        match = re.search(r"\{.*\}", raw_text, re.DOTALL)
        if not match:
            return {"ok": False, "error": f"無法解析定位結果：{raw_text[:120]}"}
        data = json.loads(match.group(0))
        if not data.get("found"):
            return {
                "ok": False,
                "found": False,
                "reason": data.get("reason", "畫面上找不到指定元素"),
                "hint": "可改說「顯示格線」用編號精準點擊。",
            }

        nx, ny = int(data["x"]), int(data["y"])
        detected_label = str(data.get("label", target_description))
        if self.guardrails is not None:
            perm = await self.guardrails.authorize(
                "click_visual_target",
                {"target_description": target_description, "button": button},
                internal_context={"detected_label": detected_label, "norm_x": nx, "norm_y": ny},
            )
            if not perm.allowed:
                return {
                    "ok": False,
                    "blocked": perm.confirmation_method == "blocked",
                    "awaiting_mic_confirmation": perm.confirmation_method == "awaiting_mic_confirm",
                    "approval_id": perm.pending_approval_id,
                    "reason": perm.reason,
                }
            ok_win, err_win = self.guardrails.verify_window_unchanged(
                perm.bound_window, tool_name="click_visual_target"
            )
            if not ok_win:
                return {"ok": False, "aborted_window_changed": True, "reason": err_win}

        action_map = {
            "click": "click",
            "double_click": "double_click",
            "double": "double_click",
            "right_click": "right_click",
            "right": "right_click",
            "move_mouse": "move_mouse",
            "hover": "move_mouse",
        }
        action = action_map.get(button.strip().lower(), "click")
        res = await asyncio.to_thread(self.driver.execute_action, action, {"x": nx, "y": ny})
        return {
            **res,
            "found": True,
            "target": target_description,
            "label": detected_label,
            "norm_coord": [nx, ny],
        }
