"""Cross-platform desktop driver interface + Windows native mss/PyAutoGUI implementation.

Handles Gemini Computer Use's 0..999 normalized coordinate space and maps every
ENVIRONMENT_DESKTOP command to concrete OS input actions.
"""

from __future__ import annotations

import io
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from PIL import Image


def denormalize_coord(norm_x: int | float, norm_y: int | float, width: int, height: int) -> tuple[int, int]:
    """Convert Gemini Computer Use normalized coordinates (0..999) to screen pixels."""
    clamped_x = max(0.0, min(999.0, float(norm_x)))
    clamped_y = max(0.0, min(999.0, float(norm_y)))
    px = int(round((clamped_x / 1000.0) * width))
    py = int(round((clamped_y / 1000.0) * height))
    return min(width - 1, max(0, px)), min(height - 1, max(0, py))


@dataclass
class ScreenshotFrame:
    png_bytes: bytes
    width: int
    height: int


class DesktopDriver(ABC):
    """Abstract desktop automation driver for Computer Use loops."""

    @abstractmethod
    def screen_size(self) -> tuple[int, int]:
        """Return (width, height) in pixels."""

    @abstractmethod
    def take_screenshot(self) -> ScreenshotFrame:
        """Capture the current desktop screen as PNG bytes."""

    @abstractmethod
    def execute_action(self, action_name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Execute a single Gemini ENVIRONMENT_DESKTOP action."""


class WindowsDesktopDriver(DesktopDriver):
    """Native Windows 10/11 desktop driver using mss (fast capture) and PyAutoGUI."""

    def __init__(self, fail_safe: bool = True, pause_seconds: float = 0.08) -> None:
        self.fail_safe = fail_safe
        self.pause_seconds = pause_seconds
        self._pyautogui: Any = None
        self._mss: Any = None

    def _ensure_libs(self) -> tuple[Any, Any]:
        if self._pyautogui is None:
            import pyautogui  # type: ignore

            pyautogui.FAILSAFE = self.fail_safe
            pyautogui.PAUSE = self.pause_seconds
            self._pyautogui = pyautogui
        if self._mss is None:
            import mss  # type: ignore

            self._mss = mss
        return self._pyautogui, self._mss

    def screen_size(self) -> tuple[int, int]:
        pyautogui, _ = self._ensure_libs()
        size = pyautogui.size()
        return int(size.width), int(size.height)

    def take_screenshot(self) -> ScreenshotFrame:
        _, mss_mod = self._ensure_libs()
        with mss_mod.mss() as sct:
            monitor = sct.monitors[1]  # Primary display
            raw = sct.grab(monitor)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            return ScreenshotFrame(
                png_bytes=buf.getvalue(),
                width=int(raw.width),
                height=int(raw.height),
            )

    def execute_action(self, action_name: str, args: dict[str, Any]) -> dict[str, Any]:
        pyautogui, _ = self._ensure_libs()
        width, height = self.screen_size()

        if action_name in {"click", "double_click", "triple_click", "right_click", "middle_click"}:
            px, py = denormalize_coord(args["x"], args["y"], width, height)
            if action_name == "click":
                pyautogui.click(px, py)
            elif action_name == "double_click":
                pyautogui.doubleClick(px, py)
            elif action_name == "triple_click":
                pyautogui.tripleClick(px, py)
            elif action_name == "right_click":
                pyautogui.rightClick(px, py)
            elif action_name == "middle_click":
                pyautogui.middleClick(px, py)
            return {"ok": True, "action": action_name, "pixel": [px, py]}

        if action_name == "move_mouse":
            px, py = denormalize_coord(args["x"], args["y"], width, height)
            pyautogui.moveTo(px, py)
            return {"ok": True, "action": action_name, "pixel": [px, py]}

        if action_name == "mouse_down":
            px, py = denormalize_coord(args["x"], args["y"], width, height)
            pyautogui.mouseDown(px, py)
            return {"ok": True, "action": action_name, "pixel": [px, py]}

        if action_name == "mouse_up":
            px, py = denormalize_coord(args["x"], args["y"], width, height)
            pyautogui.mouseUp(px, py)
            return {"ok": True, "action": action_name, "pixel": [px, py]}

        if action_name == "drag":
            sx, sy = denormalize_coord(args["start_x"], args["start_y"], width, height)
            ex, ey = denormalize_coord(args["end_x"], args["end_y"], width, height)
            pyautogui.moveTo(sx, sy)
            pyautogui.dragTo(ex, ey, duration=0.35, button="left")
            return {"ok": True, "action": action_name, "from": [sx, sy], "to": [ex, ey]}

        if action_name == "scroll":
            px, py = denormalize_coord(args.get("x", 500), args.get("y", 500), width, height)
            pyautogui.moveTo(px, py)
            direction = str(args.get("direction", "down")).lower()
            amount = int(args.get("amount", args.get("magnitude", 400)))
            if direction == "up":
                pyautogui.scroll(abs(amount))
            elif direction == "down":
                pyautogui.scroll(-abs(amount))
            elif direction == "left":
                pyautogui.hscroll(-abs(amount))
            elif direction == "right":
                pyautogui.hscroll(abs(amount))
            return {"ok": True, "action": action_name, "direction": direction, "amount": amount}

        if action_name == "type_text":
            text = str(args.get("text", ""))
            # Use clipboard paste for non-ASCII (e.g. Traditional Chinese) so Windows IME works reliably.
            if any(ord(ch) > 127 for ch in text):
                import pyperclip  # type: ignore

                pyperclip.copy(text)
                pyautogui.hotkey("ctrl", "v")
            else:
                pyautogui.write(text, interval=0.02)
            if args.get("press_enter"):
                pyautogui.press("enter")
            return {"ok": True, "action": action_name, "length": len(text)}

        if action_name == "press_key":
            key = _normalize_key_name(str(args["key"]))
            pyautogui.press(key)
            return {"ok": True, "action": action_name, "key": key}

        if action_name == "key_down":
            key = _normalize_key_name(str(args["key"]))
            pyautogui.keyDown(key)
            return {"ok": True, "action": action_name, "key": key}

        if action_name == "key_up":
            key = _normalize_key_name(str(args["key"]))
            pyautogui.keyUp(key)
            return {"ok": True, "action": action_name, "key": key}

        if action_name == "hotkey":
            keys = [_normalize_key_name(str(k)) for k in args.get("keys", [])]
            if keys:
                pyautogui.hotkey(*keys)
            return {"ok": True, "action": action_name, "keys": keys}

        if action_name == "wait":
            secs = max(0.1, min(10.0, float(args.get("seconds", 1))))
            time.sleep(secs)
            return {"ok": True, "action": action_name, "seconds": secs}

        if action_name == "take_screenshot":
            return {"ok": True, "action": action_name}

        return {"ok": False, "error": f"不支援的桌面操作：{action_name}"}


def _normalize_key_name(key: str) -> str:
    """Map Gemini key names to PyAutoGUI key names."""
    mapping = {
        "return": "enter",
        "control": "ctrl",
        "escape": "esc",
        "super": "win",
        "meta": "win",
        "command": "win",
        "arrowup": "up",
        "arrowdown": "down",
        "arrowleft": "left",
        "arrowright": "right",
        "pageup": "pageup",
        "pagedown": "pagedown",
    }
    cleaned = key.strip().lower()
    return mapping.get(cleaned, cleaned)


@dataclass
class MockDesktopDriver(DesktopDriver):
    """In-memory mock desktop driver for cross-platform automated testing."""

    width: int = 1920
    height: int = 1080
    executed_actions: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def screen_size(self) -> tuple[int, int]:
        return self.width, self.height

    def take_screenshot(self) -> ScreenshotFrame:
        img = Image.new("RGB", (64, 36), color=(18, 28, 42))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return ScreenshotFrame(png_bytes=buf.getvalue(), width=self.width, height=self.height)

    def execute_action(self, action_name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.executed_actions.append((action_name, dict(args)))
        result: dict[str, Any] = {"ok": True, "action": action_name}
        if "x" in args and "y" in args:
            px, py = denormalize_coord(args["x"], args["y"], self.width, self.height)
            result["pixel"] = [px, py]
        return result
