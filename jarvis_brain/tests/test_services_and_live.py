"""Tests for Windows system controller, calendar/mail, media, smart home, and Gemini Live session."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from jarvis.brain.guardrails import GuardrailEngine
from jarvis.brain.memory import MemoryStore
from jarvis.brain.router import TaskRouter
from jarvis.config import JarvisConfig
from jarvis.control.computer_use import ComputerUseAgent
from jarvis.control.desktop_driver import MockDesktopDriver
from jarvis.control.hands_free import HandsFreeInputController
from jarvis.control.screen_grid import HandsFreeOverlay, ScreenGridMapper
from jarvis.control.windows_sys import WindowsSystemController
from jarvis.services.calendar_mail import CalendarMailService
from jarvis.services.media import MediaController
from jarvis.services.registry import build_jarvis_tool_declarations, register_all_tools
from jarvis.services.smart_home import SmartHomeService
from jarvis.voice.audio_io import NullAudioIO
from jarvis.voice.live_session import JarvisLiveSession


def test_organize_folder_and_media_and_calendar(tmp_path: Path) -> None:
    messy = tmp_path / "downloads"
    messy.mkdir()
    (messy / "photo.png").write_bytes(b"img")
    (messy / "report.pdf").write_bytes(b"pdf")
    (messy / "script.py").write_text("print(1)", encoding="utf-8")

    memory = MemoryStore(tmp_path / "mem.db")
    sys_ctrl = WindowsSystemController(memory=memory, dry_run=False)
    res = sys_ctrl.organize_folder(str(messy))
    assert res["moved_count"] == 3
    assert (messy / "圖片" / "photo.png").exists()
    assert (messy / "文件" / "report.pdf").exists()
    assert (messy / "程式碼" / "script.py").exists()

    media = MediaController(dry_run=True)
    assert media.media_control("play_pause")["ok"] is True
    assert media.media_control("invalid_cmd")["ok"] is False

    cal = CalendarMailService(db_path=tmp_path / "cal.db")
    created = cal.create_event("跟團隊開會", "2026-12-29 15:00", "討論賈維斯架構")
    assert created["ok"] is True
    listed = cal.list_events()
    assert listed["count"] == 1
    assert listed["events"][0]["title"] == "跟團隊開會"


@pytest.mark.asyncio
async def test_smart_home_home_assistant_mock() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/states/light.desk":
            return httpx.Response(200, json={"entity_id": "light.desk", "state": "on", "attributes": {}})
        if request.url.path == "/api/services/light/turn_off":
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    sh = SmartHomeService(base_url="http://ha.local:8123", token="secret-test", transport=transport)

    state = await sh.get_state("light.desk")
    assert state["state"] == "on"

    off = await sh.call_service("light", "turn_off", "light.desk")
    assert off["ok"] is True


@pytest.mark.asyncio
async def test_live_session_barge_in_and_tool_dispatch(tmp_path: Path) -> None:
    config = JarvisConfig(data_dir=tmp_path, allowed_paths=[tmp_path])
    memory = MemoryStore(config.memory_db_path)
    guardrails = GuardrailEngine(audit_db_path=config.audit_db_path, allowed_paths=[tmp_path])
    router = TaskRouter(guardrails=guardrails)
    driver = MockDesktopDriver()
    win_sys = WindowsSystemController(memory=memory, dry_run=True)
    hf = HandsFreeInputController(
        config=config,
        driver=driver,
        overlay=HandsFreeOverlay(ScreenGridMapper(), enabled=False),
    )
    cu = ComputerUseAgent(config=config, driver=driver, guardrails=guardrails)
    register_all_tools(
        router,
        memory=memory,
        windows_sys=win_sys,
        hands_free=hf,
        computer_use=cu,
        media=MediaController(dry_run=True),
        calendar_mail=CalendarMailService(db_path=tmp_path / "cal.db"),
        smart_home=SmartHomeService(),
    )

    # Verify every declared Gemini Live tool is registered in TaskRouter.
    declarations = build_jarvis_tool_declarations()[0]["function_declarations"]
    for decl in declarations:
        assert router.has_tool(decl["name"]), f"Missing handler for {decl['name']}"
        assert decl["behavior"] == "NON_BLOCKING"

    audio = NullAudioIO()
    transcripts: list[tuple[str, str]] = []
    live = JarvisLiveSession(
        config=config,
        memory=memory,
        router=router,
        audio_io=audio,
        on_transcript=lambda spk, txt: transcripts.append((spk, txt)),
    )

    sent_tool_responses: list[Any] = []

    class _FakeLiveSession:
        async def send_tool_response(self, function_responses: Any) -> None:
            sent_tool_responses.extend(function_responses)

        async def send_realtime_input(self, **kwargs: Any) -> None:
            return None

    fake_session = _FakeLiveSession()

    # 1. Simulate incoming audio + barge-in interrupt + transcript
    msg_audio = SimpleNamespace(
        server_content=SimpleNamespace(
            interrupted=True,
            input_transcription=SimpleNamespace(text="賈維斯，記住我喜歡深色主題"),
            output_transcription=None,
            model_turn=SimpleNamespace(
                parts=[SimpleNamespace(inline_data=SimpleNamespace(data=b"\x01\x02\x03\x04"))]
            ),
        ),
        tool_call=None,
    )
    await live.handle_server_message(fake_session, msg_audio)
    assert audio.clear_count == 1
    assert audio.played_chunks == [b"\x01\x02\x03\x04"]
    assert transcripts == [("user", "賈維斯，記住我喜歡深色主題")]

    # 2. Simulate Gemini Live async tool_call -> remember_fact
    msg_tool = SimpleNamespace(
        server_content=None,
        tool_call=SimpleNamespace(
            function_calls=[
                SimpleNamespace(
                    name="remember_fact",
                    id="call-1",
                    args={"key": "theme", "content": "喜歡深色主題", "category": "preference"},
                )
            ]
        ),
    )
    await live.handle_server_message(fake_session, msg_tool)
    await asyncio.sleep(0.05)

    assert len(sent_tool_responses) == 1
    assert sent_tool_responses[0].name == "remember_fact"
    assert memory.recall("深色主題")[0].key == "theme"
