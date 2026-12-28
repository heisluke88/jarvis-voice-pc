"""Tests for 100% hands-free voice keyboard/mouse, A1-F6 screen grid, visual click, and voice passphrase."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from jarvis.brain.guardrails import GuardrailEngine, RiskLevel
from jarvis.brain.router import TaskRouter
from jarvis.config import JarvisConfig
from jarvis.control.desktop_driver import MockDesktopDriver
from jarvis.control.hands_free import HandsFreeInputController
from jarvis.control.screen_grid import HandsFreeOverlay, ScreenGridMapper


def test_screen_grid_mapping_and_zoom() -> None:
    mapper = ScreenGridMapper(screen_width=1920, screen_height=1080, rows=6, cols=6)
    cx, cy = mapper.cell_center("A1")
    assert 0 <= cx < 320 and 0 <= cy < 180

    f6_x, f6_y = mapper.cell_center("F6")
    assert 1600 <= f6_x < 1920 and 900 <= f6_y < 1080

    # Zoom into C4 and verify zoomed cell center stays inside original C4 bounds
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
    )

    # Voice typing (Traditional Chinese + Enter)
    t_res = hf.voice_type_text("明天下午三點開會", press_enter=True)
    assert t_res["ok"] is True

    # Named Chinese shortcut & raw combo
    s1 = hf.run_shortcut("複製")
    s2 = hf.run_shortcut("ctrl+shift+n")
    assert s1["ok"] is True and s2["ok"] is True

    # Voice scroll
    sc = hf.scroll_screen("往下", "一頁")
    assert sc["ok"] is True

    # Grid show -> zoom -> click -> drag
    assert hf.show_screen_grid()["ok"] is True
    assert hf.show_screen_grid(zoom_cell="C4")["zoomed_cell"] == "C4"
    c_res = hf.click_grid_cell("B3", button="雙擊")
    assert c_res["ok"] is True and c_res["cell"] == "B3"
    d_res = hf.drag_grid_cells("A1", "F6")
    assert d_res["ok"] is True and d_res["from_cell"] == "A1" and d_res["to_cell"] == "F6"

    # Single-shot visual click
    v_res = await hf.click_visual_target("右上角設定齒輪", button="click")
    assert v_res["ok"] is True
    assert v_res["label"] == "設定齒輪"
    assert v_res["norm_coord"] == [850, 120]


@pytest.mark.asyncio
async def test_hands_free_voice_passphrase_and_voice_emergency_stop(tmp_path: Path) -> None:
    guardrails = GuardrailEngine(
        audit_db_path=tmp_path / "audit.db",
        allowed_paths=[tmp_path],
        hands_free_mode=True,
        voice_confirm_passphrase="鋼鐵人授權",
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
    router.register_tool("approve_pending_action", router.approve_pending_action)
    router.register_tool("get_current_time", lambda: {"now": "12:00"})

    # 1. Level 2 sensitive action pauses for spoken passphrase instead of blocking on mouse popup
    res = await router.execute(
        "send_email",
        {"to": "boss@example.com", "subject": "週報", "body": "已完成"},
    )
    assert res["status"] == "awaiting_voice_passphrase"
    approval_id = res["approval_id"]
    assert sent_emails == []

    # 2. Wrong passphrase fails and does NOT execute
    wrong = await router.execute(
        "approve_pending_action",
        {"approval_id": approval_id, "passphrase": "亂猜的口令"},
    )
    assert wrong["result"]["status"] == "denied"
    assert sent_emails == []

    # 3. Correct spoken passphrase executes the exact pending action once
    right = await router.execute(
        "approve_pending_action",
        {"approval_id": approval_id, "passphrase": "鋼鐵人 授權！"},
    )
    assert right["result"]["status"] == "ok"
    assert len(sent_emails) == 1
    assert sent_emails[0]["to"] == "boss@example.com"

    # 4. Replaying the same approval_id fails (one-time token)
    replay = await router.execute(
        "approve_pending_action",
        {"approval_id": approval_id, "passphrase": "鋼鐵人授權"},
    )
    assert replay["result"]["status"] == "denied"

    # 5. Catastrophic command stays permanently BLOCKED even in hands-free mode
    blocked = await router.execute("run_shell_command", {"command": "format C:"})
    assert blocked["status"] == "blocked"
    assert blocked["risk_level"] == RiskLevel.BLOCKED.value

    # 6. Pure voice emergency stop & resume
    stop_res = await router.execute("emergency_stop_all", {})
    assert stop_res["result"]["status"] == "emergency_stopped"
    halted = await router.execute("get_current_time", {})
    assert halted["status"] == "halted"

    resume_res = await router.execute("resume_after_emergency_stop", {})
    assert resume_res["result"]["status"] == "resumed"
    ok_again = await router.execute("get_current_time", {})
    assert ok_again["status"] == "ok"


def test_neutral_archie_full_power_persona(tmp_path: Path) -> None:
    from jarvis.brain.memory import MemoryStore
    from jarvis.brain.persona import build_jarvis_system_prompt

    cfg = JarvisConfig(
        data_dir=tmp_path,
        assistant_name="阿奇",
        persona_style="neutral",
        hands_free_mode=True,
    )
    prompt = build_jarvis_system_prompt(cfg, MemoryStore(cfg.memory_db_path))
    assert "「阿奇」" in prompt
    assert "run_desktop_gui_task" in prompt
    assert "不演戲" in prompt

