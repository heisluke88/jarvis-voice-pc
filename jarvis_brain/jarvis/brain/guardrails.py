"""Three-tier safety guardrails with optional 100% hands-free voice passphrase approval.

- Level 0 (AUTO_ALLOW): Read-only queries and safe hands-free navigation/typing.
- Level 1 (VOICE_CONFIRM): Reversible state changes initiated directly by voice.
- Level 2 (SCREEN_CONFIRM): Destructive / privileged / external-send / payment actions.
  * When `hands_free_mode=False`: requires an explicit on-screen click/keyboard confirm.
  * When `hands_free_mode=True`: pauses execution, registers a short-lived PendingApproval,
    reads the exact action aloud, and ONLY unlocks when the user speaks back their private
    voice passphrase (checked locally, never auto-approved by the model).
- BLOCKED: Catastrophic commands (disk format, root wipe, diskpart) are permanently denied.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable


class RiskLevel(str, Enum):
    AUTO_ALLOW = "auto_allow"
    VOICE_CONFIRM = "voice_confirm"
    SCREEN_CONFIRM = "screen_confirm"
    BLOCKED = "blocked"


@dataclass
class PendingApproval:
    """A paused sensitive action awaiting the user's spoken passphrase."""

    approval_id: str
    tool_name: str
    args: dict[str, Any]
    reason: str
    expires_at: float

    def to_summary(self) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "tool_name": self.tool_name,
            "args": self.args,
            "reason": self.reason,
            "seconds_left": max(0, int(self.expires_at - time.monotonic())),
        }


@dataclass
class PermissionDecision:
    allowed: bool
    risk_level: RiskLevel
    reason: str
    confirmation_method: str  # "auto" | "voice" | "screen" | "voice_passphrase" | "pending_voice_passphrase" | "denied" | "blocked"
    pending_approval_id: str | None = None


_HARD_BLOCKED_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bformat\s+[a-zA-Z]:", re.IGNORECASE), "禁止格式化磁碟機"),
    (re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(/|\\|[A-Za-z]:\\?\s*$)", re.IGNORECASE), "禁止刪除根目錄"),
    (re.compile(r"\bRemove-Item\b.*-Recurse.*([A-Za-z]:\\[\"']?\s*$|\\Windows\\)", re.IGNORECASE), "禁止遞迴刪除系統或磁碟根目錄"),
    (re.compile(r"\b(cipher\s+/w|diskpart|bcdedit)\b", re.IGNORECASE), "禁止執行高破壞性磁碟與開機管理指令"),
]

_SCREEN_CONFIRM_COMMAND_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(del|erase|rmdir|rd|rm|Remove-Item)\b", re.IGNORECASE), "刪除檔案或資料夾"),
    (re.compile(r"\b(shutdown|restart-computer|stop-computer|logoff)\b", re.IGNORECASE), "關機、重啟或登出電腦"),
    (re.compile(r"\b(reg\s+delete|reg\s+add|Set-ItemProperty\s+HKLM:|HKLM:\\)\b", re.IGNORECASE), "修改 Windows 登錄檔"),
    (re.compile(r"\b(runas|Start-Process\b.*-Verb\s+RunAs|sudo)\b", re.IGNORECASE), "以系統管理員權限執行指令"),
    (re.compile(r"\bgit\s+push\b.*(--force|-f\b)", re.IGNORECASE), "Git 強制推送（force push）"),
    (re.compile(r"\b(taskkill\s+/f|Stop-Process\b.*-Force)\b", re.IGNORECASE), "強制結束系統處理程序"),
]

_TOOL_BASE_RISK: dict[str, RiskLevel] = {
    # Read-only / safe & control tools
    "get_current_time": RiskLevel.AUTO_ALLOW,
    "recall_memory": RiskLevel.AUTO_ALLOW,
    "list_habits": RiskLevel.AUTO_ALLOW,
    "get_system_status": RiskLevel.AUTO_ALLOW,
    "list_windows": RiskLevel.AUTO_ALLOW,
    "get_clipboard": RiskLevel.AUTO_ALLOW,
    "list_directory": RiskLevel.AUTO_ALLOW,
    "list_background_tasks": RiskLevel.AUTO_ALLOW,
    "list_calendar_events": RiskLevel.AUTO_ALLOW,
    "list_recent_emails": RiskLevel.AUTO_ALLOW,
    "get_smart_home_state": RiskLevel.AUTO_ALLOW,
    "set_progress_interval": RiskLevel.AUTO_ALLOW,
    "cancel_task": RiskLevel.AUTO_ALLOW,
    "emergency_stop_all": RiskLevel.AUTO_ALLOW,
    "resume_after_emergency_stop": RiskLevel.AUTO_ALLOW,
    "list_pending_approvals": RiskLevel.AUTO_ALLOW,
    "approve_pending_action": RiskLevel.AUTO_ALLOW,
    "deny_pending_action": RiskLevel.AUTO_ALLOW,
    # Hands-free voice keyboard/mouse direct replacements
    "voice_type_text": RiskLevel.AUTO_ALLOW,
    "press_key_action": RiskLevel.AUTO_ALLOW,
    "run_shortcut": RiskLevel.AUTO_ALLOW,
    "scroll_screen": RiskLevel.AUTO_ALLOW,
    "show_screen_grid": RiskLevel.AUTO_ALLOW,
    "hide_screen_grid": RiskLevel.AUTO_ALLOW,
    "click_grid_cell": RiskLevel.AUTO_ALLOW,
    "drag_grid_cells": RiskLevel.AUTO_ALLOW,
    "click_visual_target": RiskLevel.AUTO_ALLOW,
    # Reversible desktop / workspace actions
    "remember_fact": RiskLevel.AUTO_ALLOW,
    "forget_fact": RiskLevel.VOICE_CONFIRM,
    "open_application": RiskLevel.AUTO_ALLOW,
    "play_youtube": RiskLevel.AUTO_ALLOW,
    "search_web": RiskLevel.AUTO_ALLOW,
    "focus_or_snap_window": RiskLevel.AUTO_ALLOW,
    "set_volume": RiskLevel.AUTO_ALLOW,
    "media_control": RiskLevel.AUTO_ALLOW,
    "set_clipboard": RiskLevel.VOICE_CONFIRM,
    "organize_folder": RiskLevel.VOICE_CONFIRM,
    "run_desktop_gui_task": RiskLevel.VOICE_CONFIRM,
    "control_smart_home": RiskLevel.VOICE_CONFIRM,
    "create_calendar_event": RiskLevel.VOICE_CONFIRM,
    "run_shell_command": RiskLevel.VOICE_CONFIRM,
    # Sensitive external or destructive actions -> Level 2
    "send_email": RiskLevel.SCREEN_CONFIRM,
    "delete_files": RiskLevel.SCREEN_CONFIRM,
}

ConfirmCallback = Callable[[str, str, dict[str, Any], RiskLevel], Awaitable[bool]]


def _normalize_passphrase(text: str) -> str:
    return re.sub(r"[\s，。、,.!?！？]+", "", text.strip().lower())


class GuardrailEngine:
    """Evaluates risk, enforces screen or hands-free voice-passphrase confirmation, and audits actions."""

    def __init__(
        self,
        audit_db_path: str | Path,
        allowed_paths: list[Path] | None = None,
        screen_confirm_cb: ConfirmCallback | None = None,
        voice_confirm_cb: ConfirmCallback | None = None,
        auto_approve_voice_tier: bool = True,
        hands_free_mode: bool = False,
        voice_confirm_passphrase: str = "賈維斯授權",
        pending_ttl_seconds: int = 90,
    ) -> None:
        self.audit_db_path = Path(audit_db_path)
        self.audit_db_path.parent.mkdir(parents=True, exist_ok=True)
        self.allowed_paths = [p.resolve() for p in (allowed_paths or [Path.home()])]
        self._screen_confirm_cb = screen_confirm_cb or self._default_screen_confirm
        self._voice_confirm_cb = voice_confirm_cb
        self.auto_approve_voice_tier = auto_approve_voice_tier
        self.hands_free_mode = hands_free_mode
        self.voice_confirm_passphrase = voice_confirm_passphrase
        self.pending_ttl_seconds = pending_ttl_seconds
        self._pending: dict[str, PendingApproval] = {}
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.audit_db_path)
        conn.row_factory = sqlite3.Row
        return conn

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

    def _is_path_allowed(self, target_path: str | Path) -> bool:
        try:
            resolved = Path(target_path).expanduser().resolve()
        except OSError:
            return False
        for allowed in self.allowed_paths:
            try:
                resolved.relative_to(allowed)
                return True
            except ValueError:
                continue
        return False

    def _prune_expired(self) -> None:
        now = time.monotonic()
        expired = [k for k, v in self._pending.items() if v.expires_at <= now]
        for k in expired:
            self._pending.pop(k, None)

    def list_pending_approvals(self) -> list[dict[str, Any]]:
        self._prune_expired()
        return [p.to_summary() for p in self._pending.values()]

    def verify_pending_approval(
        self,
        approval_id: str,
        spoken_passphrase: str,
    ) -> tuple[bool, str, PendingApproval | None]:
        """Validate a user's spoken passphrase and consume the one-time pending approval."""
        self._prune_expired()
        pending = self._pending.get(approval_id.strip())
        if pending is None:
            return False, f"找不到或已過期的待確認項目：{approval_id}", None

        expected = _normalize_passphrase(self.voice_confirm_passphrase)
        provided = _normalize_passphrase(spoken_passphrase)
        if not expected or provided != expected:
            self._record_audit(
                pending.tool_name,
                pending.args,
                PermissionDecision(False, RiskLevel.SCREEN_CONFIRM, "語音授權口令不符", "denied", approval_id),
            )
            return False, "語音授權口令不正確，已拒絕執行。", None

        self._pending.pop(approval_id.strip(), None)
        self._record_audit(
            pending.tool_name,
            pending.args,
            PermissionDecision(True, RiskLevel.SCREEN_CONFIRM, "使用者語音口令核准", "voice_passphrase", approval_id),
        )
        return True, "語音授權口令驗證通過。", pending

    def deny_pending_approval(self, approval_id: str) -> dict[str, Any]:
        self._prune_expired()
        pending = self._pending.pop(approval_id.strip(), None)
        if pending is None:
            return {"ok": False, "message": f"找不到待確認項目：{approval_id}"}
        self._record_audit(
            pending.tool_name,
            pending.args,
            PermissionDecision(False, RiskLevel.SCREEN_CONFIRM, "使用者語音取消", "denied", approval_id),
        )
        return {"ok": True, "approval_id": approval_id, "message": f"已取消高風險動作：{pending.tool_name}"}

    def assess_risk(self, tool_name: str, args: dict[str, Any]) -> tuple[RiskLevel, str]:
        """Classify a tool call into AUTO_ALLOW, VOICE_CONFIRM, SCREEN_CONFIRM, or BLOCKED."""
        base_risk = _TOOL_BASE_RISK.get(tool_name, RiskLevel.VOICE_CONFIRM)

        if tool_name == "run_shell_command":
            command = str(args.get("command", ""))
            for pattern, reason in _HARD_BLOCKED_PATTERNS:
                if pattern.search(command):
                    return RiskLevel.BLOCKED, reason
            for pattern, reason in _SCREEN_CONFIRM_COMMAND_PATTERNS:
                if pattern.search(command):
                    return RiskLevel.SCREEN_CONFIRM, f"偵測到高風險指令：{reason}"

        for path_key in ("path", "folder", "target_dir", "source", "destination"):
            if path_key in args and args[path_key]:
                if not self._is_path_allowed(str(args[path_key])):
                    return (
                        RiskLevel.SCREEN_CONFIRM,
                        f"路徑超出允許工作區範圍：{args[path_key]}",
                    )

        if args.get("safety_decision") == "blocked":
            return RiskLevel.BLOCKED, "Gemini Computer Use 安全系統已攔截此動作"
        if args.get("safety_decision") == "require_confirmation":
            return (
                RiskLevel.SCREEN_CONFIRM,
                str(args.get("safety_reason") or "畫面操作涉及敏感或不可逆動作，需要安全確認"),
            )

        if base_risk == RiskLevel.SCREEN_CONFIRM:
            return RiskLevel.SCREEN_CONFIRM, f"工具 {tool_name} 屬於高風險或對外發送動作"
        if base_risk == RiskLevel.VOICE_CONFIRM:
            return RiskLevel.VOICE_CONFIRM, f"工具 {tool_name} 會變更本機或外部狀態"
        return RiskLevel.AUTO_ALLOW, "唯讀或低風險操作"

    async def authorize(self, tool_name: str, args: dict[str, Any]) -> PermissionDecision:
        """Evaluate risk, request required confirmation, and persist an audit record."""
        risk, reason = self.assess_risk(tool_name, args)

        if risk == RiskLevel.BLOCKED:
            decision = PermissionDecision(False, risk, reason, "blocked")
        elif risk == RiskLevel.AUTO_ALLOW:
            decision = PermissionDecision(True, risk, reason, "auto")
        elif risk == RiskLevel.VOICE_CONFIRM:
            if self.auto_approve_voice_tier and self._voice_confirm_cb is None:
                decision = PermissionDecision(True, risk, reason, "voice")
            else:
                cb = self._voice_confirm_cb or self._default_cli_confirm
                approved = await cb(tool_name, reason, args, risk)
                decision = PermissionDecision(
                    approved, risk, reason, "voice" if approved else "denied"
                )
        else:
            # Level 2 sensitive action
            if self.hands_free_mode:
                self._prune_expired()
                approval_id = f"apr-{uuid.uuid4().hex[:6]}"
                self._pending[approval_id] = PendingApproval(
                    approval_id=approval_id,
                    tool_name=tool_name,
                    args=dict(args),
                    reason=reason,
                    expires_at=time.monotonic() + self.pending_ttl_seconds,
                )
                decision = PermissionDecision(
                    allowed=False,
                    risk_level=risk,
                    reason=(
                        f"高風險動作暫停等待語音授權（編號 {approval_id}）：{reason}。"
                        "請口頭向使用者說明動作細節，等待使用者親口說出專屬安全口令後再呼叫 approve_pending_action。"
                    ),
                    confirmation_method="pending_voice_passphrase",
                    pending_approval_id=approval_id,
                )
            else:
                approved = await self._screen_confirm_cb(tool_name, reason, args, risk)
                decision = PermissionDecision(
                    approved, risk, reason, "screen" if approved else "denied"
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

    @staticmethod
    async def _default_screen_confirm(
        tool_name: str,
        reason: str,
        args: dict[str, Any],
        risk: RiskLevel,
    ) -> bool:
        summary = json.dumps(args, ensure_ascii=False, indent=2, default=str)
        message = (
            f"J.A.R.V.I.S. 安全確認\n\n"
            f"工具：{tool_name}\n"
            f"原因：{reason}\n\n"
            f"參數：\n{summary}\n\n"
            f"確定允許執行嗎？"
        )
        if sys.platform == "win32":
            try:
                return await asyncio.to_thread(_show_tk_confirm_dialog, message)
            except Exception:
                pass
        return await GuardrailEngine._default_cli_confirm(tool_name, reason, args, risk)

    @staticmethod
    async def _default_cli_confirm(
        tool_name: str,
        reason: str,
        args: dict[str, Any],
        risk: RiskLevel,
    ) -> bool:
        prompt = (
            f"\n[J.A.R.V.I.S. 安全確認 | {risk.value}]\n"
            f"  工具: {tool_name}\n"
            f"  原因: {reason}\n"
            f"  參數: {json.dumps(args, ensure_ascii=False, default=str)}\n"
            f"請輸入 y 允許執行，其他鍵拒絕 [y/N]: "
        )

        def _ask() -> bool:
            try:
                ans = input(prompt).strip().lower()
                return ans in {"y", "yes"}
            except EOFError:
                return False

        return await asyncio.to_thread(_ask)


def _show_tk_confirm_dialog(message: str) -> bool:
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return bool(messagebox.askyesno("J.A.R.V.I.S. 安全確認", message, parent=root))
    finally:
        root.destroy()
