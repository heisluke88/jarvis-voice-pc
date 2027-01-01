"""Windows 10/11 native fast system controller (apps, windows, volume, clipboard, files, shell)."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any

from jarvis.brain.memory import MemoryStore

# Common Chinese & English app aliases -> Windows launch commands / URIs.
APP_ALIASES: dict[str, list[str]] = {
    "chrome": ["cmd", "/c", "start", "", "chrome"],
    "google chrome": ["cmd", "/c", "start", "", "chrome"],
    "瀏覽器": ["cmd", "/c", "start", "", "chrome"],
    "edge": ["cmd", "/c", "start", "", "msedge"],
    "firefox": ["cmd", "/c", "start", "", "firefox"],
    "記事本": ["notepad.exe"],
    "notepad": ["notepad.exe"],
    "小算盤": ["calc.exe"],
    "計算機": ["calc.exe"],
    "calculator": ["calc.exe"],
    "檔案總管": ["explorer.exe"],
    "explorer": ["explorer.exe"],
    "工作管理員": ["taskmgr.exe"],
    "task manager": ["taskmgr.exe"],
    "控制台": ["control.exe"],
    "小畫家": ["mspaint.exe"],
    "終端機": ["wt.exe"],
    "terminal": ["wt.exe"],
    "powershell": ["powershell.exe"],
    "cmd": ["cmd.exe"],
    "vscode": ["cmd", "/c", "start", "", "code"],
    "vs code": ["cmd", "/c", "start", "", "code"],
    "spotify": ["cmd", "/c", "start", "", "spotify:"],
    "line": ["cmd", "/c", "start", "", "line:"],
    "discord": ["cmd", "/c", "start", "", "discord:"],
    "steam": ["cmd", "/c", "start", "", "steam://open/main"],
    "word": ["cmd", "/c", "start", "", "winword"],
    "excel": ["cmd", "/c", "start", "", "excel"],
    "powerpoint": ["cmd", "/c", "start", "", "powerpnt"],
    "ppt": ["cmd", "/c", "start", "", "powerpnt"],
    "outlook": ["cmd", "/c", "start", "", "outlook"],
    "設定": ["cmd", "/c", "start", "", "ms-settings:"],
    "settings": ["cmd", "/c", "start", "", "ms-settings:"],
    "youtube": ["https://www.youtube.com"],
    "gmail": ["https://mail.google.com"],
    "google": ["https://www.google.com"],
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
        guardrails: Any | None = None,
    ) -> None:
        self.memory = memory
        self.dry_run = dry_run
        self.guardrails = guardrails
        self._shortcut_index: dict[str, str] | None = None
        self._uwp_index: dict[str, str] | None = None
        # Optional mock window list for headless testing: [{"title": "...", "process_name": "...", "saved": None}]
        self._mock_windows: list[dict[str, Any]] = []
        self._closed_titles: list[str] = []

    def _build_shortcut_index(self) -> dict[str, str]:
        """Scan Windows Start Menu & Desktop shortcuts once and cache lowercase name -> path."""
        if self._shortcut_index is not None:
            return self._shortcut_index
        index: dict[str, str] = {}
        if sys.platform == "win32" and not self.dry_run:
            roots = [
                Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
                Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
                Path.home() / "Desktop",
                Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop",
            ]
            for root in roots:
                if not root.exists():
                    continue
                try:
                    for item in root.rglob("*"):
                        if item.suffix.lower() in {".lnk", ".url", ".exe"} and item.is_file():
                            stem = item.stem.strip().lower()
                            if stem and stem not in index:
                                index[stem] = str(item)
                except OSError:
                    continue
        self._shortcut_index = index
        return index

    def _build_uwp_index(self) -> dict[str, str]:
        """Query Windows Store / UWP apps via Get-StartApps once and cache name -> AppID."""
        if self._uwp_index is not None:
            return self._uwp_index
        index: dict[str, str] = {}
        if sys.platform == "win32" and not self.dry_run:
            try:
                import json as _json

                creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = subprocess.run(
                    [
                        "powershell",
                        "-NoProfile",
                        "-Command",
                        "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    creationflags=creation_flags,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    data = _json.loads(proc.stdout)
                    if isinstance(data, dict):
                        data = [data]
                    for entry in data or []:
                        name = str(entry.get("Name", "")).strip().lower()
                        app_id = str(entry.get("AppID", "")).strip()
                        if name and app_id and name not in index:
                            index[name] = app_id
            except Exception:
                pass
        self._uwp_index = index
        return index

    @staticmethod
    def _match_index(query: str, index: dict[str, str]) -> str | None:
        if not index:
            return None
        q = query.strip().lower()
        if q in index:
            return index[q]
        # Prefer prefix match, then substring match (shortest name wins).
        prefix_hits = [k for k in index if k.startswith(q)]
        if prefix_hits:
            return index[min(prefix_hits, key=len)]
        sub_hits = [k for k in index if q in k or k in q]
        if sub_hits:
            return index[min(sub_hits, key=len)]
        return None

    def _open_url_fast(self, url: str) -> None:
        if sys.platform == "win32" and hasattr(os, "startfile"):
            os.startfile(url)  # type: ignore[attr-defined]
        else:
            webbrowser.open(url)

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
        """Instantly launch a Windows app, Start Menu shortcut, UWP app, file path, or URL."""
        raw = app_name.strip()
        key = raw.lower()
        if self.memory:
            self.memory.record_habit("open_app", raw)

        # 1. Direct URL or existing local file/folder path -> instant os.startfile
        if key.startswith(("http://", "https://")) or (target and not key):
            url = raw if key.startswith(("http://", "https://")) else target.strip()
            if self.dry_run or sys.platform != "win32":
                return {"launched": url, "simulated": True, "message": f"（模擬模式）已開啟網址 {url}"}
            self._open_url_fast(url)
            return {"launched": url, "message": f"已開啟 {url}"}

        alias_cmd = APP_ALIASES.get(key)
        if alias_cmd and len(alias_cmd) == 1 and alias_cmd[0].startswith(("http://", "https://")):
            url = target.strip() or alias_cmd[0]
            if self.dry_run or sys.platform != "win32":
                return {"launched": raw, "url": url, "simulated": True, "message": f"（模擬模式）已開啟 {raw}"}
            self._open_url_fast(url)
            return {"launched": raw, "url": url, "message": f"已秒開 {raw}"}

        if self.dry_run or sys.platform != "win32":
            cmd = list(alias_cmd or ["cmd", "/c", "start", "", raw])
            if target:
                cmd.append(target)
            return {
                "launched": raw,
                "command": cmd,
                "simulated": True,
                "message": f"（模擬模式）已準備啟動 {raw}",
            }

        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        # 2. Direct existing path on disk
        if Path(raw).exists() and hasattr(os, "startfile"):
            os.startfile(raw)  # type: ignore[attr-defined]
            return {"launched": raw, "method": "path", "message": f"已開啟 {raw}"}

        # 3. Known fast alias
        if alias_cmd:
            cmd = list(alias_cmd)
            if target:
                cmd.append(target)
            subprocess.Popen(cmd, creationflags=creation_flags)
            return {"launched": raw, "target": target, "method": "alias", "message": f"已秒開 {raw}"}

        # 4. Windows Start Menu / Desktop shortcut index (instant os.startfile)
        shortcut = self._match_index(key, self._build_shortcut_index())
        if shortcut and hasattr(os, "startfile"):
            os.startfile(shortcut)  # type: ignore[attr-defined]
            return {"launched": raw, "path": shortcut, "method": "shortcut", "message": f"已秒開 {raw}"}

        # 5. Windows Store / UWP AppsFolder index
        app_id = self._match_index(key, self._build_uwp_index())
        if app_id:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"], creationflags=creation_flags)
            return {"launched": raw, "app_id": app_id, "method": "uwp", "message": f"已秒開 {raw}"}

        # 6. Fallback to Windows shell start
        cmd = ["cmd", "/c", "start", "", raw]
        if target:
            cmd.append(target)
        subprocess.Popen(cmd, creationflags=creation_flags)
        return {"launched": raw, "target": target, "method": "shell_start", "message": f"已嘗試開啟 {raw}"}

    def play_youtube(self, query: str) -> dict[str, Any]:
        """Instantly find the top YouTube video for a song/topic and open it directly (no GUI screenshots)."""
        q = query.strip()
        if not q:
            return {"ok": False, "error": "請提供要播放的歌名或影片關鍵字"}
        if self.memory:
            self.memory.record_habit("play_youtube", q)

        encoded = urllib.parse.quote_plus(q)
        search_url = f"https://www.youtube.com/results?search_query={encoded}"
        target_url = search_url
        video_id = ""

        if not self.dry_run:
            try:
                req = urllib.request.Request(
                    search_url,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0"},
                )
                with urllib.request.urlopen(req, timeout=3.0) as resp:
                    html = resp.read(250_000).decode("utf-8", errors="ignore")
                match = re.search(r'"videoId":"([a-zA-Z0-9_-]{11})"', html)
                if match:
                    video_id = match.group(1)
                    target_url = f"https://www.youtube.com/watch?v={video_id}"
            except Exception:
                target_url = search_url

        if self.dry_run or sys.platform != "win32":
            return {
                "ok": True,
                "query": q,
                "video_id": video_id,
                "url": target_url,
                "simulated": True,
                "message": f"（模擬模式）已秒開 YouTube 播放：{q}",
            }

        self._open_url_fast(target_url)
        return {
            "ok": True,
            "query": q,
            "video_id": video_id,
            "url": target_url,
            "message": f"已直接為你播放 YouTube：{q}",
        }

    def search_web(self, query: str, site: str = "google") -> dict[str, Any]:
        """Instantly open a web search or website in the default browser (0.3s, zero screenshots)."""
        q = query.strip()
        s = site.strip().lower()
        encoded = urllib.parse.quote_plus(q)
        if q.startswith(("http://", "https://")):
            url = q
        elif s in {"youtube", "yt"}:
            url = f"https://www.youtube.com/results?search_query={encoded}"
        elif s in {"wiki", "wikipedia", "維基", "維基百科"}:
            url = f"https://zh.wikipedia.org/w/index.php?search={encoded}"
        elif s in {"maps", "map", "地圖", "google maps"}:
            url = f"https://www.google.com/maps/search/{encoded}"
        elif s in {"shopee", "蝦皮"}:
            url = f"https://shopee.tw/search?keyword={encoded}"
        elif s in {"pchome"}:
            url = f"https://ecshweb.pchome.com.tw/search/v3.3/?q={encoded}"
        elif s in {"github"}:
            url = f"https://github.com/search?q={encoded}"
        else:
            url = f"https://www.google.com/search?q={encoded}"

        if self.dry_run or sys.platform != "win32":
            return {"ok": True, "query": q, "site": s, "url": url, "simulated": True, "message": f"（模擬模式）已搜尋 {q}"}

        self._open_url_fast(url)
        return {"ok": True, "query": q, "site": s, "url": url, "message": f"已秒開瀏覽器搜尋：{q}"}

    def _enumerate_window_dicts(self) -> list[dict[str, Any]]:
        """Return open windows as structured dicts (uses _mock_windows in headless test mode)."""
        if self._mock_windows:
            return [dict(w) for w in self._mock_windows]
        if self.dry_run or sys.platform != "win32":
            return []
        out: list[dict[str, Any]] = []
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            psapi = ctypes.WinDLL("psapi", use_last_error=True)

            def _proc_name(hwnd: int) -> str:
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if not pid.value:
                    return ""
                hproc = kernel32.OpenProcess(0x0410, False, pid.value)  # QUERY_INFORMATION | VM_READ
                if not hproc:
                    return ""
                try:
                    buf = ctypes.create_unicode_buffer(260)
                    if psapi.GetModuleBaseNameW(hproc, None, buf, 260) > 0:
                        return buf.value
                    return ""
                finally:
                    kernel32.CloseHandle(hproc)

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            def _enum_cb(hwnd: int, _lparam: int) -> bool:
                if not user32.IsWindowVisible(hwnd):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.strip()
                if title:
                    out.append({"hwnd": hwnd, "title": title, "process_name": _proc_name(hwnd)})
                return True

            user32.EnumWindows(_enum_cb, 0)
        except Exception:
            pass
        return out

    def get_active_window_info(self) -> dict[str, Any]:
        """Return foreground window metadata `{'title': ..., 'process_name': ...}`."""
        if self._mock_windows:
            for w in self._mock_windows:
                if w.get("active"):
                    return dict(w)
            return dict(self._mock_windows[0])
        if self.dry_run or sys.platform != "win32":
            return {}
        try:
            import ctypes

            hwnd = ctypes.windll.user32.GetForegroundWindow()
            if not hwnd:
                return {}
            for w in self._enumerate_window_dicts():
                if w.get("hwnd") == hwnd:
                    return w
            length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
                return {"hwnd": hwnd, "title": buf.value.strip(), "process_name": ""}
        except Exception:
            pass
        return {}

    def check_office_window_saved(self, window_info: dict[str, Any]) -> bool | None:
        """Read-only check whether an open Office document/workbook/presentation has Saved == True."""
        if "saved" in window_info and window_info["saved"] is not None:
            return bool(window_info["saved"])
        if self.dry_run or sys.platform != "win32":
            return None
        title = str(window_info.get("title", "")).lower()
        proc = str(window_info.get("process_name", "")).lower()
        try:
            import comtypes.client  # type: ignore

            if "winword" in proc or "word" in title or ".doc" in title:
                app = comtypes.client.GetActiveObject("Word.Application")
                for doc in app.Documents:
                    if str(doc.Name).lower() in title:
                        return bool(doc.Saved)
            if "excel" in proc or ".xls" in title or ".csv" in title:
                app = comtypes.client.GetActiveObject("Excel.Application")
                for wb in app.Workbooks:
                    if str(wb.Name).lower() in title:
                        return bool(wb.Saved)
            if "powerpnt" in proc or "powerpoint" in title or ".ppt" in title:
                app = comtypes.client.GetActiveObject("PowerPoint.Application")
                for pres in app.Presentations:
                    if str(pres.Name).lower() in title:
                        return bool(pres.Saved)
        except Exception:
            return None
        return None

    def _send_wm_close(self, target_window: dict[str, Any]) -> dict[str, Any]:
        """Politely send WM_CLOSE (0x0010) to a window — NEVER force-kills the process."""
        title = str(target_window.get("title", ""))
        if self._mock_windows:
            # Simulate save dialog popup if mock window declares triggers_save_dialog=True
            if target_window.get("triggers_save_dialog"):
                self._mock_windows.insert(
                    0,
                    {"title": f"是否要儲存對 {title} 的變更？", "process_name": target_window.get("process_name", ""), "active": True},
                )
                return {
                    "ok": False,
                    "save_dialog_detected": True,
                    "window": title,
                    "message": f"關閉「{title}」時跳出了存檔詢問視窗，已立即停住未點不儲存，請您指示。",
                }
            self._mock_windows = [w for w in self._mock_windows if w.get("title") != title]
            self._closed_titles.append(title)
            return {"ok": True, "closed": title, "method": "WM_CLOSE", "simulated": True}

        if self.dry_run or sys.platform != "win32":
            self._closed_titles.append(title)
            return {"ok": True, "closed": title, "method": "WM_CLOSE", "simulated": True}

        import ctypes
        import time

        WM_CLOSE = 0x0010
        hwnd = target_window.get("hwnd")
        if hwnd:
            ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            time.sleep(0.2)
            fg = self.get_active_window_info()
            fg_title = str(fg.get("title", ""))
            if re.search(r"(?:是否要儲存|是否儲存|儲存變更|save\s+changes|want\s+to\s+save)", fg_title, re.IGNORECASE):
                return {
                    "ok": False,
                    "save_dialog_detected": True,
                    "window": title,
                    "dialog_title": fg_title,
                    "message": f"關閉「{title}」後跳出存檔視窗「{fg_title}」，已停住不自動點選，請您決定。",
                }
            return {"ok": True, "closed": title, "method": "WM_CLOSE"}
        return {"ok": False, "error": f"找不到視窗控制代碼：{title}"}

    def close_window(self, window_title: str = "") -> dict[str, Any]:
        """Close a window politely via WM_CLOSE (after GuardrailEngine has authorized it)."""
        from jarvis.brain.guardrails import is_ldplayer_text

        windows = self._enumerate_window_dicts()
        target: dict[str, Any] | None = None
        if window_title.strip():
            kw = window_title.strip().lower()
            for w in windows:
                if kw in str(w.get("title", "")).lower():
                    target = w
                    break
            if target is None:
                target = {"title": window_title.strip(), "process_name": ""}
        else:
            target = self.get_active_window_info() or {"title": "前景視窗", "process_name": ""}

        if is_ldplayer_text(f"{target.get('title', '')} {target.get('process_name', '')}"):
            return {"ok": False, "blocked": True, "error": "紅線攔截：完全禁止關閉雷電模擬器"}

        return self._send_wm_close(target)

    def close_all_windows(self, confirmed_unsaved: bool = False) -> dict[str, Any]:
        """Close all normal windows via WM_CLOSE, ALWAYS skip LDPlayer, and batch unsaved windows into one prompt."""
        from jarvis.brain.guardrails import RiskLevel, is_ldplayer_text

        windows = self._enumerate_window_dicts()
        closed: list[str] = []
        skipped_ldplayer: list[str] = []
        needs_confirm: list[dict[str, Any]] = []
        save_dialogs: list[str] = []

        for w in windows:
            title = str(w.get("title", ""))
            proc = str(w.get("process_name", ""))
            if is_ldplayer_text(f"{title} {proc}"):
                skipped_ldplayer.append(title)
                continue
            if self.guardrails is not None and not confirmed_unsaved:
                lvl, reason = self.guardrails.evaluate_window_close(w)
                if lvl == RiskLevel.BLOCKED:
                    continue
                if lvl == RiskLevel.CONFIRM_REQUIRED:
                    needs_confirm.append({"window": w, "title": title, "reason": reason})
                    continue

            res = self._send_wm_close(w)
            if res.get("save_dialog_detected"):
                save_dialogs.append(title)
                break
            if res.get("ok"):
                closed.append(title)

        if needs_confirm and self.guardrails is not None and not confirmed_unsaved:
            titles_str = "、".join(item["title"] for item in needs_confirm)
            # Register ONE batched PendingApproval for all remaining unsaved windows
            import time as _time
            import uuid as _uuid
            from jarvis.brain.guardrails import PendingApproval

            aid = f"chk-{_uuid.uuid4().hex[:6]}"
            now = _time.monotonic()
            self.guardrails._pending[aid] = PendingApproval(
                approval_id=aid,
                tool_name="close_all_windows",
                args={"confirmed_unsaved": True},
                reason=f"一次關閉其餘可能尚未存檔的視窗：{titles_str}",
                created_at=now,
                ready_after=now + 3600.0,
                expires_at=now + self.guardrails.confirm_timeout_seconds + 30.0,
                prompt_spoken=False,
            )
            self.guardrails._pending_order.append(aid)
            return {
                "closed": closed,
                "skipped_ldplayer": skipped_ldplayer,
                "awaiting_mic_confirmation": True,
                "approval_id": aid,
                "pending_unsaved_windows": [item["title"] for item in needs_confirm],
                "message": f"已先關閉 {len(closed)} 個一般視窗（雷電模擬器已跳過）；尚有未確認存檔的視窗（{titles_str}），請說明後等老闆說「確認」再一起關閉。",
            }

        return {
            "closed": closed,
            "skipped_ldplayer": skipped_ldplayer,
            "save_dialogs": save_dialogs,
            "message": f"已正常關閉 {len(closed)} 個視窗。",
        }

    def list_windows(self) -> dict[str, Any]:
        """List currently open desktop windows."""
        wins = self._enumerate_window_dicts()
        if wins:
            titles = [str(w["title"]) for w in wins]
            return {"windows": titles[:30], "count": len(titles)}
        if self.dry_run or sys.platform != "win32":
            return {"windows": [], "note": "視窗列舉需在 Windows 桌面環境執行"}
        try:
            import pygetwindow as gw  # type: ignore

            titles = [w.title for w in gw.getAllWindows() if w.title and w.visible]
            return {"windows": titles[:30], "count": len(titles)}
        except Exception as exc:
            return {"windows": [], "error": str(exc)}

    def focus_or_snap_window(self, title_keyword: str, layout: str = "focus") -> dict[str, Any]:
        """Focus, maximize, minimize, or snap a window left/right on Windows (LDPlayer blocked)."""
        from jarvis.brain.guardrails import is_ldplayer_text

        if is_ldplayer_text(title_keyword):
            return {"ok": False, "blocked": True, "error": "紅線攔截：完全禁止切換或操作雷電模擬器"}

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

            matches = [
                w for w in gw.getAllWindows()
                if title_keyword.lower() in w.title.lower() and not is_ldplayer_text(w.title)
            ]
            if not matches:
                return {"found": False, "message": f"找不到標題包含「{title_keyword}」的可操作視窗"}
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
