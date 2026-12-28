"""Tests for TaskRouter background execution, deduplication, and emergency cancel."""

import asyncio
from pathlib import Path

import pytest

from jarvis.brain.guardrails import GuardrailEngine
from jarvis.brain.router import BackgroundTask, TaskRouter, TaskStatus


@pytest.mark.asyncio
async def test_background_task_dedup_and_completion(tmp_path: Path) -> None:
    guardrails = GuardrailEngine(audit_db_path=tmp_path / "audit.db")
    router = TaskRouter(guardrails=guardrails)

    completed: list[BackgroundTask] = []

    async def slow_job(label: str, _on_progress=None) -> dict[str, str]:
        if _on_progress:
            _on_progress(f"處理 {label} 中")
        await asyncio.sleep(0.08)
        return {"done": label}

    async def on_done(bg: BackgroundTask) -> None:
        completed.append(bg)

    router.register_tool("run_desktop_gui_task", slow_job, run_in_background=True)

    first = await router.execute("run_desktop_gui_task", {"label": "report"}, on_background_complete=on_done)
    assert first["status"] == "started_in_background"

    # Identical call while first is still running must be deduplicated
    dup = await router.execute("run_desktop_gui_task", {"label": "report"})
    assert dup["status"] == "duplicate_ignored"
    assert dup["task_id"] == first["task_id"]

    await asyncio.sleep(0.15)
    assert len(completed) == 1
    assert completed[0].status == TaskStatus.COMPLETED
    assert completed[0].result == {"done": "report"}


@pytest.mark.asyncio
async def test_emergency_cancel_all(tmp_path: Path) -> None:
    guardrails = GuardrailEngine(audit_db_path=tmp_path / "audit.db")
    router = TaskRouter(guardrails=guardrails)

    async def infinite_job(_on_progress=None) -> None:
        await asyncio.sleep(10)

    router.register_tool("run_desktop_gui_task", infinite_job, run_in_background=True)
    started = await router.execute("run_desktop_gui_task", {})
    assert started["status"] == "started_in_background"

    cancelled_count = router.cancel_all()
    assert cancelled_count == 1
    assert router.emergency_stop_event.is_set()

    # New executions blocked while emergency stop is active
    halted = await router.execute("run_desktop_gui_task", {})
    assert halted["status"] == "halted"
