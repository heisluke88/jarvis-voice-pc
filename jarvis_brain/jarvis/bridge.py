"""Modular JS Jarvis Bridge (`--mode bridge`) using stdio JSON Lines (Section 六 & Claude回覆 問題 1).

Guarantees:
1. `stdout` emits ONLY UTF-8 JSON Lines (`{"v": 1, "type": ..., "seq": ..., "ts": ...}`), flushed per line;
   all logs, prints, warnings, and tracebacks are redirected strictly to `stderr`.
2. Outbound `audio_chunk` carries `turn_id`; when interrupted or `shut_up` arrives, queued audio chunks from
   stale turns are purged immediately, and `interrupted` jumps to the front of the outbound priority queue.
3. Inbound `mic_audio` and `speaker_audio` (including JS Jarvis Helmet FX output) carry `sample_rate` and `ts`
   for timestamp-offset + cross-correlation AEC alignment.
4. Zero local mic, zero local speaker, zero HUD/GUI windows, and local wake-word disabled (`不可以兩邊都在聽`).
5. Self-terminates cleanly as soon as parent process closes (`stdin` EOF or parent PID exit).
"""

from __future__ import annotations

import asyncio
import base64
from collections import deque
import json
import os
import sys
import time
from typing import IO, Any, Protocol

from jarvis.config import JarvisConfig
from jarvis.voice.audio_io import NullAudioIO
from jarvis.voice.live_session import JarvisLiveSession

BRIDGE_PROTOCOL_VERSION = 1

_HIGH_PRIORITY_TYPES = frozenset({"interrupted", "fallback_required", "error", "pong"})


class BridgeTransport(Protocol):
    """Swappable transport abstraction (StdioJsonLinesTransport by default; WebSocket/Pipe pluggable later)."""

    async def read_message(self) -> dict[str, Any] | None: ...

    def write_line_sync(self, raw_json_line: str) -> None: ...

    def close(self) -> None: ...


class StdioJsonLinesTransport:
    """Strict UTF-8 JSON-Lines stdio transport that redirects global `sys.stdout` to `sys.stderr`."""

    def __init__(
        self,
        stdin_stream: IO[bytes] | None = None,
        stdout_stream: IO[bytes] | None = None,
        redirect_global_stdout: bool = True,
    ) -> None:
        raw_out = stdout_stream if stdout_stream is not None else sys.__stdout__.buffer
        self._out: IO[bytes] = raw_out
        self._in: IO[bytes] = stdin_stream if stdin_stream is not None else sys.stdin.buffer
        self._closed = False
        if redirect_global_stdout:
            # Redirect Python's global sys.stdout to sys.stderr so stray print() calls never corrupt JSON stdout
            sys.stdout = sys.stderr

    async def read_message(self) -> dict[str, Any] | None:
        if self._closed:
            return None
        line_bytes = await asyncio.to_thread(self._in.readline)
        if not line_bytes:
            # EOF -> parent closed pipe
            return None
        text = line_bytes.decode("utf-8", errors="replace").strip()
        if not text:
            return {"type": "_noop"}
        return json.loads(text)

    def write_line_sync(self, raw_json_line: str) -> None:
        if self._closed:
            return
        data = (raw_json_line + "\n").encode("utf-8")
        self._out.write(data)
        self._out.flush()

    def close(self) -> None:
        self._closed = True


class InMemoryBridgeTransport:
    """Deterministic in-memory transport for unit, latency, priority-queue, and 8h soak tests."""

    def __init__(self) -> None:
        self.inbound: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.outbound_messages: list[dict[str, Any]] = []
        self.outbound_event = asyncio.Event()
        self._closed = False

    async def push_inbound(self, msg: dict[str, Any] | None) -> None:
        await self.inbound.put(msg)

    async def read_message(self) -> dict[str, Any] | None:
        if self._closed:
            return None
        return await self.inbound.get()

    def write_line_sync(self, raw_json_line: str) -> None:
        if self._closed:
            return
        parsed = json.loads(raw_json_line)
        self.outbound_messages.append(parsed)
        self.outbound_event.set()

    def close(self) -> None:
        self._closed = True
        try:
            self.inbound.put_nowait(None)
        except Exception:
            pass


def _is_parent_alive(initial_ppid: int) -> bool:
    """Detect orphaned child process on POSIX and Windows so bridge never lingers in background."""
    if initial_ppid <= 1:
        return True
    if sys.platform != "win32":
        return os.getppid() == initial_ppid
    try:
        import ctypes

        SYNCHRONIZE = 0x00100000
        WAIT_OBJECT_0 = 0x00000000
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(SYNCHRONIZE, False, initial_ppid)
        if not handle:
            return False
        try:
            res = kernel32.WaitForSingleObject(handle, 0)
            return res != WAIT_OBJECT_0
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return True


class ArchieBridge:
    """Coordinates bidirectional JSON Lines messaging between JS Jarvis and `JarvisLiveSession`."""

    def __init__(
        self,
        runtime: Any,
        transport: BridgeTransport | None = None,
        genai_client: Any | None = None,
        watch_parent_pid: bool = True,
    ) -> None:
        self.runtime = runtime
        self.config: JarvisConfig = runtime.config
        # Enforce Section 三.0 & 六 Line 70: no local wake word, no HUD, no local mic/speaker
        self.config.wake_word_enabled = False
        self.config.hud_enabled = False

        self.transport: BridgeTransport = transport or StdioJsonLinesTransport()
        self.watch_parent_pid = bool(watch_parent_pid)
        self._initial_ppid = os.getppid()

        self._seq: int = 0
        self._high_prio_queue: deque[dict[str, Any]] = deque()
        self._normal_queue: deque[dict[str, Any]] = deque()
        self._out_notify: asyncio.Event | None = None
        self._min_valid_audio_turn_id: int = 1

        self.audio_io = NullAudioIO(
            input_rate=self.config.input_sample_rate,
            output_rate=self.config.output_sample_rate,
            echo_suppression_enabled=self.config.echo_suppression_enabled,
            barge_in_rms_threshold=self.config.barge_in_rms_threshold,
            barge_in_confirm_ms=self.config.barge_in_confirm_ms,
        )
        self.session = JarvisLiveSession(
            config=self.config,
            memory=self.runtime.memory,
            router=self.runtime.router,
            audio_io=self.audio_io,
            billing=self.runtime.billing,
            genai_client=genai_client,
            on_transcript=lambda _s, _t: None,
            on_event=self._on_session_event,
            use_console_stdout=False,
        )
        # Start in paused-listening state until JS Jarvis sends `start_listening` (or `send_text`)
        self.session.set_listening(False)
        self.runtime.router._progress_notifier = self.session.notify_progress

        self._stop_event = asyncio.Event()
        self._session_task: asyncio.Task[None] | None = None
        self._session_stop_event = asyncio.Event()

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def enqueue_outbound(self, event_type: str, payload: dict[str, Any] | None = None, *, high_priority: bool = False) -> dict[str, Any]:
        """Build a v1 JSON envelope and push to high-priority or normal lane."""
        body = dict(payload or {})
        if event_type == "audio_chunk" and "pcm_bytes" in body:
            raw_bytes = body.pop("pcm_bytes")
            body["pcm_b64"] = base64.b64encode(raw_bytes).decode("ascii")
            body.setdefault("channels", self.config.audio_channels)

        if event_type == "interrupted":
            tid = int(body.get("turn_id", self.audio_io.current_turn_id))
            self._min_valid_audio_turn_id = max(self._min_valid_audio_turn_id, tid)
            # Immediately purge any queued audio packets from older turns so interrupted jumps ahead!
            self._normal_queue = deque(
                m
                for m in self._normal_queue
                if not (m.get("type") == "audio_chunk" and int(m.get("turn_id", 0)) < self._min_valid_audio_turn_id)
            )
            high_priority = True

        if event_type == "audio_chunk":
            tid = int(body.get("turn_id", 0))
            if tid < self._min_valid_audio_turn_id:
                return {}

        envelope: dict[str, Any] = {
            "v": BRIDGE_PROTOCOL_VERSION,
            "type": event_type,
            "seq": self._next_seq(),
            "ts": round(time.time(), 6),
            **body,
        }

        if high_priority or event_type in _HIGH_PRIORITY_TYPES:
            self._high_prio_queue.append(envelope)
        else:
            self._normal_queue.append(envelope)

        if self._out_notify is not None:
            self._out_notify.set()
        return envelope

    def _on_session_event(self, event_type: str, payload: dict[str, Any]) -> None:
        self.enqueue_outbound(event_type, payload, high_priority=(event_type in _HIGH_PRIORITY_TYPES))

    async def _ensure_live_session_started(self) -> None:
        if self._session_task is not None and not self._session_task.done():
            return
        if not self.config.gemini_api_key or self.config.gemini_api_key == "your_gemini_api_key_here":
            self.enqueue_outbound(
                "fallback_required",
                {
                    "reason_code": "invalid_api_key",
                    "message": "尚未設定有效的 Gemini 金鑰，請檢查設定檔或先改用備用大腦。",
                },
                high_priority=True,
            )
            return
        self._session_stop_event = asyncio.Event()
        self._session_task = asyncio.create_task(
            self.session.run(stop_event=self._session_stop_event, initial_greeting=None)
        )

    async def handle_inbound_command(self, msg: dict[str, Any]) -> None:
        """Process one inbound JSON command from JS Jarvis."""
        cmd_type = str(msg.get("type", "")).strip()
        if not cmd_type or cmd_type == "_noop":
            return

        if cmd_type == "ping":
            self.enqueue_outbound("pong", {"echo_seq": msg.get("seq")}, high_priority=True)
            return

        if cmd_type == "shutdown":
            self._stop_event.set()
            return

        if cmd_type == "shut_up":
            self.session.shut_up()
            return

        if cmd_type == "start_listening":
            self.session.set_listening(True)
            if msg.get("connect", True):
                await self._ensure_live_session_started()
            self.enqueue_outbound("listening_state", {"listening": True})
            return

        if cmd_type == "stop_listening":
            self.session.set_listening(False)
            self.enqueue_outbound("listening_state", {"listening": False})
            return

        if cmd_type == "set_mute":
            muted = bool(msg.get("muted", True))
            self.session.set_output_muted(muted)
            if muted:
                # Purge any unsent audio chunks in normal queue immediately
                self._normal_queue = deque(m for m in self._normal_queue if m.get("type") != "audio_chunk")
            self.enqueue_outbound("mute_state", {"muted": muted})
            return

        if cmd_type == "set_voice_config":
            applied = self.session.update_voice_config(
                voice_name=msg.get("voice_name"),
                live_model=msg.get("live_model"),
                persona_tone=msg.get("persona_tone"),
                user_title=msg.get("user_title"),
            )
            self.enqueue_outbound("voice_config_updated", applied)
            return

        if cmd_type == "speaker_audio":
            b64 = msg.get("pcm_b64", "")
            if b64:
                pcm_bytes = base64.b64decode(b64)
                sr = int(msg.get("sample_rate", self.config.output_sample_rate))
                ch = int(msg.get("channels", 1))
                ts = float(msg["ts"]) if "ts" in msg and msg["ts"] is not None else time.time()
                self.audio_io.notify_external_speaker_audio(pcm_bytes, sample_rate=sr, channels=ch, ts=ts)
            return

        if cmd_type == "mic_audio":
            b64 = msg.get("pcm_b64", "")
            if b64:
                pcm_bytes = base64.b64decode(b64)
                sr = int(msg.get("sample_rate", self.config.input_sample_rate))
                ts = float(msg["ts"]) if "ts" in msg and msg["ts"] is not None else time.time()
                await self.session.ingest_mic_pcm(pcm_bytes, sample_rate=sr, ts=ts)
            return

        if cmd_type == "send_text":
            text = str(msg.get("text", ""))
            if msg.get("auto_connect", True) and (self._session_task is None or self._session_task.done()):
                if self.config.gemini_api_key and self.config.gemini_api_key != "your_gemini_api_key_here":
                    await self._ensure_live_session_started()
                    await asyncio.sleep(0.05)
            await self.session.send_text(text)
            return

        if cmd_type == "send_context":
            ctx = str(msg.get("context", ""))
            await self.session.send_context(ctx)
            self.enqueue_outbound("context_updated", {"ok": True})
            return

        if cmd_type == "sync_monthly_spend":
            if "external_usd" in msg and msg["external_usd"] is not None:
                self.runtime.billing.set_external_monthly_spend(float(msg["external_usd"]))
            if "monthly_limit_usd" in msg and msg["monthly_limit_usd"] is not None:
                self.runtime.billing.monthly_limit_usd = max(0.01, float(msg["monthly_limit_usd"]))
            spent = self.runtime.billing.get_monthly_spent_usd()
            limit = self.runtime.billing.monthly_limit_usd
            self.enqueue_outbound(
                "usage_report",
                {
                    "month": self.runtime.billing.current_month_key(),
                    "turn_usd": 0.0,
                    "monthly_spent_usd": round(spent, 4),
                    "monthly_limit_usd": round(limit, 2),
                    "budget_percent": round((spent / limit) * 100.0, 2),
                    "limit_reached": spent >= limit,
                },
            )
            if spent >= limit:
                self.enqueue_outbound(
                    "fallback_required",
                    {
                        "reason_code": "budget_exceeded",
                        "message": f"合併計算後本月語音費用已達上限（{spent:.2f}／{limit:.2f} 美元），請改用備用大腦。",
                    },
                    high_priority=True,
                )
            return

        if cmd_type == "prompt_playback_done":
            apr_id = msg.get("approval_id")
            self.runtime.guardrails.mark_prompt_spoken(str(apr_id) if apr_id else None)
            return

        self.enqueue_outbound(
            "error",
            {"message": f"未知的接口指令類型：{cmd_type}"},
            high_priority=True,
        )

    async def _outbound_writer_loop(self) -> None:
        assert self._out_notify is not None
        while not self._stop_event.is_set() or self._high_prio_queue or self._normal_queue:
            while self._high_prio_queue or self._normal_queue:
                if self._high_prio_queue:
                    env = self._high_prio_queue.popleft()
                else:
                    env = self._normal_queue.popleft()
                    if (
                        env.get("type") == "audio_chunk"
                        and int(env.get("turn_id", 0)) < self._min_valid_audio_turn_id
                    ):
                        continue
                raw = json.dumps(env, ensure_ascii=False, separators=(",", ":"))
                self.transport.write_line_sync(raw)

            if self._stop_event.is_set():
                break
            self._out_notify.clear()
            if self._high_prio_queue or self._normal_queue:
                continue
            try:
                await asyncio.wait_for(self._out_notify.wait(), timeout=0.25)
            except asyncio.TimeoutError:
                continue

    async def _inbound_reader_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                msg = await self.transport.read_message()
            except json.JSONDecodeError as exc:
                print(f"[ArchieBridge] Invalid JSON on stdin: {exc}", file=sys.stderr, flush=True)
                self.enqueue_outbound("error", {"message": f"JSON 格式錯誤：{exc}"}, high_priority=True)
                continue
            except Exception as exc:
                print(f"[ArchieBridge] stdin read error: {exc}", file=sys.stderr, flush=True)
                self._stop_event.set()
                return

            if msg is None:
                # stdin EOF -> parent closed connection; exit cleanly!
                self._stop_event.set()
                return

            try:
                await self.handle_inbound_command(msg)
            except Exception as exc:
                print(f"[ArchieBridge] Command handler error: {exc}", file=sys.stderr, flush=True)
                self.enqueue_outbound("error", {"message": f"處理指令失敗：{exc}"}, high_priority=True)

    async def _parent_watchdog_loop(self) -> None:
        if not self.watch_parent_pid:
            await self._stop_event.wait()
            return
        while not self._stop_event.is_set():
            await asyncio.sleep(0.5)
            if not _is_parent_alive(self._initial_ppid):
                print("[ArchieBridge] Parent process exited; terminating cleanly.", file=sys.stderr, flush=True)
                self._stop_event.set()
                return

    async def run(self) -> None:
        """Run the full stdio JSON Lines bridge until `shutdown`, `stdin` EOF, or parent exit."""
        self._out_notify = asyncio.Event()
        self.enqueue_outbound(
            "ready",
            {
                "voice_name": self.config.voice_name,
                "voice_fallback_to_charon": self.config.voice_fallback_used,
                "live_model": self.config.live_model,
                "user_title": self.config.user_title,
                "monthly_limit_usd": self.runtime.billing.monthly_limit_usd,
                "monthly_spent_usd": round(self.runtime.billing.get_monthly_spent_usd(), 4),
            },
        )

        writer = asyncio.create_task(self._outbound_writer_loop())
        reader = asyncio.create_task(self._inbound_reader_loop())
        watchdog = asyncio.create_task(self._parent_watchdog_loop())

        try:
            await self._stop_event.wait()
        finally:
            self._session_stop_event.set()
            if self._session_task is not None and not self._session_task.done():
                self._session_task.cancel()
                await asyncio.gather(self._session_task, return_exceptions=True)
            self.runtime.router.cancel_all()
            reader.cancel()
            watchdog.cancel()
            if self._out_notify is not None:
                self._out_notify.set()
            await asyncio.gather(writer, return_exceptions=True)
            await asyncio.gather(reader, watchdog, return_exceptions=True)
            self.transport.close()
