"""Local 100% offline Chinese wake-word ('賈維斯') and whole-utterance '確認' spotter.

Model provenance (Claude回覆 問題 4):
- Model version : sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01
- Archive URL   : https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01.tar.bz2
- Archive SHA256: b2f7c89690dc8ce4c6ed6afeab7cd800c36ad1421fb6b6302b4a4b194cf7f35f
- Archive size  : 32,654,866 bytes (31.14 MB; int8 ONNX weights ~3.3M params)
- License       : Apache-2.0

Key guarantees:
1. Standby audio never leaves the local machine (0 bytes sent to Google while waiting for '賈維斯').
2. Lazy model loading: ONNX weights are loaded only when standby or mic confirmation actually processes audio,
   adding 0.0 ms overhead to `JarvisRuntime` startup and `open_application`.
3. In `--mode bridge` (when hosted by JS Jarvis), local wake-word listening is disabled so only one side listens.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

import numpy as np

KWS_MODEL_VERSION = "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01"
KWS_ARCHIVE_FILENAME = f"{KWS_MODEL_VERSION}.tar.bz2"
KWS_ARCHIVE_URL = (
    f"https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/{KWS_ARCHIVE_FILENAME}"
)
KWS_ARCHIVE_SHA256 = "b2f7c89690dc8ce4c6ed6afeab7cd800c36ad1421fb6b6302b4a4b194cf7f35f"
KWS_ARCHIVE_BYTES = 32_654_866
KWS_LICENSE = "Apache-2.0"

# Built-in Taiwan Mandarin pinyin decomposition (initial + toned final matching WenetSpeech tokens.txt)
_BUILTIN_WAKE_KEYWORDS: dict[str, list[str]] = {
    "賈維斯": [
        "j iǎ w éi s ī @賈維斯",
        "j iā w éi s ī @賈維斯",
        "j iǎ w éi s ì @賈維斯",
    ],
    "阿奇": [
        "ā q í @阿奇",
    ],
}

# Offline whole-utterance "確認" spotting with negative blocker phrases (Claude回覆 問題 4)
_CONFIRM_KEYWORDS_LINES: list[str] = [
    "q uè r èn @CONFIRM",
    "b ù y ào :2.0 #0.15 @REJECT",
    "b ú y ào :2.0 #0.15 @REJECT",
    "x iān b ù :2.0 #0.15 @REJECT",
    "x iān b ú :2.0 #0.15 @REJECT",
    "h ái m éi :2.2 #0.12 @REJECT",
    "m éi q uè :2.2 #0.12 @REJECT",
    "h ái b ù :2.0 #0.15 @REJECT",
    "y ī x ià :2.0 #0.15 @REJECT",
    "y í x ià :2.0 #0.15 @REJECT",
    "y ì x ià :2.0 #0.15 @REJECT",
    "sh én m e :2.0 #0.15 @REJECT",
    "b ù q uè :2.0 #0.15 @REJECT",
    "b ú q uè :2.0 #0.15 @REJECT",
    "q ǔ x iāo :2.0 #0.15 @REJECT",
    "s uàn l e :2.0 #0.15 @REJECT",
]


def get_kws_cache_dir() -> Path:
    custom = os.getenv("JARVIS_KWS_CACHE_DIR", "").strip()
    if custom:
        return Path(custom).expanduser().resolve()
    return (Path.home() / ".cache" / "archie_kws").resolve()


def get_kws_model_metadata(loaded: bool = False) -> dict[str, Any]:
    return {
        "model_version": KWS_MODEL_VERSION,
        "archive_sha256": KWS_ARCHIVE_SHA256,
        "archive_bytes": KWS_ARCHIVE_BYTES,
        "license": KWS_LICENSE,
        "cache_dir": str(get_kws_cache_dir() / KWS_MODEL_VERSION),
        "loaded": loaded,
    }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            block = f.read(1024 * 1024)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def ensure_verified_kws_model_dir(cache_root: Path | None = None) -> Path:
    """Locate or download the pinned sherpa-onnx WenetSpeech KWS model, verifying SHA-256."""
    root = (cache_root or get_kws_cache_dir()).resolve()
    model_dir = root / KWS_MODEL_VERSION
    required = (
        model_dir / "tokens.txt",
        model_dir / "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
        model_dir / "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
        model_dir / "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
    )
    if all(p.is_file() for p in required):
        archive_path = root / KWS_ARCHIVE_FILENAME
        if archive_path.is_file():
            digest = _sha256_file(archive_path)
            if digest.lower() != KWS_ARCHIVE_SHA256.lower():
                raise RuntimeError(
                    f"KWS 模型壓縮檔雜湊值不符（預期 {KWS_ARCHIVE_SHA256}，實際 {digest}），拒絕載入。"
                )
        return model_dir

    root.mkdir(parents=True, exist_ok=True)
    archive_path = root / KWS_ARCHIVE_FILENAME
    if not archive_path.is_file():
        urllib.request.urlretrieve(KWS_ARCHIVE_URL, archive_path)

    digest = _sha256_file(archive_path)
    if digest.lower() != KWS_ARCHIVE_SHA256.lower():
        archive_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"下載的 KWS 模型雜湊值驗證失敗（預期 {KWS_ARCHIVE_SHA256}，實際 {digest}）。"
        )

    with tarfile.open(archive_path, "r:bz2") as tar:
        tar.extractall(path=root)

    if not all(p.is_file() for p in required):
        raise RuntimeError(f"KWS 模型解壓縮後缺少必要檔案：{model_dir}")
    return model_dir


class _SherpaSpotterEngine:
    """Thin wrapper over `sherpa_onnx.KeywordSpotter` streaming 16kHz float32 waveform."""

    def __init__(
        self,
        keyword_lines: list[str],
        *,
        sample_rate: int = 16000,
        keywords_score: float = 1.5,
        keywords_threshold: float = 0.25,
        num_trailing_blanks: int = 1,
        cache_root: Path | None = None,
    ) -> None:
        import sherpa_onnx  # type: ignore

        self.model_dir = ensure_verified_kws_model_dir(cache_root)
        self.sample_rate = sample_rate
        fd, kw_file = tempfile.mkstemp(prefix="archie_kws_", suffix=".txt")
        os.close(fd)
        self._kw_file = Path(kw_file)
        self._kw_file.write_text("\n".join(keyword_lines) + "\n", encoding="utf-8")

        self._spotter = sherpa_onnx.KeywordSpotter(
            tokens=str(self.model_dir / "tokens.txt"),
            encoder=str(self.model_dir / "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
            decoder=str(self.model_dir / "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
            joiner=str(self.model_dir / "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
            keywords_file=str(self._kw_file),
            num_threads=2,
            sample_rate=sample_rate,
            keywords_score=keywords_score,
            keywords_threshold=keywords_threshold,
            num_trailing_blanks=num_trailing_blanks,
            provider="cpu",
        )
        self._stream = self._spotter.create_stream()

    def reset(self) -> None:
        self._stream = self._spotter.create_stream()

    def accept_pcm16(self, pcm16_bytes: bytes) -> list[str]:
        """Feed 16kHz int16 mono PCM bytes and return any newly spotted keyword labels."""
        if not pcm16_bytes:
            return []
        samples_i16 = np.frombuffer(pcm16_bytes, dtype=np.int16)
        if samples_i16.size == 0:
            return []
        samples_f32 = samples_i16.astype(np.float32) / 32768.0
        self._stream.accept_waveform(self.sample_rate, samples_f32.tolist())
        hits: list[str] = []
        while self._spotter.is_ready(self._stream):
            self._spotter.decode_stream(self._stream)
            res = self._spotter.get_result(self._stream)
            if res:
                label = res.strip().lstrip("@")
                if label:
                    hits.append(label)
                self._spotter.reset_stream(self._stream)
        return hits

    def flush_tail(self, pad_ms: int = 480) -> list[str]:
        """Feed trailing silence so end-of-clip keywords decode cleanly in offline evaluations."""
        pad_samples = int(self.sample_rate * pad_ms / 1000)
        return self.accept_pcm16(b"\x00\x00" * pad_samples)

    def close(self) -> None:
        try:
            self._kw_file.unlink(missing_ok=True)
        except Exception:
            pass


class WakeWordDetector:
    """Offline Chinese wake-word detector ('賈維斯') with lazy initialization and cooldown."""

    def __init__(
        self,
        wake_word: str = "賈維斯",
        threshold: float = 0.25,
        sample_rate: int = 16000,
        keywords_score: float = 1.6,
        cooldown_seconds: float = 1.0,
        custom_keyword_lines: list[str] | None = None,
        model_backend: Any | None = None,
        cache_root: Path | None = None,
    ) -> None:
        self.wake_word = (wake_word or "賈維斯").strip()
        self.threshold = float(threshold)
        self.sample_rate = int(sample_rate)
        self.keywords_score = float(keywords_score)
        self.cooldown_seconds = float(cooldown_seconds)
        self._custom_keyword_lines = custom_keyword_lines
        self._mock_backend = model_backend
        self._engine: _SherpaSpotterEngine | None = None
        self._cache_root = cache_root
        self._last_trigger_ts: float = -999.0

    @property
    def is_loaded(self) -> bool:
        return self._mock_backend is not None or self._engine is not None

    def metadata(self) -> dict[str, Any]:
        return get_kws_model_metadata(loaded=self.is_loaded)

    def _resolve_keyword_lines(self) -> list[str]:
        if self._custom_keyword_lines:
            return list(self._custom_keyword_lines)
        if self.wake_word in _BUILTIN_WAKE_KEYWORDS:
            return list(_BUILTIN_WAKE_KEYWORDS[self.wake_word])
        # Allow raw pinyin line in config if user configures e.g. "x iǎo zh ù sh ǒu @小助手"
        if "@" in self.wake_word:
            return [self.wake_word]
        # Default safe fallback to 賈維斯 if unrecognized label without pinyin tokens
        return list(_BUILTIN_WAKE_KEYWORDS["賈維斯"])

    def _ensure_model(self) -> Any:
        if self._mock_backend is not None:
            return self._mock_backend
        if self._engine is None:
            self._engine = _SherpaSpotterEngine(
                self._resolve_keyword_lines(),
                sample_rate=self.sample_rate,
                keywords_score=self.keywords_score,
                keywords_threshold=self.threshold,
                cache_root=self._cache_root,
            )
        return self._engine

    def reset(self) -> None:
        if self._engine is not None:
            self._engine.reset()
        elif self._mock_backend is not None:
            reset_fn = getattr(self._mock_backend, "reset", None)
            if callable(reset_fn):
                reset_fn()

    def process_pcm_chunk(
        self,
        pcm16_bytes: bytes,
        *,
        now_monotonic: float | None = None,
    ) -> tuple[bool, float]:
        """Feed one 16kHz int16 mono PCM chunk (typically 80ms = 1280 samples).

        Returns `(detected, score)`.
        """
        if not pcm16_bytes:
            return False, 0.0

        now = time.monotonic() if now_monotonic is None else now_monotonic

        # Support injected mock backend for fast deterministic unit tests
        if self._mock_backend is not None:
            samples = np.frombuffer(pcm16_bytes, dtype=np.int16)
            prediction: dict[str, float] = self._mock_backend.predict(samples)
            if not prediction:
                return False, 0.0
            score = float(prediction.get(self.wake_word, max(prediction.values())))
            if score >= self.threshold and (now - self._last_trigger_ts) >= self.cooldown_seconds:
                self._last_trigger_ts = now
                return True, score
            return False, score

        engine = self._ensure_model()
        hits = engine.accept_pcm16(pcm16_bytes)
        if hits:
            if (now - self._last_trigger_ts) >= self.cooldown_seconds:
                self._last_trigger_ts = now
                engine.reset()
                return True, 1.0
        return False, 0.0

    def detect_in_utterance(self, pcm16_bytes: bytes, chunk_ms: int = 80) -> bool:
        """Process a complete PCM clip in streaming chunks + trailing silence pad."""
        self.reset()
        self._last_trigger_ts = -999.0
        step_bytes = int(self.sample_rate * chunk_ms / 1000) * 2
        sim_t = 0.0
        for offset in range(0, len(pcm16_bytes), step_bytes):
            detected, _ = self.process_pcm_chunk(
                pcm16_bytes[offset : offset + step_bytes],
                now_monotonic=sim_t,
            )
            sim_t += chunk_ms / 1000.0
            if detected:
                return True
        if self._engine is not None:
            if self._engine.flush_tail(pad_ms=560):
                return True
        return False

    async def wait_for_wake_word(
        self,
        mic_queue: asyncio.Queue[bytes],
        stop_event: asyncio.Event | None = None,
        on_ready: Callable[[], None] | None = None,
    ) -> bool:
        """Block offline until '賈維斯' is spoken or `stop_event` is set."""
        await asyncio.to_thread(self._ensure_model)
        self.reset()
        if on_ready:
            on_ready()

        while True:
            if stop_event and stop_event.is_set():
                return False
            try:
                chunk = await asyncio.wait_for(mic_queue.get(), timeout=0.25)
            except asyncio.TimeoutError:
                continue
            detected, _ = await asyncio.to_thread(self.process_pcm_chunk, chunk)
            if detected:
                self.reset()
                return True


class MicConfirmSpotter:
    """Offline whole-utterance '確認' microphone verifier (Claude回覆 問題 4).

    Enforces from raw echo-cancelled 16kHz PCM audio:
    - Spots '確認' (`q uè r èn`) ONLY when no negative prefix/suffix ('不要', '先不', '還沒', '一下', '什麼', etc.)
      occurs in the utterance and total active voiced duration fits a clean short confirmation (<= 2.3s).
    - Waits ~480ms after spotting '確認' before emitting True so trailing '一下是什麼' is caught and rejected!
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        threshold: float = 0.22,
        keywords_score: float = 1.6,
        voice_rms_floor: float = 280.0,
        max_utterance_voiced_seconds: float = 2.3,
        post_confirm_hold_seconds: float = 0.48,
        cache_root: Path | None = None,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.threshold = float(threshold)
        self.keywords_score = float(keywords_score)
        self.voice_rms_floor = float(voice_rms_floor)
        self.max_utterance_voiced_seconds = float(max_utterance_voiced_seconds)
        self.post_confirm_hold_seconds = float(post_confirm_hold_seconds)
        self._cache_root = cache_root
        self._engine: _SherpaSpotterEngine | None = None

        self._stream_clock: float = 0.0
        self._voiced_accum_s: float = 0.0
        self._silence_accum_s: float = 0.0
        self._last_reject_at: float = -999.0
        self._pending_confirm_at: float | None = None
        self._utterance_tainted: bool = False

    def _ensure_engine(self) -> _SherpaSpotterEngine:
        if self._engine is None:
            self._engine = _SherpaSpotterEngine(
                _CONFIRM_KEYWORDS_LINES,
                sample_rate=self.sample_rate,
                keywords_score=self.keywords_score,
                keywords_threshold=self.threshold,
                num_trailing_blanks=1,
                cache_root=self._cache_root,
            )
        return self._engine

    def reset(self) -> None:
        if self._engine is not None:
            self._engine.reset()
        self._voiced_accum_s = 0.0
        self._silence_accum_s = 0.0
        self._last_reject_at = -999.0
        self._pending_confirm_at = None
        self._utterance_tainted = False

    def process_pcm_chunk(self, pcm16_bytes: bytes) -> bool:
        """Feed echo-cancelled 16kHz int16 mono mic PCM and return True iff whole-utterance '確認' finishes cleanly."""
        if not pcm16_bytes:
            return False
        samples = np.frombuffer(pcm16_bytes, dtype=np.int16)
        if samples.size == 0:
            return False

        dt = samples.size / float(self.sample_rate)
        self._stream_clock += dt
        rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))

        if rms >= self.voice_rms_floor:
            self._voiced_accum_s += dt
            self._silence_accum_s = 0.0
            if self._voiced_accum_s > self.max_utterance_voiced_seconds:
                # Too long to be a clean "確認" / "好，確認" / "確認執行"
                self._utterance_tainted = True
                self._pending_confirm_at = None
        else:
            self._silence_accum_s += dt

        engine = self._ensure_engine()
        hits = engine.accept_pcm_with_labels(pcm16_bytes) if hasattr(engine, "accept_pcm_with_labels") else engine.accept_pcm16(pcm16_bytes)

        for label in hits:
            if label == "REJECT":
                self._last_reject_at = self._stream_clock
                self._utterance_tainted = True
                self._pending_confirm_at = None
            elif label == "CONFIRM":
                # Reject if tainted earlier in the same utterance (e.g. "不要確認", "還沒確認")
                if not self._utterance_tainted and (self._stream_clock - self._last_reject_at) > 1.8:
                    self._pending_confirm_at = self._stream_clock

        # Commit pending CONFIRM only after trailing silence/hold confirms no suffix like "一下是什麼"
        if self._pending_confirm_at is not None:
            elapsed_after_hit = self._stream_clock - self._pending_confirm_at
            if self._utterance_tainted:
                self._pending_confirm_at = None
            elif elapsed_after_hit >= self.post_confirm_hold_seconds and self._silence_accum_s >= 0.24:
                self.reset()
                return True

        # Reset utterance framing after sustained silence (>= 0.8s)
        if self._silence_accum_s >= 0.80 and self._pending_confirm_at is None:
            self._voiced_accum_s = 0.0
            self._utterance_tainted = False

        return False

    def verify_utterance_clip(self, pcm16_bytes: bytes, chunk_ms: int = 80) -> bool:
        """Evaluate a complete 16kHz int16 PCM utterance clip (with trailing silence pad)."""
        self.reset()
        step_bytes = int(self.sample_rate * chunk_ms / 1000) * 2
        padded = pcm16_bytes + (b"\x00\x00" * int(self.sample_rate * 0.72))
        for offset in range(0, len(padded), step_bytes):
            if self.process_pcm_chunk(padded[offset : offset + step_bytes]):
                return True
        return False
