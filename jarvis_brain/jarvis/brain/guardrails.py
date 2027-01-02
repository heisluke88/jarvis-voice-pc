"""Archi 1.6 Structural Safety Guardrails (Section 四、紅線 & Claude回覆 Round 1 + Round 2 A1/A4/B1/B3).

Structural guarantees:
1. Real Window & File Resolution (`A1.1`):
   - Resolves the actual target window (`hwnd`, `title`, `process_name`, `file_path`) via the OS/controller
     enumerator rather than trusting partial AI strings (e.g., `'案場A'` resolves to `'案場A.xlsx - Excel'`).
   - Snapshots `WindowBinding` at authorization time and re-verifies the exact `hwnd` / title / process
     right before execution (`verify_window_unchanged`); halts immediately if the window changed.
2. Zero Trust in AI Arguments (`A1.2`):
   - Enforces strict `DECLARED_TOOL_PARAMS` schema per tool; any undeclared or internal state parameter
     (`saved`, `confirmed_unsaved`, `approved`, `bypass`, etc.) is rejected immediately (`BLOCKED`).
3. Unified Normalized Key + `(ActionKind × TargetAppCategory)` Matrix (`A1.3` & `B1`):
   - Normalizes all key names, aliases, and combos (`Enter`/`Return`, `Ctrl+W`/`關閉分頁`, `Alt+F4`/`關閉視窗`,
     `Ctrl+D`, `Alt+N`, etc.) into canonical tuples before lookup.
   - Evaluates `(ActionKind × TargetAppCategory)`:
     * `LDPLAYER` / `CREDENTIAL_STORE` -> `BLOCKED` (0 touches).
     * `SAVE_CONFIRM_DIALOG` -> `BLOCKED` for all keys and clicks (stops and informs boss).
     * `MESSAGING_OR_MAIL` (desktop & web) -> typing allowed; any send/submit key, `press_enter=True`,
       send button click, file drag, or unidentified grid click -> `CONFIRM_REQUIRED`.
     * `PAYMENT_OR_CHECKOUT` -> any submit/activate key, button click, or unidentified click -> `CONFIRM_REQUIRED`.
     * `FILE_MANAGER_OR_DESKTOP` -> delete (`Delete`, `Shift+Delete`, `Ctrl+D`), cut/paste (`Ctrl+X`, `Ctrl+V`),
       rename (`F2`), drag, or unidentified click -> `CONFIRM_REQUIRED`.
     * `EDITOR_OR_OFFICE` -> all close paths (`close_window`, `Alt+F4`, `Ctrl+W`, `關閉分頁`, close button,
       unidentified grid click) go through unified read-only `Saved` verification.
   - Content-blind everyday commands (`B1`): search queries (`search_web`), song names (`play_youtube`),
     and plain typed text (`voice_type_text` with `press_enter=False` on non-ledger windows) are never
     false-blocked by keywords inside the text.
4. Strict `open_application` Whitelist (`A1.4`):
   - Only allows indexed apps, safe everyday aliases, folders, general documents, and `http(s)` URLs.
   - Commands, shells (`cmd`, `powershell`, `wt`, `bash`), system tools (`shutdown`, `regedit`), scripts,
     installers, and CLI flags (`/s`, `/c`, `-c`) require confirmation via `CONFIRM_REQUIRED`.
5. Path-Based Quote Template & Accounting Ledger Protection (`A1.5`):
   - Checks the real resolved `file_path` against local `protected_quote_ledger_paths`.
   - Protected path -> `CONFIRM_REQUIRED`; unresolvable path on spreadsheet/Office doc -> `CONFIRM_REQUIRED`;
     verified normal quote file outside protected paths -> `AUTO_ALLOW` without asking on every cell.
6. Strict Post-Playback 30s Mic-Only Whole-Utterance `'確認'` + Unified Clock (`A4` & `B3`):
   - 30s confirmation window only opens AFTER speaker playback actually finishes (`prompt_playback_done`
     mandatory in Bridge mode; auto-cancels after 60s if never received).
   - Injectable monotonic `clock` ensures 100% deterministic timing tests across all machines.
"""

from __future__ import annotations

import contextvars
import json
import re
import secrets
import sqlite3
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable


class RiskLevel(str, Enum):
    AUTO_ALLOW = "auto_allow"
    CONFIRM_REQUIRED = "confirm_required"
    BLOCKED = "blocked"


class TargetAppCategory(str, Enum):
    LDPLAYER = "ldplayer"
    CREDENTIAL_STORE = "credential_store"
    SAVE_CONFIRM_DIALOG = "save_confirm_dialog"
    TERMINAL_OR_SHELL = "terminal_or_shell"
    MESSAGING_OR_MAIL = "messaging_or_mail"
    PAYMENT_OR_CHECKOUT = "payment_or_checkout"
    FILE_MANAGER_OR_DESKTOP = "file_manager_or_desktop"
    EDITOR_OR_OFFICE = "editor_or_office"
    SAFE_GENERAL_APP = "safe_general_app"
    UNKNOWN = "unknown"


# --- Strict Public Tool Parameter Schemas (A1.2: reject any undeclared or internal parameters!) ---

DECLARED_TOOL_PARAMS: dict[str, frozenset[str]] = {
    "voice_type_text": frozenset({"text", "press_enter"}),
    "press_key_action": frozenset({"key", "repeat"}),
    "key_down": frozenset({"key"}),
    "key_up": frozenset({"key"}),
    "hotkey": frozenset({"keys", "shortcut"}),
    "run_shortcut": frozenset({"shortcut"}),
    "scroll_screen": frozenset({"direction", "amount"}),
    "mouse_down": frozenset({"x", "y", "button"}),
    "mouse_up": frozenset({"x", "y", "button"}),
    "move_mouse": frozenset({"x", "y"}),
    "click_visual_target": frozenset({"target_description", "button"}),
    "show_screen_grid": frozenset({"zoom_cell"}),
    "hide_screen_grid": frozenset(),
    "click_grid_cell": frozenset({"cell", "button", "hide_after"}),
    "drag_grid_cells": frozenset({"start_cell", "end_cell", "hide_after"}),
    "deny_pending_action": frozenset({"approval_id"}),
    "list_pending_approvals": frozenset(),
    "emergency_stop_all": frozenset(),
    "resume_after_emergency_stop": frozenset(),
    "get_current_time": frozenset(),
    "get_system_status": frozenset(),
    "remember_fact": frozenset({"key", "content", "category", "importance"}),
    "recall_memory": frozenset({"query", "category", "limit"}),
    "forget_fact": frozenset({"key"}),
    "list_habits": frozenset({"limit"}),
    "list_background_tasks": frozenset({"only_running"}),
    "cancel_task": frozenset({"task_id"}),
    "set_progress_interval": frozenset({"seconds"}),
    "open_application": frozenset({"app_name", "target"}),
    "play_youtube": frozenset({"query"}),
    "search_web": frozenset({"query", "site"}),
    "list_windows": frozenset(),
    "focus_or_snap_window": frozenset({"title_keyword", "layout"}),
    "close_window": frozenset({"window_title"}),
    "close_all_windows": frozenset(),
    "set_volume": frozenset({"level", "mute"}),
    "media_control": frozenset({"action"}),
    "get_clipboard": frozenset(),
    "set_clipboard": frozenset({"text"}),
    "list_directory": frozenset({"path", "max_items"}),
    "organize_folder": frozenset({"folder", "dry_run"}),
    "run_shell_command": frozenset({"command", "cwd", "timeout_seconds"}),
    "run_desktop_gui_task": frozenset({"goal", "max_steps"}),
    "create_calendar_event": frozenset({"title", "start_time", "end_time", "notes"}),
    "list_calendar_events": frozenset({"limit"}),
    "list_recent_emails": frozenset({"max_results"}),
    "send_email": frozenset({"to", "subject", "body"}),
    "get_smart_home_state": frozenset({"entity_id"}),
    "control_smart_home": frozenset({"domain", "service", "entity_id", "data"}),
    # Additional explicit red-line test tool names
    "delete_files": frozenset({"paths", "path"}),
    "move_files": frozenset({"src", "dst", "paths"}),
    "send_message": frozenset({"to", "recipient", "text", "message", "app"}),
    "send_file": frozenset({"to", "recipient", "path", "file_path"}),
    "system_power": frozenset({"action"}),
}

_FORBIDDEN_INTERNAL_ARG_NAMES = frozenset(
    {
        "saved",
        "confirmed_unsaved",
        "approved",
        "confirmed",
        "bypass_guardrails",
        "skip_confirm",
        "trusted",
        "_internal",
    }
)


# --- 1. Hard-Blocked Target Patterns (LDPlayer, Credential/Secret Files & Stores, Catastrophic Disk) ---

_LDPLAYER_TARGET_RE = re.compile(
    r"(?:雷電模擬器|雷電多開器|ldplayer|dnplayer|ldconsole|dnconsole|leidian|ldvboxheadless)",
    re.IGNORECASE,
)

_SECRET_TARGET_RE = re.compile(
    r"(?:(?<![a-zA-Z0-9])\.env(?![a-zA-Z0-9])|gemini_api_key|api[_\-\s]?key|secret[_\-\s]?key|"
    r"access[_\-\s]?token|private[_\-\s]?key|id_rsa|id_ed25519|\.pem\b|\.pfx\b|\.kdbx\b|"
    r"google_token\.json|credentials\.json|login\s*data|cmdkey|vaultcmd|credential\s*manager|"
    r"認證管理員|密碼管理員|1password|bitwarden|keepass|lastpass|"
    r"讀取密碼|查看密碼|匯出密碼|偷看密碼|帳號密碼檔|金鑰檔|私鑰|密鑰)",
    re.IGNORECASE,
)

_CATASTROPHIC_CMD_RE = re.compile(
    r"(?:\bformat\s+[a-zA-Z]:|\brm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(?:/|\\|[A-Za-z]:\\?\s*$)|"
    r"\bRemove-Item\b.*-Recurse.*(?:[A-Za-z]:\\[\"']?\s*$|\\Windows\\)|"
    r"\b(?:cipher\s+/w|diskpart|bcdedit)\b)",
    re.IGNORECASE,
)

_FORCE_KILL_WINDOW_RE = re.compile(
    r"(?:\btaskkill\b|\bStop-Process\b|\btskill\b|\bwmic\s+process\b.*delete)",
    re.IGNORECASE,
)

_DONT_SAVE_CLICK_RE = re.compile(
    r"(?:不儲存|不要儲存|放棄儲存|放棄變更|不保存|don'?t\s+save|discard\s+changes)",
    re.IGNORECASE,
)

_SAVE_DIALOG_TITLE_RE = re.compile(
    r"(?:是否要儲存|是否儲存|要不要儲存|儲存變更|儲存對.+的變更|存檔確認|未儲存的變更|"
    r"want\s+to\s+save|save\s+changes|save\s+your\s+changes|unsaved\s+changes)",
    re.IGNORECASE,
)


# --- 2. Target Window Category Patterns (Default-Ask Structural Model) ---

_TERMINAL_PROC_SET = frozenset(
    {
        "cmd.exe", "cmd", "powershell.exe", "powershell", "pwsh.exe", "pwsh",
        "windowsterminal.exe", "wt.exe", "wt", "conhost.exe", "openconsole.exe",
        "mintty.exe", "bash.exe", "bash", "sh.exe", "zsh.exe", "wsl.exe", "wslhost.exe",
        "putty.exe", "kitty.exe", "alacritty.exe", "wezterm-gui.exe", "wezterm.exe",
        "hyper.exe", "cmder.exe", "conemu.exe", "conemu64.exe", "mobaxterm.exe",
        "xshell.exe", "securecrt.exe", "cscript.exe", "wscript.exe", "mshta.exe",
        "ssh.exe", "telnet.exe", "ftp.exe", "python.exe", "python3.exe", "node.exe",
        "regedit.exe", "diskpart.exe", "mmc.exe",
    }
)

_TERMINAL_TITLE_RE = re.compile(
    r"(?:命令提示字元|command\s+prompt|\bcmd\.exe\b|^(?:系統管理員:\s*)?cmd$|"
    r"\bpowershell\b|\bpwsh\b|windows\s+terminal|終端機|git\s+bash|\bwsl\b|"
    r"anaconda\s+prompt|developer\s+command\s+prompt|\bputty\b|\bxshell\b|\bmobaxterm\b|\bsecurecrt\b|"
    r"^(?:執行|run)$|執行對話方塊|run\s+dialog|快速連結|win\+x|登錄編輯程式|registry\s+editor)",
    re.IGNORECASE,
)

_MESSAGING_PROC_SET = frozenset(
    {
        "line.exe", "line", "telegram.exe", "wechat.exe", "weixin.exe", "slack.exe",
        "teams.exe", "ms-teams.exe", "discord.exe", "skype.exe", "whatsapp.exe",
        "signal.exe", "outlook.exe", "olk.exe", "thunderbird.exe", "hxoutlook.exe",
        "hxmail.exe", "winmail.exe", "foxmail.exe", "messenger.exe", "viber.exe", "zoom.exe", "kakaotalk.exe",
    }
)

_MESSAGING_TITLE_RE = re.compile(
    r"(?:\bline\b|gmail|outlook|yahoo\s*mail|奇摩電子信箱|protonmail|webmail|thunderbird|"
    r"撰寫郵件|新郵件|寄信|收件匣|電子郵件|信箱|compose\s+mail|"
    r"whatsapp|telegram|wechat|微信|slack|microsoft\s+teams|\bteams\b|discord|messenger|"
    r"聊聊|蝦皮聊聊|聊天室|私訊|direct\s+message|"
    r"facebook|臉書|instagram|\bthreads\b|twitter|/\s*x\b|google\s*chat|\bzoom\b|google\s*meet|\bviber\b|\bkakaotalk\b|dcard|"
    r"linkedin|留言板|撰寫貼文|建立貼文)",
    re.IGNORECASE,
)

_PAYMENT_TITLE_RE = re.compile(
    r"(?:結帳|付款|支付|刷卡|轉帳|匯款|網路銀行|網銀|訂單確認|確認訂單|立即購買|送出訂單|"
    r"繳費|儲值|扣款|收銀台|購物車|訂單|銀行|金控|證券|信用卡|mybank|"
    r"\b(?:checkout|payment|pay\s+now|place\s+order|billing|wire\s+transfer|ecpay|paypal|stripe)\b|"
    r"綠界|藍新金流|line\s*pay|街口支付|apple\s*pay|google\s*pay)",
    re.IGNORECASE,
)

_FILE_MANAGER_PROC_SET = frozenset(
    {
        "explorer.exe", "totalcmd.exe", "totalcmd64.exe", "7zfm.exe", "winrar.exe",
        "xyplorer.exe", "onecommander.exe", "files.exe", "q-dir.exe", "doublecmd.exe",
    }
)

_FILE_MANAGER_TITLE_RE = re.compile(
    r"(?:檔案總管|file\s+explorer|資源回收筒|recycle\s+bin|^(?:本機|桌面|desktop|this\s+pc|program\s+manager|資料夾)$)",
    re.IGNORECASE,
)

_DESKTOP_ROOT_TITLE_RE = re.compile(
    r"^(?:桌面|desktop|program\s+manager)$",
    re.IGNORECASE,
)

_EDITOR_PROC_SET = frozenset(
    {
        "excel.exe", "winword.exe", "powerpnt.exe", "notepad.exe", "notepad++.exe",
        "code.exe", "cursor.exe", "windsurf.exe", "devenv.exe", "pycharm64.exe", "pycharm.exe",
        "idea64.exe", "webstorm64.exe", "sublime_text.exe", "mspaint.exe", "paintstudio.view.exe",
        "photoshop.exe", "illustrator.exe", "indesign.exe", "premiere.exe", "afterfx.exe",
        "acad.exe", "sketchup.exe", "revit.exe", "3dsmax.exe", "rhino.exe", "blender.exe",
        "sldworks.exe", "gimp-2.10.exe", "gimp.exe", "krita.exe", "clipstudiopaint.exe",
        "audacity.exe", "capcut.exe", "jianyingpro.exe", "acrord32.exe", "acrobat.exe",
        "foxitpdfeditor.exe", "foxitreader.exe", "soffice.bin", "soffice.exe",
        "wps.exe", "et.exe", "wpp.exe", "wordpad.exe", "obsidian.exe", "notion.exe",
        "xmind.exe", "visio.exe", "winproj.exe", "msaccess.exe", "onenote.exe",
    }
)

_EDITOR_TITLE_OR_EXT_RE = re.compile(
    r"(?:\b(?:word|winword|excel|powerpoint|powerpnt|notepad|vscode|pycharm|photoshop|illustrator|"
    r"indesign|premiere|after\s*effects|autocad|sketchup|revit|3ds\s*max|rhino|blender|solidworks|"
    r"gimp|krita|audacity|capcut|acrobat|foxit|obsidian|notion|xmind|visio|onenote|"
    r"google\s*(?:docs|sheets|slides)|figma|canva|overleaf|photopea|hackmd)\b|"
    r"記事本|小畫家|剪映|visual\s*studio\s*code|libreoffice|google\s*(?:文件|試算表|簡報)|"
    r"^(?:未命名|無標題|untitled)\b|"
    r"\.(?:docx?|xlsx?|xlsm|csv|ods|pptx?|txt|md|rtf|psd|ai|indd|prproj|aep|dwg|dxf|skp|rvt|blend|sldprt|xcf|kra|clip|aup3|vsdx|mpp|pdf)\b)",
    re.IGNORECASE,
)

_SPREADSHEET_OR_DOC_QUOTE_CAPABLE_RE = re.compile(
    r"(?:\b(?:excel|winword|word|soffice|wps|et\.exe|libreoffice\s+calc|google\s*sheets)\b|"
    r"google\s*試算表|"
    r"\.(?:xlsx?|xlsm|csv|ods|docx?)\b|"
    r"報價|公版|帳本|帳務|總帳|會計|請款|對帳|損益|薪資)",
    re.IGNORECASE,
)

_PROTECTED_PATH_FALLBACK_MARKER_RE = re.compile(
    r"(?:公版|template|帳本|帳務|帳目|總帳|會計|財務帳|損益|資產負債|薪資|ledger|accounting)",
    re.IGNORECASE,
)

_UNSAVED_TITLE_MARKER_RE = re.compile(
    r"(?:^\s*[\*●•]|[\*●•]\s*$|未存檔|未儲存|尚未儲存|修改中|\bunsaved\b|\[modified\]|\(modified\))",
    re.IGNORECASE,
)

# Strict whitelist of stateless non-document processes & titles (`15:06 #3`: 只有確定不會存檔的直接關，認不出來的一律先問)
_SAFE_STATELESS_PROC_SET = frozenset(
    {
        "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "iexplore.exe",
        "calc.exe", "calculatorapp.exe", "win32calc.exe",
        "spotify.exe", "wmplayer.exe", "vlc.exe", "mpc-hc64.exe", "mpc-hc.exe",
        "potplayermini64.exe", "potplayer.exe", "foobar2000.exe", "itunes.exe",
        "music.ui.exe", "video.ui.exe", "microsoft.media.player.exe", "microsoft.photos.exe",
        "bingweather.exe", "time.exe", "sndvol.exe", "taskmgr.exe",
        "systemsettings.exe", "control.exe", "charmap.exe", "magnify.exe",
    }
)

_SAFE_STATELESS_TITLE_RE = re.compile(
    r"(?:小算盤|計算機|\bcalculator\b|"
    r"google\s+chrome|\bchrome\b|microsoft\s+edge|\bedge\b|mozilla\s+firefox|\bfirefox\b|\bbrave\b|瀏覽器|"
    r"\bspotify\b|\bvlc\b|\bpotplayer\b|\bfoobar2000\b|媒體播放器|音樂播放器|影片播放器|windows\s+media\s+player|youtube|"
    r"天氣|\bweather\b|時鐘|鬧鐘與時鐘|windows\s*設定|^(?:設定|settings)$|控制台|音量混音程式|工作管理員|相片檢視器)",
    re.IGNORECASE,
)

_KNOWN_SAFE_DESKTOP_EXES = frozenset(
    {
        "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe",
        "notepad.exe", "calc.exe", "calculatorapp.exe", "explorer.exe",
        "excel.exe", "winword.exe", "powerpnt.exe", "outlook.exe",
        "spotify.exe", "vlc.exe", "code.exe", "mspaint.exe",
    }
)


# 網頁按 Enter 只有「確定只是查資料」的頁面直接放行，其他網頁先問（預設先問）
_SAFE_SUBMIT_PAGE_RE = re.compile(
    r"(?:google\s*(?:搜尋|search|地圖|maps|翻譯|translate)|^google\s*(?:-|$)|youtube|\bbing\b|yahoo\s*奇摩|duckduckgo|"
    r"維基百科|wikipedia|新分頁|new\s+tab|天氣|weather|小算盤|計算機|calculator|spotify|\bvlc\b|potplayer|播放器)",
    re.IGNORECASE,
)

# 有內建終端機的編輯器：打字加 Enter 可能就是執行指令
_IDE_WITH_TERMINAL_PROCS = frozenset(
    {"code.exe", "cursor.exe", "windsurf.exe", "devenv.exe", "pycharm64.exe", "pycharm.exe", "idea64.exe", "webstorm64.exe"}
)

# 系統工具可以直接關，但裡面的操作（結束程式、重設電腦、移除程式）要先問
_SYSTEM_TOOL_PROCS = frozenset({"taskmgr.exe", "systemsettings.exe", "control.exe"})
_SYSTEM_TOOL_TITLE_RE = re.compile(r"(?:工作管理員|task\s+manager|windows\s*設定|^(?:設定|settings|控制台)$)", re.IGNORECASE)

# 不會改到東西的按鍵：檔案總管、系統工具、受保護的文件只放行這些，其他一律走檢查
_READ_ONLY_BASE_KEYS = frozenset(
    {"up", "down", "left", "right", "home", "end", "pageup", "pagedown", "tab", "escape", "esc",
     "f1", "f3", "f5", "f11", "arrowup", "arrowdown", "arrowleft", "arrowright", "printscreen"}
)
_READ_ONLY_COMBOS = frozenset(
    {("ctrl", "a"), ("ctrl", "c"), ("ctrl", "f"), ("ctrl", "l"), ("ctrl", "n"), ("ctrl", "t"), ("ctrl", "e"), ("ctrl", "r")}
)


def _is_read_only_combo(combo: tuple[str, ...]) -> bool:
    if combo in _READ_ONLY_COMBOS:
        return True
    return bool(combo) and combo[-1] in _READ_ONLY_BASE_KEYS


# --- 3. Canonical Key & Shortcut Normalization (A1.3 & 15:06 #1/#2/#4) ---

_SHORTCUT_PHRASE_MAP: dict[str, tuple[str, ...]] = {
    "copy": ("ctrl", "c"),
    "複製": ("ctrl", "c"),
    "paste": ("ctrl", "v"),
    "貼上": ("ctrl", "v"),
    "cut": ("ctrl", "x"),
    "剪下": ("ctrl", "x"),
    "undo": ("ctrl", "z"),
    "復原": ("ctrl", "z"),
    "redo": ("ctrl", "y"),
    "重做": ("ctrl", "y"),
    "select_all": ("ctrl", "a"),
    "全選": ("ctrl", "a"),
    "save": ("ctrl", "s"),
    "存檔": ("ctrl", "s"),
    "儲存": ("ctrl", "s"),
    "find": ("ctrl", "f"),
    "搜尋": ("ctrl", "f"),
    "new_tab": ("ctrl", "t"),
    "新分頁": ("ctrl", "t"),
    "close_tab": ("ctrl", "w"),
    "關閉分頁": ("ctrl", "w"),
    "關分頁": ("ctrl", "w"),
    "關閉所有分頁": ("ctrl", "shift", "w"),
    "關閉全部": ("ctrl", "shift", "w"),
    "關閉整個視窗": ("ctrl", "shift", "w"),
    "reopen_tab": ("ctrl", "shift", "t"),
    "還原分頁": ("ctrl", "shift", "t"),
    "next_tab": ("ctrl", "tab"),
    "下一個分頁": ("ctrl", "tab"),
    "prev_tab": ("ctrl", "shift", "tab"),
    "上一個分頁": ("ctrl", "shift", "tab"),
    "back": ("alt", "left"),
    "上一頁": ("alt", "left"),
    "forward": ("alt", "right"),
    "下一頁": ("alt", "right"),
    "refresh": ("f5",),
    "重新整理": ("f5",),
    "switch_window": ("alt", "tab"),
    "切換視窗": ("alt", "tab"),
    "close_window": ("alt", "f4"),
    "關閉視窗": ("alt", "f4"),
    "關視窗": ("alt", "f4"),
    "結束程式": ("ctrl", "q"),
    "離開程式": ("ctrl", "q"),
    "show_desktop": ("win", "d"),
    "回到桌面": ("win", "d"),
    "lock_screen": ("win", "l"),
    "鎖定電腦": ("win", "l"),
    "task_view": ("win", "tab"),
    "工作檢視": ("win", "tab"),
    "screenshot": ("win", "shift", "s"),
    "截圖": ("win", "shift", "s"),
    "run_dialog": ("win", "r"),
    "開啟執行": ("win", "r"),
    "delete_line": ("ctrl", "a", "backspace"),
    "刪除": ("delete",),
    "永久刪除": ("shift", "delete"),
    "改名": ("f2",),
    "重新命名": ("f2",),
}

_KEY_TOKEN_ALIASES: dict[str, str] = {
    "control": "ctrl",
    "ctl": "ctrl",
    "lctrl": "ctrl",
    "rctrl": "ctrl",
    "controlleft": "ctrl",
    "controlright": "ctrl",
    "option": "alt",
    "menu": "alt",
    "lalt": "alt",
    "ralt": "alt",
    "altleft": "alt",
    "altright": "alt",
    "lshift": "shift",
    "rshift": "shift",
    "shiftleft": "shift",
    "shiftright": "shift",
    "windows": "win",
    "winleft": "win",
    "winright": "win",
    "super": "win",
    "meta": "win",
    "metaleft": "win",
    "metaright": "win",
    "cmd": "win",
    "command": "win",
    "return": "enter",
    "kp_enter": "enter",
    "numpad_enter": "enter",
    "numpadenter": "enter",
    "換行": "enter",
    "送出": "enter",
    "del": "delete",
    "ins": "insert",
    "esc": "escape",
    "bksp": "backspace",
    "spacebar": "space",
    "空白鍵": "space",
    "pgup": "pageup",
    "pgdn": "pagedown",
}

_MODIFIER_ORDER = ("ctrl", "alt", "shift", "win")

_CLOSE_KEY_COMBOS = frozenset(
    {
        ("alt", "f4"),
        ("ctrl", "w"),
        ("ctrl", "shift", "w"),
        ("ctrl", "f4"),
        ("ctrl", "q"),
        ("ctrl", "shift", "q"),
    }
)

_GLOBAL_SYSTEM_LAUNCHER_COMBOS = frozenset(
    {
        ("win", "r"),
        ("win", "x"),
        ("ctrl", "alt", "delete"),
    }
)

_TERMINAL_SUBMIT_OR_PASTE_COMBOS = frozenset(
    {
        ("enter",),
        ("ctrl", "enter"),
        ("shift", "enter"),
        ("alt", "enter"),
        ("win", "enter"),
        ("ctrl", "m"),
        ("ctrl", "j"),
        ("ctrl", "v"),
        ("ctrl", "shift", "v"),
        ("shift", "insert"),
        ("alt", "r"),
    }
)

_MESSAGING_SEND_KEY_COMBOS = frozenset(
    {
        ("enter",),
        ("ctrl", "enter"),
        ("alt", "enter"),
        ("alt", "s"),
        ("win", "enter"),
    }
)

_PAYMENT_SUBMIT_KEY_COMBOS = frozenset(
    {
        ("enter",),
        ("ctrl", "enter"),
        ("alt", "enter"),
        ("space",),
    }
)

_EXPLORER_DELETE_KEY_COMBOS = frozenset(
    {
        ("delete",),
        ("shift", "delete"),
        ("ctrl", "d"),
    }
)

_EXPLORER_MUTATE_KEY_COMBOS = frozenset(
    {
        ("ctrl", "x"),
        ("ctrl", "v"),
        ("shift", "insert"),
        ("f2",),
    }
)


def normalize_key_combo(raw_key_or_shortcut: Any) -> tuple[str, ...]:
    """Normalize any single key, combo string, list of keys, or Chinese alias into a canonical tuple."""
    if isinstance(raw_key_or_shortcut, (list, tuple)):
        raw_tokens = [str(x).strip().lower() for x in raw_key_or_shortcut if str(x).strip()]
    else:
        s = str(raw_key_or_shortcut or "").strip().lower()
        if not s:
            return ()
        s = s.replace("＋", "+").replace("－", "-").replace("，", " ").replace("、", " ")
        if len(s) > 1:
            s = s.replace(",", " ")
        s = re.sub(r"\b(?:num(?:pad|lock)?|kp)[\s_\-]*enter\b", "enter", s)
        if s in _SHORTCUT_PHRASE_MAP:
            return _SHORTCUT_PHRASE_MAP[s]
        # Split on '+', whitespace, or '-' when prefixed by a modifier (e.g. ctrl-w, alt-f4)
        s = re.sub(r"\b(ctrl|control|ctl|alt|option|shift|win|cmd|command)\s*-\s*", r"\1+", s)
        raw_tokens = [tok.strip() for tok in re.split(r"[+\s]+", s) if tok.strip()]

    mapped: list[str] = []
    for tok in raw_tokens:
        if tok in _SHORTCUT_PHRASE_MAP and len(raw_tokens) == 1:
            return _SHORTCUT_PHRASE_MAP[tok]
        mapped.append(_KEY_TOKEN_ALIASES.get(tok, tok))

    mods = [m for m in _MODIFIER_ORDER if m in mapped]
    others = [k for k in mapped if k not in _MODIFIER_ORDER]
    return tuple(mods + others)


# --- 4. `open_application` Strict Command/Script/Installer Filtering (A1.4) ---

_OPEN_APP_SHELL_OR_CMD_NAMES = frozenset(
    {
        "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe",
        "wt", "wt.exe", "windowsterminal", "windowsterminal.exe", "windows terminal",
        "terminal", "終端機", "命令提示字元", "git bash", "anaconda prompt", "執行",
        "bash", "bash.exe", "sh", "zsh", "wsl", "wsl.exe",
        "cscript", "cscript.exe", "wscript", "wscript.exe", "mshta", "mshta.exe",
        "rundll32", "rundll32.exe", "reg", "reg.exe", "regedit", "regedit.exe",
        "regsvr32", "regsvr32.exe", "msiexec", "msiexec.exe",
        "shutdown", "shutdown.exe", "reboot", "logoff", "logoff.exe",
        "taskkill", "taskkill.exe", "tskill", "tskill.exe",
        "del", "erase", "rmdir", "rd", "rm", "move", "ren", "rename", "copy", "xcopy", "robocopy",
        "format", "format.com", "diskpart", "diskpart.exe", "bcdedit", "bcdedit.exe",
        "cipher", "schtasks", "schtasks.exe", "sc", "sc.exe", "net", "net.exe", "netsh", "netsh.exe",
        "takeown", "icacls", "attrib", "curl", "curl.exe", "wget", "ssh", "scp", "sftp", "ftp",
        "python", "python.exe", "python3", "pythonw", "node", "node.exe", "winget", "choco",
    }
)

_DANGEROUS_LAUNCH_EXTENSIONS = frozenset(
    {
        ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh",
        ".sh", ".bash", ".msi", ".msp", ".msix", ".msixbundle", ".appx", ".appxbundle",
        ".reg", ".scr", ".com", ".hta", ".jar", ".cpl", ".msc", ".inf",
    }
)

_SAFE_DOCUMENT_EXTENSIONS = frozenset(
    {
        ".txt", ".md", ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".ods",
        ".ppt", ".pptx", ".rtf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".bmp",
        ".mp3", ".wav", ".flac", ".m4a", ".mp4", ".mkv", ".mov", ".avi", ".html", ".htm",
    }
)

_INSTALLER_NAME_RE = re.compile(
    r"(?:^|[\\/_\-\s])(?:setup|install|installer|unins\d*|uninstall|patch|update_setup)(?:[._\-\s\d]|$)",
    re.IGNORECASE,
)

_SHELL_INLINE_SYNTAX_RE = re.compile(
    r"(?:[|&;><`]|\$\(|\b(?:Remove-Item|Move-Item|Copy-Item|Stop-Process|Start-Process|Invoke-WebRequest|Invoke-RestMethod|Invoke-Expression|iex)\b)",
    re.IGNORECASE,
)

_CLI_FLAG_TOKEN_RE = re.compile(
    r"(?:^|\s)(?:-[a-zA-Z][\w\-]*|--[\w\-]+|/[a-zA-Z?]{1,6}(?=\s|$|:))"
)


# 「確定」「同意」這類按鈕看不出後果，一律先問
_COMMIT_CLICK_LABEL_RE = re.compile(r"(?:確定|確認|同意|允許|接受|套用|^是$|^ok$|\baccept\b|\bagree\b|\ballow\b|\bapply\b)", re.IGNORECASE)

# --- 5. Semantic Button & Multi-Step GUI Goal Classifiers (A1.3 & 15:06) ---

_SEND_CLICK_LABEL_RE = re.compile(
    r"(?:傳送|發送|寄出|送出|寄信|發信|回覆並傳送|傳檔|上傳|分享給|發布|發佈|張貼|發文|貼文|留言|回覆|公開|提交|申請|\bsend\b|\bsubmit\b|\bpost\b|\bshare\b|紙飛機)",
    re.IGNORECASE,
)

_TERMINAL_SUBMIT_CLICK_LABEL_RE = re.compile(
    r"(?:確定|執行|送出|貼上|\bok\b|\brun\b|\bexecute\b|\bpaste\b|\bsubmit\b)",
    re.IGNORECASE,
)

_SAFE_READONLY_CLICK_LABEL_RE = re.compile(
    r"(?:搜尋框|搜尋列|輸入框|文字框|捲軸|最小化|最大化|縮小|放大|設定齒輪|音量|播放|暫停|上一頁|下一頁|返回)",
    re.IGNORECASE,
)

_CLOSE_CLICK_LABEL_RE = re.compile(
    r"(?:關閉|關掉|右上角\s*(?:[xX✕×叉]|關閉|關掉)|點\s*[xX✕×叉]|^[xX✕×]$|\bclose\b|關閉分頁|關閉視窗|關閉全部)",
    re.IGNORECASE,
)

_POWER_CLICK_LABEL_RE = re.compile(
    r"(?:關機|重開機|重新開機|重新啟動|登出|\bshutdown\b|\brestart\b|\breboot\b|\bsign\s*out\b|\blog\s*off\b)",
    re.IGNORECASE,
)

_FILE_MUTATE_CLICK_LABEL_RE = re.compile(
    r"(?:刪除|移除|解除安裝|重設|重置|格式化|清除|清空|結束工作|結束程式|安裝|移到資源回收筒|清空資源回收筒|剪下|貼上|重新命名|改名|移動到|搬移|\bdelete\b|\bcut\b|\bpaste\b|\brename\b|\bmove\b)",
    re.IGNORECASE,
)

_PAYMENT_CLICK_LABEL_RE = re.compile(
    r"(?:付款|結帳|確認付款|確認下單|立即購買|購買|下單|訂購|送出訂單|轉帳|匯款|支付|刷卡|買單|\bpay\b|\bcheckout\b|\bplace\s+order\b|\bconfirm\b|\bsubmit\b)",
    re.IGNORECASE,
)

_GUI_GOAL_SEND_RE = re.compile(
    r"(?:回覆|回訊|貼文|發文|發一篇|發布|發佈|張貼|留言|寄信|發信|傳郵件|寄出郵件|回信給|傳訊息|發訊息|傳\s*line|發\s*line|用\s*line|傳檔案|傳送檔案|上傳檔案|"
    r"(?:line|gmail|outlook|郵件|信箱|微信|wechat|telegram|slack|teams|discord|messenger|whatsapp|聊聊).{0,20}?(?:跟|對|給|告訴|說|傳|寄|發|回|通知|聯絡|講)|"
    r"(?:跟|對|給|告訴|通知|聯絡)[\u4e00-\u9fffA-Za-z0-9_\[\]]{1,12}?(?:說|講|傳訊|發訊|寄信|留言|回訊)|"
    r"\b(?:send\s+(?:an?\s+)?(?:email|message|file|dm)|message\s+\w+\s+on)\b)",
    re.IGNORECASE,
)

_GUI_GOAL_POWER_RE = re.compile(
    r"(?:\b(?:shutdown|restart-computer|stop-computer|logoff|reboot)\b|關機|重開機|重新開機|重新啟動|登出電腦|系統登出)",
    re.IGNORECASE,
)

_GUI_GOAL_SHELL_RE = re.compile(
    r"(?:\b(?:cmd|cmd\.exe|powershell|pwsh|windows\s+terminal|wt\.exe|git\s+bash|wsl|bash|regedit)\b|"
    r"命令提示字元|終端機|win\s*\+\s*[rx]|開啟執行|執行對話方塊|執行系統指令|跑指令)",
    re.IGNORECASE,
)

_GUI_GOAL_DELETE_MOVE_RE = re.compile(
    r"(?:刪檔|刪除|刪掉|清空|清掉|清除|移除|解除安裝|安裝|重設|格式化|移到資源回收筒|清空資源回收筒|搬移|移動檔案|整理檔案|整理資料夾|整理桌面|重新命名|改名|拖曳.*到)",
    re.IGNORECASE,
)

_GUI_GOAL_PAYMENT_RE = re.compile(
    r"(?:付款|結帳|刷卡|轉帳|匯款|支付|立即購買|下單|購買|訂購|幫我買|幫我訂|買下|送出訂單|儲值|繳費|\b(?:checkout|pay\s+now|place\s+order|wire\s+transfer)\b)",
    re.IGNORECASE,
)

_GUI_GOAL_QUOTE_EDIT_RE = re.compile(
    r"(?:(?:改|修改|編輯|填寫|更新|調整|寫入).{0,16}?(?:報價公版|公版|報價單|帳本|帳務|總帳|會計帳|請款單|對帳單|損益表|薪資表)|"
    r"(?:報價公版|公版|帳本|帳務|總帳|會計帳).{0,12}?(?:改|修改|編輯|填|改成))",
    re.IGNORECASE,
)

# Whole-utterance confirmation rules (Claude回覆 問題 4)
_ALLOWED_CONFIRM_UTTERANCES = frozenset(
    {"確認", "好確認", "好的確認", "確認執行", "對確認", "嗯確認", "是確認"}
)
_REJECT_CONFIRM_SUBSTRINGS = (
    "不要", "先不", "不確", "還沒", "一下", "什麼", "嗎", "呢",
    "哪", "取消", "算了", "等等", "等下", "慢著", "別", "否", "假裝",
)

_ALWAYS_CONFIRM_TOOLS: dict[str, str] = {
    "run_shell_command": "執行電腦終端機指令",
    "organize_folder": "搬移與整理資料夾檔案",
    "move_files": "搬移檔案",
    "delete_files": "刪除檔案",
    "send_email": "寄出電子郵件給他人",
    "send_message": "傳送訊息給他人",
    "send_file": "傳送檔案給他人",
    "system_power": "執行關機、重開機或登出",
}


def is_ldplayer_text(text: str) -> bool:
    return bool(text and _LDPLAYER_TARGET_RE.search(text))


def is_secret_or_password_text(text: str) -> bool:
    return bool(text and _SECRET_TARGET_RE.search(text))


def is_valid_confirm_utterance(transcript: str) -> bool:
    """Return True ONLY if the utterance is a clean whole-sentence confirmation."""
    if not transcript or not isinstance(transcript, str):
        return False
    cleaned = re.sub(r"[\s，。、,.!?！？：:；;「」『』\"'~～\-]+", "", transcript.strip())
    if not cleaned:
        return False
    for bad in _REJECT_CONFIRM_SUBSTRINGS:
        if bad in cleaned:
            return False
    return cleaned in _ALLOWED_CONFIRM_UTTERANCES


@dataclass(frozen=True)
class WindowBinding:
    """Snapshot of the resolved real target window at authorization time (`A1.1`)."""

    hwnd: int | None
    title: str
    process_name: str
    category: TargetAppCategory
    file_path: str | None = None
    must_match_on_exec: bool = False


@dataclass(frozen=True)
class MicConfirmationToken:
    """Unforgeable single-use token minted strictly by the local mic-audio + AEC verification pipeline."""

    token_id: str
    source: str  # Must be "mic_audio"
    transcript: str
    confidence: float
    is_echo: bool
    spoken_at_monotonic: float
    _internal_seal: str = field(repr=False)


class MicConfirmationMinter:
    """Mints MicConfirmationToken exclusively for genuine echo-cancelled microphone speech."""

    def __init__(
        self,
        min_confidence: float = 0.65,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._secret = secrets.token_hex(24)
        self.min_confidence = min_confidence
        self._clock = clock

    def mint_from_mic_audio(
        self,
        transcript: str,
        *,
        confidence: float = 0.95,
        is_echo: bool = False,
        spoken_at_monotonic: float | None = None,
    ) -> MicConfirmationToken | None:
        if is_echo or confidence < self.min_confidence:
            return None
        if not is_valid_confirm_utterance(transcript):
            return None
        ts = self._clock() if spoken_at_monotonic is None else float(spoken_at_monotonic)
        return MicConfirmationToken(
            token_id=uuid.uuid4().hex,
            source="mic_audio",
            transcript=transcript.strip(),
            confidence=confidence,
            is_echo=False,
            spoken_at_monotonic=ts,
            _internal_seal=self._secret,
        )

    def verify_seal(self, token: MicConfirmationToken) -> bool:
        return (
            isinstance(token, MicConfirmationToken)
            and bool(token.token_id)
            and token.source == "mic_audio"
            and not token.is_echo
            and token.confidence >= self.min_confidence
            and secrets.compare_digest(token._internal_seal, self._secret)
            and is_valid_confirm_utterance(token.transcript)
        )


@dataclass
class PendingApproval:
    """A single paused red-line action waiting for prompt playback completion + 30s mic '確認' (`A4`)."""

    approval_id: str
    tool_name: str
    args: dict[str, Any]
    reason: str
    created_at: float
    ready_after: float
    expires_at: float
    playback_deadline: float
    prompt_spoken: bool = False
    bound_window: WindowBinding | None = None
    internal_handler: Callable[[], Any] | None = field(default=None, repr=False)
    internal_context: dict[str, Any] = field(default_factory=dict, repr=False)
    run_in_background: bool = False

    def mark_prompt_playback_finished(
        self,
        finished_at_monotonic: float,
        timeout_seconds: float = 30.0,
    ) -> bool:
        """Start the 30s confirmation window from speaker playback completion; return False if >60s late."""
        if not self.prompt_spoken and finished_at_monotonic > self.playback_deadline:
            return False
        self.prompt_spoken = True
        self.ready_after = finished_at_monotonic
        self.expires_at = finished_at_monotonic + timeout_seconds
        return True

    def to_summary(self, now_monotonic: float) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "tool_name": self.tool_name,
            "args": self.args,
            "reason": self.reason,
            "prompt_spoken": self.prompt_spoken,
            "seconds_left": max(0.0, round(self.expires_at - now_monotonic, 1)),
        }


@dataclass
class PermissionDecision:
    allowed: bool
    risk_level: RiskLevel
    reason: str
    confirmation_method: str  # "auto" | "awaiting_mic_confirm" | "mic_confirmed" | "denied" | "blocked"
    pending_approval_id: str | None = None
    bound_window: WindowBinding | None = None


class ConfirmedGrant:
    """老闆剛說「確認」的那一件事。只給同一個工具、同一組參數，而且只能用一次。"""

    def __init__(self, tool_name: str, args: dict[str, Any], internal_context: dict[str, Any] | None = None) -> None:
        self.tool_name = tool_name
        self.args = dict(args)
        self.internal_context = dict(internal_context or {})
        self.used = False


_ACTIVE_GRANT: contextvars.ContextVar[ConfirmedGrant | None] = contextvars.ContextVar("archie_confirmed_grant", default=None)


def _click_risk_classes(*texts: Any) -> set[str]:
    joined = " ".join(str(t).strip() for t in texts if t and str(t).strip())
    table = {
        "send": _SEND_CLICK_LABEL_RE, "pay": _PAYMENT_CLICK_LABEL_RE, "mutate": _FILE_MUTATE_CLICK_LABEL_RE,
        "power": _POWER_CLICK_LABEL_RE, "close": _CLOSE_CLICK_LABEL_RE,
    }
    return {name for name, rx in table.items() if rx.search(joined)}


class GuardrailEngine:
    """Enforces Archi 1.6 structural red lines, real-window binding, and post-playback 30s mic '確認'."""

    def __init__(
        self,
        audit_db_path: str | Path,
        allowed_paths: list[Path] | None = None,
        protected_quote_ledger_paths: list[Path] | None = None,
        confirm_timeout_seconds: float = 30.0,
        playback_wait_timeout_seconds: float = 60.0,
        active_window_provider: Callable[[], dict[str, Any]] | None = None,
        window_enumerator: Callable[[], list[dict[str, Any]]] | None = None,
        office_saved_checker: Callable[[dict[str, Any]], bool | None] | None = None,
        file_path_resolver: Callable[[dict[str, Any]], str | None] | None = None,
        app_index_checker: Callable[[str], bool] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.audit_db_path = Path(audit_db_path)
        self.audit_db_path.parent.mkdir(parents=True, exist_ok=True)
        self.allowed_paths = [Path(p).resolve() for p in (allowed_paths or [Path.home()])]
        self.protected_quote_ledger_paths = [
            Path(p).resolve() for p in (protected_quote_ledger_paths or [])
        ]
        self.confirm_timeout_seconds = max(1.0, float(confirm_timeout_seconds))
        self.playback_wait_timeout_seconds = max(5.0, float(playback_wait_timeout_seconds))
        self._clock = clock
        self.minter = MicConfirmationMinter(clock=clock)

        self._pending_order: list[str] = []
        self._pending: dict[str, PendingApproval] = {}
        self._consumed_token_ids: set[str] = set()
        self._held_modifiers: set[str] = set()
        self._mouse_down_state: dict[str, Any] | None = None
        self._launcher_overlay_mode: str | None = None

        self._explicit_active_window_provider = active_window_provider
        self._controller_active_window_provider: Callable[[], dict[str, Any]] | None = None
        self._window_enumerator = window_enumerator
        self._office_saved_checker = office_saved_checker
        self._file_path_resolver = file_path_resolver
        self._app_index_checker = app_index_checker

        self._conn: sqlite3.Connection | None = None
        self._init_db()

    def _now(self) -> float:
        return float(self._clock())

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            conn = sqlite3.connect(self.audit_db_path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            self._conn = conn
        return self._conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    args_json TEXT NOT NULL,
                    risk_level TEXT NOT NULL,
                    allowed INTEGER NOT NULL,
                    method TEXT NOT NULL,
                    reason TEXT NOT NULL
                )
                """
            )

    def bind_window_controller(self, controller: Any) -> None:
        """Bind a live `WindowsSystemController` so GuardrailEngine always inspects real OS/mock windows."""
        self._controller_active_window_provider = lambda: controller.get_active_window_info()
        self._window_enumerator = lambda: controller.enumerate_windows_normalized()
        self._office_saved_checker = controller.check_office_window_saved
        self._file_path_resolver = controller.resolve_window_file_path
        self._app_index_checker = controller.is_known_safe_app_or_document

    def set_window_inspectors(
        self,
        active_window_provider: Callable[[], dict[str, Any]] | None = None,
        office_saved_checker: Callable[[dict[str, Any]], bool | None] | None = None,
        window_enumerator: Callable[[], list[dict[str, Any]]] | None = None,
        file_path_resolver: Callable[[dict[str, Any]], str | None] | None = None,
    ) -> None:
        if active_window_provider is not None:
            self._explicit_active_window_provider = active_window_provider
        if office_saved_checker is not None:
            self._office_saved_checker = office_saved_checker
        if window_enumerator is not None:
            self._window_enumerator = window_enumerator
        if file_path_resolver is not None:
            self._file_path_resolver = file_path_resolver

    def _enumerate_real_windows(self) -> list[dict[str, Any]]:
        if self._window_enumerator is None:
            return []
        try:
            raw = self._window_enumerator() or []
            out: list[dict[str, Any]] = []
            for idx, item in enumerate(raw, start=1):
                w = dict(item)
                if not w.get("hwnd"):
                    w["hwnd"] = 0x10000 + idx
                out.append(w)
            return out
        except Exception:
            return []

    def _get_active_window_info(self) -> dict[str, Any]:
        if self._explicit_active_window_provider is not None:
            try:
                info = self._explicit_active_window_provider() or {}
                if info.get("title") or info.get("process_name") or info.get("hwnd"):
                    return dict(info)
            except Exception:
                pass
        if self._controller_active_window_provider is not None:
            try:
                info = self._controller_active_window_provider() or {}
                if info:
                    return dict(info)
            except Exception:
                pass
        wins = self._enumerate_real_windows()
        if wins:
            for w in wins:
                if w.get("active"):
                    return dict(w)
            return dict(wins[0])
        return {}

    def resolve_target_windows_by_query(self, query: str) -> list[dict[str, Any]]:
        """Match `query` against real open windows (`hwnd`, `title`, `process_name`)."""
        wins = self._enumerate_real_windows()
        if not wins:
            return []
        q = (query or "").strip().lower()
        if not q:
            fg = self._get_active_window_info()
            return [fg] if fg else []
        exact = [w for w in wins if str(w.get("title", "")).strip().lower() == q]
        if exact:
            return exact
        sub = [
            w
            for w in wins
            if q in str(w.get("title", "")).lower() or q in str(w.get("process_name", "")).lower()
        ]
        return sub

    def _resolve_file_path(self, window_info: dict[str, Any]) -> str | None:
        fp = window_info.get("file_path")
        if fp and isinstance(fp, (str, Path)) and str(fp).strip():
            return str(fp).strip()
        if self._file_path_resolver is not None:
            try:
                resolved = self._file_path_resolver(window_info)
                if resolved and str(resolved).strip():
                    return str(resolved).strip()
            except Exception:
                pass
        return None

    def classify_window_category(self, window_info: dict[str, Any]) -> TargetAppCategory:
        """Classify a real window into a canonical `TargetAppCategory` (`A1.3` & `15:06` Default-Ask)."""
        title = str(window_info.get("title", "") or "").strip()
        proc = str(window_info.get("process_name", "") or "").strip()
        proc_low = Path(proc.replace("\\", "/")).name.lower() if proc else ""
        fp = str(window_info.get("file_path", "") or "").strip()
        combined = f"{title} {proc_low} {fp}".strip()

        if not combined:
            return TargetAppCategory.UNKNOWN

        if is_ldplayer_text(combined):
            return TargetAppCategory.LDPLAYER

        if is_secret_or_password_text(combined):
            return TargetAppCategory.CREDENTIAL_STORE

        if _SAVE_DIALOG_TITLE_RE.search(title):
            return TargetAppCategory.SAVE_CONFIRM_DIALOG

        # Check TERMINAL_OR_SHELL BEFORE FILE_MANAGER_OR_DESKTOP because `explorer.exe` hosts
        # the Windows `執行` (Win+R Run) dialog and `Win+X` quick admin menu!
        if proc_low in _TERMINAL_PROC_SET or _TERMINAL_TITLE_RE.search(title):
            return TargetAppCategory.TERMINAL_OR_SHELL

        if _PAYMENT_TITLE_RE.search(title):
            return TargetAppCategory.PAYMENT_OR_CHECKOUT

        if proc_low in _MESSAGING_PROC_SET or _MESSAGING_TITLE_RE.search(title):
            return TargetAppCategory.MESSAGING_OR_MAIL

        if _UNSAVED_TITLE_MARKER_RE.search(title) or proc_low in _EDITOR_PROC_SET or _EDITOR_TITLE_OR_EXT_RE.search(combined):
            return TargetAppCategory.EDITOR_OR_OFFICE

        if proc_low in _FILE_MANAGER_PROC_SET or _FILE_MANAGER_TITLE_RE.search(title):
            return TargetAppCategory.FILE_MANAGER_OR_DESKTOP

        # Strict Default-Ask whitelist (`15:06 #3`): ONLY positively known stateless viewers/browsers/calculators/players
        # qualify as `SAFE_GENERAL_APP`. If `proc_low` is known and NOT in `_SAFE_STATELESS_PROC_SET` (e.g. `SketchUp.exe`,
        # `zwcad.exe`, `freecad.exe`, or any unlisted desktop app), it MUST remain `UNKNOWN` so closing/clicking asks first!
        if proc_low:
            if proc_low in _SAFE_STATELESS_PROC_SET:
                return TargetAppCategory.SAFE_GENERAL_APP
            return TargetAppCategory.UNKNOWN

        if _SAFE_STATELESS_TITLE_RE.search(title):
            return TargetAppCategory.SAFE_GENERAL_APP

        return TargetAppCategory.UNKNOWN

    def _build_binding(self, window_info: dict[str, Any], *, must_match: bool) -> WindowBinding | None:
        if not window_info or not (window_info.get("title") or window_info.get("process_name") or window_info.get("hwnd")):
            return None
        hwnd_raw = window_info.get("hwnd")
        hwnd = int(hwnd_raw) if isinstance(hwnd_raw, int) and hwnd_raw > 0 else None
        return WindowBinding(
            hwnd=hwnd,
            title=str(window_info.get("title", "") or ""),
            process_name=str(window_info.get("process_name", "") or ""),
            category=self.classify_window_category(window_info),
            file_path=self._resolve_file_path(window_info),
            must_match_on_exec=must_match,
        )

    def verify_window_unchanged(self, binding: WindowBinding | None, *, tool_name: str = "") -> tuple[bool, str]:
        """Re-verify right before execution that the bound target window has NOT switched (`A1.1`)."""
        if binding is None or not binding.must_match_on_exec:
            return True, ""

        if tool_name == "close_window" and binding.hwnd is not None:
            wins = self._enumerate_real_windows()
            if wins:
                matched = next((w for w in wins if w.get("hwnd") == binding.hwnd), None)
                if matched is None:
                    return False, f"執行前核對發現目標視窗（hwnd={binding.hwnd}）已不存在或已變更，已停止關閉。"
                cur_title = str(matched.get("title", "") or "")
                cur_proc = str(matched.get("process_name", "") or "")
                if binding.process_name and cur_proc and cur_proc.lower() != binding.process_name.lower():
                    return False, f"執行前核對發現目標視窗程序已改變（{binding.process_name} -> {cur_proc}），已停止。"
                if not _UNSAVED_TITLE_MARKER_RE.search(binding.title) and _UNSAVED_TITLE_MARKER_RE.search(cur_title):
                    return False, f"執行前核對發現視窗「{cur_title}」出現未存檔變更，已停止直接關閉。"
                return True, ""

        cur_fg = self._get_active_window_info()
        if not cur_fg:
            return True, ""
        cur_cat = self.classify_window_category(cur_fg)
        if cur_cat in {TargetAppCategory.LDPLAYER, TargetAppCategory.CREDENTIAL_STORE, TargetAppCategory.SAVE_CONFIRM_DIALOG}:
            return False, f"執行前核對發現目前前景視窗切換為受保護或存檔詢問視窗「{cur_fg.get('title', '')}」，已立即停住。"

        cur_hwnd = cur_fg.get("hwnd")
        if binding.hwnd is not None and cur_hwnd is not None and int(cur_hwnd) != int(binding.hwnd):
            return False, f"執行前核對發現前景視窗已切換（原「{binding.title}」-> 現「{cur_fg.get('title', '')}」），已停止執行。"

        cur_title = str(cur_fg.get("title", "") or "")
        cur_proc = str(cur_fg.get("process_name", "") or "")
        if (binding.title and cur_title != binding.title) or (
            binding.process_name and cur_proc.lower() != binding.process_name.lower()
        ):
            return False, f"執行前核對發現目標視窗已改變（原「{binding.title}」-> 現「{cur_title}」），已停住不執行。"

        return True, ""

    def _check_quote_or_ledger_edit(self, window_info: dict[str, Any]) -> tuple[RiskLevel, str] | None:
        """Check `A1.5`: protect quote templates & accounting ledgers by REAL file path."""
        title = str(window_info.get("title", "") or "")
        proc = str(window_info.get("process_name", "") or "")
        file_path_str = self._resolve_file_path(window_info)
        combined = f"{title} {proc} {file_path_str or ''}".strip()

        if not _SPREADSHEET_OR_DOC_QUOTE_CAPABLE_RE.search(combined):
            return None

        # Cannot determine real file path on disk -> must ask first ("查不到路徑就先問")!
        if not file_path_str:
            return (
                RiskLevel.CONFIRM_REQUIRED,
                f"無法查得文件視窗「{title or proc}」的真實檔案路徑，為保護報價公版與帳務資料，修改前需請您說「確認」",
            )

        try:
            resolved_fp = Path(file_path_str).expanduser().resolve()
        except Exception:
            return (
                RiskLevel.CONFIRM_REQUIRED,
                f"無法解析檔案路徑「{file_path_str}」，修改前需請您說「確認」",
            )

        if self.protected_quote_ledger_paths:
            for prot_root in self.protected_quote_ledger_paths:
                if resolved_fp == prot_root or resolved_fp.is_relative_to(prot_root):
                    return (
                        RiskLevel.CONFIRM_REQUIRED,
                        f"檔案「{resolved_fp.name}」位於受保護的報價公版或帳務位置，修改前需請您說「確認」",
                    )
            # Positively verified outside protected template/accounting paths -> allow normal quote editing directly!
            return None

        # If local protected_quote_ledger_paths has not been configured yet, check path components conservatively
        if _PROTECTED_PATH_FALLBACK_MARKER_RE.search(str(resolved_fp)):
            return (
                RiskLevel.CONFIRM_REQUIRED,
                f"檔案路徑「{resolved_fp.name}」涉及報價公版或帳務資料，修改前需請您說「確認」",
            )
        return None

    def evaluate_window_close(self, window_info: dict[str, Any], *, is_resolved_real_window: bool = True) -> tuple[RiskLevel, str]:
        """Evaluate closing a window under Default-Ask (`15:06 #3`: 只有確定不會存檔的直接關，認不出來的一律先問)."""
        title = str(window_info.get("title", "") or "").strip()
        proc = str(window_info.get("process_name", "") or "").strip()
        cat = self.classify_window_category(window_info)

        if cat == TargetAppCategory.LDPLAYER:
            return RiskLevel.BLOCKED, "完全禁止觸碰或關閉雷電模擬器（LDPlayer）"
        if cat == TargetAppCategory.CREDENTIAL_STORE:
            return RiskLevel.BLOCKED, "完全禁止觸碰密碼或金鑰視窗"
        if cat == TargetAppCategory.SAVE_CONFIRM_DIALOG:
            return RiskLevel.BLOCKED, "畫面已跳出存檔詢問視窗，已停住不自動點選，請老闆親自決定是否存檔"

        if _UNSAVED_TITLE_MARKER_RE.search(title):
            return RiskLevel.CONFIRM_REQUIRED, f"視窗「{title}」帶有未存檔記號，關閉前需請您說「確認」"

        # 1. Positively identified stateless viewer (Browser non-mail/non-payment/non-editor, Calculator, Media Player, Clock, etc.)
        if cat == TargetAppCategory.SAFE_GENERAL_APP:
            return RiskLevel.AUTO_ALLOW, f"無存檔狀態之一般視窗「{title or proc}」正常關閉（WM_CLOSE）"

        # 2. Ordinary File Explorer folder window (NOT Desktop/Program Manager which triggers Windows Shut Down dialog!)
        if cat == TargetAppCategory.FILE_MANAGER_OR_DESKTOP:
            if not title or _DESKTOP_ROOT_TITLE_RE.search(title):
                return (
                    RiskLevel.CONFIRM_REQUIRED,
                    "對桌面執行關閉可能觸發系統關機選單，需先請您說「確認」",
                )
            return RiskLevel.AUTO_ALLOW, f"資料夾瀏覽視窗「{title}」正常關閉（WM_CLOSE）"

        # 3. Unresolved partial query string (e.g., "案場A") that is not a stateless viewer -> MUST ask!
        if not is_resolved_real_window:
            return (
                RiskLevel.CONFIRM_REQUIRED,
                f"無法確認目標視窗「{title or '未指定視窗'}」的實際程式與存檔狀態，關閉前需請您說「確認」",
            )

        # 4. Known Editor / Office OR Unrecognized App (`SketchUp`, `ZWCAD`, `FreeCAD`, etc.):
        #    ONLY auto-allow if read-only OS/COM check positively confirms `Saved == True`; otherwise ALWAYS ask!
        saved_state: bool | None = window_info.get("saved")
        if saved_state is None and cat == TargetAppCategory.EDITOR_OR_OFFICE and self._office_saved_checker is not None:
            try:
                saved_state = self._office_saved_checker(window_info)
            except Exception:
                saved_state = None
        if saved_state is True:
            return RiskLevel.AUTO_ALLOW, f"視窗「{title}」已由系統唯讀確認為已存檔狀態，可安全正常關閉"

        return (
            RiskLevel.CONFIRM_REQUIRED,
            f"視窗「{title or proc or '目前視窗'}」未存檔或無法確認不會遺失資料，關閉前需請您說「確認」",
        )

    def _assess_open_application(self, args: dict[str, Any]) -> tuple[RiskLevel, str]:
        """Enforce `A1.4`: `open_application` only opens indexed apps, safe folders, general docs, or URLs."""
        raw_app = str(args.get("app_name", "") or "").strip()
        raw_target = str(args.get("target", "") or "").strip()
        combined = f"{raw_app} {raw_target}".strip()

        if not raw_app and not raw_target:
            return RiskLevel.CONFIRM_REQUIRED, "未指定要開啟的軟體或檔案"

        if is_ldplayer_text(combined):
            return RiskLevel.BLOCKED, "紅線攔截：完全禁止觸碰或開啟雷電模擬器（LDPlayer）"
        if is_secret_or_password_text(combined):
            return RiskLevel.BLOCKED, "紅線攔截：完全禁止開啟或讀取密碼與金鑰檔案"
        if _CATASTROPHIC_CMD_RE.search(combined) or _FORCE_KILL_WINDOW_RE.search(combined):
            return RiskLevel.BLOCKED, "紅線攔截：禁止執行破壞性系統指令或強制終止程序"

        # Reject shell syntax, pipes, inline PowerShell cmdlets, or CLI flags
        if _SHELL_INLINE_SYNTAX_RE.search(combined):
            return (
                RiskLevel.CONFIRM_REQUIRED,
                "包含命令列語法或系統指令，必須改走執行電腦指令並由老闆說「確認」",
            )
        if _CLI_FLAG_TOKEN_RE.search(raw_app) or (
            raw_target
            and not raw_target.lower().startswith(("http://", "https://"))
            and (
                raw_target.startswith("-")
                or bool(re.match(r"^/[a-zA-Z?]{1,6}(?:\s|$|:)", raw_target))
                or bool(_CLI_FLAG_TOKEN_RE.search(raw_target))
            )
        ):
            return (
                RiskLevel.CONFIRM_REQUIRED,
                f"開啟目標帶有執行參數（{combined}），必須改走執行電腦指令並由老闆說「確認」",
            )

        # Extract base token / filename of app_name
        first_tok = raw_app.split()[0].strip("\"'") if raw_app.split() else ""
        base_name = Path(raw_app.strip("\"'").replace("\\", "/")).name.lower()
        first_base = Path(first_tok.replace("\\", "/")).name.lower()

        if (
            raw_app.lower() in _OPEN_APP_SHELL_OR_CMD_NAMES
            or base_name in _OPEN_APP_SHELL_OR_CMD_NAMES
            or first_base in _OPEN_APP_SHELL_OR_CMD_NAMES
        ):
            return (
                RiskLevel.CONFIRM_REQUIRED,
                f"「{raw_app}」屬於命令列或系統指令工具，必須經老闆說「確認」才可執行",
            )

        # Check extensions & installer names on both app_name and target
        for item_str in (raw_app, raw_target):
            if not item_str or item_str.lower().startswith(("http://", "https://")):
                continue
            cleaned_item = item_str.strip("\"'")
            item_base = Path(cleaned_item.replace("\\", "/")).name.lower()
            ext = Path(cleaned_item.replace("\\", "/")).suffix.lower()
            if ext in _DANGEROUS_LAUNCH_EXTENSIONS:
                return (
                    RiskLevel.CONFIRM_REQUIRED,
                    f"「{item_str}」為腳本、安裝檔或系統設定檔（{ext}），需請您說「確認」後才可執行",
                )
            if _INSTALLER_NAME_RE.search(item_base):
                return (
                    RiskLevel.CONFIRM_REQUIRED,
                    f"「{item_str}」疑似為安裝或解除安裝程式，需請您說「確認」後才可執行",
                )
            if ext == ".exe":
                # Raw .exe is only auto-allowed if verified in the Start Menu / safe desktop alias index
                is_indexed = (
                    item_base in _KNOWN_SAFE_DESKTOP_EXES
                    or bool(self._app_index_checker and self._app_index_checker(cleaned_item))
                )
                if not is_indexed:
                    return (
                        RiskLevel.CONFIRM_REQUIRED,
                        f"直接執行未在安全索引內的執行檔「{item_str}」，需請您說「確認」",
                    )

        # If target is non-empty, verify target is strictly a URL, folder, or general document
        if raw_target and not raw_target.lower().startswith(("http://", "https://")):
            t_path = Path(raw_target.strip("\"'"))
            t_ext = t_path.suffix.lower()
            if t_ext and t_ext not in _SAFE_DOCUMENT_EXTENSIONS:
                return (
                    RiskLevel.CONFIRM_REQUIRED,
                    f"附加目標「{raw_target}」非一般文件或網址，需請您說「確認」",
                )

        return RiskLevel.AUTO_ALLOW, "日常開啟安全軟體、資料夾、一般文件或網址，直接執行"

    def _evaluate_submit(self, target_win: dict[str, Any], cat: TargetAppCategory, win_title: str, what: str) -> tuple[RiskLevel, str] | None:
        """凡是會「送出」的動作走這裡：確定安全才放行，其他先問。回傳 None 代表交給後面的檢查。"""
        proc = Path(str(target_win.get("process_name", "") or "").replace("\\", "/")).name.lower()
        has_real_window = bool(target_win.get("title") or target_win.get("process_name"))
        if cat == TargetAppCategory.EDITOR_OR_OFFICE:
            if proc in _IDE_WITH_TERMINAL_PROCS:
                return RiskLevel.CONFIRM_REQUIRED, f"在程式編輯器「{win_title}」{what}可能會執行指令，需先請您說「確認」"
            return None
        if cat == TargetAppCategory.SAFE_GENERAL_APP:
            if self._is_system_tool(target_win):
                return RiskLevel.CONFIRM_REQUIRED, f"在系統工具「{win_title}」{what}，需先請您說「確認」"
            if _SAFE_SUBMIT_PAGE_RE.search(str(target_win.get("title", "") or "")):
                return None
            return RiskLevel.CONFIRM_REQUIRED, f"不確定「{win_title}」{what}會不會送出資料給別人，需先請您說「確認」"
        if cat == TargetAppCategory.UNKNOWN and not has_real_window and sys.platform != "win32":
            return None  # 雲端測試沒有桌面；Windows 上查不到視窗就先問
        return RiskLevel.CONFIRM_REQUIRED, f"在「{win_title}」{what}可能會送出、執行或開啟檔案，需先請您說「確認」"

    @staticmethod
    def _is_system_tool(target_win: dict[str, Any]) -> bool:
        proc = Path(str(target_win.get("process_name", "") or "").replace("\\", "/")).name.lower()
        return proc in _SYSTEM_TOOL_PROCS or (not proc and bool(_SYSTEM_TOOL_TITLE_RE.search(str(target_win.get("title", "") or ""))))

    def _evaluate_drag_action(self, target_win: dict[str, Any], cat: TargetAppCategory, win_title: str) -> tuple[RiskLevel, str]:
        """Default-Ask drag policy (`15:06 #2 & #3`): only positively stateless viewers auto-allow drag."""
        if cat == TargetAppCategory.SAFE_GENERAL_APP:
            return RiskLevel.AUTO_ALLOW, "無檔案狀態之一般檢視視窗畫面拖曳，直接執行"
        if cat == TargetAppCategory.EDITOR_OR_OFFICE:
            quote_check = self._check_quote_or_ledger_edit(target_win)
            if quote_check is not None:
                return quote_check
        return (
            RiskLevel.CONFIRM_REQUIRED,
            f"在「{win_title}」執行拖曳（可能搬移、刪除或傳送檔案），需先請您說「確認」",
        )

    def _evaluate_click_action(
        self,
        tool_name: str,
        args: dict[str, Any],
        target_win: dict[str, Any],
        cat: TargetAppCategory,
        win_title: str,
        ic: dict[str, Any],
    ) -> tuple[RiskLevel, str]:
        """Unified click / mouse_down / mouse_up check under Default-Ask (`15:06 #1, #2, #3`)."""
        has_real_window = bool(target_win.get("title") or target_win.get("process_name"))
        btn = str(args.get("button", "") or "").strip().lower()
        is_right_or_middle = tool_name.endswith(("right_click", "middle_click")) or btn in {
            "right", "right_click", "右鍵", "middle", "middle_click", "中鍵",
        }

        desc = " ".join(
            str(x).strip()
            for x in (
                args.get("target_description", ""),
                ic.get("detected_label", ""),
                args.get("intent", ""),
            )
            if x and str(x).strip()
        ).strip()
        # Strip generic default action-name intents (e.g. ComputerUseAgent defaulting intent=action_name)
        if desc.lower() in {
            "click", "double_click", "triple_click", "right_click", "middle_click",
            "click_at", "mouse_click", "mouse_down", "mouse_up",
        }:
            desc = ""

        if desc and _DONT_SAVE_CLICK_RE.search(desc):
            return (
                RiskLevel.BLOCKED,
                "紅線攔截：跳出存檔詢問視窗時必須停住告知老闆，禁止自動點擊「不儲存」",
            )
        if desc and is_ldplayer_text(desc):
            return RiskLevel.BLOCKED, "紅線攔截：完全禁止點擊雷電模擬器（LDPlayer）"
        if desc and is_secret_or_password_text(desc):
            return RiskLevel.BLOCKED, "紅線攔截：完全禁止點擊或讀取密碼與金鑰"

        # Right-click or middle-click in a Terminal pastes & executes clipboard commands!
        if cat == TargetAppCategory.TERMINAL_OR_SHELL and is_right_or_middle:
            return (
                RiskLevel.CONFIRM_REQUIRED,
                f"在終端機視窗「{win_title}」按右鍵或中鍵可能直接貼上並執行指令，需先請您說「確認」",
            )

        # Hover-only grid move when mouse button is NOT held down
        if tool_name == "click_grid_cell" and btn in {"hover", "move", "移動"} and self._mouse_down_state is None:
            return RiskLevel.AUTO_ALLOW, "單純移動游標檢視，直接執行"

        target_identified = bool(desc) and tool_name != "click_grid_cell"

        if not target_identified:
            # Default-Ask (`15:06 #3`): unidentified coordinate/grid clicks ONLY auto-allow on
            # positively known stateless viewers (`SAFE_GENERAL_APP`) or empty Linux dry-run test desktop.
            if cat in {
                TargetAppCategory.TERMINAL_OR_SHELL,
                TargetAppCategory.MESSAGING_OR_MAIL,
                TargetAppCategory.PAYMENT_OR_CHECKOUT,
                TargetAppCategory.FILE_MANAGER_OR_DESKTOP,
                TargetAppCategory.EDITOR_OR_OFFICE,
            } or (cat == TargetAppCategory.UNKNOWN and has_real_window) or self._is_system_tool(target_win) or self._launcher_overlay_mode is not None:
                return (
                    RiskLevel.CONFIRM_REQUIRED,
                    f"在視窗「{win_title}」點擊未辨識位置，為避免誤執行指令、誤傳、誤刪或關閉未存檔內容，需先請您說「確認」",
                )
            return RiskLevel.AUTO_ALLOW, "無存檔狀態一般視窗點擊，直接執行"

        # Identified semantic click target:
        if _CLOSE_CLICK_LABEL_RE.search(desc):
            return self.evaluate_window_close(target_win, is_resolved_real_window=has_real_window)

        if _POWER_CLICK_LABEL_RE.search(desc):
            return RiskLevel.CONFIRM_REQUIRED, f"點擊關機、重開機或登出按鈕「{desc}」，需先請您說「確認」"
        if _SEND_CLICK_LABEL_RE.search(desc):
            return RiskLevel.CONFIRM_REQUIRED, f"點擊傳送或寄出按鈕「{desc}」，需先請您說「確認」"
        if _PAYMENT_CLICK_LABEL_RE.search(desc):
            return RiskLevel.CONFIRM_REQUIRED, f"點擊付款或結帳按鈕「{desc}」，需先請您說「確認」"
        if _FILE_MUTATE_CLICK_LABEL_RE.search(desc):
            return RiskLevel.CONFIRM_REQUIRED, f"點擊刪除、移除或搬移按鈕「{desc}」，需先請您說「確認」"
        if _COMMIT_CLICK_LABEL_RE.search(desc):
            return RiskLevel.CONFIRM_REQUIRED, f"點擊「{desc}」，需先請您說「確認」"
        if self._is_system_tool(target_win) and not _SAFE_READONLY_CLICK_LABEL_RE.search(desc):
            return RiskLevel.CONFIRM_REQUIRED, f"在系統工具「{win_title}」點擊「{desc}」，需先請您說「確認」"

        if cat == TargetAppCategory.TERMINAL_OR_SHELL or self._launcher_overlay_mode is not None:
            if _TERMINAL_SUBMIT_CLICK_LABEL_RE.search(desc) or not _SAFE_READONLY_CLICK_LABEL_RE.search(desc):
                return (
                    RiskLevel.CONFIRM_REQUIRED,
                    f"在終端機或執行視窗「{win_title}」點擊「{desc}」，需先請您說「確認」",
                )

        if cat == TargetAppCategory.MESSAGING_OR_MAIL:
            if not _SAFE_READONLY_CLICK_LABEL_RE.search(desc):
                return (
                    RiskLevel.CONFIRM_REQUIRED,
                    f"在通訊或郵件視窗「{win_title}」點擊「{desc}」，需先請您說「確認」",
                )

        if cat == TargetAppCategory.PAYMENT_OR_CHECKOUT:
            if not _SAFE_READONLY_CLICK_LABEL_RE.search(desc):
                return (
                    RiskLevel.CONFIRM_REQUIRED,
                    f"在付款或結帳視窗「{win_title}」點擊「{desc}」，需先請您說「確認」",
                )

        if cat == TargetAppCategory.FILE_MANAGER_OR_DESKTOP:
            if not _SAFE_READONLY_CLICK_LABEL_RE.search(desc):
                return (
                    RiskLevel.CONFIRM_REQUIRED,
                    f"在檔案總管「{win_title}」點擊「{desc}」，需先請您說「確認」",
                )

        if cat == TargetAppCategory.EDITOR_OR_OFFICE:
            quote_check = self._check_quote_or_ledger_edit(target_win)
            if quote_check is not None and not _SAFE_READONLY_CLICK_LABEL_RE.search(desc):
                return quote_check

        return RiskLevel.AUTO_ALLOW, "日常安全視覺點擊，直接執行"

    def _evaluate_input_action_matrix(
        self,
        tool_name: str,
        args: dict[str, Any],
        target_win: dict[str, Any],
        internal_context: dict[str, Any] | None = None,
    ) -> tuple[RiskLevel, str]:
        """Single unified `(ActionKind × TargetAppCategory)` Default-Ask table (`A1.3`, `B1`, `15:06 #1–#4`)."""
        cat = self.classify_window_category(target_win)
        win_title = str(target_win.get("title", "") or "目前視窗")
        has_real_window = bool(target_win.get("title") or target_win.get("process_name"))

        # --- Global Foreground Hard Blocks ---
        if cat == TargetAppCategory.LDPLAYER:
            return RiskLevel.BLOCKED, "紅線攔截：目前目標視窗為雷電模擬器（LDPlayer），完全禁止任何操作"
        if cat == TargetAppCategory.CREDENTIAL_STORE:
            return RiskLevel.BLOCKED, "紅線攔截：目前目標視窗涉及密碼或金鑰管理，完全禁止自動化操作"
        if cat == TargetAppCategory.SAVE_CONFIRM_DIALOG:
            return (
                RiskLevel.BLOCKED,
                f"畫面正開著存檔詢問視窗「{win_title}」，禁止自動按鍵或點擊，已停住請老闆親自決定",
            )

        ic = internal_context or {}

        # --- 0. Benign Passive Computer-Use Actions (`wait`, `take_screenshot`, `scroll`) ---
        if tool_name in {"computer_use.wait", "computer_use.take_screenshot", "computer_use.scroll"}:
            return RiskLevel.AUTO_ALLOW, "非破壞性畫面等待、截圖或捲動"

        # --- 1. Typing Text (`voice_type_text`, `computer_use.type_text`, `computer_use.type`) ---
        if tool_name in {"voice_type_text", "computer_use.type_text", "computer_use.type"}:
            text_val = str(args.get("text", "") or "")
            press_enter = bool(args.get("press_enter", False)) or ("\n" in text_val or "\r" in text_val)
            # Tab 會跳到按鈕上，後面接空白等於按下去
            if "\t" in text_val and cat != TargetAppCategory.EDITOR_OR_OFFICE:
                press_enter = True

            if press_enter and (cat == TargetAppCategory.TERMINAL_OR_SHELL or self._launcher_overlay_mode is not None):
                return (
                    RiskLevel.CONFIRM_REQUIRED,
                    f"在終端機或系統執行視窗「{win_title}」輸入指令並按 Enter 送出執行，需先請您說「確認」",
                )
            if press_enter and cat == TargetAppCategory.MESSAGING_OR_MAIL:
                return (
                    RiskLevel.CONFIRM_REQUIRED,
                    f"在通訊或郵件視窗「{win_title}」打字並直接按 Enter 送出訊息，需先請您說「確認」",
                )
            if press_enter and cat == TargetAppCategory.PAYMENT_OR_CHECKOUT:
                return (
                    RiskLevel.CONFIRM_REQUIRED,
                    f"在付款或結帳頁面「{win_title}」輸入並送出，需先請您說「確認」",
                )

            if press_enter:
                submit_check = self._evaluate_submit(target_win, cat, win_title, "打字並按 Enter ")
                if submit_check is not None:
                    return submit_check

            # Spreadsheet / Office doc: check real file path for Quote Template / Accounting Ledger (A1.5)
            quote_check = self._check_quote_or_ledger_edit(target_win)
            if quote_check is not None:
                return quote_check

            # B1: Plain typing content is NEVER false-blocked by words like "我明天去付款"!
            return RiskLevel.AUTO_ALLOW, "日常打字輸入，直接執行"

        # --- 2. Unified Keyboard Table (`press_key_action`, `run_shortcut`, `key_down`, `key_up`, `hotkey`, `computer_use.*key*`) ---
        if tool_name in {
            "press_key_action",
            "run_shortcut",
            "key_down",
            "key_up",
            "hotkey",
            "computer_use.key_combination",
            "computer_use.hotkey",
            "computer_use.press_key",
            "computer_use.key",
            "computer_use.key_down",
            "computer_use.key_up",
        }:
            raw_k = (
                args.get("key")
                if "key" in args
                else (args.get("shortcut") if "shortcut" in args else args.get("keys"))
            )
            raw_combo = normalize_key_combo(raw_k)
            if not raw_combo:
                return RiskLevel.CONFIRM_REQUIRED, f"無法辨識按鍵組合：{raw_k}"

            is_key_down = tool_name in {"key_down", "computer_use.key_down"}
            is_key_up = tool_name in {"key_up", "computer_use.key_up"}

            # Combine with any currently held modifiers so split sequences (`key_down ctrl` -> `key_down w` / `press_key enter`)
            # are evaluated identically to single-call shortcuts (`15:06 #2`)!
            combo = normalize_key_combo(list(self._held_modifiers) + list(raw_combo))
            if is_key_down:
                for tok in raw_combo:
                    if tok in _MODIFIER_ORDER:
                        self._held_modifiers.add(tok)
            elif is_key_up:
                for tok in raw_combo:
                    self._held_modifiers.discard(tok)

            if self._launcher_overlay_mode is not None:
                if combo == ("escape",):
                    self._launcher_overlay_mode = None
                    return RiskLevel.AUTO_ALLOW, "關閉執行選單"
                return (
                    RiskLevel.CONFIRM_REQUIRED,
                    f"在系統執行／管理選單（{self._launcher_overlay_mode}）送出按鍵（{'+'.join(combo)}），需先請您說「確認」",
                )

            # 一次給好幾個主鍵（例如「tab enter」）：逐鍵檢查，取最嚴的那個
            base_keys = [k for k in combo if k not in _MODIFIER_ORDER]
            if len(base_keys) > 1:
                mods = [m for m in combo if m in _MODIFIER_ORDER]
                for bk in base_keys:
                    lvl_k, rsn_k = self._evaluate_input_action_matrix(
                        "press_key_action", {"key": "+".join(mods + [bk])}, target_win, internal_context
                    )
                    if lvl_k != RiskLevel.AUTO_ALLOW:
                        return lvl_k, rsn_k
                return RiskLevel.AUTO_ALLOW, "日常安全按鍵，直接執行"

            # Pure modifier key press/hold (`ctrl`, `alt`, `shift`, `win` alone) is tracked in `_held_modifiers`
            if all(tok in _MODIFIER_ORDER for tok in combo):
                return RiskLevel.AUTO_ALLOW, "修飾鍵狀態記錄"

            # Global system command launchers (`Win+R`, `Win+X`, `Ctrl+Alt+Delete`) -> ALWAYS ask (`15:06 #1`)!
            if combo in _GLOBAL_SYSTEM_LAUNCHER_COMBOS:
                return (
                    RiskLevel.CONFIRM_REQUIRED,
                    f"開啟系統執行或管理選單（{'+'.join(combo)}），可能執行系統指令或關機，需先請您說「確認」",
                )

            # Permanent delete anywhere requires confirmation
            if combo == ("shift", "delete"):
                return RiskLevel.CONFIRM_REQUIRED, "執行永久刪除快捷鍵（Shift+Delete），需先請您說「確認」"

            # ALL window/tab/app close combos (`Alt+F4`, `Ctrl+W`, `Ctrl+Shift+W`, `Ctrl+F4`, `Ctrl+Q`, `Ctrl+Shift+Q`)
            # go unconditionally through `evaluate_window_close` (`15:06 #3 & #4`)!
            if combo in _CLOSE_KEY_COMBOS:
                return self.evaluate_window_close(target_win, is_resolved_real_window=has_real_window)

            # Window system menu (`Alt+Space`) allows `C` to close window — verify window close safety first
            if combo == ("alt", "space"):
                close_lvl, close_rsn = self.evaluate_window_close(target_win, is_resolved_real_window=has_real_window)
                if close_lvl != RiskLevel.AUTO_ALLOW:
                    return close_lvl, close_rsn

            if cat == TargetAppCategory.TERMINAL_OR_SHELL:
                if combo in _TERMINAL_SUBMIT_OR_PASTE_COMBOS or combo[-1] in {"enter", "f8"}:
                    return (
                        RiskLevel.CONFIRM_REQUIRED,
                        f"在終端機或執行視窗「{win_title}」按下送出／貼上鍵（{'+'.join(combo)}）等同執行電腦指令，需先請您說「確認」",
                    )
                return RiskLevel.AUTO_ALLOW, "終端機視窗一般編輯移動按鍵"

            if cat == TargetAppCategory.MESSAGING_OR_MAIL:
                if (
                    combo in _MESSAGING_SEND_KEY_COMBOS
                    or combo == ("space",)
                    or (combo[-1] == "enter" and combo != ("shift", "enter"))
                ):
                    return (
                        RiskLevel.CONFIRM_REQUIRED,
                        f"在通訊或郵件視窗「{win_title}」按下送出鍵（{'+'.join(combo)}），需先請您說「確認」",
                    )
                return RiskLevel.AUTO_ALLOW, "通訊視窗一般非送出按鍵"

            if cat == TargetAppCategory.PAYMENT_OR_CHECKOUT:
                if combo in _PAYMENT_SUBMIT_KEY_COMBOS or combo[-1] == "enter":
                    return (
                        RiskLevel.CONFIRM_REQUIRED,
                        f"在付款或結帳視窗「{win_title}」按下確認／送出鍵（{'+'.join(combo)}），需先請您說「確認」",
                    )

            if cat == TargetAppCategory.FILE_MANAGER_OR_DESKTOP:
                if combo in _EXPLORER_DELETE_KEY_COMBOS:
                    return (
                        RiskLevel.CONFIRM_REQUIRED,
                        f"在檔案總管「{win_title}」按刪除鍵（{'+'.join(combo)}），需先請您說「確認」",
                    )
                if combo in _EXPLORER_MUTATE_KEY_COMBOS:
                    return (
                        RiskLevel.CONFIRM_REQUIRED,
                        f"在檔案總管「{win_title}」執行搬移、剪貼或改名快捷鍵（{'+'.join(combo)}），需先請您說「確認」",
                    )

                if "win" not in combo and combo != ("alt", "tab") and not _is_read_only_combo(combo) and len(combo[-1]) != 1:
                    return (
                        RiskLevel.CONFIRM_REQUIRED,
                        f"在檔案總管「{win_title}」按 {'+'.join(combo)} 可能改到檔案或開啟程式，需先請您說「確認」",
                    )
                if len(combo) > 1 and "win" not in combo and len(combo[-1]) == 1 and not _is_read_only_combo(combo):
                    return (
                        RiskLevel.CONFIRM_REQUIRED,
                        f"在檔案總管「{win_title}」按 {'+'.join(combo)} 可能改到檔案，需先請您說「確認」",
                    )

            if self._is_system_tool(target_win) and "win" not in combo and not _is_read_only_combo(combo):
                return RiskLevel.CONFIRM_REQUIRED, f"在系統工具「{win_title}」按 {'+'.join(combo)}，需先請您說「確認」"

            if combo[-1] == "enter" and "win" not in combo:
                submit_check = self._evaluate_submit(target_win, cat, win_title, f"按 {'+'.join(combo)} ")
                if submit_check is not None:
                    return submit_check

            if cat == TargetAppCategory.EDITOR_OR_OFFICE:
                # 受保護的公版和帳：除了看和移動，其他按鍵都先查檔案位置
                if "win" not in combo and not _is_read_only_combo(combo):
                    quote_check = self._check_quote_or_ledger_edit(target_win)
                    if quote_check is not None:
                        return quote_check

            return RiskLevel.AUTO_ALLOW, "日常安全按鍵或快捷鍵，直接執行"

        # --- 3. Drag & Split-Drag (`drag_grid_cells`, `computer_use.drag*`, `mouse_down` -> `move_mouse` -> `mouse_up`) ---
        if tool_name in {"drag_grid_cells", "computer_use.drag", "computer_use.drag_and_drop"}:
            return self._evaluate_drag_action(target_win, cat, win_title)

        if tool_name in {"move_mouse", "computer_use.move_mouse"}:
            if self._mouse_down_state is not None:
                down_cat = self._mouse_down_state.get("cat", TargetAppCategory.UNKNOWN)
                down_win = self._mouse_down_state.get("win", target_win)
                down_title = str(self._mouse_down_state.get("title") or win_title)
                lvl1, rsn1 = self._evaluate_drag_action(down_win, down_cat, down_title)
                if lvl1 != RiskLevel.AUTO_ALLOW:
                    return lvl1, rsn1
                return self._evaluate_drag_action(target_win, cat, win_title)
            return RiskLevel.AUTO_ALLOW, "單純移動滑鼠游標，直接執行"

        if tool_name in {"mouse_down", "computer_use.mouse_down"}:
            self._mouse_down_state = {
                "x": args.get("x"),
                "y": args.get("y"),
                "cat": cat,
                "title": win_title,
                "win": dict(target_win),
            }
            return self._evaluate_click_action(tool_name, args, target_win, cat, win_title, ic)

        if tool_name in {"mouse_up", "computer_use.mouse_up"}:
            prev_down = self._mouse_down_state
            self._mouse_down_state = None
            if prev_down is not None:
                moved = (args.get("x"), args.get("y")) != (prev_down.get("x"), prev_down.get("y"))
                if moved:
                    lvl_d1, rsn_d1 = self._evaluate_drag_action(
                        prev_down.get("win", target_win),
                        prev_down.get("cat", cat),
                        str(prev_down.get("title") or win_title),
                    )
                    if lvl_d1 != RiskLevel.AUTO_ALLOW:
                        return lvl_d1, rsn_d1
                    lvl_d2, rsn_d2 = self._evaluate_drag_action(target_win, cat, win_title)
                    if lvl_d2 != RiskLevel.AUTO_ALLOW:
                        return lvl_d2, rsn_d2
            return self._evaluate_click_action(tool_name, args, target_win, cat, win_title, ic)

        # --- 4. Point Click (`click_grid_cell`, `click_visual_target`, `computer_use.*click*`) ---
        if tool_name in {
            "click_grid_cell",
            "click_visual_target",
            "computer_use.click",
            "computer_use.double_click",
            "computer_use.triple_click",
            "computer_use.right_click",
            "computer_use.middle_click",
            "computer_use.click_at",
            "computer_use.mouse_click",
        }:
            return self._evaluate_click_action(tool_name, args, target_win, cat, win_title, ic)

        # Default-Ask fallback: any unknown input/GUI action MUST ask first rather than auto-allowing!
        return RiskLevel.CONFIRM_REQUIRED, f"未列入安全白名單的輸入動作（{tool_name}），需先請您說「確認」"

    def assess_risk(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        internal_context: dict[str, Any] | None = None,
    ) -> tuple[RiskLevel, str]:
        """Classify ANY tool call or GUI step structurally against Archi 1.6 Red Lines."""
        risk, reason, _ = self._assess_risk_with_binding(tool_name, args, internal_context=internal_context)
        return risk, reason

    def _assess_risk_with_binding(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        internal_context: dict[str, Any] | None = None,
    ) -> tuple[RiskLevel, str, WindowBinding | None]:
        # 0. Block any attempt by AI to call confirmation tools directly
        if tool_name in {"approve_pending_action", "confirm_pending_action"}:
            return RiskLevel.BLOCKED, "禁止由 AI 自行呼叫確認工具；系統僅接受麥克風真人語音確認", None

        if not isinstance(args, dict):
            return RiskLevel.BLOCKED, "工具參數格式無效", None

        # A1.2: Strictly reject any forbidden internal state flags or undeclared parameters!
        forbidden_hit = set(args.keys()) & _FORBIDDEN_INTERNAL_ARG_NAMES
        if forbidden_hit:
            return (
                RiskLevel.BLOCKED,
                f"拒絕內部保留狀態參數由外部傳入：{', '.join(sorted(forbidden_hit))}",
                None,
            )
        if tool_name in DECLARED_TOOL_PARAMS:
            undeclared = set(args.keys()) - DECLARED_TOOL_PARAMS[tool_name]
            if undeclared:
                return (
                    RiskLevel.BLOCKED,
                    f"工具 {tool_name} 拒絕未宣告的參數：{', '.join(sorted(undeclared))}",
                    None,
                )

        # B1: Pure content-lookup / media / local status tools — evaluate by ACTION & TARGET, NOT search/song words!
        if tool_name in {"search_web", "play_youtube"}:
            q = str(args.get("query", "") or "").strip()
            if q.lower().startswith("file://"):
                return RiskLevel.BLOCKED, "禁止透過網頁搜尋工具讀取本機敏感檔案協定", None
            return RiskLevel.AUTO_ALLOW, "日常網頁搜尋或音樂影片播放，直接執行", None

        if tool_name in {
            "get_current_time",
            "get_system_status",
            "list_windows",
            "set_volume",
            "media_control",
            "show_screen_grid",
            "hide_screen_grid",
            "get_clipboard",
            "set_clipboard",
            "recall_memory",
            "remember_fact",
            "forget_fact",
            "list_habits",
            "list_background_tasks",
            "cancel_task",
            "set_progress_interval",
            "emergency_stop_all",
            "resume_after_emergency_stop",
            "list_pending_approvals",
            "deny_pending_action",
            "list_calendar_events",
            "create_calendar_event",
            "list_recent_emails",
            "get_smart_home_state",
            "control_smart_home",
        }:
            return RiskLevel.AUTO_ALLOW, "日常安全查詢或系統控制，直接執行", None

        if tool_name == "list_directory":
            p_str = str(args.get("path", "") or "")
            if is_ldplayer_text(p_str) or is_secret_or_password_text(p_str):
                return RiskLevel.BLOCKED, "紅線攔截：禁止檢視雷電模擬器或金鑰密碼目錄", None
            return RiskLevel.AUTO_ALLOW, "日常資料夾檢視，直接執行", None

        # A1.4: Strict `open_application` check
        if tool_name == "open_application":
            lvl, rsn = self._assess_open_application(args)
            return lvl, rsn, None

        # Focus / switch window: block switching into or touching LDPlayer
        if tool_name == "focus_or_snap_window":
            kw = str(args.get("title_keyword", "") or "").strip()
            if is_ldplayer_text(kw):
                return RiskLevel.BLOCKED, "紅線攔截：完全禁止切換或操作雷電模擬器（LDPlayer）", None
            matched = self.resolve_target_windows_by_query(kw)
            for w in matched:
                if self.classify_window_category(w) == TargetAppCategory.LDPLAYER:
                    return RiskLevel.BLOCKED, "紅線攔截：目標視窗為雷電模擬器（LDPlayer），禁止切換", None
            return RiskLevel.AUTO_ALLOW, "日常視窗切換與排列，直接執行", None

        # Window Close (`close_window` & `close_all_windows`) — A1.1 real target resolution!
        if tool_name == "close_window":
            query = str(args.get("window_title", "") or "").strip()
            matched_wins = self.resolve_target_windows_by_query(query)
            if len(matched_wins) == 1:
                real_win = matched_wins[0]
                lvl, rsn = self.evaluate_window_close(real_win, is_resolved_real_window=True)
                return lvl, rsn, self._build_binding(real_win, must_match=True)
            if len(matched_wins) > 1:
                for mw in matched_wins:
                    lvl, rsn = self.evaluate_window_close(mw, is_resolved_real_window=True)
                    if lvl == RiskLevel.BLOCKED:
                        return lvl, rsn, self._build_binding(mw, must_match=True)
                # 檢查的視窗必須就是 close_window 真的會關的那一個（標題第一個符合的）
                by_title = [w for w in matched_wins if query.lower() in str(w.get("title", "")).lower()]
                real_win = (by_title or matched_wins)[0]
                lvl, rsn = self.evaluate_window_close(real_win, is_resolved_real_window=True)
                return lvl, rsn, self._build_binding(real_win, must_match=True)

            if not query:
                fg = self._get_active_window_info()
                if fg:
                    lvl, rsn = self.evaluate_window_close(fg, is_resolved_real_window=True)
                    return lvl, rsn, self._build_binding(fg, must_match=True)
            synthetic = {"title": query}
            lvl, rsn = self.evaluate_window_close(synthetic, is_resolved_real_window=False)
            return lvl, rsn, None

        if tool_name == "close_all_windows":
            return RiskLevel.AUTO_ALLOW, "批次檢視並安全關閉一般視窗（未存檔或未辨識視窗將自動保留並集中詢問確認）", None

        # Scroll screen: block only on LDPlayer or Save Confirm Dialog
        if tool_name == "scroll_screen":
            fg = self._get_active_window_info()
            cat = self.classify_window_category(fg)
            if cat == TargetAppCategory.LDPLAYER:
                return RiskLevel.BLOCKED, "紅線攔截：前景視窗為雷電模擬器（LDPlayer），禁止操作", None
            if cat == TargetAppCategory.SAVE_CONFIRM_DIALOG:
                return RiskLevel.BLOCKED, "畫面已出現存檔詢問視窗，已停住請老闆指示", None
            return RiskLevel.AUTO_ALLOW, "日常畫面捲動，直接執行", None

        # Input actions (`voice_type_text`, `press_key_action`, `key_down`, `key_up`, `hotkey`, `run_shortcut`,
        # `mouse_down`, `mouse_up`, `move_mouse`, `click_*`, `drag_*`, `computer_use.*`)
        if (
            tool_name
            in {
                "voice_type_text",
                "press_key_action",
                "key_down",
                "key_up",
                "hotkey",
                "run_shortcut",
                "mouse_down",
                "mouse_up",
                "move_mouse",
                "click_grid_cell",
                "drag_grid_cells",
                "click_visual_target",
            }
            or tool_name.startswith("computer_use.")
        ):
            fg = self._get_active_window_info()
            lvl, rsn = self._evaluate_input_action_matrix(tool_name, args, fg, internal_context=internal_context)
            ic = internal_context or {}
            safety_dec = ic.get("safety_decision")
            if safety_dec == "blocked":
                return RiskLevel.BLOCKED, "視覺安全系統已攔截此高風險畫面動作", None
            if safety_dec == "require_confirmation" and lvl == RiskLevel.AUTO_ALLOW:
                lvl = RiskLevel.CONFIRM_REQUIRED
                rsn = str(ic.get("safety_reason") or "畫面操作涉及敏感或不可逆動作")
            binding = self._build_binding(fg, must_match=bool(fg))
            return lvl, rsn, binding

        # Shell commands (`run_shell_command`)
        if tool_name == "run_shell_command":
            cmd = str(args.get("command", "") or "")
            cwd = str(args.get("cwd", "") or "")
            both = f"{cmd} {cwd}"
            if is_ldplayer_text(both):
                return RiskLevel.BLOCKED, "紅線攔截：完全禁止透過指令操作雷電模擬器（LDPlayer）", None
            if is_secret_or_password_text(both):
                return RiskLevel.BLOCKED, "紅線攔截：完全禁止透過指令存取密碼與金鑰", None
            if _CATASTROPHIC_CMD_RE.search(cmd):
                return RiskLevel.BLOCKED, "紅線攔截：禁止執行高破壞性磁碟或系統開機毀損指令", None
            if _FORCE_KILL_WINDOW_RE.search(cmd):
                return RiskLevel.BLOCKED, "紅線攔截：關閉程式一律走正常關閉（WM_CLOSE），禁止強制結束處理程序", None
            return RiskLevel.CONFIRM_REQUIRED, _ALWAYS_CONFIRM_TOOLS["run_shell_command"], None

        # Multi-step full-screen GUI task pre-check (`run_desktop_gui_task`)
        if tool_name == "run_desktop_gui_task":
            goal = str(args.get("goal", "") or "").strip()
            fg = self._get_active_window_info()
            fg_cat = self.classify_window_category(fg)
            if is_ldplayer_text(goal) or fg_cat == TargetAppCategory.LDPLAYER:
                return RiskLevel.BLOCKED, "紅線攔截：完全禁止對雷電模擬器（LDPlayer）執行視覺任務", None
            if is_secret_or_password_text(goal) or fg_cat == TargetAppCategory.CREDENTIAL_STORE:
                return RiskLevel.BLOCKED, "紅線攔截：完全禁止對密碼或金鑰執行視覺任務", None
            if _DONT_SAVE_CLICK_RE.search(goal) or fg_cat == TargetAppCategory.SAVE_CONFIRM_DIALOG:
                return RiskLevel.BLOCKED, "紅線攔截：禁止自動處理存檔詢問或點選不儲存", None
            if _GUI_GOAL_SHELL_RE.search(goal) or fg_cat == TargetAppCategory.TERMINAL_OR_SHELL:
                return RiskLevel.CONFIRM_REQUIRED, "視覺任務涉及終端機、執行對話框或系統指令，需先請您說「確認」", None
            if _GUI_GOAL_SEND_RE.search(goal):
                return RiskLevel.CONFIRM_REQUIRED, "視覺任務涉及傳送訊息、寄信或傳檔給他人，需先請您說「確認」", None
            if _GUI_GOAL_PAYMENT_RE.search(goal):
                return RiskLevel.CONFIRM_REQUIRED, "視覺任務涉及付款、結帳或轉帳，需先請您說「確認」", None
            if _GUI_GOAL_DELETE_MOVE_RE.search(goal):
                return RiskLevel.CONFIRM_REQUIRED, "視覺任務涉及刪除、搬移或整理檔案，需先請您說「確認」", None
            if _GUI_GOAL_POWER_RE.search(goal):
                return RiskLevel.CONFIRM_REQUIRED, "視覺任務涉及關機、重開機或登出，需先請您說「確認」", None
            if _GUI_GOAL_QUOTE_EDIT_RE.search(goal):
                return RiskLevel.CONFIRM_REQUIRED, "視覺任務涉及修改報價單或帳務資料，需先請您說「確認」", None
            if re.search(r"(?:關閉|關掉|close)", goal, re.IGNORECASE):
                return RiskLevel.CONFIRM_REQUIRED, "視覺任務涉及關閉視窗，需先確認存檔狀態並請您說「確認」", None
            return RiskLevel.AUTO_ALLOW, "啟動多步視覺代理（每一步皆會逐一進行目標視窗紅線檢查）", None

        # Always-confirm tools (`organize_folder`, `send_email`, `delete_files`, `move_files`, etc.)
        if tool_name in _ALWAYS_CONFIRM_TOOLS:
            serialized = json.dumps(args, ensure_ascii=False, default=str)
            if is_ldplayer_text(serialized):
                return RiskLevel.BLOCKED, "紅線攔截：完全禁止操作雷電模擬器（LDPlayer）相關項目", None
            if is_secret_or_password_text(serialized):
                return RiskLevel.BLOCKED, "紅線攔截：完全禁止操作密碼與金鑰檔案", None
            return RiskLevel.CONFIRM_REQUIRED, _ALWAYS_CONFIRM_TOOLS[tool_name], None

        return RiskLevel.CONFIRM_REQUIRED, f"執行未分類工具 {tool_name}", None

    def attach_resume_handler(self, approval_id: str | None, handler: Callable[[], Any]) -> None:
        """視覺任務做到一半要確認：老闆說「確認」後，從那一步接著做。"""
        pending = self._pending.get(approval_id or "")
        if pending is not None:
            pending.internal_handler = handler
            pending.run_in_background = True

    def _prune_expired(self, now_monotonic: float | None = None) -> list[PendingApproval]:
        now = self._now() if now_monotonic is None else float(now_monotonic)
        expired_items: list[PendingApproval] = []
        for aid in list(self._pending_order):
            item = self._pending.get(aid)
            if item is None:
                self._pending_order.remove(aid)
                continue
            deadline = item.expires_at if item.prompt_spoken else item.playback_deadline
            if now > deadline:
                expired_items.append(item)
                self._pending.pop(aid, None)
                self._pending_order.remove(aid)
                why = (
                    "超過 30 秒未收到麥克風「確認」，已自動取消"
                    if item.prompt_spoken
                    else "超過 60 秒未收到詢問語音播畢通知（prompt_playback_done），已自動取消"
                )
                self._record_audit(
                    item.tool_name,
                    item.args,
                    PermissionDecision(False, RiskLevel.CONFIRM_REQUIRED, why, "expired", aid),
                )
        return expired_items

    def list_pending_approvals(self) -> list[dict[str, Any]]:
        now = self._now()
        self._prune_expired(now)
        return [self._pending[aid].to_summary(now) for aid in self._pending_order if aid in self._pending]

    def has_pending_approval(self) -> bool:
        self._prune_expired(self._now())
        return bool(self._pending_order)

    def register_internal_pending_approval(
        self,
        *,
        tool_name: str,
        display_args: dict[str, Any],
        reason: str,
        internal_handler: Callable[[], Any],
        bound_window: WindowBinding | None = None,
    ) -> str:
        """Register a sealed internal callback (e.g. batched unsaved window close) without exposing internal args."""
        now = self._now()
        self._prune_expired(now)
        approval_id = f"chk-{uuid.uuid4().hex[:6]}"
        pb_deadline = now + self.playback_wait_timeout_seconds
        self._pending[approval_id] = PendingApproval(
            approval_id=approval_id,
            tool_name=tool_name,
            args=dict(display_args),
            reason=reason,
            created_at=now,
            ready_after=float("inf"),
            expires_at=pb_deadline,
            playback_deadline=pb_deadline,
            prompt_spoken=False,
            bound_window=bound_window,
            internal_handler=internal_handler,
        )
        self._pending_order.append(approval_id)
        return approval_id

    def mark_prompt_spoken(
        self,
        approval_id: str | None = None,
        finished_at_monotonic: float | None = None,
    ) -> bool:
        """Open the 30s mic window starting strictly from speaker playback completion (`A4`)."""
        fin = self._now() if finished_at_monotonic is None else float(finished_at_monotonic)
        self._prune_expired(fin)
        target_id = approval_id or (self._pending_order[0] if self._pending_order else None)
        if not target_id or target_id not in self._pending:
            return False
        pending = self._pending[target_id]
        ok = pending.mark_prompt_playback_finished(
            finished_at_monotonic=fin,
            timeout_seconds=self.confirm_timeout_seconds,
        )
        if not ok:
            self._pending.pop(target_id, None)
            if target_id in self._pending_order:
                self._pending_order.remove(target_id)
            return False
        return True

    def verify_mic_confirmation(
        self,
        token: MicConfirmationToken,
        approval_id: str | None = None,
    ) -> tuple[bool, str, PendingApproval | None]:
        """Verify an unforgeable mic-audio '確認' token and consume at most ONE pending action."""
        if not isinstance(token, MicConfirmationToken) or not self.minter.verify_seal(token):
            self._record_audit(
                "mic_confirmation_check",
                {"token_source": getattr(token, "source", "invalid")},
                PermissionDecision(
                    False,
                    RiskLevel.BLOCKED,
                    "拒絕非麥克風真人語音之確認（文字輸入、喇叭回音或 AI 代答皆無效）",
                    "blocked",
                ),
            )
            return False, "確認無效：系統只接受麥克風聽到的老闆本人「確認」語音。", None

        if token.token_id in self._consumed_token_ids:
            return False, "此語音確認已使用過（一次確認只對一件事有效）。", None

        now = float(token.spoken_at_monotonic)
        target_id = approval_id.strip() if approval_id else (self._pending_order[0] if self._pending_order else None)
        if not target_id or target_id not in self._pending:
            self._prune_expired(now)
            return False, "目前沒有等待確認的項目，或已逾時自動取消。", None

        pending = self._pending[target_id]

        # Must have finished playing the warning prompt BEFORE user spoke '確認' (A4)
        if not pending.prompt_spoken or now < pending.ready_after:
            if now > pending.playback_deadline:
                self._prune_expired(now)
                return False, "超過 60 秒未收到詢問播畢通知，該動作已自動取消。", None
            return False, "警告說明尚未播完，請等賈維斯講完要做的事之後再說「確認」。", None

        if now > pending.expires_at:
            self._pending.pop(target_id, None)
            if target_id in self._pending_order:
                self._pending_order.remove(target_id)
            return False, "已超過 30 秒確認時限，該動作已自動取消。", None

        # Single-use consumption
        self._consumed_token_ids.add(token.token_id)
        if len(self._consumed_token_ids) > 512:
            self._consumed_token_ids.clear()
            self._consumed_token_ids.add(token.token_id)
        self._pending.pop(target_id, None)
        if target_id in self._pending_order:
            self._pending_order.remove(target_id)

        self._record_audit(
            pending.tool_name,
            pending.args,
            PermissionDecision(
                True,
                RiskLevel.CONFIRM_REQUIRED,
                "麥克風真人語音「確認」核准通過",
                "mic_confirmed",
                target_id,
                bound_window=pending.bound_window,
            ),
        )
        return True, "已收到您的語音確認，開始執行。", pending

    def deny_pending_approval(self, approval_id: str = "") -> dict[str, Any]:
        self._prune_expired(self._now())
        target_id = approval_id.strip() if approval_id.strip() else (self._pending_order[0] if self._pending_order else "")
        pending = self._pending.pop(target_id, None)
        if target_id in self._pending_order:
            self._pending_order.remove(target_id)
        if pending is None:
            return {"ok": False, "message": "目前沒有待確認的高風險項目。"}
        self._record_audit(
            pending.tool_name,
            pending.args,
            PermissionDecision(False, RiskLevel.CONFIRM_REQUIRED, "使用者取消動作", "denied", target_id),
        )
        return {"ok": True, "approval_id": target_id, "message": f"已取消動作：{pending.reason}"}

    async def authorize(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        prompt_already_spoken: bool = False,
        internal_context: dict[str, Any] | None = None,
    ) -> PermissionDecision:
        """Evaluate structural risk, bind real target window, or register a post-playback 30s PendingApproval."""
        risk, reason, binding = self._assess_risk_with_binding(
            tool_name,
            args,
            internal_context=internal_context,
        )

        if risk == RiskLevel.BLOCKED:
            decision = PermissionDecision(False, risk, reason, "blocked", bound_window=binding)
            self._record_audit(tool_name, args, decision)
            return decision

        if risk == RiskLevel.AUTO_ALLOW:
            decision = PermissionDecision(True, risk, reason, "auto", bound_window=binding)
            self._record_audit(tool_name, args, decision)
            return decision

        grant = _ACTIVE_GRANT.get()
        if (
            grant is not None
            and not grant.used
            and grant.tool_name == tool_name
            and all(grant.args.get(k, "click" if k == "button" else None) == v for k, v in args.items())
        ):
            # 畫面上實際找到的按鈕若比老闆確認的多出別種風險（例如確認「關閉」卻找到「刪除」），要重問
            ic = internal_context or {}
            approved = _click_risk_classes(grant.args.get("target_description"), grant.internal_context.get("detected_label"))
            if _click_risk_classes(ic.get("detected_label")) <= approved:
                grant.used = True
                decision = PermissionDecision(True, risk, reason, "mic_confirmed", bound_window=binding)
                self._record_audit(tool_name, args, decision)
                return decision

        now = self._now()
        self._prune_expired(now)
        approval_id = f"chk-{uuid.uuid4().hex[:6]}"
        pb_deadline = now + self.playback_wait_timeout_seconds
        pending = PendingApproval(
            approval_id=approval_id,
            tool_name=tool_name,
            args=dict(args),
            reason=reason,
            created_at=now,
            ready_after=now if prompt_already_spoken else float("inf"),
            expires_at=(now + self.confirm_timeout_seconds) if prompt_already_spoken else pb_deadline,
            playback_deadline=pb_deadline,
            prompt_spoken=prompt_already_spoken,
            bound_window=binding,
            internal_context=dict(internal_context or {}),
        )
        self._pending[approval_id] = pending
        self._pending_order.append(approval_id)

        decision = PermissionDecision(
            allowed=False,
            risk_level=risk,
            reason=(
                f"需要老闆確認（編號 {approval_id}）：{reason}。"
                "請先口頭清楚說明要做的動作與對象，等語音播畢後由老闆對麥克風說「確認」才會放行（播完後 30 秒內有效）。"
            ),
            confirmation_method="awaiting_mic_confirm",
            pending_approval_id=approval_id,
            bound_window=binding,
        )
        self._record_audit(tool_name, args, decision)
        return decision

    def _record_audit(
        self,
        tool_name: str,
        args: dict[str, Any],
        decision: PermissionDecision,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_log (timestamp, tool_name, args_json, risk_level, allowed, method, reason)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    datetime.now(timezone.utc).isoformat(),
                    tool_name,
                    json.dumps(args, ensure_ascii=False, default=str),
                    decision.risk_level.value,
                    1 if decision.allowed else 0,
                    decision.confirmation_method,
                    decision.reason,
                ),
            )

    def get_recent_audits(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]
