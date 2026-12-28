"""Windows 10/11 native fast system controller (apps, windows, volume, clipboard, files, shell)."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from jarvis.brain.memory import MemoryStore

# Common Chinese & English app aliases -> Windows launch commands.
APP_ALIASES: dict[str, list[str]] = {
    "chrome": ["cmd", "/c", "start", "", "chrome"],
    "瀏覽器": ["cmd", "/c", "start", "", "chrome"],
    "edge": ["cmd", "/c", "start", "", "msedge"],
    "記事本": ["notepad.exe"],
    "notepad": ["notepad.exe"],
    "小算盤": ["calc.exe"],
    "calculator": ["calc.exe"],
    "檔案總管": ["explorer.exe"],
    "explorer": ["explorer.exe"],
    "終端機": ["wt.exe"],
    "terminal": ["wt.exe"],
    "powershell": ["powershell.exe"],
    "vscode": ["cmd", "/c", "start", "", "code"],
    "vs code": ["cmd", "/c", "start", "", "code"],
    "spotify": ["cmd", "/c", "start", "", "spotify:"],
    "line": ["cmd", "/c", "start", "", "line:"],
    "discord": ["cmd", "/c", "start", "", "discord:"],
    "設定": ["cmd", "/c", "start", "", "ms-settings:"],
    "settings": ["cmd", "/c", "start", "", "ms-settings:"],
}

# File categories for smart folder organization.
FILE_CATEGORY_MAP: dict[str, str] = {
    ".jpg": "圖片",
    ".jpeg": "圖片",
    ".png": "圖片",
    ".gif": "圖片",
    ".webp": "圖片",
    ".svg": "圖片",
    ".mp4": "影片",
    ".mkv": "影片",
    ".mov": "影片",
    ".avi": "影片",
    ".mp3": "音訊",
    ".wav": "音訊",
    ".flac": "音訊",
    ".pdf": "文件",
    ".doc": "文件",
    ".docx": "文件",
    ".xls": "試算表",
    ".xlsx": "試算表",
    ".csv": "試算表",
    ".ppt": "簡報",
    ".pptx": "簡報",
    ".txt": "文字與筆記",
    ".md": "文字與筆記",
    ".zip": "壓縮檔",
    ".rar": "壓縮檔",
    ".7z": "壓縮檔",
    ".exe": "安裝檔",
    ".msi": "安裝檔",
    ".py": "程式碼",
    ".js": "程式碼",
    ".ts": "程式碼",
    ".json": "程式碼",
}


class WindowsSystemController:
    """Fast-track system operations for Windows 10/11 (safely mockable on non-Windows)."""

    def __init__(
        self,
        memory: MemoryStore | None = None,
        dry_run: bool = False,
    ) -> None:
        self.memory = memory
        self.dry_run = dry_run

    @staticmethod
    def get_current_time() -> dict[str, str]:
        now = datetime.now()
        return {
            "local_time": now.strftime("%Y-%m-%d %H:%M:%S"),
            "weekday": now.strftime("%A"),
        }

    @staticmethod
    def get_system_status() -> dict[str, Any]:
        info: dict[str, Any] = {
            "os": f"{platform.system()} {platform.release()}",
            "machine": platform.machine(),
            "cwd": os.getcwd(),
            "time": datetime.now().strftime("%H:%M:%S"),
        }
        try:
            usage = shutil.disk_usage(Path.home())
            info["home_disk_free_gb"] = round(usage.free / (1024**3), 1)
        except OSError:
            pass
        return info

    def open_application(self, app_name: str, target: str = "") -> dict[str, Any]:
        """Launch a Windows application or URL by friendly Chinese/English name."""
        key = app_name.strip().lower()
        if self.memory:
            self.memory.record_habit("open_app", app_name.strip())

        cmd = list(APP_ALIASES.get(key, ["cmd", "/c", "start", "", app_name.strip()]))
        if target:
            cmd.append(target)

        if self.dry_run or sys.platform != "win32":
            return {
                "launched": app_name,
                "command": cmd,
                "simulated": True,
                "message": f"（模擬模式）已準備啟動 {app_name}",
            }

        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(cmd, creationflags=creation_flags)
        return {"launched": app_name, "target": target, "message": f"已開啟 {app_name}"}

    def list_windows(self) -> dict[str, Any]:
        """List currently open desktop windows."""
        if self.dry_run or sys.platform != "win32":
            return {"windows": [], "note": "視窗列舉需在 Windows 桌面環境執行"}
        try:
            import pygetwindow as gw  # type: ignore

            titles = [w.title for w in gw.getAllWindows() if w.title and w.visible]
            return {"windows": titles[:30], "count": len(titles)}
        except Exception as exc:
            return {"windows": [], "error": str(exc)}

    def focus_or_snap_window(self, title_keyword: str, layout: str = "focus") -> dict[str, Any]:
        """Focus, maximize, minimize, or snap a window left/right on Windows."""
        layout = layout.strip().lower()
        if self.dry_run or sys.platform != "win32":
            return {
                "simulated": True,
                "window": title_keyword,
                "layout": layout,
                "message": f"（模擬模式）視窗「{title_keyword}」已執行 {layout}",
            }
        try:
            import pyautogui  # type: ignore
            import pygetwindow as gw  # type: ignore

            matches = [w for w in gw.getAllWindows() if title_keyword.lower() in w.title.lower()]
            if not matches:
                return {"found": False, "message": f"找不到標題包含「{title_keyword}」的視窗"}
            win = matches[0]
            if win.isMinimized:
                win.restore()
            win.activate()

            sw, sh = pyautogui.size()
            if layout == "maximize":
                win.maximize()
            elif layout == "minimize":
                win.minimize()
            elif layout == "left":
                win.restore()
                win.moveTo(0, 0)
                win.resizeTo(sw // 2, sh - 48)
            elif layout == "right":
                win.restore()
                win.moveTo(sw // 2, 0)
                win.resizeTo(sw // 2, sh - 48)
            return {"found": True, "title": win.title, "layout": layout}
        except Exception as exc:
            return {"found": False, "error": str(exc)}

    def set_volume(self, level: int | None = None, mute: bool | None = None) -> dict[str, Any]:
        """Set Windows master audio volume (0..100) or toggle mute."""
        if self.dry_run or sys.platform != "win32":
            return {"simulated": True, "level": level, "mute": mute}
        try:
            from ctypes import POINTER, cast
            from comtypes import CLSCTX_ALL  # type: ignore
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume  # type: ignore

            devices = AudioUtilities.GetSpeakers()
            interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            volume = cast(interface, POINTER(IAudioEndpointVolume))
            if level is not None:
                clamped = max(0, min(100, int(level)))
                volume.SetMasterVolumeLevelScalar(clamped / 100.0, None)
            if mute is not None:
                volume.SetMute(1 if mute else 0, None)
            current = round(volume.GetMasterVolumeLevelScalar() * 100)
            is_muted = bool(volume.GetMute())
            return {"volume": current, "muted": is_muted}
        except Exception as exc:
            return {"error": f"調整音量失敗：{exc}"}

    def get_clipboard(self) -> dict[str, Any]:
        if self.dry_run:
            return {"text": "", "simulated": True}
        try:
            import pyperclip  # type: ignore

            text = pyperclip.paste()
            return {"text": text[:2000], "truncated": len(text) > 2000}
        except Exception as exc:
            return {"error": str(exc)}

    def set_clipboard(self, text: str) -> dict[str, Any]:
        if self.dry_run:
            return {"copied_length": len(text), "simulated": True}
        try:
            import pyperclip  # type: ignore

            pyperclip.copy(text)
            return {"copied_length": len(text)}
        except Exception as exc:
            return {"error": str(exc)}

    def list_directory(self, path: str, max_items: int = 50) -> dict[str, Any]:
        target = Path(path).expanduser().resolve()
        if not target.exists() or not target.is_dir():
            return {"error": f"資料夾不存在：{target}"}
        items = []
        for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:max_items]:
            items.append(
                {
                    "name": entry.name,
                    "type": "dir" if entry.is_dir() else "file",
                    "size_bytes": entry.stat().st_size if entry.is_file() else None,
                }
            )
        return {"path": str(target), "count": len(items), "items": items}

    def organize_folder(self, folder: str, dry_run: bool = False) -> dict[str, Any]:
        """Organize loose files in a folder into categorized subfolders by extension."""
        target = Path(folder).expanduser().resolve()
        if not target.exists() or not target.is_dir():
            return {"error": f"資料夾不存在：{target}"}

        if self.memory:
            self.memory.record_habit("organize_folder", str(target))

        moved: list[dict[str, str]] = []
        for entry in list(target.iterdir()):
            if not entry.is_file() or entry.name.startswith("."):
                continue
            category = FILE_CATEGORY_MAP.get(entry.suffix.lower(), "其他")
            dest_dir = target / category
            dest_path = dest_dir / entry.name
            # Avoid overwriting existing files with the same name.
            counter = 1
            while dest_path.exists():
                dest_path = dest_dir / f"{entry.stem}_{counter}{entry.suffix}"
                counter += 1
            if not (dry_run or self.dry_run):
                dest_dir.mkdir(exist_ok=True)
                shutil.move(str(entry), str(dest_path))
            moved.append({"file": entry.name, "category": category, "to": str(dest_path)})

        return {
            "folder": str(target),
            "dry_run": dry_run or self.dry_run,
            "moved_count": len(moved),
            "moved": moved[:30],
        }

    def run_shell_command(
        self,
        command: str,
        cwd: str | None = None,
        timeout_seconds: int = 60,
        _on_progress: Any = None,
    ) -> dict[str, Any]:
        """Execute a guarded shell / PowerShell command and capture output."""
        work_dir = str(Path(cwd).expanduser().resolve()) if cwd else os.getcwd()
        if self.dry_run:
            return {"simulated": True, "command": command, "cwd": work_dir, "returncode": 0}

        if sys.platform == "win32":
            shell_cmd = ["powershell", "-NoProfile", "-Command", command]
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            shell_cmd = ["bash", "-lc", command]
            creation_flags = 0

        proc = subprocess.run(
            shell_cmd,
            cwd=work_dir,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            creationflags=creation_flags,
        )
        return {
            "returncode": proc.returncode,
            "stdout": proc.stdout[-4000:],
            "stderr": proc.stderr[-2000:],
        }
