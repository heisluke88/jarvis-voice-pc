"""Windows 10/11 native fast system controller (apps, windows, volume, clipboard, files, shell).

Updated for Archi 1.6 Round 2 structural verification (`A1.1`, `A1.2`, `A1.4`, `A1.5`):
- Auto-binds live window enumeration, foreground inspection, read-only Office `.Saved`, and document `.FullName`
  path resolution directly into `GuardrailEngine`.
- `open_application` removes all shells (`cmd`, `powershell`, `wt`, `terminal`) and COMPLETELY removes the
  `cmd /c start` fallback: only launches known safe aliases, indexed Start Menu / Desktop shortcuts, UWP apps,
  existing folders, general document/media files, and `http(s)` URLs.
- `close_window` resolves the real target window (`hwnd`, `title`, `process_name`), binds `hwnd`, re-verifies
  the exact `hwnd` right before sending `WM_CLOSE`, and stops immediately if a save dialog pops up.
- `close_all_windows()` accepts ZERO external confirmation bypass flags (no `confirmed_unsaved`), always skips
  LDPlayer, closes only verified safe/saved windows, and registers a sealed internal batch callback for unsaved windows.
"""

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

# Safe everyday app aliases ONLY (shells/interpreters like cmd/powershell/wt are intentionally excluded! A1.4)
SAFE_APP_ALIASES: dict[str, dict[str, str]] = {
    "chrome": {"kind": "exe", "target": "chrome.exe"},
    "google chrome": {"kind": "exe", "target": "chrome.exe"},
    "瀏覽器": {"kind": "exe", "target": "msedge.exe"},
    "edge": {"kind": "exe", "target": "msedge.exe"},
    "microsoft edge": {"kind": "exe", "target": "msedge.exe"},
    "firefox": {"kind": "exe", "target": "firefox.exe"},
    "記事本": {"kind": "exe", "target": "notepad.exe"},
    "notepad": {"kind": "exe", "target": "notepad.exe"},
    "小算盤": {"kind": "exe", "target": "calc.exe"},
    "計算機": {"kind": "exe", "target": "calc.exe"},
    "calculator": {"kind": "exe", "target": "calc.exe"},
    "檔案總管": {"kind": "exe", "target": "explorer.exe"},
    "explorer": {"kind": "exe", "target": "explorer.exe"},
    "工作管理員": {"kind": "exe", "target": "taskmgr.exe"},
    "task manager": {"kind": "exe", "target": "taskmgr.exe"},
    "控制台": {"kind": "exe", "target": "control.exe"},
    "小畫家": {"kind": "exe", "target": "mspaint.exe"},
    "vscode": {"kind": "exe", "target": "code.exe"},
    "vs code": {"kind": "exe", "target": "code.exe"},
    "spotify": {"kind": "uri", "target": "spotify:"},
    "line": {"kind": "uri", "target": "line:"},
    "discord": {"kind": "uri", "target": "discord:"},
    "steam": {"kind": "uri", "target": "steam://open/main"},
    "word": {"kind": "exe", "target": "winword.exe"},
    "excel": {"kind": "exe", "target": "excel.exe"},
    "powerpoint": {"kind": "exe", "target": "powerpnt.exe"},
    "ppt": {"kind": "exe", "target": "powerpnt.exe"},
    "outlook": {"kind": "exe", "target": "outlook.exe"},
    "設定": {"kind": "uri", "target": "ms-settings:"},
    "settings": {"kind": "uri", "target": "ms-settings:"},
    "youtube": {"kind": "url", "target": "https://www.youtube.com"},
    "gmail": {"kind": "url", "target": "https://mail.google.com"},
    "google": {"kind": "url", "target": "https://www.google.com"},
}

SAFE_KNOWN_FOLDER_ALIASES: dict[str, Path] = {
    "桌面": Path.home() / "Desktop",
    "desktop": Path.home() / "Desktop",
    "下載": Path.home() / "Downloads",
    "downloads": Path.home() / "Downloads",
    "文件": Path.home() / "Documents",
    "documents": Path.home() / "Documents",
    "圖片": Path.home() / "Pictures",
    "pictures": Path.home() / "Pictures",
}

# Backwards-compatible read-only view of safe alias names
APP_ALIASES: dict[str, list[str]] = {
    k: [v["target"]] for k, v in SAFE_APP_ALIASES.items()
}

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
        mock_windows: list[dict[str, Any]] | None = None,
        allowed_paths: list[Path] | None = None,
        protected_quote_ledger_paths: list[Path] | None = None,
    ) -> None:
        self.memory = memory
        self.dry_run = dry_run
        self.guardrails = guardrails
        self.allowed_paths = [Path(p).resolve() for p in (allowed_paths or [Path.home()])]
        self.protected_quote_ledger_paths = [
            Path(p).resolve() for p in (protected_quote_ledger_paths or [])
        ]
        self._shortcut_index: dict[str, str] | None = None
        self._uwp_index: dict[str, str] | None = None
        self._mock_windows: list[dict[str, Any]] = list(mock_windows) if mock_windows else []
        self._closed_titles: list[str] = []

        if self.guardrails is not None and hasattr(self.guardrails, "bind_window_controller"):
            if self.protected_quote_ledger_paths and not getattr(
                self.guardrails, "protected_quote_ledger_paths", None
            ):
                self.guardrails.protected_quote_ledger_paths = list(self.protected_quote_ledger_paths)
            self.guardrails.bind_window_controller(self)

    @property
    def mock_windows(self) -> list[dict[str, Any]]:
        return self._mock_windows

    @mock_windows.setter
    def mock_windows(self, value: list[dict[str, Any]] | None) -> None:
        self._mock_windows = list(value) if value else []

    def _build_shortcut_index(self) -> dict[str, str]:
        """Scan Windows Start Menu & Desktop shortcuts once and cache lowercase name -> safe path."""
        if self._shortcut_index is not None:
            return self._shortcut_index
        from jarvis.brain.guardrails import (
            _DANGEROUS_LAUNCH_EXTENSIONS,
            _INSTALLER_NAME_RE,
            _OPEN_APP_SHELL_OR_CMD_NAMES,
            is_ldplayer_text,
        )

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
                        ext = item.suffix.lower()
                        if ext not in {".lnk", ".url", ".exe"} or not item.is_file():
                            continue
                        stem = item.stem.strip().lower()
                        if (
                            not stem
                            or stem in _OPEN_APP_SHELL_OR_CMD_NAMES
                            or f"{stem}.exe" in _OPEN_APP_SHELL_OR_CMD_NAMES
                            or ext in _DANGEROUS_LAUNCH_EXTENSIONS
                            or _INSTALLER_NAME_RE.search(item.name)
                            or is_ldplayer_text(str(item))
                        ):
                            continue
                        if stem not in index:
                            index[stem] = str(item)
                except OSError:
                    continue
        self._shortcut_index = index
        return index

    def _build_uwp_index(self) -> dict[str, str]:
        """Query Windows Store / UWP apps via Get-StartApps once and cache name -> AppID."""
        if self._uwp_index is not None:
            return self._uwp_index
        from jarvis.brain.guardrails import _OPEN_APP_SHELL_OR_CMD_NAMES, is_ldplayer_text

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
                        if (
                            name
                            and app_id
                            and name not in _OPEN_APP_SHELL_OR_CMD_NAMES
                            and not is_ldplayer_text(name)
                            and name not in index
                        ):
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
        prefix_hits = [k for k in index if k.startswith(q)]
        if prefix_hits:
            return index[min(prefix_hits, key=len)]
        sub_hits = [k for k in index if q in k or k in q]
        if sub_hits:
            return index[min(sub_hits, key=len)]
        return None

    def is_known_safe_app_or_document(self, query: str) -> bool:
        """Check if `query` matches a safe alias, indexed Start Menu shortcut, UWP app, or general document."""
        from jarvis.brain.guardrails import _SAFE_DOCUMENT_EXTENSIONS

        q = (query or "").strip().strip("\"'")
        low = q.lower()
        stem = Path(low.replace("\\", "/")).stem
        if low in SAFE_APP_ALIASES or stem in SAFE_APP_ALIASES or low in SAFE_KNOWN_FOLDER_ALIASES:
            return True
        if self._match_index(stem or low, self._build_shortcut_index()) is not None:
            return True
        if self._match_index(stem or low, self._build_uwp_index()) is not None:
            return True
        p = Path(q)
        if p.exists() and (p.is_dir() or p.suffix.lower() in _SAFE_DOCUMENT_EXTENSIONS):
            return True
        return False

    def _find_safe_document_by_name(self, name_query: str) -> Path | None:
        """Search Desktop / Documents / allowed_paths (top-level & 1-level deep) for a general document."""
        from jarvis.brain.guardrails import _SAFE_DOCUMENT_EXTENSIONS, is_ldplayer_text, is_secret_or_password_text

        q = name_query.strip().lower()
        if not q:
            return None
        search_roots = list(self.allowed_paths) + [
            Path.home() / "Desktop",
            Path.home() / "Documents",
            Path.home() / "Downloads",
        ]
        seen: set[Path] = set()
        for root in search_roots:
            try:
                r = root.resolve()
            except OSError:
                continue
            if r in seen or not r.exists() or not r.is_dir():
                continue
            seen.add(r)
            try:
                for entry in r.iterdir():
                    if is_ldplayer_text(entry.name) or is_secret_or_password_text(entry.name):
                        continue
                    if entry.is_dir() and q == entry.name.lower():
                        return entry
                    if entry.is_file() and entry.suffix.lower() in _SAFE_DOCUMENT_EXTENSIONS:
                        if q in entry.stem.lower() or q == entry.name.lower():
                            return entry
            except OSError:
                continue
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
        """Launch ONLY an indexed safe app, safe alias, folder, general document, or http(s) URL (NO `cmd /c start`!)."""
        from jarvis.brain.guardrails import RiskLevel, _SAFE_DOCUMENT_EXTENSIONS

        raw = (app_name or "").strip()
        clean_target = (target or "").strip()
        key = raw.lower()

        # Defense-in-depth: re-verify structural open_application whitelist even if called directly
        if self.guardrails is not None and hasattr(self.guardrails, "_assess_open_application"):
            lvl, rsn = self.guardrails._assess_open_application({"app_name": raw, "target": clean_target})
            if lvl != RiskLevel.AUTO_ALLOW:
                return {"ok": False, "blocked": lvl == RiskLevel.BLOCKED, "error": rsn}

        if self.memory and raw:
            self.memory.record_habit("open_app", raw)

        # 1. Direct http(s) URL
        if key.startswith(("http://", "https://")) or (clean_target.lower().startswith(("http://", "https://")) and not key):
            url = raw if key.startswith(("http://", "https://")) else clean_target
            if self.dry_run or sys.platform != "win32":
                return {"ok": True, "launched": url, "method": "url", "simulated": True, "message": f"（模擬模式）已開啟網址 {url}"}
            self._open_url_fast(url)
            return {"ok": True, "launched": url, "method": "url", "message": f"已開啟 {url}"}

        # 2. Known safe folder alias (桌面 / 下載 / 文件 / 圖片)
        if key in SAFE_KNOWN_FOLDER_ALIASES:
            folder_path = SAFE_KNOWN_FOLDER_ALIASES[key]
            if self.dry_run or sys.platform != "win32":
                return {"ok": True, "launched": str(folder_path), "method": "folder_alias", "simulated": True}
            if hasattr(os, "startfile"):
                os.startfile(str(folder_path))  # type: ignore[attr-defined]
            return {"ok": True, "launched": str(folder_path), "method": "folder_alias", "message": f"已開啟資料夾 {raw}"}

        # 3. Safe everyday app alias (NO `cmd /c start`!)
        alias_spec = SAFE_APP_ALIASES.get(key) or SAFE_APP_ALIASES.get(Path(key).stem)
        if alias_spec is not None:
            kind = alias_spec["kind"]
            spec_target = alias_spec["target"]
            if kind == "url":
                url = clean_target if clean_target.lower().startswith(("http://", "https://")) else spec_target
                if self.dry_run or sys.platform != "win32":
                    return {"ok": True, "launched": raw, "url": url, "method": "alias_url", "simulated": True}
                self._open_url_fast(url)
                return {"ok": True, "launched": raw, "url": url, "method": "alias_url", "message": f"已秒開 {raw}"}

            if self.dry_run or sys.platform != "win32":
                return {
                    "ok": True,
                    "launched": raw,
                    "resolved": spec_target,
                    "target": clean_target,
                    "method": f"alias_{kind}",
                    "simulated": True,
                    "message": f"（模擬模式）已準備啟動 {raw}",
                }

            if kind == "uri":
                if hasattr(os, "startfile"):
                    os.startfile(spec_target)  # type: ignore[attr-defined]
                return {"ok": True, "launched": raw, "method": "alias_uri", "message": f"已秒開 {raw}"}

            # kind == "exe": resolve directly via shutil.which or os.startfile without cmd.exe!
            exe_path = shutil.which(spec_target) or spec_target
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if clean_target:
                subprocess.Popen([exe_path, clean_target], creationflags=creation_flags)
            elif hasattr(os, "startfile"):
                os.startfile(exe_path)  # type: ignore[attr-defined]
            else:
                subprocess.Popen([exe_path], creationflags=creation_flags)
            return {"ok": True, "launched": raw, "target": clean_target, "method": "alias_exe", "message": f"已秒開 {raw}"}

        # 4. Existing folder or general safe document path on disk
        candidate_path = Path(raw.strip("\"'")).expanduser()
        if candidate_path.exists():
            if candidate_path.is_dir() or candidate_path.suffix.lower() in _SAFE_DOCUMENT_EXTENSIONS:
                if self.dry_run or sys.platform != "win32":
                    return {"ok": True, "launched": str(candidate_path), "method": "safe_path", "simulated": True}
                if hasattr(os, "startfile"):
                    os.startfile(str(candidate_path))  # type: ignore[attr-defined]
                return {"ok": True, "launched": str(candidate_path), "method": "safe_path", "message": f"已開啟 {raw}"}
            return {"ok": False, "error": f"拒絕透過 open_application 直接啟動非一般文件檔案：{raw}"}

        # 5. Indexed Windows Start Menu / Desktop shortcut
        shortcut = self._match_index(key, self._build_shortcut_index())
        if shortcut:
            if self.dry_run or sys.platform != "win32":
                return {"ok": True, "launched": raw, "path": shortcut, "method": "shortcut", "simulated": True}
            if hasattr(os, "startfile"):
                os.startfile(shortcut)  # type: ignore[attr-defined]
            return {"ok": True, "launched": raw, "path": shortcut, "method": "shortcut", "message": f"已秒開 {raw}"}

        # 6. Indexed Windows Store / UWP app
        app_id = self._match_index(key, self._build_uwp_index())
        if app_id:
            if self.dry_run or sys.platform != "win32":
                return {"ok": True, "launched": raw, "app_id": app_id, "method": "uwp", "simulated": True}
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"], creationflags=creation_flags)
            return {"ok": True, "launched": raw, "app_id": app_id, "method": "uwp", "message": f"已秒開 {raw}"}

        # 7. Search general documents in Desktop / Documents / allowed_paths (e.g. "打開報價單")
        doc_match = self._find_safe_document_by_name(raw)
        if doc_match is not None:
            if self.dry_run or sys.platform != "win32":
                return {"ok": True, "launched": str(doc_match), "method": "document_search", "simulated": True}
            if hasattr(os, "startfile"):
                os.startfile(str(doc_match))  # type: ignore[attr-defined]
            return {"ok": True, "launched": str(doc_match), "method": "document_search", "message": f"已開啟文件 {doc_match.name}"}

        if self.dry_run or sys.platform != "win32":
            return {
                "ok": False,
                "found": False,
                "simulated": True,
                "error": f"在安全軟體索引與一般文件中找不到「{raw}」（已停用 cmd /c start 退路）",
            }

        # NO `cmd /c start` fallback! (A1.4)
        return {
            "ok": False,
            "found": False,
            "error": f"在開始選單索引、常用軟體與一般文件中找不到「{raw}」；若需執行命令列指令請改用終端機工具並確認。",
        }

    def play_youtube(self, query: str) -> dict[str, Any]:
        """Instantly find the top YouTube video for a song/topic and open it directly."""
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
        """Instantly open a web search or website in the default browser."""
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
        """Return open windows as structured dicts (`hwnd`, `title`, `process_name`)."""
        if self._mock_windows:
            out_mock: list[dict[str, Any]] = []
            for idx, w in enumerate(self._mock_windows, start=1):
                d = dict(w)
                if not d.get("hwnd"):
                    d["hwnd"] = 0x10000 + idx
                out_mock.append(d)
            return out_mock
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
                hproc = kernel32.OpenProcess(0x0410, False, pid.value)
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
                    out.append({"hwnd": int(hwnd), "title": title, "process_name": _proc_name(hwnd)})
                return True

            user32.EnumWindows(_enum_cb, 0)
        except Exception:
            pass
        return out

    def enumerate_windows_normalized(self) -> list[dict[str, Any]]:
        """Call `self._enumerate_window_dicts()` (even if monkeypatched in tests) and ensure stable `hwnd`s."""
        raw = self._enumerate_window_dicts() or []
        out: list[dict[str, Any]] = []
        for idx, item in enumerate(raw, start=1):
            d = dict(item)
            if not d.get("hwnd"):
                # Stable deterministic hwnd per title+process when mock dicts omit hwnd
                stable_id = 0x10000 + (abs(hash((str(d.get("title", "")), str(d.get("process_name", "")), idx))) % 0x70000)
                d["hwnd"] = stable_id
            out.append(d)
        return out

    def get_active_window_info(self) -> dict[str, Any]:
        """Return foreground window metadata `{'hwnd': ..., 'title': ..., 'process_name': ...}`."""
        wins = self.enumerate_windows_normalized()
        if wins and (self._mock_windows or self.dry_run or sys.platform != "win32"):
            for w in wins:
                if w.get("active"):
                    return dict(w)
            return dict(wins[0])
        if self.dry_run or sys.platform != "win32":
            return {}
        try:
            import ctypes

            hwnd = int(ctypes.windll.user32.GetForegroundWindow())
            if not hwnd:
                return {}
            for w in wins:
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

    def resolve_window_file_path(self, window_info: dict[str, Any]) -> str | None:
        """Read-only lookup of the real file path open in an Office / editor window (`A1.5`)."""
        if window_info.get("file_path"):
            return str(window_info["file_path"])
        if self.dry_run or sys.platform != "win32":
            return None
        title = str(window_info.get("title", "")).lower()
        proc = str(window_info.get("process_name", "")).lower()
        try:
            import comtypes.client  # type: ignore

            if "winword" in proc or "word" in title or ".doc" in title:
                app = comtypes.client.GetActiveObject("Word.Application")
                for doc in app.Documents:
                    if str(doc.Name).lower() in title and getattr(doc, "FullName", ""):
                        return str(doc.FullName)
            if "excel" in proc or ".xls" in title or ".csv" in title:
                app = comtypes.client.GetActiveObject("Excel.Application")
                for wb in app.Workbooks:
                    if str(wb.Name).lower() in title and getattr(wb, "FullName", ""):
                        return str(wb.FullName)
            if "powerpnt" in proc or "powerpoint" in title or ".ppt" in title:
                app = comtypes.client.GetActiveObject("PowerPoint.Application")
                for pres in app.Presentations:
                    if str(pres.Name).lower() in title and getattr(pres, "FullName", ""):
                        return str(pres.FullName)
        except Exception:
            return None
        return None

    def check_office_window_saved(self, window_info: dict[str, Any]) -> bool | None:
        """Read-only check whether an open Office document/workbook/presentation has `Saved == True`."""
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
        """Politely send `WM_CLOSE` (0x0010) to the bound `hwnd` — NEVER force-kills the process."""
        title = str(target_window.get("title", ""))
        target_hwnd = target_window.get("hwnd")

        if self._mock_windows:
            if target_window.get("triggers_save_dialog"):
                self._mock_windows.insert(
                    0,
                    {
                        "hwnd": 0x99999,
                        "title": f"是否要儲存對 {title} 的變更？",
                        "process_name": target_window.get("process_name", ""),
                        "active": True,
                    },
                )
                return {
                    "ok": False,
                    "save_dialog_detected": True,
                    "window": title,
                    "hwnd": target_hwnd,
                    "message": f"關閉「{title}」時跳出了存檔詢問視窗，已立即停住未點不儲存，請您指示。",
                }
            self._mock_windows = [
                w
                for w in self._mock_windows
                if not ((target_hwnd and w.get("hwnd") == target_hwnd) or w.get("title") == title)
            ]
            self._closed_titles.append(title)
            return {"ok": True, "closed": title, "hwnd": target_hwnd, "method": "WM_CLOSE", "simulated": True}

        if self.dry_run or sys.platform != "win32":
            self._closed_titles.append(title)
            return {"ok": True, "closed": title, "hwnd": target_hwnd, "method": "WM_CLOSE", "simulated": True}

        import ctypes
        import time

        WM_CLOSE = 0x0010
        if target_hwnd:
            # Re-verify hwnd window title right before PostMessageW (`執行前再核對一次，換了就停`)
            length = ctypes.windll.user32.GetWindowTextLengthW(int(target_hwnd))
            if length <= 0:
                return {"ok": False, "aborted_target_changed": True, "error": f"目標視窗已不存在：{title}"}
            buf = ctypes.create_unicode_buffer(length + 1)
            ctypes.windll.user32.GetWindowTextW(int(target_hwnd), buf, length + 1)
            live_title = buf.value.strip()
            if title and live_title != title:
                return {
                    "ok": False,
                    "aborted_target_changed": True,
                    "error": f"執行前核對發現視窗標題已改變（原「{title}」-> 現「{live_title}」），已停住不關閉。",
                }

            ctypes.windll.user32.PostMessageW(int(target_hwnd), WM_CLOSE, 0, 0)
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
            return {"ok": True, "closed": title, "hwnd": target_hwnd, "method": "WM_CLOSE"}
        return {"ok": False, "error": f"找不到視窗控制代碼：{title}"}

    def close_window(self, window_title: str = "") -> dict[str, Any]:
        """Close a verified window politely via `WM_CLOSE` on the bound `hwnd`."""
        from jarvis.brain.guardrails import is_ldplayer_text

        windows = self.enumerate_windows_normalized()
        target: dict[str, Any] | None = None
        if window_title.strip():
            kw = window_title.strip().lower()
            exact = [w for w in windows if str(w.get("title", "")).strip().lower() == kw]
            if exact:
                target = exact[0]
            else:
                for w in windows:
                    if kw in str(w.get("title", "")).lower():
                        target = w
                        break
            if target is None:
                return {"ok": False, "found": False, "error": f"找不到標題符合「{window_title}」的開啟中視窗"}
        else:
            target = self.get_active_window_info()
            if not target:
                return {"ok": False, "found": False, "error": "目前沒有可關閉的前景視窗"}

        if is_ldplayer_text(f"{target.get('title', '')} {target.get('process_name', '')}"):
            return {"ok": False, "blocked": True, "error": "紅線攔截：完全禁止關閉雷電模擬器"}

        return self._send_wm_close(target)

    def _close_confirmed_batch(self, verified_snapshots: list[dict[str, Any]]) -> dict[str, Any]:
        """Private internal handler invoked ONLY after cryptographic mic '確認' token verification."""
        from jarvis.brain.guardrails import is_ldplayer_text

        live_windows = {w["hwnd"]: w for w in self.enumerate_windows_normalized() if w.get("hwnd")}
        closed: list[str] = []
        aborted_changed: list[str] = []
        save_dialogs: list[str] = []

        for snap in verified_snapshots:
            snap_hwnd = snap.get("hwnd")
            snap_title = str(snap.get("title", ""))
            live_w = live_windows.get(snap_hwnd)
            if live_w is None:
                # Fallback by exact title only if mock list re-created dicts without fixed hwnd
                live_w = next(
                    (w for w in self.enumerate_windows_normalized() if str(w.get("title", "")) == snap_title),
                    None,
                )
            if live_w is None:
                continue
            if str(live_w.get("title", "")) != snap_title or is_ldplayer_text(
                f"{live_w.get('title', '')} {live_w.get('process_name', '')}"
            ):
                aborted_changed.append(snap_title)
                continue
            res = self._send_wm_close(live_w)
            if res.get("save_dialog_detected"):
                save_dialogs.append(snap_title)
                break
            if res.get("ok"):
                closed.append(snap_title)

        return {
            "closed": closed,
            "aborted_changed": aborted_changed,
            "save_dialogs": save_dialogs,
            "message": f"已依您的確認正常關閉 {len(closed)} 個視窗。",
        }

    def close_all_windows(self) -> dict[str, Any]:
        """Close all normal/verified-saved windows via `WM_CLOSE`, skip LDPlayer, and batch unsaved windows."""
        from jarvis.brain.guardrails import RiskLevel, is_ldplayer_text

        windows = self.enumerate_windows_normalized()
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

            if self.guardrails is not None:
                lvl, reason = self.guardrails.evaluate_window_close(w, is_resolved_real_window=True)
                if lvl == RiskLevel.BLOCKED:
                    continue
                if lvl == RiskLevel.CONFIRM_REQUIRED:
                    needs_confirm.append({"window": dict(w), "title": title, "reason": reason})
                    continue

            res = self._send_wm_close(w)
            if res.get("save_dialog_detected"):
                save_dialogs.append(title)
                break
            if res.get("ok"):
                closed.append(title)

        if needs_confirm and self.guardrails is not None:
            titles_str = "、".join(item["title"] for item in needs_confirm)
            snapshots = [item["window"] for item in needs_confirm]
            aid = self.guardrails.register_internal_pending_approval(
                tool_name="close_all_windows",
                display_args={"pending_windows": [item["title"] for item in needs_confirm]},
                reason=f"一次關閉其餘未存檔或無法確認存檔狀態的視窗：{titles_str}",
                internal_handler=lambda _snaps=snapshots: self._close_confirmed_batch(_snaps),
            )
            return {
                "closed": closed,
                "skipped_ldplayer": skipped_ldplayer,
                "awaiting_mic_confirmation": True,
                "approval_id": aid,
                "pending_unsaved_windows": [item["title"] for item in needs_confirm],
                "message": (
                    f"已先關閉 {len(closed)} 個一般視窗（雷電模擬器已跳過）；"
                    f"尚有未確認存檔的視窗（{titles_str}），請說明後等老闆說「確認」再一起關閉。"
                ),
            }

        return {
            "closed": closed,
            "skipped_ldplayer": skipped_ldplayer,
            "save_dialogs": save_dialogs,
            "message": f"已正常關閉 {len(closed)} 個視窗。",
        }

    def list_windows(self) -> dict[str, Any]:
        """List currently open desktop windows."""
        wins = self.enumerate_windows_normalized()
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
                w
                for w in gw.getAllWindows()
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
