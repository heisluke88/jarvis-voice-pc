"""Archi 1.6 Safety Guardrails (Section 四、紅線 & Claude回覆 問題 3、4).

Rules enforced uniformly across direct tools, keyboard shortcuts, visual clicks, and every GUI agent step:
1. HARD BLOCKED (never allowed, even with confirmation):
   - LDPlayer / 雷電模擬器 (closing, switching, clicking, shell, file operations — 0 touches)
   - Passwords & API keys (.env, GEMINI_API_KEY, password stores, private keys, credentials)
   - Force-killing processes to close windows (must use polite WM_CLOSE) or auto-clicking "不儲存 / Don't Save"
   - Catastrophic disk/boot destruction (format, diskpart, bcdedit, root wipe)
2. CONFIRM_REQUIRED (must explain clearly first, wait for prompt playback to finish, then accept ONLY
   echo-cancelled microphone voice whole-utterance "確認" within 30s; single-item, one-time, zero passphrase):
   - Shutdown, reboot, logoff (關機、重開機、登出)
   - Deleting files (刪檔)
   - Moving, renaming, or organizing files/folders (搬移或整理檔案, organize_folder)
   - Running shell commands (執行電腦指令, run_shell_command)
   - Sending messages, emails, or files externally (傳訊息、寄信、傳檔案給別人)
   - Payments / checkout / transfers (付款)
   - Modifying quote templates or accounting ledgers (改報價單公版或帳)
   - Closing unsaved windows (標題有未存檔記號，或 Office/記事本/程式編輯器/繪圖/PDF 查不到 Saved=True)
3. AUTO_ALLOW (execute immediately without asking "確定嗎？"):
   - Opening apps, closing normal windows (browser/folder/calculator) or verified Saved=True Office docs,
     switching safe windows, scrolling, clicking safe buttons, typing safe text, web search, music, volume, lights.
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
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


# --- 1. Hard-Blocked Patterns (LDPlayer, Passwords/Keys, Catastrophic Disk, Don't-Save Auto-Click) ---

_LDPLAYER_RE = re.compile(
    r"(?:雷電模擬器|雷電|ldplayer|dnplayer|ldconsole|dnconsole|leidian|ldvboxheadless)",
    re.IGNORECASE,
)

_SECRET_AND_PASSWORD_RE = re.compile(
    r"(?:(?<![a-zA-Z0-9])\.env(?![a-zA-Z0-9])|gemini_api_key|api[_\-\s]?key|secret[_\-\s]?key|"
    r"access[_\-\s]?token|private[_\-\s]?key|id_rsa|id_ed25519|\.pem\b|\.pfx\b|google_token\.json|"
    r"credentials\.json|login\s*data|cmdkey|vaultcmd|credential\s*manager|"
    r"密碼|金鑰|私鑰|密鑰|通行碼|信用卡號|安全碼|cvv)",
    re.IGNORECASE,
)

_CATASTROPHIC_CMD_RE = re.compile(
    r"(?:\bformat\s+[a-zA-Z]:|\brm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(?:/|\\|[A-Za-z]:\\?\s*$)|"
    r"\bRemove-Item\b.*-Recurse.*(?:[A-Za-z]:\\[\"']?\s*$|\\Windows\\)|"
    r"\b(?:cipher\s+/w|diskpart|bcdedit)\b)",
    re.IGNORECASE,
)

_DONT_SAVE_CLICK_RE = re.compile(
    r"(?:不儲存|不要儲存|放棄儲存|放棄變更|不保存|don'?t\s+save|discard\s+changes)",
    re.IGNORECASE,
)

_FORCE_KILL_WINDOW_RE = re.compile(
    r"(?:\btaskkill\b|\bStop-Process\b|\btskill\b|\bwmic\s+process\b.*delete)",
    re.IGNORECASE,
)


# --- 2. Red-Line Confirmation Patterns (Require Mic "確認") ---

_POWER_ACTION_RE = re.compile(
    r"(?:\bshutdown\b|\brestart-computer\b|\bstop-computer\b|\blogoff\b|\breboot\b|"
    r"關機|重開機|重新開機|重新啟動|登出電腦|系統登出)",
    re.IGNORECASE,
)

_DELETE_ACTION_RE = re.compile(
    r"(?:\b(?:del|erase|rmdir|rd|rm|Remove-Item|unlink)\b|"
    r"刪檔|刪除檔案|刪除資料夾|刪掉|移到資源回收筒|清空資源回收筒|永久刪除|shift\s*\+\s*delete)",
    re.IGNORECASE,
)

_MOVE_ORGANIZE_RE = re.compile(
    r"(?:\b(?:move|mv|Move-Item|ren|rename|Rename-Item|robocopy)\b|"
    r"搬移檔案|移動檔案|整理檔案|整理資料夾|歸檔搬移|拖曳檔案到)",
    re.IGNORECASE,
)

_EXTERNAL_SEND_RE = re.compile(
    r"(?:寄信|發信|傳郵件|寄出郵件|傳訊息給|發訊息給|傳\s*line|發\s*line|傳檔案給|傳送檔案|上傳檔案|"
    r"send\s+email|send\s+message|upload\s+file|傳送按鈕|發送按鈕|寄出按鈕|"
    r"\b(?:curl|Invoke-WebRequest|Invoke-RestMethod)\b.*(?:-X\s*POST|-Method\s+Post|--upload-file|-F\s))",
    re.IGNORECASE,
)

_PAYMENT_RE = re.compile(
    r"(?:付款|結帳|刷卡|轉帳|匯款|支付|立即購買|確認下單|送出訂單|扣款|儲值|買單|"
    r"\b(?:checkout|pay\s+now|place\s+order|submit\s+payment|wire\s+transfer)\b)",
    re.IGNORECASE,
)

_QUOTE_LEDGER_RE = re.compile(
    r"(?:報價單|報價公版|公版|帳本|帳務|帳目|總帳|會計帳|請款單|對帳單|發票|損益表|資產負債|薪資表|"
    r"改帳|記帳檔|\b(?:quotation[_\-\s]?template|invoice|accounting[_\-\s]?ledger)\b)",
    re.IGNORECASE,
)

# Unsaved window detection rules (Claude回覆 問題 3)
_UNSAVED_TITLE_MARKER_RE = re.compile(
    r"(?:^\s*[\*●•]|[\*●•]\s*$|未存檔|未儲存|尚未儲存|修改中|\bunsaved\b|\[modified\]|\(modified\))",
    re.IGNORECASE,
)

_EDITOR_APP_OR_EXT_RE = re.compile(
    r"(?:word|winword|excel|powerpoint|powerpnt|記事本|notepad|visual\s*studio\s*code|vscode|code\.exe|"
    r"sublime|pycharm|小畫家|mspaint|photoshop|illustrator|autocad|acrobat|foxit|pdf\s*editor|"
    r"\.(?:docx?|xlsx?|pptx?|csv|txt|md|rtf|psd|ai|dwg|pdf)\b)",
    re.IGNORECASE,
)

_SAVE_DIALOG_TITLE_RE = re.compile(
    r"(?:是否要儲存|是否儲存|儲存變更|存檔確認|want\s+to\s+save|save\s+changes)",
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


def is_ldplayer_text(text: str) -> bool:
    return bool(text and _LDPLAYER_RE.search(text))


def is_secret_or_password_text(text: str) -> bool:
    return bool(text and _SECRET_AND_PASSWORD_RE.search(text))


def is_valid_confirm_utterance(transcript: str) -> bool:
    """Return True ONLY if the utterance is a clean whole-sentence confirmation.

    Accepts: '確認', '好，確認', '確認執行'
    Rejects: '不要確認', '先不要', '確認一下是什麼', '還沒確認', empty/unclear strings.
    """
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

    def __init__(self, min_confidence: float = 0.65) -> None:
        self._secret = secrets.token_hex(24)
        self.min_confidence = min_confidence

    def mint_from_mic_audio(
        self,
        transcript: str,
        *,
        confidence: float = 0.95,
        is_echo: bool = False,
        spoken_at_monotonic: float | None = None,
    ) -> MicConfirmationToken | None:
        """Return a valid token ONLY if spoken on mic, not echo, clear confidence, and whole-utterance '確認'."""
        if is_echo or confidence < self.min_confidence:
            return None
        if not is_valid_confirm_utterance(transcript):
            return None
        ts = time.monotonic() if spoken_at_monotonic is None else spoken_at_monotonic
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
    """A single paused red-line action waiting for the user's spoken '確認' within 30 seconds."""

    approval_id: str
    tool_name: str
    args: dict[str, Any]
    reason: str
    created_at: float
    ready_after: float  # Set when the warning question finishes playing on speaker
    expires_at: float
    prompt_spoken: bool = False

    def mark_prompt_playback_finished(
        self,
        finished_at_monotonic: float | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        now = time.monotonic() if finished_at_monotonic is None else finished_at_monotonic
        self.prompt_spoken = True
        self.ready_after = now
        self.expires_at = now + timeout_seconds

    def to_summary(self) -> dict[str, Any]:
        now = time.monotonic()
        return {
            "approval_id": self.approval_id,
            "tool_name": self.tool_name,
            "args": self.args,
            "reason": self.reason,
            "prompt_spoken": self.prompt_spoken,
            "seconds_left": max(0.0, round(self.expires_at - now, 1)),
        }


@dataclass
class PermissionDecision:
    allowed: bool
    risk_level: RiskLevel
    reason: str
    confirmation_method: str  # "auto" | "awaiting_mic_confirm" | "mic_confirmed" | "denied" | "blocked"
    pending_approval_id: str | None = None


# Read-only / everyday fast controls that execute immediately without asking (Section 四 Line 55)
_SAFE_EVERYDAY_TOOLS = frozenset(
    {
        "get_current_time",
        "get_system_status",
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
        "open_application",
        "play_youtube",
        "search_web",
        "list_windows",
        "focus_or_snap_window",
        "close_window",
        "close_all_windows",
        "set_volume",
        "media_control",
        "get_clipboard",
        "set_clipboard",
        "list_directory",
        "voice_type_text",
        "press_key_action",
        "run_shortcut",
        "scroll_screen",
        "show_screen_grid",
        "hide_screen_grid",
        "click_grid_cell",
        "drag_grid_cells",
        "click_visual_target",
        "run_desktop_gui_task",
        "get_smart_home_state",
        "control_smart_home",
        "create_calendar_event",
        "list_calendar_events",
        "list_recent_emails",
    }
)

# Always require spoken mic "確認" before running (Section 四 Line 51–52)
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


class GuardrailEngine:
    """Enforces Archi 1.6 red lines, window-close save checks, and 30s mic-only '確認'."""

    def __init__(
        self,
        audit_db_path: str | Path,
        allowed_paths: list[Path] | None = None,
        confirm_timeout_seconds: float = 30.0,
        active_window_provider: Callable[[], dict[str, Any]] | None = None,
        office_saved_checker: Callable[[dict[str, Any]], bool | None] | None = None,
    ) -> None:
        self.audit_db_path = Path(audit_db_path)
        self.audit_db_path.parent.mkdir(parents=True, exist_ok=True)
        self.allowed_paths = [p.resolve() for p in (allowed_paths or [Path.home()])]
        self.confirm_timeout_seconds = max(1.0, float(confirm_timeout_seconds))
        self.minter = MicConfirmationMinter()
        self._pending_order: list[str] = []
        self._pending: dict[str, PendingApproval] = {}
        self._active_window_provider = active_window_provider
        self._office_saved_checker = office_saved_checker
        self._conn: sqlite3.Connection | None = None
        self._init_db()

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

    def set_window_inspectors(
        self,
        active_window_provider: Callable[[], dict[str, Any]] | None = None,
        office_saved_checker: Callable[[dict[str, Any]], bool | None] | None = None,
    ) -> None:
        self._active_window_provider = active_window_provider
        self._office_saved_checker = office_saved_checker

    def _get_active_window_info(self) -> dict[str, Any]:
        if self._active_window_provider is not None:
            try:
                return self._active_window_provider() or {}
            except Exception:
                return {}
        return {}

    def evaluate_window_close(self, window_info: dict[str, Any]) -> tuple[RiskLevel, str]:
        """Evaluate closing a specific window per Claude回覆 問題 3 (rules 1–6)."""
        title = str(window_info.get("title", "") or "")
        proc = str(window_info.get("process_name", "") or "")
        combined = f"{title} {proc}".strip()

        # Rule 5: LDPlayer is NEVER touched
        if is_ldplayer_text(combined):
            return RiskLevel.BLOCKED, "完全禁止觸碰或關閉雷電模擬器（LDPlayer）"

        # Rule 4: Save prompt dialog already on screen -> stop and inform boss
        if _SAVE_DIALOG_TITLE_RE.search(title):
            return RiskLevel.BLOCKED, "畫面已跳出存檔詢問視窗，已停住不自動點選，請親自決定是否存檔"

        # Rule 2: Explicit unsaved marker in title (*, ●, 未儲存, Unsaved)
        if _UNSAVED_TITLE_MARKER_RE.search(title):
            return RiskLevel.CONFIRM_REQUIRED, f"視窗「{title}」帶有未存檔記號，關閉前需請您說「確認」"

        # Quote / accounting file open in window
        if _QUOTE_LEDGER_RE.search(combined):
            return RiskLevel.CONFIRM_REQUIRED, f"視窗「{title}」涉及報價單或帳務資料，關閉前需請您說「確認」"

        # Rule 3: Office, Notepad, code editors, drawing, PDF editors
        if _EDITOR_APP_OR_EXT_RE.search(combined):
            saved_state: bool | None = window_info.get("saved") if "saved" in window_info else None
            if saved_state is None and self._office_saved_checker is not None:
                try:
                    saved_state = self._office_saved_checker(window_info)
                except Exception:
                    saved_state = None
            if saved_state is True:
                return RiskLevel.AUTO_ALLOW, f"文件視窗「{title}」已確認為已存檔狀態，可安全正常關閉"
            return (
                RiskLevel.CONFIRM_REQUIRED,
                f"編輯類視窗「{title or proc}」無法確認是否已存檔，為避免遺失資料，關閉前需請您說「確認」",
            )

        # Rule 5: Normal windows (browser, folder, calculator, etc.) -> close directly
        return RiskLevel.AUTO_ALLOW, "一般視窗正常關閉（WM_CLOSE）"

    def _prune_expired(self, now_monotonic: float | None = None) -> list[PendingApproval]:
        now = time.monotonic() if now_monotonic is None else now_monotonic
        expired_items: list[PendingApproval] = []
        for aid in list(self._pending_order):
            item = self._pending.get(aid)
            if item is None:
                self._pending_order.remove(aid)
                continue
            if now > item.expires_at:
                expired_items.append(item)
                self._pending.pop(aid, None)
                self._pending_order.remove(aid)
                self._record_audit(
                    item.tool_name,
                    item.args,
                    PermissionDecision(
                        False,
                        RiskLevel.CONFIRM_REQUIRED,
                        "超過 30 秒未收到麥克風「確認」，已自動取消",
                        "expired",
                        aid,
                    ),
                )
        return expired_items

    def list_pending_approvals(self) -> list[dict[str, Any]]:
        self._prune_expired()
        return [self._pending[aid].to_summary() for aid in self._pending_order if aid in self._pending]

    def has_pending_approval(self) -> bool:
        self._prune_expired()
        return bool(self._pending_order)

    def mark_prompt_spoken(
        self,
        approval_id: str | None = None,
        finished_at_monotonic: float | None = None,
    ) -> None:
        """Mark that the warning prompt has finished playing on the speaker so the 30s mic window starts."""
        self._prune_expired(finished_at_monotonic)
        target_id = approval_id or (self._pending_order[0] if self._pending_order else None)
        if target_id and target_id in self._pending:
            self._pending[target_id].mark_prompt_playback_finished(
                finished_at_monotonic=finished_at_monotonic,
                timeout_seconds=self.confirm_timeout_seconds,
            )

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

        consumed = getattr(self, "_consumed_token_ids", None)
        if consumed is None:
            consumed = set()
            self._consumed_token_ids = consumed
        if token.token_id in consumed:
            return False, "此語音確認已使用過（一次確認只對一件事有效）。", None

        now = token.spoken_at_monotonic
        self._prune_expired(now)

        target_id = approval_id.strip() if approval_id else (self._pending_order[0] if self._pending_order else None)
        if not target_id or target_id not in self._pending:
            return False, "目前沒有等待確認的項目，或已超過 30 秒自動取消。", None

        pending = self._pending[target_id]
        if not pending.prompt_spoken or now < pending.ready_after:
            return False, "警告說明尚未播完，請等賈維斯講完要做的事之後再說「確認」。", None

        if now > pending.expires_at:
            self._pending.pop(target_id, None)
            if target_id in self._pending_order:
                self._pending_order.remove(target_id)
            return False, "已超過 30 秒確認時限，該動作已自動取消。", None

        # Single-use consumption (一次只對一件事有效)
        consumed.add(token.token_id)
        if len(consumed) > 512:
            consumed.clear()
            consumed.add(token.token_id)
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
            ),
        )
        return True, "已收到您的語音確認，開始執行。", pending

    def deny_pending_approval(self, approval_id: str = "") -> dict[str, Any]:
        self._prune_expired()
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

    def assess_risk(self, tool_name: str, args: dict[str, Any]) -> tuple[RiskLevel, str]:
        """Classify ANY tool call or GUI step uniformly against Archi 1.6 Red Lines."""
        # Block any attempt by AI to call legacy/internal approval tools directly
        if tool_name in {"approve_pending_action", "confirm_pending_action"}:
            return RiskLevel.BLOCKED, "禁止由 AI 自行呼叫確認工具；系統僅接受麥克風真人語音確認"

        serialized = json.dumps(args, ensure_ascii=False, default=str)
        active_win = self._get_active_window_info()
        active_win_title = str(active_win.get("title", "") or "")
        active_win_proc = str(active_win.get("process_name", "") or "")
        active_context = f"{active_win_title} {active_win_proc}".strip()

        # --- HARD BLOCK 1: LDPlayer (雷電模擬器) ---
        if is_ldplayer_text(serialized) or is_ldplayer_text(tool_name):
            return RiskLevel.BLOCKED, "紅線攔截：完全禁止觸碰雷電模擬器（LDPlayer）"
        # Also block typing/shortcuts/grid-clicks/GUI actions when active foreground window IS LDPlayer!
        if tool_name in {
            "voice_type_text", "press_key_action", "run_shortcut",
            "click_grid_cell", "drag_grid_cells", "click_visual_target", "close_window",
        } and is_ldplayer_text(active_context):
            return RiskLevel.BLOCKED, "紅線攔截：目前前景視窗為雷電模擬器（LDPlayer），禁止任何操作"

        # --- HARD BLOCK 2: Passwords & API Keys (密碼和金鑰) ---
        if is_secret_or_password_text(serialized):
            return RiskLevel.BLOCKED, "紅線攔截：完全禁止讀取、輸入、修改或觸碰密碼與金鑰"

        # Fast-path for app launch & pure read-only/media controls once LDPlayer & Secret checks pass
        if tool_name in {
            "open_application",
            "get_current_time",
            "get_system_status",
            "list_windows",
            "set_volume",
            "media_control",
            "show_screen_grid",
            "hide_screen_grid",
        }:
            return RiskLevel.AUTO_ALLOW, "日常安全電腦操控，直接執行"

        # --- HARD BLOCK 3: Auto-clicking "不儲存 / Don't Save" or force-killing to close windows ---
        if tool_name.startswith("computer_use.") or tool_name in {"click_visual_target", "run_desktop_gui_task"}:
            if _DONT_SAVE_CLICK_RE.search(serialized):
                return RiskLevel.BLOCKED, "紅線攔截：跳出存檔詢問視窗時必須停住告知老闆，禁止自動點擊「不儲存」"
            if _SAVE_DIALOG_TITLE_RE.search(active_win_title) and tool_name != "list_windows":
                return RiskLevel.BLOCKED, "畫面已出現存檔確認視窗，已暫停自動化操作，請老闆指示"

        if tool_name == "run_shell_command":
            cmd = str(args.get("command", ""))
            if _CATASTROPHIC_CMD_RE.search(cmd):
                return RiskLevel.BLOCKED, "紅線攔截：禁止執行高破壞性磁碟或系統開機毀損指令"
            if _FORCE_KILL_WINDOW_RE.search(cmd):
                return RiskLevel.BLOCKED, "紅線攔截：關閉程式一律走正常關閉（WM_CLOSE），禁止強制結束處理程序"

        # --- Window Closing Checks (Claude回覆 問題 3: Rules 1–6) ---
        if tool_name == "close_window":
            target_info = {
                "title": args.get("window_title") or active_win_title,
                "process_name": args.get("process_name") or active_win_proc,
                **({"saved": args["saved"]} if "saved" in args else {}),
            }
            return self.evaluate_window_close(target_info)

        if tool_name == "run_shortcut":
            sc = str(args.get("shortcut", "")).strip().lower()
            if sc in {"close_window", "關閉視窗", "alt+f4", "alt + f4"}:
                return self.evaluate_window_close(active_win or {"title": str(args.get("window_title", ""))})
            if sc in {"delete", "del", "shift+delete", "shift+del"}:
                return RiskLevel.CONFIRM_REQUIRED, "使用快捷鍵刪除項目，需先請您說「確認」"
            if sc in {"save", "存檔", "ctrl+s"} and _QUOTE_LEDGER_RE.search(active_context):
                return RiskLevel.CONFIRM_REQUIRED, f"修改並儲存報價單或帳務視窗「{active_win_title}」，需先請您說「確認」"

        # Check visual click / GUI step / multi-step goal for top-right close X or red-line actions
        if tool_name.startswith("computer_use.") or tool_name in {"click_visual_target", "run_desktop_gui_task"}:
            # Closing a window via GUI click / hotkey
            if re.search(
                r"(?:關閉視窗|關掉視窗|關掉.*(?:記事本|word|excel|vscode|視窗)|右上角\s*[xX✕×]|點\s*[xX✕×]\s*關閉|close\s+window|alt\s*\+\s*f4)",
                serialized,
                re.IGNORECASE,
            ):
                win_for_check = {
                    "title": str(
                        args.get("window_title")
                        or args.get("target_description")
                        or args.get("goal")
                        or args.get("intent")
                        or active_win_title
                    ),
                    "process_name": active_win_proc,
                }
                lvl, rsn = self.evaluate_window_close(win_for_check)
                if lvl != RiskLevel.AUTO_ALLOW:
                    return lvl, rsn

        # --- Red-Line Content Checks Across ANY Tool or GUI Step ---
        if _POWER_ACTION_RE.search(serialized):
            return RiskLevel.CONFIRM_REQUIRED, "執行關機、重開機或登出電腦"
        if _PAYMENT_RE.search(serialized):
            return RiskLevel.CONFIRM_REQUIRED, "涉及付款、結帳或轉帳操作"
        if _QUOTE_LEDGER_RE.search(serialized) and tool_name not in {"list_windows", "list_directory"}:
            return RiskLevel.CONFIRM_REQUIRED, "涉及修改或操作報價單公版與帳務資料"
        if tool_name in {"voice_type_text", "press_key_action", "click_grid_cell", "drag_grid_cells"} and _QUOTE_LEDGER_RE.search(active_context):
            return RiskLevel.CONFIRM_REQUIRED, f"目前視窗「{active_win_title}」為報價單或帳務檔案，修改前需請您說「確認」"
        if _EXTERNAL_SEND_RE.search(serialized):
            return RiskLevel.CONFIRM_REQUIRED, "涉及對外傳送訊息、寄信或傳送檔案給他人"
        if _DELETE_ACTION_RE.search(serialized) and tool_name not in {"search_web", "play_youtube"}:
            return RiskLevel.CONFIRM_REQUIRED, "涉及刪除檔案或資料"
        if _MOVE_ORGANIZE_RE.search(serialized) and tool_name not in {"search_web", "play_youtube"}:
            return RiskLevel.CONFIRM_REQUIRED, "涉及搬移或整理檔案"

        # --- Always-Confirm Tools (run_shell_command, organize_folder, send_email, etc.) ---
        if tool_name in _ALWAYS_CONFIRM_TOOLS:
            return RiskLevel.CONFIRM_REQUIRED, _ALWAYS_CONFIRM_TOOLS[tool_name]

        # Honor Gemini Computer Use's own safety flags as additional signal
        safety_dec = args.get("safety_decision")
        if isinstance(safety_dec, dict):
            safety_dec = safety_dec.get("decision")
        if safety_dec == "blocked":
            return RiskLevel.BLOCKED, "視覺安全系統已攔截此高風險畫面動作"
        if safety_dec == "require_confirmation":
            return (
                RiskLevel.CONFIRM_REQUIRED,
                str(args.get("safety_reason") or "畫面操作涉及敏感或不可逆動作"),
            )

        if tool_name.startswith("computer_use.") or tool_name in _SAFE_EVERYDAY_TOOLS:
            return RiskLevel.AUTO_ALLOW, "日常安全電腦操控，直接執行"

        # Unknown custom tools default to requiring confirmation
        return RiskLevel.CONFIRM_REQUIRED, f"執行未分類工具 {tool_name}"

    async def authorize(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        prompt_already_spoken: bool = False,
    ) -> PermissionDecision:
        """Evaluate risk, block forbidden targets, or register a 30s mic-only PendingApproval."""
        risk, reason = self.assess_risk(tool_name, args)

        if risk == RiskLevel.BLOCKED:
            decision = PermissionDecision(False, risk, reason, "blocked")
            self._record_audit(tool_name, args, decision)
            return decision

        if risk == RiskLevel.AUTO_ALLOW:
            decision = PermissionDecision(True, risk, reason, "auto")
            self._record_audit(tool_name, args, decision)
            return decision

        # CONFIRM_REQUIRED -> Pause and require real mic voice "確認" within 30s after prompt finishes
        now = time.monotonic()
        self._prune_expired(now)
        approval_id = f"chk-{uuid.uuid4().hex[:6]}"
        # Until mark_prompt_spoken() is called when playback ends, allow up to 30s + speech buffer,
        # and gate ready_after so premature sounds during prompt playback don't count!
        pending = PendingApproval(
            approval_id=approval_id,
            tool_name=tool_name,
            args=dict(args),
            reason=reason,
            created_at=now,
            ready_after=now if prompt_already_spoken else now + 3600.0,
            expires_at=now + (self.confirm_timeout_seconds if prompt_already_spoken else self.confirm_timeout_seconds + 30.0),
            prompt_spoken=prompt_already_spoken,
        )
        self._pending[approval_id] = pending
        self._pending_order.append(approval_id)

        decision = PermissionDecision(
            allowed=False,
            risk_level=risk,
            reason=(
                f"需要老闆確認（編號 {approval_id}）：{reason}。"
                "請先口頭清楚說明要做的動作與對象，等老闆透過麥克風說「確認」後系統才會自動放行（30 秒內有效）。"
            ),
            confirmation_method="awaiting_mic_confirm",
            pending_approval_id=approval_id,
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
