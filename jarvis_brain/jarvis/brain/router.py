"""Asynchronous task router, background job manager, voice emergency stop, and approval executor."""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Awaitable, Callable

from jarvis.brain.guardrails import GuardrailEngine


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


class TaskRouter:
    """Dispatches tool calls through GuardrailEngine and tracks async background jobs."""

    def __init__(
        self,
        guardrails: GuardrailEngine,
        emergency_stop_event: asyncio.Event | None = None,
        progress_notifier: ProgressNotifier | None = None,
        progress_interval_seconds: int = 0,
    ) -> None:
        self.guardrails = guardrails
        self.emergency_stop_event = emergency_stop_event or asyncio.Event()
        self._progress_notifier = progress_notifier
        self.progress_interval_seconds = max(0, int(progress_interval_seconds))
        self._tools: dict[str, ToolCallable] = {}
        self._background_tools: set[str] = set()
        self._tasks: dict[str, BackgroundTask] = {}
        self._in_flight_signatures: dict[str, str] = {}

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
        """Immediately cancel all running background tasks (emergency stop)."""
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
        """Hands-free voice tool to trigger emergency stop without touching the keyboard."""
        count = self.cancel_all()
        return {
            "status": "emergency_stopped",
            "cancelled_tasks": count,
            "message": f"已緊急停止所有操作（共中止 {count} 個背景任務）。說『解除緊急停止』即可恢復。",
        }

    def resume_after_emergency_stop(self) -> dict[str, Any]:
        """Hands-free voice tool to clear the emergency stop latch."""
        self.reset_emergency_stop()
        return {"status": "resumed", "message": "已解除緊急停止狀態，隨時聽候指令。"}

    def reset_emergency_stop(self) -> None:
        self.emergency_stop_event.clear()

    async def approve_pending_action(
        self,
        approval_id: str,
        passphrase: str,
        on_background_complete: Callable[[BackgroundTask], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        """Verify spoken passphrase and execute a previously paused Level 2 action."""
        ok, msg, pending = self.guardrails.verify_pending_approval(approval_id, passphrase)
        if not ok or pending is None:
            return {"status": "denied", "message": msg}
        return await self._execute_authorized(
            pending.tool_name,
            pending.args,
            on_background_complete=on_background_complete,
        )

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
        """Authorize and execute a registered tool (inline or as a tracked background job)."""
        args = dict(args or {})

        safe_during_halt = {
            "cancel_task",
            "list_background_tasks",
            "emergency_stop_all",
            "resume_after_emergency_stop",
            "deny_pending_action",
        }
        if self.emergency_stop_event.is_set() and tool_name not in safe_during_halt:
            return {
                "status": "halted",
                "message": "緊急停止狀態已啟動，請先說『解除緊急停止』後再執行新任務。",
            }

        if tool_name not in self._tools:
            return {"status": "error", "message": f"未知的工具：{tool_name}"}

        sig = self._signature(tool_name, args)
        existing_id = self._in_flight_signatures.get(sig)
        if existing_id and existing_id in self._tasks and self._tasks[existing_id].status == TaskStatus.RUNNING:
            return {
                "status": "duplicate_ignored",
                "task_id": existing_id,
                "message": f"相同任務（{existing_id}）已在背景執行中，略過重複呼叫。",
            }

        decision = await self.guardrails.authorize(tool_name, args)
        if not decision.allowed:
            if decision.confirmation_method == "pending_voice_passphrase":
                return {
                    "status": "awaiting_voice_passphrase",
                    "approval_id": decision.pending_approval_id,
                    "risk_level": decision.risk_level.value,
                    "reason": decision.reason,
                }
            return {
                "status": "denied" if decision.confirmation_method == "denied" else "blocked",
                "risk_level": decision.risk_level.value,
                "reason": decision.reason,
            }

        return await self._execute_authorized(
            tool_name,
            args,
            on_background_complete=on_background_complete,
        )

    async def _execute_authorized(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        on_background_complete: Callable[[BackgroundTask], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        handler = self._tools[tool_name]
        sig = self._signature(tool_name, args)

        if tool_name in self._background_tools:
            return self._spawn_background(tool_name, args, sig, handler, on_background_complete)

        self._in_flight_signatures[sig] = "inline"
        try:
            res = handler(**args)
            if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
                res = await res
            return {"status": "ok", "result": res}
        except asyncio.CancelledError:
            return {"status": "cancelled", "message": f"工具 {tool_name} 已中止"}
        except Exception as exc:
            return {"status": "error", "message": str(exc)}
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
                bg.status = TaskStatus.COMPLETED
                bg.progress_note = "已完成"
            except asyncio.CancelledError:
                bg.status = TaskStatus.CANCELLED
                bg.progress_note = "已由使用者中止"
                raise
            except Exception as exc:
                bg.status = TaskStatus.FAILED
                bg.error = str(exc)
                bg.progress_note = f"執行失敗：{exc}"
            finally:
                bg.finished_at = datetime.now(timezone.utc).isoformat()
                self._in_flight_signatures.pop(sig, None)
                progress_reporter.cancel()
                if on_complete:
                    try:
                        await on_complete(bg)
                    except Exception:
                        pass

        bg._asyncio_task = asyncio.create_task(_runner())
        return {
            "status": "started_in_background",
            "task_id": task_id,
            "message": f"任務 {task_id} 已在背景啟動，完成後會通知你。",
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
