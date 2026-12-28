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


def _run_exe_self_test() -> None:
    """Run an automated self-test inside the compiled Windows .exe before release."""
    from google.genai import types  # type: ignore
    from jarvis.voice.audio_io import NullAudioIO
    from jarvis.voice.live_session import JarvisLiveSession

    app_dir = _app_home_dir()
    test_env = app_dir / ".env.selftest"
    _save_env_key(test_env, "test-key-first-1111", "口令A")
    cfg1 = JarvisConfig.from_env(test_env)
    assert cfg1.gemini_api_key == "test-key-first-1111"

    # Verify load_dotenv(override=True) replaces old key immediately in the same process
    _save_env_key(test_env, "test-key-second-2222", "口令B")
    cfg2 = JarvisConfig.from_env(test_env)
    assert cfg2.gemini_api_key == "test-key-second-2222", "override=True failed!"
    test_env.unlink(missing_ok=True)

    cfg2.hud_enabled = False
    cfg2.wake_word_enabled = False
    cfg2.data_dir = app_dir / "selftest_data"
    runtime = JarvisRuntime(cfg2, dry_run=True)
    assert len(runtime.router._tools) >= 35, f"Too few tools: {len(runtime.router._tools)}"

    # Verify LiveConnectConfig and single-slash v1beta WebSocket base URL
    live = JarvisLiveSession(cfg2, runtime.memory, runtime.router, NullAudioIO())
    lc = types.LiveConnectConfig(**live.build_live_config())
    assert lc.http_options.api_version == "v1beta"
    ws_base = live._get_client()._api_client._websocket_base_url(
        live._get_client()._api_client._http_options
    )
    assert ws_base == "wss://generativelanguage.googleapis.com", f"Bad ws_base: {ws_base}"

    # Verify sounddevice module imports cleanly inside PyInstaller bundle
    import sounddevice as sd  # type: ignore

    _ = sd.query_devices()
    print(
        f"[SELF-TEST PASS] v1.4 EXE verified on {sys.platform}: "
        f"{len(runtime.router._tools)} tools, ws={ws_base}, override=True OK",
        flush=True,
    )


def main() -> None:
    if "--self-test" in sys.argv:
        _run_exe_self_test()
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
