"""Local zero-cost wake-word detector using openWakeWord ('Hey Jarvis').

Runs entirely offline on CPU so Gemini Live API is only connected after you summon Jarvis.
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable


class WakeWordDetector:
    """Listens to 16kHz PCM audio chunks and triggers when the wake word score crosses threshold."""

    def __init__(
        self,
        wake_word: str = "hey_jarvis",
        threshold: float = 0.55,
        sample_rate: int = 16000,
        model_backend: Any | None = None,
    ) -> None:
        self.wake_word = wake_word
        self.threshold = threshold
        self.sample_rate = sample_rate
        self._model = model_backend

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        try:
            import openwakeword  # type: ignore
            from openwakeword.model import Model  # type: ignore

            openwakeword.utils.download_models([self.wake_word])
            self._model = Model(wakeword_models=[self.wake_word], inference_framework="onnx")
            return self._model
        except Exception as exc:
            raise RuntimeError(
                f"無法初始化本地喚醒詞模型 ({self.wake_word})：{exc}。"
                "請確認已安裝 openwakeword，或在 .env 將 JARVIS_WAKE_WORD_ENABLED=false。"
            ) from exc

    def process_pcm_chunk(self, pcm16_bytes: bytes) -> tuple[bool, float]:
        """Feed one 16kHz int16 mono PCM chunk (typically 80ms = 1280 samples)."""
        import numpy as np  # type: ignore

        model = self._ensure_model()
        samples = np.frombuffer(pcm16_bytes, dtype=np.int16)
        prediction: dict[str, float] = model.predict(samples)
        if not prediction:
            return False, 0.0
        score = float(prediction.get(self.wake_word, max(prediction.values())))
        return score >= self.threshold, score

    async def wait_for_wake_word(
        self,
        mic_queue: asyncio.Queue[bytes],
        stop_event: asyncio.Event | None = None,
        on_ready: Callable[[], None] | None = None,
    ) -> bool:
        """Block until the wake word is detected or stop_event is set.

        Returns True when woken up, False if stopped/cancelled.
        """
        self._ensure_model()
        if on_ready:
            on_ready()

        while True:
            if stop_event and stop_event.is_set():
                return False
            try:
                chunk = await asyncio.wait_for(mic_queue.get(), timeout=0.25)
            except asyncio.TimeoutError:
                continue
            detected, score = await asyncio.to_thread(self.process_pcm_chunk, chunk)
            if detected:
                # Reset internal model buffer if supported to avoid double-triggering.
                reset_fn = getattr(self._model, "reset", None)
                if callable(reset_fn):
                    reset_fn()
                return True
