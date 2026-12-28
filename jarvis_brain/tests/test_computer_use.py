"""Tests for Gemini Computer Use coordinate scaling, multi-step loop, and safety gates."""

import asyncio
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
    guardrails = GuardrailEngine(audit_db_path=tmp_path / "audit.db")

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
async def test_computer_use_honors_safety_decision_denial(tmp_path: Path) -> None:
    config = JarvisConfig(data_dir=tmp_path, gui_step_delay_seconds=0.01)
    driver = MockDesktopDriver()

    async def deny_all(*args: Any) -> bool:
        return False

    guardrails = GuardrailEngine(audit_db_path=tmp_path / "audit.db", screen_confirm_cb=deny_all)

    risky_step = _make_response(
        [
            SimpleNamespace(
                function_call=SimpleNamespace(
                    name="click",
                    args={
                        "x": 700,
                        "y": 800,
                        "intent": "點擊確認付款按鈕",
                        "safety_decision": {
                            "decision": "require_confirmation",
                            "explanation": "付款操作需要使用者確認",
                        },
                    },
                ),
                text=None,
            )
        ]
    )
    fake_client = SimpleNamespace(models=_FakeModels([risky_step]))
    agent = ComputerUseAgent(config=config, driver=driver, guardrails=guardrails, genai_client=fake_client)

    result = await agent.run_task("完成結帳")
    assert result["success"] is False
    assert result["aborted"] is True
    assert driver.executed_actions == []
