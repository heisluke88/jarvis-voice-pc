"""Portable real wall-clock soak test for Archi 1.6 (`Claude回覆 問題 2 & B4`, zero Google API calls).

Runs `ArchieBridge` + `JarvisRuntime` + `JarvisLiveSession` + `AcousticEchoCanceller` against a local
in-memory mock session (`US$0.0000` API cost) for `--duration-seconds` (default `3600` = 60 minutes).

Usage:
    PYTHONPATH=. python benchmarks/run_real_60min_soak.py --duration-seconds 3600
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import gc
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import tracemalloc
from types import SimpleNamespace
from typing import Any

import numpy as np

BRAIN_ROOT = Path(__file__).resolve().parents[1]
if str(BRAIN_ROOT) not in sys.path:
    sys.path.insert(0, str(BRAIN_ROOT))

from jarvis.bridge import ArchieBridge, InMemoryBridgeTransport  # noqa: E402
from jarvis.config import JarvisConfig  # noqa: E402
from jarvis.main import JarvisRuntime  # noqa: E402


def get_rss_mb() -> float:
    try:
        statm = Path("/proc/self/statm").read_text().split()
        return (int(statm[1]) * os.sysconf("SC_PAGE_SIZE")) / (1024.0 * 1024.0)
    except Exception:
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


class _RealtimeMockLiveConnect:
    def __init__(self) -> None:
        self.connect_calls = 0
        self.active_sessions: list[_RealtimeMockSession] = []

    def connect(self, *, model: str, config: dict[str, Any]) -> "_RealtimeMockSession":
        self.connect_calls += 1
        sess = _RealtimeMockSession(self.connect_calls)
        self.active_sessions.append(sess)
        if len(self.active_sessions) > 4:
            self.active_sessions.pop(0)
        return sess


class _RealtimeMockSession:
    def __init__(self, idx: int) -> None:
        self.idx = idx
        self._queue: asyncio.Queue[Any] = asyncio.Queue()
        self._closed = False
        self._queue.put_nowait(
            SimpleNamespace(
                session_resumption_update=SimpleNamespace(new_handle=f"real-soak-handle-{idx}", resumable=True),
                go_away=None,
                server_content=None,
                tool_call=None,
                usage_metadata=None,
            )
        )

    async def __aenter__(self) -> "_RealtimeMockSession":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._closed = True

    async def send_realtime_input(self, **kwargs: Any) -> None:
        if "text" in kwargs and kwargs["text"]:
            txt = str(kwargs["text"])
            pcm24 = (np.sin(2.0 * np.pi * 220.0 * np.arange(1920) / 24000.0) * 7000).astype(np.int16).tobytes()
            await self._queue.put(
                SimpleNamespace(
                    session_resumption_update=None,
                    go_away=None,
                    server_content=SimpleNamespace(
                        interrupted=False,
                        input_transcription=None,
                        output_transcription=SimpleNamespace(text=f"收到，先生：{txt[:18]}。"),
                        model_turn=SimpleNamespace(
                            parts=[SimpleNamespace(inline_data=SimpleNamespace(data=pcm24))]
                        ),
                        turn_complete=True,
                    ),
                    tool_call=None,
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=40,
                        response_token_count=30,
                        prompt_tokens_details=[],
                        response_tokens_details=[],
                    ),
                )
            )

    async def send_client_content(self, **kwargs: Any) -> None:
        return None

    async def send_tool_response(self, function_responses: Any) -> None:
        return None

    def trigger_go_away(self) -> None:
        self._queue.put_nowait(
            SimpleNamespace(
                session_resumption_update=SimpleNamespace(new_handle=f"real-soak-goaway-{self.idx}", resumable=True),
                go_away=SimpleNamespace(time_left="5s"),
                server_content=None,
                tool_call=None,
                usage_metadata=None,
            )
        )

    async def receive(self):
        while not self._closed:
            try:
                msg = await asyncio.wait_for(self._queue.get(), timeout=1.0)
                yield msg
                sc = getattr(msg, "server_content", None)
                if sc and getattr(sc, "turn_complete", False):
                    return
            except asyncio.TimeoutError:
                continue


async def run_soak(duration_seconds: int, out_json: Path) -> None:
    tracemalloc.start()
    tmp_dir = Path(tempfile.mkdtemp(prefix="archie16_real_soak_"))
    cfg = JarvisConfig(
        gemini_api_key="dummy_mock_soak_key_no_network",
        data_dir=tmp_dir / "data",
        allowed_paths=[tmp_dir],
        hud_enabled=False,
        wake_word_enabled=False,
        monthly_budget_usd=350.0,
    )
    runtime = JarvisRuntime(cfg, dry_run=True)
    mock_live = _RealtimeMockLiveConnect()
    fake_client = SimpleNamespace(aio=SimpleNamespace(live=mock_live))
    transport = InMemoryBridgeTransport()
    bridge = ArchieBridge(runtime, transport=transport, genai_client=fake_client, watch_parent_pid=False)

    bridge_task = asyncio.create_task(bridge.run())
    await asyncio.sleep(0.1)
    await transport.push_inbound({"v": 1, "type": "start_listening", "seq": 1, "ts": time.time()})
    await asyncio.sleep(0.1)

    t24 = np.arange(1920, dtype=np.float32) / 24000.0
    spkr_b64 = base64.b64encode((np.sin(2.0 * np.pi * 195.0 * t24) * 9000.0).astype(np.int16).tobytes()).decode("ascii")
    t16 = np.arange(1280, dtype=np.float32) / 16000.0
    echo_b64 = base64.b64encode((np.sin(2.0 * np.pi * 195.0 * t16) * 2800.0).astype(np.int16).tobytes()).decode("ascii")
    sil_b64 = base64.b64encode(np.zeros(1280, dtype=np.int16).tobytes()).decode("ascii")

    start_wall = time.time()
    start_mono = time.monotonic()
    next_minute_mark = 60.0
    next_reconnect_mark = 600.0
    next_turn_mark = 15.0

    gc.collect()
    initial_rss_mb = get_rss_mb()
    cur_mem, _ = tracemalloc.get_traced_memory()
    initial_heap_mb = cur_mem / (1024.0 * 1024.0)

    timeline: list[dict[str, Any]] = [
        {"minute": 0, "elapsed_s": 0.0, "rss_mb": round(initial_rss_mb, 3), "heap_mb": round(initial_heap_mb, 3), "chunks_sent": 0, "turns": 0, "reconnects": 0}
    ]
    chunks_sent = 0
    turns_sent = 0
    errors: list[str] = []
    seq = 2

    def _save(status: str) -> None:
        cur_b, peak_b = tracemalloc.get_traced_memory()
        latest_rss = get_rss_mb()
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(
            json.dumps(
                {
                    "status": status,
                    "target_duration_seconds": duration_seconds,
                    "started_at_epoch": start_wall,
                    "elapsed_wall_seconds": round(time.monotonic() - start_mono, 2),
                    "chunks_processed": chunks_sent,
                    "turns_completed": turns_sent,
                    "reconnect_count": bridge.session.reconnect_count,
                    "connect_calls": mock_live.connect_calls,
                    "initial_rss_mb": round(initial_rss_mb, 3),
                    "current_rss_mb": round(latest_rss, 3),
                    "rss_delta_mb": round(latest_rss - initial_rss_mb, 3),
                    "initial_heap_mb": round(initial_heap_mb, 3),
                    "current_heap_mb": round(cur_b / (1024.0 * 1024.0), 3),
                    "peak_heap_mb": round(peak_b / (1024.0 * 1024.0), 3),
                    "error_count": len(errors),
                    "errors": errors[:10],
                    "timeline": timeline,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    _save("running")
    try:
        while True:
            elapsed = time.monotonic() - start_mono
            if elapsed >= duration_seconds:
                break
            now_ts = time.time()
            if len(transport.outbound_messages) > 200:
                del transport.outbound_messages[:-50]
            if (int(elapsed) % 20) < 6:
                seq += 1
                await transport.push_inbound({"v": 1, "type": "speaker_audio", "seq": seq, "ts": now_ts, "sample_rate": 24000, "pcm_b64": spkr_b64})
                seq += 1
                await transport.push_inbound({"v": 1, "type": "mic_audio", "seq": seq, "ts": now_ts, "sample_rate": 16000, "pcm_b64": echo_b64})
            else:
                seq += 1
                await transport.push_inbound({"v": 1, "type": "mic_audio", "seq": seq, "ts": now_ts, "sample_rate": 16000, "pcm_b64": sil_b64})
            chunks_sent += 1

            if elapsed >= next_turn_mark:
                next_turn_mark += 15.0
                turns_sent += 1
                seq += 1
                await transport.push_inbound({"v": 1, "type": "send_text", "seq": seq, "ts": now_ts, "text": f"第 {turns_sent} 次例行狀態確認"})
                res = await runtime.router.execute("open_application", {"app_name": "小算盤"})
                if res.get("status") != "ok":
                    errors.append(f"open_application failed: {res}")

            if elapsed >= next_reconnect_mark:
                next_reconnect_mark += 600.0
                if mock_live.active_sessions:
                    mock_live.active_sessions[-1].trigger_go_away()

            if elapsed >= next_minute_mark:
                m_idx = int(round(next_minute_mark / 60.0))
                next_minute_mark += 60.0
                gc.collect()
                rss_now = get_rss_mb()
                cur_b, _ = tracemalloc.get_traced_memory()
                timeline.append(
                    {
                        "minute": m_idx,
                        "elapsed_s": round(elapsed, 1),
                        "rss_mb": round(rss_now, 3),
                        "heap_mb": round(cur_b / (1024.0 * 1024.0), 3),
                        "chunks_sent": chunks_sent,
                        "turns": turns_sent,
                        "reconnects": bridge.session.reconnect_count,
                    }
                )
                _save("running")

            await asyncio.sleep(0.080)
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
    finally:
        await transport.push_inbound({"v": 1, "type": "shutdown", "seq": seq + 1, "ts": time.time()})
        await asyncio.gather(bridge_task, return_exceptions=True)
        gc.collect()
        _save("completed" if not errors else "failed")
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Archi 1.6 real wall-clock soak test (mock session, $0 API cost).")
    parser.add_argument("--duration-seconds", type=int, default=int(os.getenv("SOAK_DURATION_SECONDS", "3600")))
    parser.add_argument(
        "--out",
        default=str(Path(__file__).resolve().parent / "results" / "real_60min_soak_rerun.json"),
    )
    args = parser.parse_args()
    asyncio.run(run_soak(args.duration_seconds, Path(args.out)))


if __name__ == "__main__":
    main()
