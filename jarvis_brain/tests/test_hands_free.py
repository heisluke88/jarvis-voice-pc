"""Tests for hands-free voice keyboard/mouse, A1-F6 screen grid, visual click, unified fake clock (B3), and non-latching stop (B2)."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from jarvis.brain.guardrails import GuardrailEngine, RiskLevel
from jarvis.brain.memory import MemoryStore
from jarvis.brain.persona import build_jarvis_system_prompt
from jarvis.brain.router import TaskRouter
from jarvis.config import JarvisConfig
from jarvis.control.desktop_driver import MockDesktopDriver
from jarvis.control.hands_free import HandsFreeInputController
from jarvis.control.screen_grid import HandsFreeOverlay, ScreenGridMapper


class FakeMonotonicClock:
    """Deterministic monotonic clock shared across GuardrailEngine, Minter, and tests (B3)."""

    def __init__(self, initial: float = 1000.0) -> None:
        self.now = float(initial)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += float(seconds)
        return self.now


def test_screen_grid_mapping_and_zoom() -> None:
    mapper = ScreenGridMapper(screen_width=1920, screen_height=1080, rows=6, cols=6)
    cx, cy = mapper.cell_center("A1")
    assert 0 <= cx < 320 and 0 <= cy < 180

    f6_x, f6_y = mapper.cell_center("F6")
    assert 1600 <= f6_x < 1920 and 900 <= f6_y < 1080

    c4_bounds = mapper.cell_bounds("C4")
    mapper.zoom_into("C4")
    sub_x, sub_y = mapper.cell_center("B2")
    assert c4_bounds.left <= sub_x <= c4_bounds.left + c4_bounds.width
    assert c4_bounds.top <= sub_y <= c4_bounds.top + c4_bounds.height

    with pytest.raises(ValueError):
        mapper.parse_cell("Z9")


@pytest.mark.asyncio
async def test_hands_free_typing_shortcuts_scroll_grid_and_visual_click(tmp_path: Path) -> None:
    config = JarvisConfig(data_dir=tmp_path)
    driver = MockDesktopDriver(width=1920, height=1080)
    overlay = HandsFreeOverlay(ScreenGridMapper(1920, 1080), enabled=False)
    guardrails = GuardrailEngine(audit_db_path=tmp_path / "audit.db")

    fake_vision_client = SimpleNamespace(
        models=SimpleNamespace(
            generate_content=lambda **kwargs: SimpleNamespace(
                text='{"found": true, "x": 850, "y": 120, "label": "設定齒輪"}'
            )
        )
    )
    hf = HandsFreeInputController(
        config=config,
        driver=driver,
        overlay=overlay,
        genai_client=fake_vision_client,
        guardrails=guardrails,
    )

    assert hf.voice_type_text("明天下午三點開會", press_enter=True)["ok"] is True
    assert hf.run_shortcut("複製")["ok"] is True
    assert hf.run_shortcut("ctrl+shift+n")["ok"] is True
    assert hf.scroll_screen("往下", "一頁")["ok"] is True
    assert hf.show_screen_grid()["ok"] is True
    assert hf.show_screen_grid(zoom_cell="C4")["zoomed_cell"] == "C4"
    assert hf.click_grid_cell("B3", button="雙擊")["ok"] is True
    assert hf.drag_grid_cells("A1", "F6")["ok"] is True

    v_res = await hf.click_visual_target("右上角設定齒輪", button="click")
    assert v_res["ok"] is True
    assert v_res["label"] == "設定齒輪"
    assert v_res["norm_coord"] == [850, 120]


@pytest.mark.asyncio
async def test_mic_only_confirmation_and_voice_emergency_stop(tmp_path: Path) -> None:
    clock = FakeMonotonicClock(initial=10.0)
    guardrails = GuardrailEngine(
        audit_db_path=tmp_path / "audit.db",
        allowed_paths=[tmp_path],
        confirm_timeout_seconds=30.0,
        playback_wait_timeout_seconds=60.0,
        clock=clock,
    )
    router = TaskRouter(guardrails=guardrails)

    sent_emails: list[dict[str, Any]] = []
    router.register_tool(
        "send_email",
        lambda to, subject, body: sent_emails.append({"to": to, "subject": subject, "body": body}) or {"sent": True},
    )
    router.register_tool("run_shell_command", lambda command: {"ran": command})
    router.register_tool("emergency_stop_all", router.emergency_stop_all)
    router.register_tool("resume_after_emergency_stop", router.resume_after_emergency_stop)
    router.register_tool("get_current_time", lambda: {"now": "12:00"})

    async def slow_bg(goal: str, _on_progress=None) -> dict[str, str]:
        await asyncio.sleep(10)
        return {"goal": goal}

    router.register_tool("run_desktop_gui_task", slow_bg, run_in_background=True)

    # 1. Red-line action pauses for mic '確認' at t=10.0
    res = await router.execute(
        "send_email",
        {"to": "test@example.com", "subject": "週報", "body": "已完成"},
    )
    assert res["status"] == "awaiting_mic_confirmation"
    approval_id = res["approval_id"]
    assert sent_emails == []

    # 2. Premature '確認' at t=14.0 BEFORE warning prompt finishes playing is rejected
    clock.advance(4.0)
    early_tok = guardrails.minter.mint_from_mic_audio("確認")
    assert early_tok is not None
    early_res = await router.execute_confirmed_by_mic(early_tok, approval_id=approval_id)
    assert early_res["status"] == "denied"
    assert sent_emails == []

    # 3. Mark warning prompt finished at t=18.0; echo token & negative phrase are rejected
    clock.advance(4.0)
    assert guardrails.mark_prompt_spoken(approval_id) is True
    clock.advance(2.0)
    assert guardrails.minter.mint_from_mic_audio("確認", is_echo=True) is None
    assert guardrails.minter.mint_from_mic_audio("不要確認") is None

    # 4. Genuine mic '確認' within 30s (at t=23.0, 5s after playback ended) executes once
    clock.advance(3.0)
    valid_tok = guardrails.minter.mint_from_mic_audio("確認")
    assert valid_tok is not None
    right = await router.execute_confirmed_by_mic(valid_tok, approval_id=approval_id)
    assert right["status"] == "ok"
    assert len(sent_emails) == 1

    # 5. Replaying the same token fails (single-use)
    replay = await router.execute_confirmed_by_mic(valid_tok, approval_id=approval_id)
    assert replay["status"] == "denied"

    # 6. Catastrophic command stays BLOCKED
    blocked = await router.execute("run_shell_command", {"command": "format C:"})
    assert blocked["status"] == "blocked"
    assert blocked["risk_level"] == RiskLevel.BLOCKED.value

    # 7. Voice emergency stop cancels active background task AND lets subsequent new commands run directly (B2)!
    bg_started = await router.execute("run_desktop_gui_task", {"goal": "檢查報表狀態"})
    assert bg_started["status"] == "started_in_background"
    stop_res = await router.execute("emergency_stop_all", {})
    assert stop_res["result"]["status"] == "emergency_stopped"
    assert stop_res["result"]["cancelled_tasks"] == 1
    # Next new command executes directly without getting stuck in 'halted'!
    assert (await router.execute("get_current_time", {}))["status"] == "ok"


def test_jarvis_default_persona_and_charon_fallback(tmp_path: Path) -> None:
    cfg = JarvisConfig(data_dir=tmp_path, voice_name="NotARealVoice123")
    assert cfg.voice_name == "Charon"
    assert cfg.voice_fallback_used is True
    assert cfg.persona_style == "jarvis"
    assert cfg.user_title == "先生"

    prompt = build_jarvis_system_prompt(cfg, MemoryStore(cfg.memory_db_path))
    assert "先生" in prompt
    assert "賈維斯" in prompt
    assert "awaiting_mic_confirmation" in prompt
