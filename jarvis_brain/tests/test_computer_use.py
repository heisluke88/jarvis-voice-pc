"""Tests for Gemini Computer Use coordinate scaling, multi-step loop, and Archi 1.6 red-line gates."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from jarvis.brain.guardrails import GuardrailEngine
from jarvis.config import JarvisConfig
from jarvis.control.computer_use import ComputerUseAgent
from jarvis.control.desktop_driver import MockDesktopDriver, denormalize_coord


def test_denormalize_coord_bounds() -> None:
    assert denormalize_coord(0, 0, 1920, 1080) == (0, 0)
    assert denormalize_coord(500, 500, 1920, 1080) == (960, 540)
    assert denormalize_coord(999, 999, 1920, 1080) == (1918, 1079)
    assert denormalize_coord(1200, -10, 1920, 1080) == (1918, 0)


class _FakeModels:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls = 0

    def generate_content(self, **kwargs: Any) -> Any:
        resp = self._responses[self.calls]
        self.calls += 1
        return resp


def _make_response(parts: list[Any]) -> Any:
    return SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=parts))])


@pytest.mark.asyncio
async def test_computer_use_multi_step_success(tmp_path: Path) -> None:
    config = JarvisConfig(data_dir=tmp_path, gui_step_delay_seconds=0.01)
    driver = MockDesktopDriver(width=1920, height=1080)
    guardrails = GuardrailEngine(
        audit_db_path=tmp_path / "audit.db",
        active_window_provider=lambda: {"title": "Google - Google Chrome", "process_name": "chrome.exe", "hwnd": 1},
    )

    step1 = _make_response(
        [
            SimpleNamespace(
                function_call=SimpleNamespace(
                    name="click",
                    args={"x": 500, "y": 250, "intent": "點擊搜尋列"},
                ),
                text=None,
            )
        ]
    )
    step2 = _make_response(
        [
            SimpleNamespace(
                function_call=SimpleNamespace(
                    name="type_text",
                    args={"text": "Jarvis", "press_enter": True, "intent": "輸入 Jarvis"},
                ),
                text=None,
            )
        ]
    )
    step3 = _make_response([SimpleNamespace(function_call=None, text="已完成搜尋。")])

    fake_client = SimpleNamespace(models=_FakeModels([step1, step2, step3]))
    agent = ComputerUseAgent(config=config, driver=driver, guardrails=guardrails, genai_client=fake_client)

    progress_notes: list[str] = []
    result = await agent.run_task("打開搜尋列輸入 Jarvis", _on_progress=progress_notes.append)

    assert result["success"] is True
    assert result["steps_taken"] == 2
    assert driver.executed_actions[0][0] == "click"
    assert driver.executed_actions[1][0] == "type_text"
    assert any("點擊搜尋列" in note for note in progress_notes)


@pytest.mark.asyncio
async def test_computer_use_enforces_red_lines_on_every_step(tmp_path: Path) -> None:
    config = JarvisConfig(data_dir=tmp_path, gui_step_delay_seconds=0.01)
    driver = MockDesktopDriver()
    guardrails = GuardrailEngine(audit_db_path=tmp_path / "audit.db")

    # Innocent-sounding initial goal, but step 1 attempts to click a payment button (or LDPlayer)
    risky_step = _make_response(
        [
            SimpleNamespace(
                function_call=SimpleNamespace(
                    name="click",
                    args={
                        "x": 700,
                        "y": 800,
                        "intent": "點擊立即付款按鈕",
                    },
                ),
                text=None,
            )
        ]
    )
    fake_client = SimpleNamespace(models=_FakeModels([risky_step]))
    agent = ComputerUseAgent(config=config, driver=driver, guardrails=guardrails, genai_client=fake_client)

    result = await agent.run_task("幫我檢查網頁畫面")
    assert result["success"] is False
    assert result["aborted"] is True
    assert driver.executed_actions == []
    assert guardrails.has_pending_approval() is True

    # LDPlayer attempt inside GUI step must be HARD BLOCKED with 0 actions
    ld_step = _make_response(
        [
            SimpleNamespace(
                function_call=SimpleNamespace(
                    name="click",
                    args={"x": 200, "y": 200, "intent": "點擊雷電模擬器視窗"},
                ),
                text=None,
            )
        ]
    )
    agent_ld = ComputerUseAgent(
        config=config,
        driver=driver,
        guardrails=guardrails,
        genai_client=SimpleNamespace(models=_FakeModels([ld_step])),
    )
    res_ld = await agent_ld.run_task("看一下左邊視窗")
    assert res_ld["success"] is False
    assert res_ld["aborted"] is True
    assert driver.executed_actions == []
