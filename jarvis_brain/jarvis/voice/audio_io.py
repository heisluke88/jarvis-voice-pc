"""Full-duplex 16kHz mic input and 24kHz speaker playback for Gemini Live API."""

from __future__ import annotations

import asyncio
import queue
import threading
from typing import Any


class AudioIO:
    """Real-time audio I/O backed by sounddevice with instant barge-in playback flush."""

    def __init__(
        self,
        input_rate: int = 16000,
        output_rate: int = 24000,
        channels: int = 1,
        chunk_ms: int = 80,
    ) -> None:
        self.input_rate = input_rate
        self.output_rate = output_rate
        self.channels = channels
        self.chunk_samples = int(input_rate * chunk_ms / 1000)

        self.mic_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=100)
        self._play_queue: queue.Queue[bytes] = queue.Queue(maxsize=400)
        self._play_buffer = bytearray()
        self._play_lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._in_stream: Any = None
        self._out_stream: Any = None
        self._muted = False

    def set_muted(self, muted: bool) -> None:
        self._muted = muted

    def clear_playback(self) -> None:
        """Immediately flush queued speaker audio on user barge-in interruption."""
        with self._play_lock:
            self._play_buffer.clear()
        while True:
            try:
                self._play_queue.get_nowait()
            except queue.Empty:
                break

    def enqueue_audio(self, pcm24k_bytes: bytes) -> None:
        """Queue 24kHz int16 little-endian PCM bytes from Gemini Live for playback."""
        if not pcm24k_bytes:
            return
        try:
            self._play_queue.put_nowait(pcm24k_bytes)
        except queue.Full:
            try:
                self._play_queue.get_nowait()
            except queue.Empty:
                pass
            self._play_queue.put_nowait(pcm24k_bytes)

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        import sounddevice as sd  # type: ignore

        self._loop = loop

        def _input_cb(indata: bytes, frames: int, time_info: Any, status: Any) -> None:
            loop_ref = self._loop
            if self._muted or loop_ref is None or loop_ref.is_closed():
                return
            data = bytes(indata)

            def _push() -> None:
                if self.mic_queue.full():
                    try:
                        self.mic_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                self.mic_queue.put_nowait(data)

            try:
                loop_ref.call_soon_threadsafe(_push)
            except RuntimeError:
                return

        def _output_cb(outdata: bytearray, frames: int, time_info: Any, status: Any) -> None:
            needed = frames * self.channels * 2  # int16 = 2 bytes
            with self._play_lock:
                while len(self._play_buffer) < needed:
                    try:
                        self._play_buffer.extend(self._play_queue.get_nowait())
                    except queue.Empty:
                        break
                if len(self._play_buffer) >= needed:
                    outdata[:] = self._play_buffer[:needed]
                    del self._play_buffer[:needed]
                else:
                    avail = len(self._play_buffer)
                    outdata[:avail] = self._play_buffer
                    outdata[avail:] = b"\x00" * (needed - avail)
                    self._play_buffer.clear()

        self._in_stream = sd.RawInputStream(
            samplerate=self.input_rate,
            blocksize=self.chunk_samples,
            channels=self.channels,
            dtype="int16",
            callback=_input_cb,
        )
        self._out_stream = sd.RawOutputStream(
            samplerate=self.output_rate,
            blocksize=int(self.output_rate * 0.04),
            channels=self.channels,
            dtype="int16",
            callback=_output_cb,
        )
        self._in_stream.start()
        self._out_stream.start()

    def stop(self) -> None:
        self._loop = None
        self.clear_playback()
        if self._in_stream is not None:
            try:
                self._in_stream.stop()
                self._in_stream.close()
            except Exception:
                pass
            self._in_stream = None
        if self._out_stream is not None:
            try:
                self._out_stream.stop()
                self._out_stream.close()
            except Exception:
                pass
            self._out_stream = None


class NullAudioIO:
    """Headless audio I/O stub for automated testing and text-only environments."""

    def __init__(self) -> None:
        self.mic_queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.played_chunks: list[bytes] = []
        self.clear_count: int = 0

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        return None

    def stop(self) -> None:
        return None

    def set_muted(self, muted: bool) -> None:
        return None

    def clear_playback(self) -> None:
        self.clear_count += 1

    def enqueue_audio(self, pcm24k_bytes: bytes) -> None:
        self.played_chunks.append(pcm24k_bytes)
