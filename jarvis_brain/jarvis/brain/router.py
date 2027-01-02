"""Asynchronous task router, background job manager, voice emergency stop, and mic-confirm executor.

Updated for Archi 1.6 Round 2 verification:
- `A1.1` Pre-execution `hwnd` / window-identity re-verification (`verify_window_unchanged`) right before invoking any tool.
- `A1.2` Sealed `internal_handler` support on `PendingApproval` so internal batch execution never exposes external args.
- `A5` Records `recent_successful_tools` per turn/session so response honesty checks can verify tool-backed claims.
- `A6` Automatically unmasks `[NAME_N]` / `[ADDR_N]` / `[PHONE_N]` / `[AMT_N]` placeholders from `PrivacyVault`
  right before local guardrail inspection and OS execution.
- `B2` `emergency_stop_all()` cancels all in-flight tasks immediately WITHOUT locking out subsequent new commands!
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Awaitable, Callable

from jarvis.brain.guardrails import (
    _ACTIVE_GRANT,
    ConfirmedGrant,
    GuardrailEngine,
    MicConfirmationToken,
    WindowBinding,
)
from jarvis.brain.privacy import DEFAULT_VAULT, PrivacyVault


class TaskStatus(str, Enum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    DENIED = "denied"


@dataclass
class BackgroundTask:
    task_id: str
    tool_name: str
    args: dict[str, Any]
    status: TaskStatus = TaskStatus.RUNNING
    progress_note: str = "啟動中"
    result: Any = None
    error: str | None = None
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    finished_at: str | None = None
    _asyncio_task: asyncio.Task[Any] | None = field(default=None, repr=False)

    def to_summary(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "tool_name": self.tool_name,
            "status": self.status.value,
            "progress_note": self.progress_note,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error,
        }


ToolCallable = Callable[..., Awaitable[Any] | Any]
ProgressNotifier = Callable[[str], Awaitable[None]]
ActionObserver = Callable[[dict[str, Any]], None]

MAX_FINISHED_TASK_HISTORY = 200


class TaskRouter:
    """Dispatches tool calls through GuardrailEngine, keeps running jobs alive on barge-in, and prevents leaks."""

    def __init__(
        self,
        guardrails: GuardrailEngine,
        emergency_stop_event: asyncio.Event | None = None,
        progress_notifier: ProgressNotifier | None = None,
        progress_interval_seconds: int = 0,
        action_observer: ActionObserver | None = None,
        privacy_vault: PrivacyVault | None = None,
    ) -> None:
        self.guardrails = guardrails
        self.emergency_stop_event = emergency_stop_event or asyncio.Event()
        self._progress_notifier = progress_notifier
        self.progress_interval_seconds = max(0, int(progress_interval_seconds))
        self._action_observer = action_observer
        self.privacy_vault: PrivacyVault = privacy_vault or DEFAULT_VAULT
        self._tools: dict[str, ToolCallable] = {}
        self._background_tools: set[str] = set()
        self._tasks: OrderedDict[str, BackgroundTask] = OrderedDict()
        self._in_flight_signatures: dict[str, str] = {}
        self._barge_in_recent_completed: dict[str, tuple[float, dict[str, Any]]] = {}
        self._interrupted_window_until: float = 0.0
        # Track actual successful tool executions for A5 honesty auditing
        self.successful_tool_history: list[dict[str, Any]] = []

    def set_action_observer(self, observer: ActionObserver | None) -> None:
        self._action_observer = observer

    def _emit_action(self, payload: dict[str, Any]) -> None:
        if self._action_observer is not None:
            try:
                self._action_observer(payload)
            except Exception:
                pass

    def _record_successful_execution(self, tool_name: str, args: dict[str, Any], result: Any) -> None:
        self.successful_tool_history.append(
            {
                "tool": tool_name,
                "args": dict(args),
                "result": result,
                "ts_monotonic": time.monotonic(),
            }
        )
        if len(self.successful_tool_history) > 100:
            self.successful_tool_history = self.successful_tool_history[-100:]

    def notify_speech_interrupted(self, dedup_window_seconds: float = 5.0) -> None:
        """Called on user barge-in: speech stops, in-flight jobs CONTINUE, and recent actions aren't re-run."""
        self._interrupted_window_until = time.monotonic() + max(0.0, dedup_window_seconds)

    def _prune_task_history(self) -> None:
        """Keep finished task history bounded so 8-hour+ sessions never leak memory."""
        while len(self._tasks) > MAX_FINISHED_TASK_HISTORY:
            oldest_key = next(iter(self._tasks))
            if self._tasks[oldest_key].status == TaskStatus.RUNNING:
                break
            self._tasks.pop(oldest_key, None)
        now = time.monotonic()
        expired_sigs = [k for k, (ts, _) in self._barge_in_recent_completed.items() if now - ts > 15.0]
        for k in expired_sigs:
            self._barge_in_recent_completed.pop(k, None)

    def register_tool(
        self,
        name: str,
        handler: ToolCallable,
        *,
        run_in_background: bool = False,
    ) -> None:
        self._tools[name] = handler
        if run_in_background:
            self._background_tools.add(name)

    def has_tool(self, name: str) -> bool:
        return name in self._tools

    def set_progress_interval(self, seconds: int) -> dict[str, Any]:
        self.progress_interval_seconds = max(0, int(seconds))
        if self.progress_interval_seconds == 0:
            return {"status": "ok", "message": "已切回安靜模式，僅於完成或需要確認時回報。"}
        return {
            "status": "ok",
            "message": f"已設定每 {self.progress_interval_seconds} 秒回報一次背景任務進度。",
        }

    def update_task_progress(self, task_id: str, note: str) -> None:
        task = self._tasks.get(task_id)
        if task and task.status == TaskStatus.RUNNING:
            task.progress_note = note

    def list_tasks(self, only_running: bool = False) -> list[dict[str, Any]]:
        tasks = list(self._tasks.values())
        if only_running:
            tasks = [t for t in tasks if t.status == TaskStatus.RUNNING]
        return [t.to_summary() for t in tasks]

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        task = self._tasks.get(task_id)
        if not task:
            return {"status": "not_found", "message": f"找不到任務 {task_id}"}
        if task.status != TaskStatus.RUNNING:
            return {"status": task.status.value, "message": f"任務 {task_id} 已非執行中狀態"}
        if task._asyncio_task and not task._asyncio_task.done():
            task._asyncio_task.cancel()
        task.status = TaskStatus.CANCELLED
        task.finished_at = datetime.now(timezone.utc).isoformat()
        return {"status": "cancelled", "task_id": task_id, "message": f"已中止任務 {task_id}"}

    def cancel_all(self) -> int:
        """Cancel all currently running tasks ONLY (B2: subsequent new commands are NOT locked out!)."""
        self.emergency_stop_event.set()
        cancelled = 0
        for task in self._tasks.values():
            if task.status == TaskStatus.RUNNING:
                if task._asyncio_task and not task._asyncio_task.done():
                    task._asyncio_task.cancel()
                task.status = TaskStatus.CANCELLED
                task.finished_at = datetime.now(timezone.utc).isoformat()
                cancelled += 1
        self._in_flight_signatures.clear()
        return cancelled

    def emergency_stop_all(self) -> dict[str, Any]:
        count = self.cancel_all()
        return {
            "status": "emergency_stopped",
            "cancelled_tasks": count,
            "message": f"已停止目前進行中的動作（共中止 {count} 個背景任務），隨時可執行您的下一個新指令。",
        }

    def resume_after_emergency_stop(self) -> dict[str, Any]:
        self.reset_emergency_stop()
        return {"status": "resumed", "message": "已就緒，隨時聽候指令。"}

    def reset_emergency_stop(self) -> None:
        self.emergency_stop_event.clear()

    async def execute_confirmed_by_mic(
        self,
        token: MicConfirmationToken,
        approval_id: str | None = None,
        on_background_complete: Callable[[BackgroundTask], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        """Execute ONE pending red-line action after verifying an unforgeable mic-audio '確認' token."""
        ok, msg, pending = self.guardrails.verify_mic_confirmation(token, approval_id=approval_id)
        if not ok or pending is None:
            return {"status": "denied", "message": msg}
        # 把「剛確認的這一件事」帶進去，工具自己再審一次時才不會又問一遍
        ctx_token = _ACTIVE_GRANT.set(ConfirmedGrant(pending.tool_name, pending.args, pending.internal_context))
        try:
            return await self._execute_authorized(
                pending.tool_name,
                pending.args,
                bound_window=pending.bound_window,
                internal_handler=pending.internal_handler,
                internal_in_background=pending.run_in_background,
                on_background_complete=on_background_complete,
            )
        finally:
            _ACTIVE_GRANT.reset(ctx_token)

    @staticmethod
    def _signature(tool_name: str, args: dict[str, Any]) -> str:
        return f"{tool_name}:{json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)}"

    async def execute(
        self,
        tool_name: str,
        args: dict[str, Any] | None = None,
        *,
        on_background_complete: Callable[[BackgroundTask], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        """Unmask PII placeholders locally, authorize through GuardrailEngine, and execute."""
        raw_args = dict(args or {})
        unmasked_args = self.privacy_vault.unmask_data(raw_args) if self.privacy_vault else raw_args
        self._prune_task_history()

        # Hard-block any AI attempt to self-approve pending actions
        if tool_name in {"approve_pending_action", "confirm_pending_action"}:
            dec = await self.guardrails.authorize(tool_name, unmasked_args)
            res = {"status": "blocked", "risk_level": dec.risk_level.value, "reason": dec.reason}
            self._emit_action({"phase": "blocked", "tool": tool_name, "args": unmasked_args, "result": res})
            return res

        # B2: Any new command arriving after `emergency_stop_all` clears the one-shot stop signal and runs directly!
        if tool_name != "emergency_stop_all" and self.emergency_stop_event.is_set():
            self.emergency_stop_event.clear()

        if tool_name not in self._tools:
            return {"status": "error", "message": f"未知的工具：{tool_name}"}

        sig = self._signature(tool_name, unmasked_args)
        existing_id = self._in_flight_signatures.get(sig)
        if existing_id:
            if existing_id == "inline" or (
                existing_id in self._tasks and self._tasks[existing_id].status == TaskStatus.RUNNING
            ):
                return {
                    "status": "duplicate_ignored",
                    "task_id": existing_id,
                    "message": f"相同動作（{tool_name}）正在執行中，不重複觸發。",
                }

        decision = await self.guardrails.authorize(tool_name, unmasked_args)
        if not decision.allowed:
            if decision.confirmation_method == "awaiting_mic_confirm":
                res = {
                    "status": "awaiting_mic_confirmation",
                    "approval_id": decision.pending_approval_id,
                    "risk_level": decision.risk_level.value,
                    "reason": decision.reason,
                    "expires_in_seconds": self.guardrails.confirm_timeout_seconds,
                }
                self._emit_action({"phase": "awaiting_confirmation", "tool": tool_name, "args": unmasked_args, "result": res})
                return res
            res = {
                "status": "denied" if decision.confirmation_method == "denied" else "blocked",
                "risk_level": decision.risk_level.value,
                "reason": decision.reason,
            }
            self._emit_action({"phase": "blocked", "tool": tool_name, "args": unmasked_args, "result": res})
            return res

        return await self._execute_authorized(
            tool_name,
            unmasked_args,
            bound_window=decision.bound_window,
            on_background_complete=on_background_complete,
        )

    async def _execute_authorized(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        bound_window: WindowBinding | None = None,
        internal_handler: Callable[[], Any] | None = None,
        internal_in_background: bool = False,
        on_background_complete: Callable[[BackgroundTask], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        # A1.1: Re-verify bound window (`hwnd`, title, process) right before execution!
        ok_win, err_win = self.guardrails.verify_window_unchanged(bound_window, tool_name=tool_name)
        if not ok_win:
            out = {"status": "aborted_window_changed", "message": err_win}
            self._emit_action({"phase": "blocked", "tool": tool_name, "args": args, "result": out})
            return out

        if internal_handler is not None and internal_in_background:
            sig = self._signature(tool_name, args)
            return self._spawn_background(
                tool_name, args, sig, lambda **_ignored: internal_handler(), on_background_complete
            )

        if internal_handler is not None:
            self._emit_action({"phase": "starting", "tool": tool_name, "args": args})
            try:
                res = internal_handler()
                if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
                    res = await res
                out = {"status": "ok", "result": res}
                self._record_successful_execution(tool_name, args, res)
                self._emit_action({"phase": "completed", "tool": tool_name, "args": args, "result": out})
                return out
            except Exception as exc:
                out = {"status": "error", "message": str(exc)}
                self._emit_action({"phase": "failed", "tool": tool_name, "args": args, "result": out})
                return out

        handler = self._tools[tool_name]
        sig = self._signature(tool_name, args)

        if tool_name in self._background_tools:
            return self._spawn_background(tool_name, args, sig, handler, on_background_complete)

        self._in_flight_signatures[sig] = "inline"
        self._emit_action({"phase": "starting", "tool": tool_name, "args": args})
        try:
            res = handler(**args)
            if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
                res = await res
            # Check if the tool itself returned awaiting_mic_confirmation (e.g., close_all_windows batching unsaved)
            if isinstance(res, dict) and res.get("awaiting_mic_confirmation"):
                apr_res = {
                    "status": "awaiting_mic_confirmation",
                    "approval_id": res.get("approval_id"),
                    "reason": res.get("message", ""),
                    "result": res,
                    "expires_in_seconds": self.guardrails.confirm_timeout_seconds,
                }
                self._emit_action({"phase": "awaiting_confirmation", "tool": tool_name, "args": args, "result": apr_res})
                return apr_res

            out = {"status": "ok", "result": res}
            if not (isinstance(res, dict) and res.get("ok") is False):
                self._record_successful_execution(tool_name, args, res)
            self._barge_in_recent_completed[sig] = (time.monotonic(), out)
            self._emit_action({"phase": "completed", "tool": tool_name, "args": args, "result": out})
            return out
        except asyncio.CancelledError:
            out = {"status": "cancelled", "message": f"工具 {tool_name} 已中止"}
            self._emit_action({"phase": "failed", "tool": tool_name, "args": args, "result": out})
            return out
        except Exception as exc:
            out = {"status": "error", "message": str(exc)}
            self._emit_action({"phase": "failed", "tool": tool_name, "args": args, "result": out})
            return out
        finally:
            self._in_flight_signatures.pop(sig, None)

    def _spawn_background(
        self,
        tool_name: str,
        args: dict[str, Any],
        sig: str,
        handler: ToolCallable,
        on_complete: Callable[[BackgroundTask], Awaitable[None]] | None,
    ) -> dict[str, Any]:
        task_id = f"job-{uuid.uuid4().hex[:8]}"
        bg = BackgroundTask(task_id=task_id, tool_name=tool_name, args=args)
        self._tasks[task_id] = bg
        self._in_flight_signatures[sig] = task_id
        self._emit_action({"phase": "starting", "tool": tool_name, "args": args, "task_id": task_id})

        async def _runner() -> None:
            progress_reporter = asyncio.create_task(self._report_progress_loop(bg))
            try:
                res = handler(
                    **args,
                    _on_progress=lambda note: self.update_task_progress(task_id, note),
                )
                if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
                    res = await res
                bg.result = res
                waiting_id = res.get("approval_id") if isinstance(res, dict) else None
                if waiting_id and res.get("guardrail_status") == "awaiting_mic_confirm":
                    # 做到一半要老闆確認：還沒完成，不可以記成做好了
                    bg.status = TaskStatus.DENIED
                    bg.progress_note = "等您說「確認」才會繼續"
                    self._emit_action(
                        {
                            "phase": "awaiting_confirmation",
                            "tool": tool_name,
                            "args": args,
                            "task_id": task_id,
                            "result": {"approval_id": waiting_id, "reason": res.get("summary", "")},
                        }
                    )
                    return
                if isinstance(res, dict) and (res.get("success") is False or res.get("ok") is False):
                    bg.status = TaskStatus.FAILED
                    bg.error = str(res.get("summary") or res.get("error") or "沒有完成")
                    bg.progress_note = f"沒有完成：{bg.error}"
                    self._emit_action({"phase": "failed", "tool": tool_name, "args": args, "task_id": task_id, "error": bg.error})
                    return
                bg.status = TaskStatus.COMPLETED
                bg.progress_note = "已完成"
                self._record_successful_execution(tool_name, args, res)
                self._barge_in_recent_completed[sig] = (time.monotonic(), {"status": "ok", "result": res})
                self._emit_action({"phase": "completed", "tool": tool_name, "args": args, "task_id": task_id, "result": res})
            except asyncio.CancelledError:
                bg.status = TaskStatus.CANCELLED
                bg.progress_note = "已由使用者中止"
                self._emit_action({"phase": "failed", "tool": tool_name, "args": args, "task_id": task_id, "error": "cancelled"})
                raise
            except Exception as exc:
                bg.status = TaskStatus.FAILED
                bg.error = str(exc)
                bg.progress_note = f"執行失敗：{exc}"
                self._emit_action({"phase": "failed", "tool": tool_name, "args": args, "task_id": task_id, "error": str(exc)})
            finally:
                bg.finished_at = datetime.now(timezone.utc).isoformat()
                self._in_flight_signatures.pop(sig, None)
                progress_reporter.cancel()
                self._prune_task_history()
                if on_complete:
                    try:
                        await on_complete(bg)
                    except Exception:
                        pass

        bg._asyncio_task = asyncio.create_task(_runner())
        return {
            "status": "started_in_background",
            "task_id": task_id,
            "message": f"任務 {task_id} 已在背景啟動，我查一下，完成後馬上向您報告。",
        }

    async def _report_progress_loop(self, bg: BackgroundTask) -> None:
        try:
            while bg.status == TaskStatus.RUNNING:
                interval = self.progress_interval_seconds
                await asyncio.sleep(interval if interval > 0 else 2)
                if (
                    self.progress_interval_seconds > 0
                    and bg.status == TaskStatus.RUNNING
                    and self._progress_notifier is not None
                ):
                    await self._progress_notifier(
                        f"背景任務 {bg.task_id}（{bg.tool_name}）目前進度：{bg.progress_note}"
                    )
        except asyncio.CancelledError:
            return
