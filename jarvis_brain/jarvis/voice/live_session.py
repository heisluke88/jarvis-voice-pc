"""Gemini Live API bidirectional voice session orchestrator for J.A.R.V.I.S.

Architecture mirrors Antigravity Voice Mode:
- Real-time bidirectional native audio (16kHz PCM in / 24kHz PCM out) via `gemini-live-1`
- Instant barge-in interruption (flushes speaker queue immediately when user speaks)
- Non-blocking asynchronous tool execution routed through GuardrailEngine & TaskRouter
- Automatic background task completion announcement back into the live voice call
- Idle auto-sleep timer so wake-word standby saves API credits when you're not talking
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Callable

from jarvis.brain.memory import MemoryStore
from jarvis.brain.persona import build_jarvis_system_prompt
from jarvis.brain.router import BackgroundTask, TaskRouter
from jarvis.config import JarvisConfig
from jarvis.services.registry import build_jarvis_tool_declarations


class JarvisLiveSession:
    """Manages one active Gemini Live voice session connected to Jarvis's tools."""

    def __init__(
        self,
        config: JarvisConfig,
        memory: MemoryStore,
        router: TaskRouter,
        audio_io: Any,
        genai_client: Any | None = None,
        on_transcript: Callable[[str, str], None] | None = None,
    ) -> None:
        self.config = config
        self.memory = memory
        self.router = router
        self.audio_io = audio_io
        self._client = genai_client
        self._on_transcript = on_transcript or self._default_print_transcript
        self._last_activity_ts = time.monotonic()
        self._active_session: Any | None = None

    def _default_print_transcript(self, speaker: str, text: str) -> None:
        label = "你" if speaker == "user" else self.config.assistant_name
        print(f"[{label}] {text}", flush=True)

    def _get_client(self) -> Any:
        if self._client is None:
            from google import genai  # type: ignore

            self._client = genai.Client(
                api_key=self.config.gemini_api_key,
                http_options={
                    "api_version": "v1beta",
                    "base_url": "https://generativelanguage.googleapis.com",
                },
            )
        return self._client

    def build_live_config(self) -> dict[str, Any]:
        """Build the Gemini Live `BidiGenerateContent` setup configuration."""
        return {
            "http_options": {
                "api_version": "v1beta",
                "base_url": "https://generativelanguage.googleapis.com",
            },
            "response_modalities": ["AUDIO"],
            "system_instruction": build_jarvis_system_prompt(self.config, self.memory),
            "tools": build_jarvis_tool_declarations(),
            "speech_config": {
                "voice_config": {
                    "prebuilt_voice_config": {"voice_name": self.config.voice_name}
                }
            },
            "input_audio_transcription": {},
            "output_audio_transcription": {},
            "realtime_input_config": {
                "automatic_activity_detection": {
                    "disabled": False,
                    "prefix_padding_ms": 40,
                    "silence_duration_ms": 700,
                }
            },
        }

    async def notify_progress(self, message: str) -> None:
        """Send an optional periodic background task status update into the live session."""
        if self._active_session is not None:
            try:
                await self._active_session.send_realtime_input(
                    text=f"[系統進度回報，請簡短一句口頭告知使用者] {message}"
                )
            except Exception:
                pass

    async def run(
        self,
        stop_event: asyncio.Event | None = None,
        initial_greeting: str | None = None,
    ) -> None:
        """Connect to Gemini Live and run concurrent mic-uplink + downlink + idle monitor."""
        client = self._get_client()
        live_config = self.build_live_config()
        stop_ev = stop_event or asyncio.Event()
        self._last_activity_ts = time.monotonic()

        async with client.aio.live.connect(model=self.config.live_model, config=live_config) as session:
            self._active_session = session
            print(
                f"\n[已連線] 「{self.config.assistant_name}」語音已上線，現在可以直接對麥克風說話！",
                flush=True,
            )
            try:
                if initial_greeting:
                    await session.send_realtime_input(text=initial_greeting)

                uplink = asyncio.create_task(self._mic_uplink_loop(session, stop_ev))
                downlink = asyncio.create_task(self._downlink_loop(session, stop_ev))
                idle_watch = asyncio.create_task(self._idle_watch_loop(stop_ev))

                done, pending = await asyncio.wait(
                    {uplink, downlink, idle_watch},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                for task in done:
                    exc = task.exception()
                    if exc and not isinstance(exc, asyncio.CancelledError):
                        raise exc
            finally:
                self._active_session = None
                self.audio_io.clear_playback()

    async def _mic_uplink_loop(self, session: Any, stop_event: asyncio.Event) -> None:
        from google.genai import types  # type: ignore

        while not stop_event.is_set():
            try:
                chunk = await asyncio.wait_for(self.audio_io.mic_queue.get(), timeout=0.2)
            except asyncio.TimeoutError:
                continue
            await session.send_realtime_input(
                audio=types.Blob(
                    data=chunk,
                    mime_type=f"audio/pcm;rate={self.config.input_sample_rate}",
                )
            )

    async def _downlink_loop(self, session: Any, stop_event: asyncio.Event) -> None:
        # google-genai's session.receive() yields one turn and returns on turn_complete,
        # so we must loop to stay connected across unlimited voice turns.
        while not stop_event.is_set():
            received_any = False
            async for message in session.receive():
                received_any = True
                if stop_event.is_set():
                    return
                await self.handle_server_message(session, message)
            if not received_any:
                break

    async def _idle_watch_loop(self, stop_event: asyncio.Event) -> None:
        timeout = self.config.idle_sleep_seconds
        if timeout <= 0 or not self.config.wake_word_enabled:
            # Stay connected indefinitely until stopped.
            await stop_event.wait()
            return

        while not stop_event.is_set():
            await asyncio.sleep(1.0)
            running_jobs = self.router.list_tasks(only_running=True)
            if running_jobs:
                self._last_activity_ts = time.monotonic()
                continue
            if time.monotonic() - self._last_activity_ts >= timeout:
                print(f"\n[J.A.R.V.I.S.] 已閒置 {timeout} 秒，切回本地喚醒詞待命模式（省費中）。", flush=True)
                return

    async def handle_server_message(self, session: Any, message: Any) -> None:
        """Process one incoming Gemini Live server message (audio, transcripts, interrupts, tool calls)."""
        server_content = getattr(message, "server_content", None)
        if server_content is not None:
            if getattr(server_content, "interrupted", False):
                self.audio_io.clear_playback()
                self._last_activity_ts = time.monotonic()

            in_tx = getattr(server_content, "input_transcription", None)
            if in_tx and getattr(in_tx, "text", None):
                self._last_activity_ts = time.monotonic()
                self._on_transcript("user", in_tx.text)
                self.memory.log_turn("user", in_tx.text)

            out_tx = getattr(server_content, "output_transcription", None)
            if out_tx and getattr(out_tx, "text", None):
                self._last_activity_ts = time.monotonic()
                self._on_transcript("assistant", out_tx.text)
                self.memory.log_turn("assistant", out_tx.text)

            model_turn = getattr(server_content, "model_turn", None)
            if model_turn and getattr(model_turn, "parts", None):
                for part in model_turn.parts:
                    inline_data = getattr(part, "inline_data", None)
                    if inline_data and getattr(inline_data, "data", None):
                        self._last_activity_ts = time.monotonic()
                        self.audio_io.enqueue_audio(inline_data.data)

        tool_call = getattr(message, "tool_call", None)
        if tool_call and getattr(tool_call, "function_calls", None):
            self._last_activity_ts = time.monotonic()
            asyncio.create_task(self._dispatch_tool_calls(session, list(tool_call.function_calls)))

    async def _dispatch_tool_calls(self, session: Any, function_calls: list[Any]) -> None:
        from google.genai import types  # type: ignore

        responses = []
        for fc in function_calls:
            fc_name = fc.name
            fc_id = getattr(fc, "id", None)
            fc_args = dict(getattr(fc, "args", None) or {})

            async def _on_bg_done(bg: BackgroundTask) -> None:
                if self._active_session is None:
                    return
                payload = json.dumps(
                    {
                        "task_id": bg.task_id,
                        "tool": bg.tool_name,
                        "status": bg.status.value,
                        "result": bg.result,
                        "error": bg.error,
                    },
                    ensure_ascii=False,
                    default=str,
                )
                try:
                    await self._active_session.send_realtime_input(
                        text=f"[背景任務完成通知，請用 1-2 句精簡口頭向使用者報告結果] {payload}"
                    )
                except Exception:
                    pass

            result = await self.router.execute(
                fc_name,
                fc_args,
                on_background_complete=_on_bg_done,
            )
            responses.append(
                types.FunctionResponse(
                    name=fc_name,
                    id=fc_id,
                    response=result,
                )
            )

        if responses:
            await session.send_tool_response(function_responses=responses)
