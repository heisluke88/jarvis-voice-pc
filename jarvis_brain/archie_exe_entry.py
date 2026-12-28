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
    home = Path.home() / ".archie_voice_pc"
    home.mkdir(parents=True, exist_ok=True)
    return home


def _save_env_key(env_path: Path, api_key: str, passphrase: str) -> None:
    lines = [
        f"GEMINI_API_KEY={api_key.strip()}",
        "JARVIS_ASSISTANT_NAME=阿奇",
        "JARVIS_PERSONA_STYLE=neutral",
        "JARVIS_VOICE_NAME=Aoede",
        "JARVIS_WAKE_WORD_ENABLED=false",
        "JARVIS_HANDS_FREE_MODE=true",
        f"JARVIS_VOICE_PASSPHRASE={passphrase.strip() or '阿奇授權'}",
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
    root.title("阿奇 — 全電腦語音控制首次設定")
    root.geometry("520x320")
    root.resizable(False, False)
    root.configure(bg="#0F172A")
    root.attributes("-topmost", True)

    tk.Label(
        root,
        text="阿奇 — 全免手觸電腦控制系統",
        fg="#38BDF8",
        bg="#0F172A",
        font=("Microsoft JhengHei UI", 14, "bold"),
    ).pack(pady=(18, 4))

    tk.Label(
        root,
        text="首次啟動只需貼上一次 Gemini API Key（Ultra 訂戶可免費領每月抵用金）",
        fg="#CBD5E1",
        bg="#0F172A",
        font=("Microsoft JhengHei UI", 9),
    ).pack(pady=(0, 12))

    btn_key_page = tk.Button(
        root,
        text="點我開啟 Google AI Studio 領抵用金 / 取得 API Key",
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
    key_entry.pack(fill="x", ipady=6, pady=(4, 10))
    key_entry.focus_set()

    tk.Label(
        frm,
        text="高風險操作語音口令（刪檔 / 寄信 / 關機時口頭確認用）：",
        fg="#F8FAFC",
        bg="#0F172A",
        font=("Microsoft JhengHei UI", 9),
    ).pack(anchor="w")

    pass_var = tk.StringVar(value="阿奇授權")
    pass_entry = tk.Entry(
        frm,
        textvariable=pass_var,
        bg="#1E293B",
        fg="#F8FAFC",
        insertbackground="#38BDF8",
        relief="flat",
        font=("Microsoft JhengHei UI", 10),
    )
    pass_entry.pack(fill="x", ipady=5, pady=(4, 14))

    def _on_submit() -> None:
        key = key_var.get().strip()
        if not key or len(key) < 10:
            messagebox.showwarning("請輸入 API Key", "請貼上有效的 Gemini API Key。", parent=root)
            return
        _save_env_key(env_path, key, pass_var.get())
        saved["ok"] = True
        root.destroy()

    tk.Button(
        root,
        text="儲存並立即啟動「阿奇」全語音控制",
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
    _save_env_key(env_path, key, "阿奇授權")
    print(f"[完成] 已儲存金鑰（尾碼 ...{key[-4:]}）", flush=True)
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
        _save_env_key(test_env, f"AQ.test_key_old_{iteration:04d}", "口令A")
        cfg1 = JarvisConfig.from_env(test_env)
        assert cfg1.gemini_api_key == f"AQ.test_key_old_{iteration:04d}"

        _save_env_key(test_env, f"AQ.test_key_new_{iteration:04d}", "阿奇授權")
        cfg = JarvisConfig.from_env(test_env)
        assert cfg.gemini_api_key == f"AQ.test_key_new_{iteration:04d}", "override=True failed"

        cfg.hud_enabled = False
        cfg.wake_word_enabled = False
        cfg.hands_free_mode = True
        cfg.voice_confirm_passphrase = "阿奇授權"
        cfg.data_dir = iter_dir / "data"
        cfg.allowed_paths = [iter_dir]
        cfg.gui_step_delay_seconds = 0.0

        # 2. Full runtime initialization (all tools wired)
        runtime = JarvisRuntime(cfg, dry_run=True)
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

        # 4. Guardrails: hard block + hands-free voice passphrase + replay prevention
        blk = await runtime.router.execute("run_shell_command", {"command": "format C:"})
        assert blk["status"] == "blocked" and blk["risk_level"] == RiskLevel.BLOCKED.value

        pending = await runtime.router.execute(
            "send_email",
            {"to": "test@example.com", "subject": "測試", "body": "內文"},
        )
        assert pending["status"] == "awaiting_voice_passphrase"
        apr_id = pending["approval_id"]

        bad_apr = await runtime.router.execute(
            "approve_pending_action",
            {"approval_id": apr_id, "passphrase": "錯的口令"},
        )
        assert bad_apr["result"]["status"] == "denied"

        ok_apr = await runtime.router.execute(
            "approve_pending_action",
            {"approval_id": apr_id, "passphrase": "阿奇授權"},
        )
        assert ok_apr["result"]["status"] == "ok"

        replay_apr = await runtime.router.execute(
            "approve_pending_action",
            {"approval_id": apr_id, "passphrase": "阿奇授權"},
        )
        assert replay_apr["result"]["status"] == "denied"

        # 5. Hands-free keyboard, shortcuts, scroll, A1-F6 grid zoom/click/drag
        assert (await runtime.router.execute("voice_type_text", {"text": "繁體中文測試", "press_enter": True}))["status"] == "ok"
        assert (await runtime.router.execute("run_shortcut", {"shortcut": "複製"}))["status"] == "ok"
        assert (await runtime.router.execute("scroll_screen", {"direction": "往下", "amount": "一頁"}))["status"] == "ok"
        assert (await runtime.router.execute("show_screen_grid", {}))["status"] == "ok"
        assert (await runtime.router.execute("show_screen_grid", {"zoom_cell": "C4"}))["status"] == "ok"
        assert (await runtime.router.execute("click_grid_cell", {"cell": "B2", "button": "雙擊"}))["status"] == "ok"
        assert (await runtime.router.execute("drag_grid_cells", {"start_cell": "A1", "end_cell": "F6"}))["status"] == "ok"

        # 6. Voice emergency stop & resume
        stop_r = await runtime.router.execute("emergency_stop_all", {})
        assert stop_r["result"]["status"] == "emergency_stopped"
        assert (await runtime.router.execute("get_current_time", {}))["status"] == "halted"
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


def _run_stress_test(total_runs: int = 100, min_pass_rate: float = 0.99) -> None:
    """Run N full end-to-end iterations and enforce >= 99% completion rate."""
    import shutil
    import tempfile
    import time

    # On Windows, strictly verify sounddevice + PortAudio load cleanly inside the PyInstaller bundle
    if sys.platform == "win32":
        import sounddevice as sd  # type: ignore

        _ = sd.query_devices()

    base_tmp = Path(tempfile.mkdtemp(prefix="archie_stress_"))
    passed = 0
    failures: list[tuple[int, str]] = []
    t0 = time.perf_counter()

    try:
        for i in range(1, total_runs + 1):
            try:
                asyncio.run(_run_one_end_to_end_iteration(i, base_tmp))
                passed += 1
            except Exception as exc:
                failures.append((i, f"{type(exc).__name__}: {exc}"))
            if i % 20 == 0 or i == total_runs:
                rate = (passed / i) * 100.0
                print(f"[STRESS] {i}/{total_runs} 完成 | 通過 {passed}/{i} ({rate:.1f}%)", flush=True)
    finally:
        shutil.rmtree(base_tmp, ignore_errors=True)

    elapsed = time.perf_counter() - t0
    final_rate = passed / max(1, total_runs)
    print(
        f"[STRESS SUMMARY] 平台={sys.platform} | 通過={passed}/{total_runs} "
        f"({final_rate * 100:.2f}%) | 耗時={elapsed:.2f}s",
        flush=True,
    )
    if failures:
        print("[FAILURES] 前 5 筆失敗原因：", flush=True)
        for idx, msg in failures[:5]:
            print(f"  - 第 {idx} 次：{msg}", flush=True)

    if final_rate < min_pass_rate:
        raise SystemExit(
            f"未達標！通過率 {final_rate * 100:.2f}% 低於要求的 {min_pass_rate * 100:.0f}%"
        )


def main() -> None:
    if "--self-test" in sys.argv:
        _run_stress_test(total_runs=1, min_pass_rate=1.0)
        return
    if "--stress-test" in sys.argv:
        idx = sys.argv.index("--stress-test")
        count = int(sys.argv[idx + 1]) if idx + 1 < len(sys.argv) and sys.argv[idx + 1].isdigit() else 100
        _run_stress_test(total_runs=count, min_pass_rate=0.99)
        return

    import faulthandler
    import traceback

    app_dir = _app_home_dir()
    crash_log = open(app_dir / "crash.log", "w", encoding="utf-8")
    faulthandler.enable(file=crash_log)

    print("[版本] ArchieFullControl v1.4 (zero-Tkinter-crash + thread-safe audio)", flush=True)
    env_path = app_dir / ".env"

    if not env_path.exists() and not os.getenv("GEMINI_API_KEY"):
        if not _prompt_api_key_console(env_path):
            input("未設定 API Key，按 Enter 關閉視窗...")
            sys.exit(0)

    while True:
        config = JarvisConfig.from_env(env_path if env_path.exists() else None)
        if not config.gemini_api_key or config.gemini_api_key == "your_gemini_api_key_here":
            if not _prompt_api_key_console(env_path):
                break
            continue

        tail = config.gemini_api_key[-4:] if len(config.gemini_api_key) >= 4 else "????"
        print(f"[金鑰] 已載入 API Key（尾碼 ...{tail}）", flush=True)

        # Full-power neutral Archie defaults for 1-click launcher.
        # hud_enabled=False prevents Windows Tcl/Tk background-thread C-level crashes.
        config.assistant_name = os.getenv("JARVIS_ASSISTANT_NAME", "阿奇")
        config.persona_style = os.getenv("JARVIS_PERSONA_STYLE", "neutral")
        config.voice_name = os.getenv("JARVIS_VOICE_NAME", "Aoede")
        config.wake_word_enabled = False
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
            print("\n[阿奇] 已安全停止。", flush=True)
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
