"""Gemini Live API (`gemini-live-1`) bidirectional voice session orchestrator for Archi 1.6.

Key v1.6 capabilities:
- Seamless auto-reconnect before/on ~10-minute `GoAway` or transient WebSocket drop using
  `SessionResumptionConfig` + `ContextWindowCompressionConfig` + PII-redacted 7-day memory fallback,
  with ZERO re-greeting on reconnect.
- Plain-Chinese error classification (network down / quota exhausted / $35 monthly cap / invalid API key)
  emitting `fallback_required` immediately without infinite retries.
- Instant barge-in (`< 0.5s`): flushes audio queue and advances `turn_id` while letting running background
  tasks continue; `"停"` / `"全部停下來"` halts actions; `"繼續"` resumes interrupted speech from breakpoint.
- Strict microphone-only whole-utterance `"確認"` verification (rejects text input, speaker echo, AI self-reply,
  negative phrases like `"不要確認"` / `"確認一下是什麼"`, premature speech before prompt ends, and >30s expiry).
- Full turn usage accounting (`UsageLedger`) even when output is muted (`只出字不出聲`), plus topic notifications.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, Callable

from jarvis.brain.billing import UsageLedger
from jarvis.brain.guardrails import is_valid_confirm_utterance
from jarvis.brain.memory import MemoryStore
from jarvis.brain.persona import build_jarvis_system_prompt
from jarvis.brain.privacy import redact_for_google
from jarvis.brain.router import BackgroundTask, TaskRouter
from jarvis.config import DEFAULT_VOICE, JarvisConfig, normalize_voice_name
from jarvis.services.registry import build_jarvis_tool_declarations
from jarvis.voice.wake_word import MicConfirmSpotter

EventCallback = Callable[[str, dict[str, Any]], None]

_STOP_ALL_UTTERANCE_RE = re.compile(
    r"^(?:停|停下來|全部停|全部停下來|緊急停止|馬上停|動作全部停下來)[！!。，,\s]*$"
)
_CONTINUE_UTTERANCE_RE = re.compile(
    r"^(?:繼續|繼續講|接著講|往下講|把剛剛講完|繼續說)[！!。，,\s]*$"
)

_TOPIC_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("行程與會議", ("行程", "開會", "會議", "行事曆", "幾點", "提醒")),
    ("郵件與訊息", ("信", "郵件", "email", "gmail", "訊息", "line")),
    ("檔案與視窗管理", ("檔案", "資料夾", "視窗", "桌面", "整理", "關閉", "打開")),
    ("音樂與媒體", ("音樂", "歌", "youtube", "音量", "播放", "暫停")),
    ("智慧家庭", ("燈", "冷氣", "空調", "家電", "客廳", "臥室")),
    ("系統與電腦設定", ("系統", "cpu", "記憶體", "電腦", "網路", "狀態")),
]


def classify_live_error(exc: BaseException) -> tuple[str, str, bool]:
    """Classify a Gemini Live exception into `(reason_code, plain_chinese_message, is_retryable)`."""
    raw = f"{type(exc).__name__}: {exc}"
    low = raw.lower()

    if any(k in low for k in ("api_key_invalid", "api key not valid", "invalid api key", "401", "permission_denied", "403", "unauthenticated")):
        return (
            "invalid_api_key",
            "Google 語音金鑰無效或沒有權限，請檢查設定檔中的金鑰，目前已切換請改用備用大腦。",
            False,
        )
    if any(k in low for k in ("resource_exhausted", "429", "quota", "rate limit", "billing")):
        return (
            "quota_exceeded",
            "Google 語音額度已用完或達到速率上限，目前已停止連線並請改用備用大腦。",
            False,
        )
    if any(k in low for k in ("voice", "prebuilt_voice_config")) and any(k in low for k in ("invalid", "not found", "unsupported", "1007")):
        return (
            "invalid_voice",
            "指定的語音名稱不受支援，自動退回預設聲音 Charon。",
            True,
        )
    if any(
        k in low
        for k in (
            "gaierror",
            "name or service not known",
            "temporary failure in name resolution",
            "network is unreachable",
            "no route to host",
            "connection refused",
            "dns",
        )
    ):
        return (
            "network_error",
            "網路連線中斷，無法連上 Google 語音伺服器，目前已停止重試並請改用備用大腦。",
            False,
        )
    # WebSocket transient close / 1006 / 1011 / GoAway / deadline -> retryable reconnect
    return (
        "transient_disconnect",
        "Google 語音連線暫時中斷，正在自動接回。",
        True,
    )


def infer_conversation_topic(text: str) -> str | None:
    if not text or len(text.strip()) < 2:
        return None
    low = text.lower()
    for topic, kws in _TOPIC_KEYWORDS:
        if any(k in low for k in kws):
            return topic
    return "一般對話"


class JarvisLiveSession:
    """Manages a persistent, auto-reconnecting Gemini Live voice session connected to Jarvis's tools."""

    def __init__(
        self,
        config: JarvisConfig,
        memory: MemoryStore,
        router: TaskRouter,
        audio_io: Any,
        *,
        billing: UsageLedger | None = None,
        genai_client: Any | None = None,
        on_transcript: Callable[[str, str], None] | None = None,
        on_event: EventCallback | None = None,
        use_console_stdout: bool = True,
    ) -> None:
        self.config = config
        self.memory = memory
        self.router = router
        self.audio_io = audio_io
        self.billing = billing or UsageLedger(
            config.data_dir / "jarvis_usage.db",
            monthly_limit_usd=config.monthly_budget_usd,
        )
        self._client = genai_client
        self._use_console_stdout = bool(use_console_stdout)
        self._on_transcript = on_transcript or self._default_print_transcript
        self._on_event = on_event

        self._last_activity_ts = time.monotonic()
        self._active_session: Any | None = None
        self._resumption_handle: str | None = None
        self._background_context: str = ""
        self._listening_enabled: bool = True
        self._output_muted: bool = False
        self._current_topic: str = ""

        # Turn & interruption tracking
        self._user_turn_fragments: list[str] = []
        self._assistant_turn_fragments: list[str] = []
        self._speaking_turn_active: bool = False
        self._interrupted_assistant_text: str = ""
        self._awaiting_prompt_approval_id: str | None = None

        # Mic-only confirmation provenance tracking
        self._recent_mic_non_echo_frames: int = 0
        self._first_mic_voice_mono: float = 0.0
        self._last_mic_voice_mono: float = 0.0
        self._last_input_was_text: bool = False
        self._confirm_spotter: MicConfirmSpotter | None = None

        # Usage fallback counters per turn when server usage_metadata omits audio details
        self._turn_mic_audio_bytes: int = 0
        self._turn_out_audio_bytes: int = 0
        self._turn_text_in_chars: int = 0
        self._turn_text_out_chars: int = 0

        # Reconnect control
        self._force_reconnect_event = asyncio.Event()
        self.reconnect_count: int = 0

        # Hook local barge-in callback on audio_io if supported
        if hasattr(self.audio_io, "on_local_barge_in") and getattr(self.audio_io, "on_local_barge_in") is None:
            self.audio_io.on_local_barge_in = self._on_local_barge_in_detected

        # Hook router action observer to forward action & awaiting_confirmation events
        self.router.set_action_observer(self._on_router_action_event)

    def _log_info(self, msg: str) -> None:
        if self._use_console_stdout:
            print(msg, flush=True)

    def _emit(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        if self._on_event is not None:
            try:
                self._on_event(event_type, payload or {})
            except Exception:
                pass

    def _default_print_transcript(self, speaker: str, text: str) -> None:
        if not self._use_console_stdout:
            return
        label = "你" if speaker == "user" else self.config.assistant_name
        print(f"[{label}] {text}", flush=True)

    def _on_router_action_event(self, payload: dict[str, Any]) -> None:
        phase = payload.get("phase")
        if phase == "awaiting_confirmation":
            res = payload.get("result") or {}
            apr_id = res.get("approval_id")
            self._awaiting_prompt_approval_id = apr_id
            self._emit(
                "awaiting_confirmation",
                {
                    "approval_id": apr_id,
                    "tool": payload.get("tool"),
                    "args": payload.get("args"),
                    "reason": res.get("reason", ""),
                    "expires_in_seconds": res.get("expires_in_seconds", self.config.confirm_timeout_seconds),
                },
            )
        self._emit("action", payload)

    def _on_local_barge_in_detected(self) -> None:
        """Triggered <0.5s when BargeInDetector hears genuine user speech over speaker output."""
        if self._assistant_turn_fragments:
            self._interrupted_assistant_text = "".join(self._assistant_turn_fragments).strip()
        self._speaking_turn_active = False
        self.router.notify_speech_interrupted()
        tid = getattr(self.audio_io, "current_turn_id", 1)
        self._emit("interrupted", {"turn_id": tid, "reason": "user_barge_in"})

    def set_listening(self, enabled: bool) -> None:
        """Enable or pause microphone audio forwarding (`start_listening` / `stop_listening`)."""
        self._listening_enabled = bool(enabled)
        if hasattr(self.audio_io, "set_muted"):
            self.audio_io.set_muted(not self._listening_enabled)
        if self._listening_enabled:
            self._last_activity_ts = time.monotonic()

    def set_output_muted(self, muted: bool) -> None:
        """Toggle mute mode (`只出字不出聲`); usage is still recorded normally (Claude回覆 問題 5)."""
        self._output_muted = bool(muted)
        if hasattr(self.audio_io, "set_output_muted"):
            self.audio_io.set_output_muted(self._output_muted)

    def shut_up(self) -> None:
        """Immediately silence speech and flush queued audio (`馬上閉嘴`)."""
        if self._assistant_turn_fragments:
            self._interrupted_assistant_text = "".join(self._assistant_turn_fragments).strip()
        self._speaking_turn_active = False
        self.audio_io.clear_playback()
        tid = getattr(self.audio_io, "current_turn_id", 1)
        self._emit("interrupted", {"turn_id": tid, "reason": "shut_up"})

    def force_reconnect(self) -> None:
        """Trigger an immediate session disconnect + auto-reconnect cycle (used by reconnect tests & voice changes)."""
        self._force_reconnect_event.set()

    def update_voice_config(
        self,
        *,
        voice_name: str | None = None,
        live_model: str | None = None,
        persona_tone: str | None = None,
        user_title: str | None = None,
        reconnect_if_active: bool = True,
    ) -> dict[str, Any]:
        """Update voice/model/tone/title settings (auto-falling back to Charon if invalid)."""
        applied = self.config.update_voice_settings(
            voice_name=voice_name,
            live_model=live_model,
            persona_tone=persona_tone,
            user_title=user_title,
        )
        if reconnect_if_active and self._active_session is not None:
            # Voice changes in Gemini Live take effect on reconnect; preserve resumption/memory without re-greeting
            self.force_reconnect()
        return applied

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

    def build_live_config(self, *, use_resumption_handle: bool = True) -> dict[str, Any]:
        """Build the Gemini Live `BidiGenerateContent` setup configuration."""
        canonical_voice, fell_back = normalize_voice_name(self.config.voice_name)
        self.config.voice_name = canonical_voice
        self.config.voice_fallback_used = fell_back

        cfg: dict[str, Any] = {
            "http_options": {
                "api_version": "v1beta",
                "base_url": "https://generativelanguage.googleapis.com",
            },
            "response_modalities": ["AUDIO"],
            "system_instruction": build_jarvis_system_prompt(
                self.config,
                self.memory,
                extra_context=self._background_context,
            ),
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
                    "silence_duration_ms": 650,
                }
            },
        }

        if self.config.session_resumption_enabled:
            if use_resumption_handle and self._resumption_handle:
                cfg["session_resumption"] = {"handle": self._resumption_handle}
            else:
                cfg["session_resumption"] = {}

        if self.config.context_compression_enabled:
            cfg["context_window_compression"] = {
                "trigger_tokens": self.config.context_compression_trigger_tokens,
                "sliding_window": {
                    "target_tokens": self.config.context_compression_target_tokens,
                },
            }

        return cfg

    async def send_text(self, text: str) -> bool:
        """Send a user text message into the active session (NEVER counts as mic confirmation!)."""
        clean = (text or "").strip()
        if not clean:
            return False

        # Text input explicitly clears mic confirmation provenance so text '確認' is NEVER accepted!
        self._last_input_was_text = True
        self._recent_mic_non_echo_frames = 0

        if self.router.guardrails.has_pending_approval() and is_valid_confirm_utterance(clean):
            self._emit(
                "action",
                {
                    "phase": "blocked",
                    "tool": "text_confirmation_rejected",
                    "reason": "拒絕文字輸入之「確認」：紅線動作只接受麥克風真人語音確認。",
                },
            )
            return False

        # Instant voice/text brake check ("停" / "全部停下來")
        if _STOP_ALL_UTTERANCE_RE.match(clean):
            self.shut_up()
            res = self.router.emergency_stop_all()
            self._emit("action", {"phase": "completed", "tool": "emergency_stop_all", "result": res})
            return True

        safe_text = redact_for_google(clean, self.config.sensitive_names_path)
        self.memory.log_turn("user", clean)
        self._update_topic(clean)
        self._turn_text_in_chars += len(safe_text)
        self._last_activity_ts = time.monotonic()

        if self._active_session is None:
            return False

        self._emit("thinking", {"active": True})
        if _CONTINUE_UTTERANCE_RE.match(clean) and self._interrupted_assistant_text:
            snippet = redact_for_google(self._interrupted_assistant_text[-160:], self.config.sensitive_names_path)
            prompt = (
                f"使用者說：「{safe_text}」。你剛才講到一半被插話打斷，當時已講出的前半段為：「{snippet}」。"
                "請直接從斷掉的地方接著往下講完，不要重頭重複前半段。"
            )
            self._interrupted_assistant_text = ""
            await self._active_session.send_realtime_input(text=prompt)
        else:
            await self._active_session.send_realtime_input(text=safe_text)
        return True

    async def send_context(self, context_text: str) -> bool:
        """Inject PII-redacted background context without making Jarvis speak out loud unsolicited."""
        if not context_text or not context_text.strip():
            return False
        safe_ctx = redact_for_google(context_text.strip(), self.config.sensitive_names_path)
        self._background_context = safe_ctx
        if self._active_session is not None and hasattr(self._active_session, "send_client_content"):
            try:
                await self._active_session.send_client_content(
                    turns={"role": "user", "parts": [{"text": f"[背景參考資料更新，請記住但現在無須口頭回答]\n{safe_ctx}"}]},
                    turn_complete=False,
                )
            except Exception:
                pass
        return True

    async def ingest_mic_pcm(
        self,
        raw_pcm: bytes,
        *,
        sample_rate: int | None = None,
        ts: float | None = None,
    ) -> None:
        """Process raw microphone PCM through AEC + BargeIn + offline ConfirmSpotter, then queue for Gemini."""
        if not self._listening_enabled or not raw_pcm:
            return

        if hasattr(self.audio_io, "process_incoming_mic_pcm"):
            clean_16k, aec_res, _ = self.audio_io.process_incoming_mic_pcm(
                raw_pcm,
                sample_rate=sample_rate or self.config.input_sample_rate,
                ts=ts,
            )
        else:
            clean_16k = raw_pcm
            aec_res = None

        now_mono = time.monotonic()
        is_echo = bool(aec_res.is_echo_only) if aec_res is not None else False
        clean_rms = float(aec_res.clean_rms) if aec_res is not None else 350.0

        if not is_echo and clean_rms >= 220.0:
            self._last_input_was_text = False
            if self._recent_mic_non_echo_frames == 0:
                self._first_mic_voice_mono = now_mono
            self._recent_mic_non_echo_frames += 1
            self._last_mic_voice_mono = now_mono
            self._last_activity_ts = now_mono

        # Offline whole-utterance '確認' check when a pending red-line action is waiting
        if not is_echo and self.router.guardrails.has_pending_approval():
            if self._confirm_spotter is None:
                self._confirm_spotter = MicConfirmSpotter(sample_rate=self.config.input_sample_rate)
            confirmed_offline = await asyncio.to_thread(self._confirm_spotter.process_pcm_chunk, clean_16k)
            if confirmed_offline:
                await self._try_consume_mic_confirmation("確認", spoken_at_monotonic=now_mono)

        if self.audio_io.mic_queue.full():
            try:
                self.audio_io.mic_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        self.audio_io.mic_queue.put_nowait(clean_16k)

    async def _try_consume_mic_confirmation(self, transcript: str, *, spoken_at_monotonic: float) -> bool:
        """Mint an unforgeable mic-audio token and execute at most ONE pending red-line action."""
        token = self.router.guardrails.minter.mint_from_mic_audio(
            transcript,
            confidence=0.95,
            is_echo=False,
            spoken_at_monotonic=spoken_at_monotonic,
        )
        if token is None:
            return False

        # Consume mic frames immediately so one utterance cannot approve two items
        self._recent_mic_non_echo_frames = 0
        if self._confirm_spotter is not None:
            self._confirm_spotter.reset()

        res = await self.router.execute_confirmed_by_mic(
            token,
            on_background_complete=self._notify_bg_task_done,
        )
        if res.get("status") == "denied":
            return False

        if self._active_session is not None:
            summary_json = json.dumps(res, ensure_ascii=False, default=str)
            try:
                await self._active_session.send_realtime_input(
                    text=f"[系統通知：使用者已透過麥克風親口說「確認」，核准動作執行結果如下，請用 1 句話簡潔回報] {summary_json}"
                )
            except Exception:
                pass
        return True

    async def notify_progress(self, message: str) -> None:
        if self._active_session is not None:
            try:
                await self._active_session.send_realtime_input(
                    text=f"[系統進度回報，請簡短一句口頭告知使用者] {message}"
                )
            except Exception:
                pass

    async def _notify_bg_task_done(self, bg: BackgroundTask) -> None:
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
                text=f"[背景任務完成通知，請依真實結果用 1-2 句精簡口頭向使用者報告] {payload}"
            )
        except Exception:
            pass

    def _check_budget_before_connect(self) -> bool:
        """Return True if within monthly budget; emit `fallback_required` and return False if >= 100%."""
        if self.billing.is_budget_exceeded():
            spent = self.billing.get_monthly_spent_usd()
            limit = self.billing.monthly_limit_usd
            msg = f"本月語音費用已達上限（已使用 {spent:.2f} 美元／上限 {limit:.2f} 美元），已自動停止連線並請改用備用大腦。"
            self._log_info(f"\n[費用上限] {msg}")
            self._emit(
                "fallback_required",
                {
                    "reason_code": "budget_exceeded",
                    "message": msg,
                    "monthly_spent_usd": round(spent, 4),
                    "monthly_limit_usd": round(limit, 2),
                },
            )
            return False
        return True

    async def run(
        self,
        stop_event: asyncio.Event | None = None,
        initial_greeting: str | None = None,
        max_transient_retries: int = 3,
    ) -> None:
        """Connect to Gemini Live and maintain seamless session across ~10-min GoAway / transient drops."""
        if not self._check_budget_before_connect():
            return

        client = self._get_client()
        stop_ev = stop_event or asyncio.Event()
        self._last_activity_ts = time.monotonic()

        connect_index = 0
        consecutive_failures = 0
        use_handle = True

        while not stop_ev.is_set():
            if not self._check_budget_before_connect():
                return

            self._force_reconnect_event.clear()
            live_config = self.build_live_config(use_resumption_handle=use_handle)

            try:
                async with client.aio.live.connect(model=self.config.live_model, config=live_config) as session:
                    self._active_session = session
                    consecutive_failures = 0
                    use_handle = True

                    if connect_index == 0:
                        self._log_info(
                            f"\n[已連線] 「{self.config.assistant_name}」語音已上線（聲音：{self.config.voice_name}）。"
                        )
                        self._emit(
                            "connection_state",
                            {"state": "connected", "voice_name": self.config.voice_name, "reconnect_count": 0},
                        )
                        # Greeting ONLY on first connection, NEVER on auto-reconnect!
                        if initial_greeting:
                            await session.send_realtime_input(text=initial_greeting)
                    else:
                        self.reconnect_count += 1
                        self._emit(
                            "connection_state",
                            {
                                "state": "reconnected",
                                "voice_name": self.config.voice_name,
                                "reconnect_count": self.reconnect_count,
                                "resumed_with_handle": bool(self._resumption_handle),
                            },
                        )

                    connect_index += 1

                    uplink = asyncio.create_task(self._mic_uplink_loop(session, stop_ev))
                    downlink = asyncio.create_task(self._downlink_loop(session, stop_ev))
                    idle_watch = asyncio.create_task(self._idle_watch_loop(stop_ev))
                    reconnect_watch = asyncio.create_task(self._force_reconnect_event.wait())

                    done, pending = await asyncio.wait(
                        {uplink, downlink, idle_watch, reconnect_watch},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for task in pending:
                        task.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)

                    self._active_session = None

                    # 1. Explicit stop requested
                    if stop_ev.is_set():
                        self._flush_pending_transcripts()
                        self.audio_io.clear_playback()
                        self._emit("connection_state", {"state": "disconnected", "reason": "stopped"})
                        return

                    # 2. Idle sleep timer expired -> return cleanly to offline wake-word standby
                    if idle_watch in done and not idle_watch.cancelled() and idle_watch.exception() is None:
                        self._flush_pending_transcripts()
                        self.audio_io.clear_playback()
                        self._emit("connection_state", {"state": "disconnected", "reason": "idle_sleep"})
                        return

                    # 3. Forced reconnect (e.g. GoAway, voice change, or test-induced disconnect)
                    if reconnect_watch in done:
                        self._flush_pending_transcripts()
                        self._emit("connection_state", {"state": "reconnecting", "reason": "forced_or_go_away"})
                        continue

                    # 4. Check if uplink/downlink raised an exception or stream closed (~10-min server EOF)
                    for task in done:
                        if task is reconnect_watch:
                            continue
                        exc = task.exception()
                        if exc and not isinstance(exc, asyncio.CancelledError):
                            raise exc

                    # Server closed stream cleanly (~10-min limit) -> auto-reconnect immediately!
                    self._flush_pending_transcripts()
                    self._emit("connection_state", {"state": "reconnecting", "reason": "server_stream_eof"})
                    continue

            except Exception as exc:
                self._active_session = None
                self._flush_pending_transcripts()
                reason_code, plain_msg, retryable = classify_live_error(exc)

                if reason_code == "invalid_voice" and self.config.voice_name != DEFAULT_VOICE:
                    self.config.voice_name = DEFAULT_VOICE
                    self.config.voice_fallback_used = True
                    continue

                # If a stale resumption handle caused a 400/1007 error, drop handle once and fallback to 7-day memory
                if self._resumption_handle and use_handle and any(k in str(exc).lower() for k in ("handle", "resum", "1007", "invalid argument")):
                    self._resumption_handle = None
                    use_handle = False
                    continue

                if not retryable:
                    self._log_info(f"\n[連線錯誤] {plain_msg}")
                    self._emit("connection_state", {"state": "disconnected", "reason": reason_code})
                    self._emit(
                        "fallback_required",
                        {"reason_code": reason_code, "message": plain_msg},
                    )
                    return

                consecutive_failures += 1
                if consecutive_failures > max_transient_retries:
                    net_msg = "網路或 Google 語音連線連續中斷無法恢復，已停止重試並請改用備用大腦。"
                    self._log_info(f"\n[連線中斷] {net_msg}")
                    self._emit("connection_state", {"state": "disconnected", "reason": "network_error"})
                    self._emit(
                        "fallback_required",
                        {"reason_code": "network_error", "message": net_msg},
                    )
                    return

                self._emit(
                    "connection_state",
                    {"state": "reconnecting", "reason": reason_code, "attempt": consecutive_failures},
                )
                await asyncio.sleep(min(1.2, 0.35 * consecutive_failures))

    async def _mic_uplink_loop(self, session: Any, stop_event: asyncio.Event) -> None:
        from google.genai import types  # type: ignore

        while not stop_event.is_set():
            try:
                chunk = await asyncio.wait_for(self.audio_io.mic_queue.get(), timeout=0.2)
            except asyncio.TimeoutError:
                continue
            if not self._listening_enabled or not chunk:
                continue
            self._turn_mic_audio_bytes += len(chunk)
            await session.send_realtime_input(
                audio=types.Blob(
                    data=chunk,
                    mime_type=f"audio/pcm;rate={self.config.input_sample_rate}",
                )
            )

    async def _downlink_loop(self, session: Any, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set() and not self._force_reconnect_event.is_set():
            received_any = False
            async for message in session.receive():
                received_any = True
                if stop_event.is_set() or self._force_reconnect_event.is_set():
                    return
                await self.handle_server_message(session, message)
            if not received_any:
                break

    async def _idle_watch_loop(self, stop_event: asyncio.Event) -> None:
        timeout = self.config.idle_sleep_seconds
        if timeout <= 0 or not self.config.wake_word_enabled:
            await stop_event.wait()
            return

        while not stop_event.is_set():
            await asyncio.sleep(1.0)
            running_jobs = self.router.list_tasks(only_running=True)
            if running_jobs or self._speaking_turn_active or self.router.guardrails.has_pending_approval():
                self._last_activity_ts = time.monotonic()
                continue
            if time.monotonic() - self._last_activity_ts >= timeout:
                self._log_info(f"\n[{self.config.assistant_name}] 已閒置 {timeout} 秒，切回本地「{self.config.wake_word_name}」待命模式。")
                return

    def _update_topic(self, text: str) -> None:
        topic = infer_conversation_topic(text)
        if topic and topic != self._current_topic:
            self._current_topic = topic
            self._emit("topic_changed", {"topic": topic})

    def _flush_user_transcript_if_any(self) -> str:
        if not self._user_turn_fragments:
            return ""
        full_user = "".join(self._user_turn_fragments).strip()
        self._user_turn_fragments.clear()
        if full_user:
            self._on_transcript("user", full_user)
            self.memory.log_turn("user", full_user)
            self._turn_text_in_chars += len(full_user)
            self._update_topic(full_user)
            self._emit("user_transcript", {"text": full_user, "final": True})
        return full_user

    def _flush_assistant_transcript_if_any(self) -> str:
        if not self._assistant_turn_fragments:
            return ""
        full_asst = "".join(self._assistant_turn_fragments).strip()
        self._assistant_turn_fragments.clear()
        if full_asst:
            self._on_transcript("assistant", full_asst)
            self.memory.log_turn("assistant", full_asst)
            self._turn_text_out_chars += len(full_asst)
            tid = getattr(self.audio_io, "current_turn_id", 1)
            self._emit("assistant_transcript", {"text": full_asst, "final": True, "turn_id": tid})
        return full_asst

    def _flush_pending_transcripts(self) -> None:
        self._flush_user_transcript_if_any()
        self._flush_assistant_transcript_if_any()

    def _record_turn_usage(self, usage_meta: Any | None = None) -> None:
        """Record turn usage in `UsageLedger` (including during mute mode!) and enforce 80%/100% rules."""
        text_in = 0
        audio_in = 0
        text_out = 0
        audio_out = 0

        if usage_meta is not None:
            for item in getattr(usage_meta, "prompt_tokens_details", None) or []:
                mod = str(getattr(item, "modality", "")).upper()
                cnt = int(getattr(item, "token_count", 0) or 0)
                if "AUDIO" in mod:
                    audio_in += cnt
                else:
                    text_in += cnt
            for item in getattr(usage_meta, "response_tokens_details", None) or []:
                mod = str(getattr(item, "modality", "")).upper()
                cnt = int(getattr(item, "token_count", 0) or 0)
                if "AUDIO" in mod:
                    audio_out += cnt
                else:
                    text_out += cnt

            if (text_in + audio_in) == 0:
                text_in = int(getattr(usage_meta, "prompt_token_count", 0) or 0)
            if (text_out + audio_out) == 0:
                audio_out = int(getattr(usage_meta, "response_token_count", 0) or 0)

        in_sec = self._turn_mic_audio_bytes / float(max(1, self.config.input_sample_rate * 2))
        out_sec = self._turn_out_audio_bytes / float(max(1, self.config.output_sample_rate * 2))
        if text_in == 0 and self._turn_text_in_chars > 0:
            text_in = max(1, self._turn_text_in_chars)
        if text_out == 0 and self._turn_text_out_chars > 0:
            text_out = max(1, self._turn_text_out_chars)

        self._turn_mic_audio_bytes = 0
        self._turn_out_audio_bytes = 0
        self._turn_text_in_chars = 0
        self._turn_text_out_chars = 0

        if (text_in + audio_in + text_out + audio_out) == 0 and in_sec == 0.0 and out_sec == 0.0:
            return

        snap = self.billing.record_usage(
            model=self.config.live_model,
            text_in_tokens=text_in,
            audio_in_tokens=audio_in,
            text_out_tokens=text_out,
            audio_out_tokens=audio_out,
            audio_in_seconds_fallback=in_sec,
            audio_out_seconds_fallback=out_sec,
        )
        self._emit("usage_report", snap.to_dict())

        if snap.warn_80_triggered:
            self._emit(
                "budget_warning",
                {
                    "message": f"本月語音費用已達上限的 {snap.budget_ratio * 100:.1f}%（{snap.monthly_spent_usd:.2f}／{snap.monthly_limit_usd:.2f} 美元）。",
                    **snap.to_dict(),
                },
            )
        if snap.limit_reached:
            msg = f"本月語音費用已達上限（{snap.monthly_spent_usd:.2f}／{snap.monthly_limit_usd:.2f} 美元），即將停止並切換至備用大腦。"
            self._emit(
                "fallback_required",
                {"reason_code": "budget_exceeded", "message": msg, **snap.to_dict()},
            )

    async def handle_server_message(self, session: Any, message: Any) -> None:
        """Process one incoming Gemini Live server message (resumption, GoAway, audio, transcripts, tools)."""
        # Cache latest turn usage_metadata so we record accurately once on turn_complete
        if getattr(message, "usage_metadata", None) is not None:
            self._latest_turn_usage_meta = getattr(message, "usage_metadata", None)

        # 1. Session resumption handle update
        resump = getattr(message, "session_resumption_update", None)
        if resump is not None:
            new_handle = getattr(resump, "new_handle", None)
            if new_handle:
                self._resumption_handle = str(new_handle)

        # 2. Proactive reconnect before ~10-minute GoAway disconnect
        go_away = getattr(message, "go_away", None)
        if go_away is not None:
            self._force_reconnect_event.set()

        # 3. Server content (interruptions, transcriptions, audio chunks, turn completion)
        server_content = getattr(message, "server_content", None)
        if server_content is not None:
            if getattr(server_content, "interrupted", False):
                if self._assistant_turn_fragments:
                    self._interrupted_assistant_text = "".join(self._assistant_turn_fragments).strip()
                self._flush_assistant_transcript_if_any()
                self._speaking_turn_active = False
                self.audio_io.clear_playback()
                self.router.notify_speech_interrupted()
                self._last_activity_ts = time.monotonic()
                tid = getattr(self.audio_io, "current_turn_id", 1)
                self._emit("interrupted", {"turn_id": tid, "reason": "server_interrupted"})
                um = getattr(self, "_latest_turn_usage_meta", None)
                self._latest_turn_usage_meta = None
                self._record_turn_usage(um)

            in_tx = getattr(server_content, "input_transcription", None)
            if in_tx and getattr(in_tx, "text", None):
                frag = str(in_tx.text)
                self._last_activity_ts = time.monotonic()
                self._user_turn_fragments.append(frag)
                self._emit("user_transcript", {"text": frag, "final": False})

                joined_so_far = "".join(self._user_turn_fragments).strip()
                if _STOP_ALL_UTTERANCE_RE.match(joined_so_far):
                    self.shut_up()
                    self.router.emergency_stop_all()

            out_tx = getattr(server_content, "output_transcription", None)
            if out_tx and getattr(out_tx, "text", None):
                # Once assistant starts speaking, finalize the preceding user utterance
                user_utt = self._flush_user_transcript_if_any()
                if user_utt:
                    await self._check_user_utterance_hooks(session, user_utt)

                frag = str(out_tx.text)
                self._last_activity_ts = time.monotonic()
                if not self._speaking_turn_active:
                    self._speaking_turn_active = True
                    self._emit("thinking", {"active": False})
                    self._emit("speech_started", {"turn_id": getattr(self.audio_io, "current_turn_id", 1)})
                self._assistant_turn_fragments.append(frag)
                self._emit(
                    "assistant_transcript",
                    {"text": frag, "final": False, "turn_id": getattr(self.audio_io, "current_turn_id", 1)},
                )

            model_turn = getattr(server_content, "model_turn", None)
            if model_turn and getattr(model_turn, "parts", None):
                user_utt = self._flush_user_transcript_if_any()
                if user_utt:
                    await self._check_user_utterance_hooks(session, user_utt)

                for part in model_turn.parts:
                    inline_data = getattr(part, "inline_data", None)
                    if inline_data and getattr(inline_data, "data", None):
                        pcm_bytes = bytes(inline_data.data)
                        self._last_activity_ts = time.monotonic()
                        self._turn_out_audio_bytes += len(pcm_bytes)
                        tid = getattr(self.audio_io, "current_turn_id", 1)
                        if not self._speaking_turn_active:
                            self._speaking_turn_active = True
                            self._emit("thinking", {"active": False})
                            self._emit("speech_started", {"turn_id": tid})
                        if not self._output_muted:
                            self.audio_io.enqueue_audio(pcm_bytes, turn_id=tid)
                            self._emit(
                                "audio_chunk",
                                {
                                    "pcm_bytes": pcm_bytes,
                                    "sample_rate": self.config.output_sample_rate,
                                    "turn_id": tid,
                                },
                            )

            if getattr(server_content, "turn_complete", False):
                user_utt = self._flush_user_transcript_if_any()
                if user_utt:
                    await self._check_user_utterance_hooks(session, user_utt)
                self._flush_assistant_transcript_if_any()
                if self._speaking_turn_active:
                    self._speaking_turn_active = False
                    self._emit("speech_ended", {"turn_id": getattr(self.audio_io, "current_turn_id", 1)})
                self._emit("thinking", {"active": False})

                # If this turn just finished speaking a red-line confirmation question, open the 30s mic window now!
                if self._awaiting_prompt_approval_id:
                    self.router.guardrails.mark_prompt_spoken(self._awaiting_prompt_approval_id)
                    self._awaiting_prompt_approval_id = None

                um = getattr(self, "_latest_turn_usage_meta", None)
                self._latest_turn_usage_meta = None
                self._record_turn_usage(um)

        # 4. Tool calls
        tool_call = getattr(message, "tool_call", None)
        if tool_call and getattr(tool_call, "function_calls", None):
            user_utt = self._flush_user_transcript_if_any()
            if user_utt:
                await self._check_user_utterance_hooks(session, user_utt)
            self._last_activity_ts = time.monotonic()
            self._emit("thinking", {"active": True})
            asyncio.create_task(self._dispatch_tool_calls(session, list(tool_call.function_calls)))

    async def _check_user_utterance_hooks(self, session: Any, user_utt: str) -> None:
        """Handle whole-utterance mic confirmation, voice brake ('停'), and interrupted continuation ('繼續')."""
        clean = user_utt.strip()
        if not clean:
            return

        if _STOP_ALL_UTTERANCE_RE.match(clean):
            self.shut_up()
            self.router.emergency_stop_all()
            return

        # Whole-utterance mic-only '確認' verification (requires genuine non-echo mic frames!)
        if (
            self.router.guardrails.has_pending_approval()
            and not self._last_input_was_text
            and self._recent_mic_non_echo_frames >= 3
            and is_valid_confirm_utterance(clean)
        ):
            await self._try_consume_mic_confirmation(
                clean,
                spoken_at_monotonic=self._last_mic_voice_mono or time.monotonic(),
            )
            return

        # Reset mic frame counter after non-confirm utterance concludes
        self._recent_mic_non_echo_frames = 0

    async def _dispatch_tool_calls(self, session: Any, function_calls: list[Any]) -> None:
        from google.genai import types  # type: ignore

        responses = []
        for fc in function_calls:
            fc_name = fc.name
            fc_id = getattr(fc, "id", None)
            fc_args = dict(getattr(fc, "args", None) or {})

            result = await self.router.execute(
                fc_name,
                fc_args,
                on_background_complete=self._notify_bg_task_done,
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
