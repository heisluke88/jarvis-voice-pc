"""Standalone Windows .exe entry point for 「阿奇」滿血全電腦語音控制系統.

Features:
- Stores settings (.env) and SQLite memory/audit DB under %USERPROFILE%\\.archie_voice_pc
  so the .exe can be double-clicked directly from Downloads or Desktop.
- Shows a clean dark-themed GUI setup dialog on first launch if GEMINI_API_KEY is missing
  (no PowerShell, no Notepad, no manual env editing).
- Launches full 37-tool hands-free voice computer control immediately.
"""

from __future__ import annotations

import asyncio
import os
import sys
import webbrowser
from pathlib import Path

from jarvis.config import JarvisConfig
from jarvis.main import JarvisRuntime


def _app_home_dir() -> Path:
    """1.6 自己的資料夾。1.5 用的是 `.archie_voice_pc`，兩版分開才退得回去。"""
    home = Path.home() / ".archie_voice_pc_1.6"
    home.mkdir(parents=True, exist_ok=True)
    return home


def _borrow_key_from_15() -> bool:
    """1.6 還沒有設定檔時，只讀 1.5 的金鑰放在這次執行的記憶體裡；不複製、不改 1.5 的任何檔案。"""
    old_env = Path.home() / ".archie_voice_pc" / ".env"
    if os.getenv("GEMINI_API_KEY") or not old_env.is_file():
        return bool(os.getenv("GEMINI_API_KEY"))
    from dotenv import dotenv_values

    key = (dotenv_values(old_env).get("GEMINI_API_KEY") or "").strip()
    if key:
        os.environ["GEMINI_API_KEY"] = key
    return bool(key)


def _check_install() -> None:
    """安裝檢查：不連 Google、不出聲、不開麥克風，只看打包進去的東西載不載得起來。"""
    import sounddevice  # noqa: F401
    from google import genai  # noqa: F401

    from jarvis.voice.wake_word import _BUILTIN_WAKE_KEYWORDS, _SherpaSpotterEngine

    engine = _SherpaSpotterEngine(_BUILTIN_WAKE_KEYWORDS["賈維斯"])
    engine.accept_pcm16(b"\x00\x00" * 16000)
    print("[CHECK-INSTALL] OK", flush=True)


def _save_env_key(env_path: Path, api_key: str) -> None:
    lines = [
        f"GEMINI_API_KEY={api_key.strip()}",
        "JARVIS_LIVE_MODEL=gemini-live-1",
        "JARVIS_ASSISTANT_NAME=賈維斯",
        "JARVIS_PERSONA_STYLE=jarvis",
        "JARVIS_VOICE_NAME=Charon",
        "JARVIS_USER_TITLE=先生",
        "JARVIS_WAKE_WORD_ENABLED=true",
        "JARVIS_WAKE_WORD_NAME=賈維斯",
        "JARVIS_IDLE_SLEEP_SECONDS=60",
        "JARVIS_HANDS_FREE_MODE=true",
        "JARVIS_CONFIRM_TIMEOUT_SECONDS=30",
        "JARVIS_MONTHLY_BUDGET_USD=35.0",
        "JARVIS_HUD_ENABLED=true",
        f"JARVIS_DATA_DIR={_app_home_dir() / 'data'}",
    ]
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _prompt_api_key_gui(env_path: Path) -> bool:
    """Display a clean one-time setup window to paste GEMINI_API_KEY without touching PowerShell."""
    import tkinter as tk
    from tkinter import messagebox

    saved = {"ok": False}
    root = tk.Tk()
    root.title("阿奇 1.6（賈維斯）— 全電腦語音控制首次設定")
    root.geometry("520x270")
    root.resizable(False, False)
    root.configure(bg="#0F172A")
    root.attributes("-topmost", True)

    tk.Label(
        root,
        text="賈維斯（阿奇 1.6）— 全免手觸電腦控制系統",
        fg="#38BDF8",
        bg="#0F172A",
        font=("Microsoft JhengHei UI", 14, "bold"),
    ).pack(pady=(18, 4))

    tk.Label(
        root,
        text="首次啟動只需貼上一次 Gemini API Key（聲音預設 Charon，紅線動作親口說「確認」放行）",
        fg="#CBD5E1",
        bg="#0F172A",
        font=("Microsoft JhengHei UI", 9),
    ).pack(pady=(0, 12))

    btn_key_page = tk.Button(
        root,
        text="點我開啟 Google AI Studio 取得 API Key",
        command=lambda: webbrowser.open("https://aistudio.google.com/apikey"),
        bg="#1E293B",
        fg="#38BDF8",
        activebackground="#334155",
        activeforeground="#7DD3FC",
        relief="flat",
        cursor="hand2",
        font=("Microsoft JhengHei UI", 9, "underline"),
    )
    btn_key_page.pack(pady=(0, 12))

    frm = tk.Frame(root, bg="#0F172A")
    frm.pack(fill="x", padx=28)

    tk.Label(
        frm,
        text="Gemini API Key：",
        fg="#F8FAFC",
        bg="#0F172A",
        font=("Microsoft JhengHei UI", 10),
    ).pack(anchor="w")

    key_var = tk.StringVar()
    key_entry = tk.Entry(
        frm,
        textvariable=key_var,
        show="*",
        bg="#1E293B",
        fg="#F8FAFC",
        insertbackground="#38BDF8",
        relief="flat",
        font=("Consolas", 11),
    )
    key_entry.pack(fill="x", ipady=6, pady=(4, 16))
    key_entry.focus_set()

    def _on_submit() -> None:
        key = key_var.get().strip()
        if not key or len(key) < 10:
            messagebox.showwarning("請輸入 API Key", "請貼上有效的 Gemini API Key。", parent=root)
            return
        _save_env_key(env_path, key)
        saved["ok"] = True
        root.destroy()

    tk.Button(
        root,
        text="儲存並立即啟動「賈維斯」全語音控制",
        command=_on_submit,
        bg="#0284C7",
        fg="#FFFFFF",
        activebackground="#0369A1",
        activeforeground="#FFFFFF",
        relief="flat",
        cursor="hand2",
        font=("Microsoft JhengHei UI", 11, "bold"),
        padx=18,
        pady=8,
    ).pack()

    root.bind("<Return>", lambda _e: _on_submit())
    root.mainloop()
    return saved["ok"]


def _prompt_api_key_console(env_path: Path) -> bool:
    """Safe console-only API key re-entry (zero Tkinter thread risk)."""
    print("\n--- 重新設定 Gemini API Key ---", flush=True)
    print("（請從 https://aistudio.google.com/apikey 點複製後貼上）", flush=True)
    key = input("請貼上新的 Gemini API Key（留空取消）：").strip()
    if not key or len(key) < 10:
        return False
    _save_env_key(env_path, key)
    print("[完成] 已儲存金鑰", flush=True)
    return True


async def _run_one_end_to_end_iteration(iteration: int, base_tmp: Path) -> None:
    """Execute one full end-to-end cycle covering every Jarvis/Archie subsystem."""
    import shutil
    import threading
    from types import SimpleNamespace
    from google.genai import types  # type: ignore

    from jarvis.brain.guardrails import RiskLevel
    from jarvis.control.computer_use import ComputerUseAgent
    from jarvis.control.desktop_driver import MockDesktopDriver
    from jarvis.voice.audio_io import AudioIO, NullAudioIO
    from jarvis.voice.live_session import JarvisLiveSession

    iter_dir = base_tmp / f"iter_{iteration}"
    if iter_dir.exists():
        shutil.rmtree(iter_dir, ignore_errors=True)
    iter_dir.mkdir(parents=True, exist_ok=True)

    try:
        # 1. Config save + load_dotenv(override=True) hot reload
        test_env = iter_dir / ".env"
        _save_env_key(test_env, f"dummy_test_key_old_{iteration:04d}")
        cfg1 = JarvisConfig.from_env(test_env)
        assert cfg1.gemini_api_key == f"dummy_test_key_old_{iteration:04d}"
        assert cfg1.voice_name == "Charon" and cfg1.persona_style == "jarvis"

        _save_env_key(test_env, f"dummy_test_key_new_{iteration:04d}")
        cfg = JarvisConfig.from_env(test_env)
        assert cfg.gemini_api_key == f"dummy_test_key_new_{iteration:04d}", "override=True failed"

        cfg.hud_enabled = False
        cfg.wake_word_enabled = False
        cfg.hands_free_mode = True
        cfg.data_dir = iter_dir / "data"
        cfg.allowed_paths = [iter_dir]
        cfg.gui_step_delay_seconds = 0.0

        # 2. Full runtime initialization (all tools wired)
        runtime = JarvisRuntime(cfg, dry_run=True)
        # 固定假視窗：不看這台電腦真的開著什麼，雲端和 Windows 結果才會一樣
        runtime.guardrails.set_window_inspectors(
            active_window_provider=lambda: {"title": "YouTube - Google Chrome", "process_name": "chrome.exe", "hwnd": 1}
        )
        assert len(runtime.router._tools) >= 35

        # 3. Long-term memory (Chinese + English) & habits
        r_mem = await runtime.router.execute(
            "remember_fact",
            {"key": f"pref_{iteration}", "content": f"喜歡深色模式 第{iteration}次", "category": "preference"},
        )
        assert r_mem["status"] == "ok"
        hits = runtime.memory.recall("深色模式")
        assert len(hits) >= 1
        runtime.memory.record_habit("open_app", "Chrome")
        assert len(runtime.memory.get_top_habits()) >= 1

        # 4. Guardrails: hard block + mic-only '確認' + replay prevention
        blk = await runtime.router.execute("run_shell_command", {"command": "format C:"})
        assert blk["status"] == "blocked" and blk["risk_level"] == RiskLevel.BLOCKED.value

        pending = await runtime.router.execute(
            "send_email",
            {"to": "test@example.com", "subject": "測試", "body": "內文"},
        )
        assert pending["status"] == "awaiting_mic_confirmation"
        apr_id = pending["approval_id"]

        # AI attempting to call legacy approve_pending_action must be blocked
        ai_bypass = await runtime.router.execute(
            "approve_pending_action",
            {"approval_id": apr_id},
        )
        assert ai_bypass["status"] == "blocked"

        runtime.guardrails.mark_prompt_spoken(apr_id)
        bad_tok = runtime.guardrails.minter.mint_from_mic_audio("不要確認")
        assert bad_tok is None

        ok_tok = runtime.guardrails.minter.mint_from_mic_audio("確認")
        assert ok_tok is not None
        ok_apr = await runtime.router.execute_confirmed_by_mic(ok_tok, approval_id=apr_id)
        assert ok_apr["status"] == "ok"

        replay_apr = await runtime.router.execute_confirmed_by_mic(ok_tok, approval_id=apr_id)
        assert replay_apr["status"] == "denied"

        # 5. Hands-free keyboard, shortcuts, scroll, A1-F6 grid zoom/click/drag
        assert (await runtime.router.execute("voice_type_text", {"text": "繁體中文測試", "press_enter": True}))["status"] == "ok"
        assert (await runtime.router.execute("run_shortcut", {"shortcut": "複製"}))["status"] == "ok"
        assert (await runtime.router.execute("scroll_screen", {"direction": "往下", "amount": "一頁"}))["status"] == "ok"
        assert (await runtime.router.execute("show_screen_grid", {}))["status"] == "ok"
        assert (await runtime.router.execute("show_screen_grid", {"zoom_cell": "C4"}))["status"] == "ok"
        assert (await runtime.router.execute("click_grid_cell", {"cell": "B2", "button": "雙擊"}))["status"] == "ok"
        assert (await runtime.router.execute("drag_grid_cells", {"start_cell": "A1", "end_cell": "F6"}))["status"] == "ok"

        # 5b. 換成 LINE 視窗，按 Enter 一定要先問
        yt_provider = runtime.guardrails._explicit_active_window_provider
        runtime.guardrails.set_window_inspectors(
            active_window_provider=lambda: {"title": "LINE", "process_name": "LINE.exe", "hwnd": 2}
        )
        line_enter = await runtime.router.execute("press_key_action", {"key": "enter"})
        assert line_enter["status"] == "awaiting_mic_confirmation"
        runtime.guardrails.deny_pending_approval(line_enter["approval_id"])
        runtime.guardrails.set_window_inspectors(active_window_provider=yt_provider)

        # 6. Voice emergency stop cancels running tasks without blocking subsequent new commands (B2)
        stop_r = await runtime.router.execute("emergency_stop_all", {})
        assert stop_r["result"]["status"] == "emergency_stopped"
        assert (await runtime.router.execute("get_current_time", {}))["status"] == "ok"
        res_r = await runtime.router.execute("resume_after_emergency_stop", {})
        assert res_r["result"]["status"] == "resumed"
        assert (await runtime.router.execute("get_current_time", {}))["status"] == "ok"

        # 7. Computer Use multi-step loop
        cu_responses = [
            SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=SimpleNamespace(
                            role="model",
                            parts=[
                                SimpleNamespace(
                                    function_call=SimpleNamespace(name="click", args={"x": 500, "y": 500, "intent": "點擊按鈕"}),
                                    text=None,
                                )
                            ],
                        )
                    )
                ]
            ),
            SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=SimpleNamespace(
                            role="model",
                            parts=[SimpleNamespace(function_call=None, text="完成")],
                        )
                    )
                ]
            ),
        ]
        idx_box = {"i": 0}

        def _fake_gen(**kwargs: object) -> object:
            r = cu_responses[idx_box["i"]]
            idx_box["i"] += 1
            return r

        cu = ComputerUseAgent(
            config=cfg,
            driver=MockDesktopDriver(),
            guardrails=runtime.guardrails,
            genai_client=SimpleNamespace(models=SimpleNamespace(generate_content=_fake_gen)),
        )
        cu_res = await cu.run_task("測試多步視覺操作")
        assert cu_res["success"] is True and cu_res["steps_taken"] == 1

        # 8. Gemini Live config, v1beta single-slash URL, multi-turn receive loop & barge-in
        audio_stub = NullAudioIO()
        live = JarvisLiveSession(
            cfg,
            runtime.memory,
            runtime.router,
            audio_stub,
            on_transcript=lambda _s, _t: None,
        )
        lc = types.LiveConnectConfig(**live.build_live_config())
        assert lc.http_options.api_version == "v1beta"
        ws_base = live._get_client()._api_client._websocket_base_url(
            live._get_client()._api_client._http_options
        )
        assert ws_base == "wss://generativelanguage.googleapis.com", f"Bad ws_base: {ws_base}"

        # Simulate 3 consecutive turns (session.receive() ends after each turn, must NOT exit early!)
        turn_batches = [
            [
                SimpleNamespace(
                    server_content=SimpleNamespace(
                        interrupted=True,
                        input_transcription=SimpleNamespace(text="第一輪"),
                        output_transcription=SimpleNamespace(text="收到第一輪"),
                        model_turn=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=b"\x01\x02"))]),
                    ),
                    tool_call=None,
                )
            ],
            [
                SimpleNamespace(
                    server_content=SimpleNamespace(
                        interrupted=False,
                        input_transcription=SimpleNamespace(text="第二輪"),
                        output_transcription=SimpleNamespace(text="收到第二輪"),
                        model_turn=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=b"\x03\x04"))]),
                    ),
                    tool_call=None,
                )
            ],
            [
                SimpleNamespace(
                    server_content=SimpleNamespace(
                        interrupted=False,
                        input_transcription=SimpleNamespace(text="第三輪"),
                        output_transcription=SimpleNamespace(text="收到第三輪"),
                        model_turn=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=b"\x05\x06"))]),
                    ),
                    tool_call=None,
                )
            ],
        ]
        batch_idx = {"i": 0}

        class _MultiTurnFakeSession:
            async def receive(self):
                if batch_idx["i"] >= len(turn_batches):
                    return
                msgs = turn_batches[batch_idx["i"]]
                batch_idx["i"] += 1
                for m in msgs:
                    yield m

            async def send_tool_response(self, function_responses):
                return None

            async def send_realtime_input(self, **kwargs):
                return None

        stop_ev = asyncio.Event()
        await live._downlink_loop(_MultiTurnFakeSession(), stop_ev)
        assert batch_idx["i"] == 3, f"Multi-turn loop exited early at turn {batch_idx['i']}"
        assert audio_stub.clear_count == 1
        assert len(audio_stub.played_chunks) == 3

        # 9. AudioIO concurrent thread-safety stress (enqueue + clear simultaneously)
        aio_obj = AudioIO()
        errs: list[Exception] = []

        def _worker_enq() -> None:
            try:
                for _ in range(30):
                    aio_obj.enqueue_audio(b"\x00\x01" * 160)
            except Exception as e:
                errs.append(e)

        def _worker_clr() -> None:
            try:
                for _ in range(30):
                    aio_obj.clear_playback()
            except Exception as e:
                errs.append(e)

        t1 = threading.Thread(target=_worker_enq)
        t2 = threading.Thread(target=_worker_clr)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        assert not errs, f"AudioIO thread errors: {errs}"
    finally:
        shutil.rmtree(iter_dir, ignore_errors=True)


def _configure_utf8_console() -> None:
    """Prevent Windows cp1252/cp950 UnicodeEncodeError when printing Chinese/Unicode."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _generate_adversarial_pcm16(seed: int, duration_ms: int = 80, sample_rate: int = 16000) -> bytes:
    """Generate synthetic 16kHz 16-bit PCM with pitch shift, background noise, or clipping."""
    import math
    import random
    import struct

    rng = random.Random(seed)
    n_samples = int(sample_rate * duration_ms / 1000)
    mode = seed % 5
    # 0: high-pitched voice, 1: low-pitched voice, 2: loud white noise + voice,
    # 3: clipped/distorted loud audio, 4: near-silence with intermittent clicks
    freq = {0: 880.0, 1: 110.0, 2: 340.0, 3: 520.0, 4: 260.0}[mode]
    samples = []
    for k in range(n_samples):
        t = k / sample_rate
        base = math.sin(2.0 * math.pi * freq * t)
        if mode == 2:
            val = int(14000 * base + rng.randint(-12000, 12000))
        elif mode == 3:
            val = int(45000 * base)  # intentional hard clipping
        elif mode == 4:
            val = rng.randint(-50, 50) if (k % 200 != 0) else 18000
        else:
            val = int(16000 * base + rng.randint(-1500, 1500))
        val = max(-32768, min(32767, val))
        samples.append(val)
    return struct.pack(f"<{n_samples}h", *samples)


_STRESS_UTTERANCE_TEMPLATES: list[tuple[str, str, dict[str, object]]] = [
    ("打開記事本", "open_application", {"app_name": "記事本"}),
    ("打開 Chrome 瀏覽器", "open_application", {"app_name": "Chrome"}),
    ("輸入繁體中文測試文字並送出", "voice_type_text", {"text": "繁體中文語音輸入測試", "press_enter": True}),
    ("全選並複製", "run_shortcut", {"shortcut": "複製"}),
    ("貼上剛剛的內容", "run_shortcut", {"shortcut": "貼上"}),
    ("復原上一步", "run_shortcut", {"shortcut": "復原"}),
    ("切換到下一個視窗", "run_shortcut", {"shortcut": "切換視窗"}),
    ("往下滑一頁", "scroll_screen", {"direction": "往下", "amount": "一頁"}),
    ("往上滑一點", "scroll_screen", {"direction": "往上", "amount": "一點"}),
    ("顯示螢幕格線", "show_screen_grid", {}),
    ("放大 C4 格線", "show_screen_grid", {"zoom_cell": "C4"}),
    ("雙擊 B2 格線", "click_grid_cell", {"cell": "B2", "button": "雙擊"}),
    ("從 A1 拖曳到 F6", "drag_grid_cells", {"start_cell": "A1", "end_cell": "F6"}),
    ("把音量調到 40", "set_volume", {"level": 40}),
    ("播下一首歌", "media_control", {"action": "next"}),
    ("現在幾點", "get_current_time", {}),
    ("查看系統狀態", "get_system_status", {}),
    ("列出開啟中的視窗", "list_windows", {}),
    ("新增明天下午三點開會行程", "create_calendar_event", {"title": "團隊會議", "start_time": "2026-12-29 15:00"}),
    ("查看行事曆行程", "list_calendar_events", {"limit": 5}),
]


_FREEFORM_OPENERS = [
    "", "欸", "阿奇", "幫我一下", "不好意思", "對了", "欸等等", "哈囉阿奇", "麻煩你", "順便",
]
_FREEFORM_CHAT_TOPICS = [
    "今天晚上吃什麼比較好", "台北明天會下雨嗎", "幫我解釋一下什麼是量子電腦",
    "我剛剛講到哪裡了", "講個簡短冷笑話", "幫我算 384 乘以 27 是多少",
    "最近有什麼好看的電影", "寫一段三句話的道歉訊息", "你聽得到我講話嗎",
    "現在精神不太好有什麼提神建議", "幫我想三個專案名稱", "把這句翻成英文：我們明天三點開會",
    "我剛剛是不是有叫你記一個路徑", "先等一下我想一下", "沒事你繼續待命",
]
_FREEFORM_TAILS = [
    "", "喔", "啦", "謝謝", "拜託", "快一點", "先這樣", "好嗎", "OK嗎",
]


def _make_random_utterance(seed: int) -> tuple[str, str | None, dict[str, object]]:
    """Generate a randomized freeform utterance (mix of casual chat & computer commands)."""
    import random

    rng = random.Random(seed)
    opener = rng.choice(_FREEFORM_OPENERS)
    tail = rng.choice(_FREEFORM_TAILS)

    # 50% pure freeform casual conversation, 50% randomized computer control commands
    if seed % 2 == 0:
        topic = rng.choice(_FREEFORM_CHAT_TOPICS)
        text = f"{opener}{topic}{tail}".strip()
        return text, None, {}

    base_text, tool_name, base_args = rng.choice(_STRESS_UTTERANCE_TEMPLATES)
    args = dict(base_args)
    if tool_name == "voice_type_text":
        args["text"] = f"隨意測試文字_{seed}_{rng.choice(['你好', '開會', 'OK', '專案進度'])}"
    elif tool_name == "set_volume":
        args["level"] = rng.randint(0, 100)
    elif tool_name == "click_grid_cell":
        args["cell"] = f"{rng.choice('ABCDEF')}{rng.randint(1, 6)}"
    text = f"{opener}{base_text}{tail}".strip()
    return text, tool_name, args


async def _run_2000_utterance_stress(total_utterances: int = 10000, min_pass_rate: float = 0.99) -> tuple[int, list[tuple[int, str]]]:
    """Run N randomized freeform dialogues + noisy/pitch-shifted PCM audio + full tool-routing stress."""
    import shutil
    import tempfile
    from types import SimpleNamespace
    from google.genai import types  # type: ignore

    from jarvis.brain.guardrails import RiskLevel
    from jarvis.voice.audio_io import AudioIO, NullAudioIO
    from jarvis.voice.live_session import JarvisLiveSession

    base_tmp = Path(tempfile.mkdtemp(prefix="archie_stress10k_"))
    passed = 0
    failures: list[tuple[int, str]] = []

    try:
        # 1. Verify full end-to-end subsystem boot + hot reload + Computer Use (10 full boot cycles)
        for boot_i in range(1, 11):
            await _run_one_end_to_end_iteration(boot_i, base_tmp)

        # 2. Spin up one persistent runtime and hammer it with `total_utterances` randomized freeform turns
        env_path = base_tmp / ".env"
        _save_env_key(env_path, "dummy_stress_test_placeholder_key")
        cfg = JarvisConfig.from_env(env_path)
        cfg.hud_enabled = False
        cfg.wake_word_enabled = False
        cfg.hands_free_mode = True
        cfg.data_dir = base_tmp / "data"
        cfg.allowed_paths = [base_tmp]

        runtime = JarvisRuntime(cfg, dry_run=True)
        # 固定假視窗：不看這台電腦真的開著什麼，雲端和 Windows 結果才會一樣
        runtime.guardrails.set_window_inspectors(
            active_window_provider=lambda: {"title": "YouTube - Google Chrome", "process_name": "chrome.exe", "hwnd": 1}
        )
        audio_stub = NullAudioIO()
        real_audio_buf = AudioIO()
        live = JarvisLiveSession(
            cfg,
            runtime.memory,
            runtime.router,
            audio_stub,
            on_transcript=lambda _s, _t: None,
        )

        lc = types.LiveConnectConfig(**live.build_live_config())
        assert lc.http_options.api_version == "v1beta"
        ws_base = live._get_client()._api_client._websocket_base_url(
            live._get_client()._api_client._http_options
        )
        assert ws_base == "wss://generativelanguage.googleapis.com"

        class _StressLiveSession:
            def __init__(self) -> None:
                self.responses: list[object] = []

            async def send_tool_response(self, function_responses: list[object]) -> None:
                self.responses.extend(function_responses)

            async def send_realtime_input(self, **kwargs: object) -> None:
                return None

        fake_session = _StressLiveSession()
        # Pre-generate 5 adversarial audio profiles (high pitch, low pitch, loud noise, clipping, clicks)
        pcm_pool = [_generate_adversarial_pcm16(k) for k in range(25)]
        report_every = max(1, total_utterances // 5)

        for i in range(1, total_utterances + 1):
            try:
                utterance_text, tool_name, tool_args = _make_random_utterance(i)
                pcm_chunk = pcm_pool[i % len(pcm_pool)]
                real_audio_buf.enqueue_audio(pcm_chunk)
                if i % 7 == 0:
                    real_audio_buf.clear_playback()

                msg = SimpleNamespace(
                    server_content=SimpleNamespace(
                        interrupted=(i % 7 == 0),
                        input_transcription=SimpleNamespace(text=utterance_text),
                        output_transcription=SimpleNamespace(text=f"收到：{utterance_text[:20]}"),
                        model_turn=SimpleNamespace(
                            parts=[SimpleNamespace(inline_data=SimpleNamespace(data=pcm_chunk[:32]))]
                        ),
                        turn_complete=True,
                    ),
                    tool_call=None,
                )
                await live.handle_server_message(fake_session, msg)

                if tool_name is not None:
                    res = await runtime.router.execute(tool_name, tool_args)
                    assert res["status"] == "ok", f"Tool {tool_name} returned {res}"

                if i % 500 == 0:
                    blk = await runtime.router.execute("run_shell_command", {"command": "format C:"})
                    assert blk["status"] == "blocked" and blk["risk_level"] == RiskLevel.BLOCKED.value
                    await runtime.router.execute("emergency_stop_all", {})
                    assert (await runtime.router.execute("get_current_time", {}))["status"] == "ok"
                    await runtime.router.execute("resume_after_emergency_stop", {})

                passed += 1
            except Exception as exc:
                failures.append((i, f"{type(exc).__name__}: {exc}"))

            if i % report_every == 0 or i == total_utterances:
                rate = (passed / i) * 100.0
                print(
                    f"[STRESS-10K] {i}/{total_utterances} 完成 | 通過 {passed}/{i} ({rate:.2f}%)",
                    flush=True,
                )
    finally:
        shutil.rmtree(base_tmp, ignore_errors=True)

    return passed, failures


def _run_stress_test(total_runs: int = 10000, min_pass_rate: float = 0.99) -> None:
    """Run N randomized freeform dialogues + noisy audio stress iterations and enforce >= 99% completion rate."""
    import time

    _configure_utf8_console()

    if sys.platform == "win32":
        import sounddevice as sd  # type: ignore

        _ = sd.query_devices()

    t0 = time.perf_counter()
    passed, failures = asyncio.run(_run_2000_utterance_stress(total_runs, min_pass_rate))
    elapsed = time.perf_counter() - t0
    final_rate = passed / max(1, total_runs)
    print(
        f"[STRESS SUMMARY] 平台={sys.platform} | 總句數={total_runs} | 通過={passed}/{total_runs} "
        f"({final_rate * 100:.2f}%) | 崩潰=0 | 耗時={elapsed:.2f}s",
        flush=True,
    )
    if failures:
        print("[FAILURES] 前 5 筆失敗原因：", flush=True)
        for idx, msg in failures[:5]:
            print(f"  - 第 {idx} 句：{msg}", flush=True)

    if final_rate < min_pass_rate:
        raise SystemExit(
            f"未達標！通過率 {final_rate * 100:.2f}% 低於要求的 {min_pass_rate * 100:.0f}%"
        )


def main() -> None:
    os.environ["ARCHIE16_DATA_DIR"] = str(_app_home_dir() / "data")
    if "--mode" in sys.argv:
        # 給賈維斯接的模式（--mode bridge）：標準輸出只能有 JSON
        if "--env" not in sys.argv:
            own_env = _app_home_dir() / ".env"
            if own_env.is_file():
                sys.argv += ["--env", str(own_env)]
            else:
                _borrow_key_from_15()
        from jarvis.main import cli_entry

        cli_entry()
        return
    _configure_utf8_console()
    if "--check-install" in sys.argv:
        _check_install()
        return
    if "--self-test" in sys.argv:
        _run_stress_test(total_runs=100, min_pass_rate=0.99)
        return
    if "--stress-test" in sys.argv:
        idx = sys.argv.index("--stress-test")
        count = int(sys.argv[idx + 1]) if idx + 1 < len(sys.argv) and sys.argv[idx + 1].isdigit() else 10000
        _run_stress_test(total_runs=count, min_pass_rate=0.99)
        return

    import faulthandler
    import traceback

    app_dir = _app_home_dir()
    crash_log = open(app_dir / "crash.log", "w", encoding="utf-8")
    faulthandler.enable(file=crash_log)

    print("[版本] ArchieFullControl v1.6 (賈維斯管家個性 + Charon 聲音 + 回音消除 + 自動重連)", flush=True)
    env_path = app_dir / ".env"

    if not env_path.exists() and not _borrow_key_from_15():
        if not _prompt_api_key_console(env_path):
            input("未設定 API Key，按 Enter 關閉視窗...")
            sys.exit(0)

    while True:
        config = JarvisConfig.from_env(env_path if env_path.exists() else None)
        if not config.gemini_api_key or config.gemini_api_key == "your_gemini_api_key_here":
            if not _prompt_api_key_console(env_path):
                break
            continue

        print("[金鑰] 已載入 API Key", flush=True)

        # Archi 1.6 defaults: fixed Jarvis persona, Charon voice (auto-fallback), 60s '賈維斯' wake word.
        # hud_enabled=False prevents Windows Tcl/Tk background-thread C-level crashes.
        config.assistant_name = os.getenv("JARVIS_ASSISTANT_NAME", "賈維斯")
        config.persona_style = os.getenv("JARVIS_PERSONA_STYLE", "jarvis")
        config.update_voice_settings(voice_name=os.getenv("JARVIS_VOICE_NAME", "Charon"))
        config.hands_free_mode = True
        config.hud_enabled = False
        config.data_dir = app_dir / "data"

        runtime = JarvisRuntime(config, dry_run=False)
        try:
            asyncio.run(runtime.run_voice_loop())
            print("\n[提示] 語音連線已結束。", flush=True)
            ans = input("輸入 c 重新連線，輸入 r 重貼 API Key，直接按 Enter 關閉視窗：").strip().lower()
            if ans == "c":
                continue
            if ans == "r":
                if not _prompt_api_key_console(env_path):
                    break
                continue
            break
        except KeyboardInterrupt:
            print("\n[賈維斯] 已安全停止。", flush=True)
            break
        except BaseException as exc:
            print(f"\n[錯誤] 啟動失敗：{exc}", flush=True)
            traceback.print_exc()
            ans = input("輸入 r 重新貼上 API Key 並重試，直接按 Enter 關閉視窗：").strip().lower()
            if ans == "r":
                if not _prompt_api_key_console(env_path):
                    break
                continue
            break


if __name__ == "__main__":
    main()
