"""Hands-free screen coordinate grid math + Windows click-through transparent HUD/grid overlay.

Allows 100% hands-free pixel-accurate mouse control by voice:
- Say "顯示格線" -> draws A1..F6 translucent grid over the screen (never steals window focus).
- Say "點 C4" / "雙擊 B2" / "右鍵 E5" / "從 A2 拖到 D4" -> converts cell center to pixels and clicks.
- Say "放大 C4" -> zooms a sub-grid inside cell C4 for tiny UI targets.
"""

from __future__ import annotations

import math
import queue
import sys
import threading
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class GridRegion:
    """Bounding box on screen in pixel coordinates."""

    left: int
    top: int
    width: int
    height: int


class ScreenGridMapper:
    """Pure math mapper converting cell labels (e.g. 'C4') to screen pixels with zoom support."""

    def __init__(
        self,
        screen_width: int = 1920,
        screen_height: int = 1080,
        rows: int = 6,
        cols: int = 6,
    ) -> None:
        self.screen_width = screen_width
        self.screen_height = screen_height
        self.rows = max(2, min(26, rows))
        self.cols = max(2, min(26, cols))
        self.active_region = GridRegion(0, 0, screen_width, screen_height)
        self.visible = False

    def reset(self, screen_width: int | None = None, screen_height: int | None = None) -> None:
        if screen_width is not None:
            self.screen_width = screen_width
        if screen_height is not None:
            self.screen_height = screen_height
        self.active_region = GridRegion(0, 0, self.screen_width, self.screen_height)

    def row_labels(self) -> list[str]:
        return [chr(ord("A") + i) for i in range(self.rows)]

    def parse_cell(self, cell_label: str) -> tuple[int, int]:
        """Parse labels like 'A1', 'c4', 'F6' (or 1-based numeric cell index '1'..'36') into 0-based (row_idx, col_idx)."""
        cleaned = str(cell_label).strip().upper().replace(" ", "")
        if cleaned.isdigit():
            idx = int(cleaned) - 1
            total = self.rows * self.cols
            if 0 <= idx < total:
                return idx // self.cols, idx % self.cols
            # Support 10x10 percentage-style two-digit cell numbers like '45' -> row 4, col 5 if > total
            if len(cleaned) == 2:
                r10 = min(self.rows - 1, int(cleaned[0]) * self.rows // 10)
                c10 = min(self.cols - 1, int(cleaned[1]) * self.cols // 10)
                return r10, c10
            raise ValueError(f"格線編號超出範圍：{cell_label}")
        if len(cleaned) < 2 or not cleaned[0].isalpha() or not cleaned[1:].isdigit():
            raise ValueError(f"無效的格線座標：{cell_label}（格式應為 A1 到 {self.row_labels()[-1]}{self.cols}）")
        row_idx = ord(cleaned[0]) - ord("A")
        col_idx = int(cleaned[1:]) - 1
        if not (0 <= row_idx < self.rows and 0 <= col_idx < self.cols):
            raise ValueError(
                f"格線座標超出範圍：{cell_label}（有效範圍 A1–{self.row_labels()[-1]}{self.cols}）"
            )
        return row_idx, col_idx

    def cell_bounds(self, cell_label: str) -> GridRegion:
        """Return pixel bounding box of a cell inside the current active region."""
        row_idx, col_idx = self.parse_cell(cell_label)
        cell_w = self.active_region.width / self.cols
        cell_h = self.active_region.height / self.rows
        left = int(round(self.active_region.left + col_idx * cell_w))
        top = int(round(self.active_region.top + row_idx * cell_h))
        return GridRegion(
            left=left,
            top=top,
            width=max(1, int(math.ceil(cell_w))),
            height=max(1, int(math.ceil(cell_h))),
        )

    def cell_center(self, cell_label: str) -> tuple[int, int]:
        """Return (x, y) pixel center of the requested grid cell."""
        box = self.cell_bounds(cell_label)
        cx = min(self.screen_width - 1, max(0, box.left + box.width // 2))
        cy = min(self.screen_height - 1, max(0, box.top + box.height // 2))
        return cx, cy

    def cell_normalized_center(self, cell_label: str) -> tuple[int, int]:
        """Return (norm_x, norm_y) in 0..999 space compatible with DesktopDriver."""
        cx, cy = self.cell_center(cell_label)
        nx = min(999, max(0, int(round((cx / max(1, self.screen_width)) * 1000))))
        ny = min(999, max(0, int(round((cy / max(1, self.screen_height)) * 1000))))
        return nx, ny

    def zoom_into(self, cell_label: str) -> GridRegion:
        """Subdivide a single cell into a new A1..F6 sub-grid for pinpoint clicking."""
        self.active_region = self.cell_bounds(cell_label)
        return self.active_region


class HandsFreeOverlay:
    """Optional Windows click-through transparent HUD pill + A1..F6 screen grid overlay.

    Runs Tkinter in a dedicated background UI thread so it never blocks asyncio.
    On non-Windows or headless systems, operates cleanly as a no-op state tracker.
    """

    def __init__(self, mapper: ScreenGridMapper, enabled: bool = True) -> None:
        self.mapper = mapper
        self.enabled = enabled and sys.platform == "win32"
        self.status_text = "J.A.R.V.I.S. 待命中"
        self._cmd_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._started = False

    def start(self) -> None:
        if not self.enabled or self._started:
            return
        self._started = True
        self._thread = threading.Thread(target=self._ui_loop, name="jarvis-hud", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._started:
            self._cmd_queue.put(("quit", None))
            self._started = False

    def set_status(self, status: str) -> None:
        self.status_text = status
        if self._started:
            self._cmd_queue.put(("status", status))

    def show_grid(self, region: GridRegion | None = None) -> None:
        self.mapper.visible = True
        if region is not None:
            self.mapper.active_region = region
        if self._started:
            self._cmd_queue.put(("show_grid", self.mapper.active_region))

    def hide_grid(self) -> None:
        self.mapper.visible = False
        if self._started:
            self._cmd_queue.put(("hide_grid", None))

    def _ui_loop(self) -> None:  # pragma: no cover - Windows desktop GUI thread
        try:
            import ctypes
            import tkinter as tk

            root = tk.Tk()
            root.title("J.A.R.V.I.S. HUD")
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            root.attributes("-alpha", 0.85)
            root.configure(bg="#0B1220")

            sw = root.winfo_screenwidth()
            sh = root.winfo_screenheight()
            self.mapper.reset(sw, sh)

            pill_w, pill_h = 380, 34
            root.geometry(f"{pill_w}x{pill_h}+{(sw - pill_w) // 2}+8")
            label = tk.Label(
                root,
                text=self.status_text,
                fg="#38BDF8",
                bg="#0B1220",
                font=("Segoe UI", 10, "bold"),
            )
            label.pack(fill=tk.BOTH, expand=True)

            # Make HUD click-through & no-activate on Windows so it never steals focus.
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_NOACTIVATE = 0x08000000
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
            )

            grid_win: tk.Toplevel | None = None

            def _draw_grid(region: GridRegion) -> None:
                nonlocal grid_win
                if grid_win is not None:
                    grid_win.destroy()
                grid_win = tk.Toplevel(root)
                grid_win.overrideredirect(True)
                grid_win.attributes("-topmost", True)
                grid_win.attributes("-alpha", 0.42)
                grid_win.geometry(f"{region.width}x{region.height}+{region.left}+{region.top}")
                canvas = tk.Canvas(grid_win, bg="#000000", highlightthickness=0)
                canvas.pack(fill=tk.BOTH, expand=True)

                cell_w = region.width / self.mapper.cols
                cell_h = region.height / self.mapper.rows
                for r in range(self.mapper.rows):
                    y0 = r * cell_h
                    canvas.create_line(0, y0, region.width, y0, fill="#38BDF8", width=1)
                    for c in range(self.mapper.cols):
                        x0 = c * cell_w
                        if r == 0:
                            canvas.create_line(x0, 0, x0, region.height, fill="#38BDF8", width=1)
                        tag = f"{chr(ord('A') + r)}{c + 1}"
                        canvas.create_text(
                            x0 + cell_w / 2,
                            y0 + cell_h / 2,
                            text=tag,
                            fill="#FACC15",
                            font=("Consolas", 14, "bold"),
                        )

                ghwnd = ctypes.windll.user32.GetParent(grid_win.winfo_id())
                gstyle = ctypes.windll.user32.GetWindowLongW(ghwnd, GWL_EXSTYLE)
                ctypes.windll.user32.SetWindowLongW(
                    ghwnd, GWL_EXSTYLE, gstyle | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
                )

            def _poll() -> None:
                nonlocal grid_win
                while True:
                    try:
                        cmd, payload = self._cmd_queue.get_nowait()
                    except queue.Empty:
                        break
                    if cmd == "quit":
                        if grid_win is not None:
                            grid_win.destroy()
                        root.destroy()
                        return
                    if cmd == "status":
                        label.config(text=str(payload))
                    elif cmd == "show_grid":
                        _draw_grid(payload)
                    elif cmd == "hide_grid":
                        if grid_win is not None:
                            grid_win.destroy()
                            grid_win = None
                root.after(60, _poll)

            root.after(60, _poll)
            root.mainloop()
        except Exception:
            return
