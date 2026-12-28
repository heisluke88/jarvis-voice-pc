"""J.A.R.V.I.S. Brain main entry point (100% hands-free voice mode, HUD overlay, and text console)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from jarvis.brain.guardrails import GuardrailEngine
from jarvis.brain.memory import MemoryStore
from jarvis.brain.persona import build_jarvis_system_prompt
from jarvis.brain.router import TaskRouter
from jarvis.config import JarvisConfig
from jarvis.control.computer_use import ComputerUseAgent
from jarvis.control.desktop_driver import MockDesktopDriver, WindowsDesktopDriver
from jarvis.control.hands_free import HandsFreeInputController
from jarvis.control.screen_grid import HandsFreeOverlay, ScreenGridMapper
from jarvis.control.windows_sys import WindowsSystemController
from jarvis.services.calendar_mail import CalendarMailService
from jarvis.services.media import MediaController
from jarvis.services.registry import register_all_tools
from jarvis.services.smart_home import SmartHomeService
from jarvis.voice.audio_io import AudioIO
from jarvis.voice.live_session import JarvisLiveSession
from jarvis.voice.wake_word import WakeWordDetector


class JarvisRuntime:
    """Assembles every layer of J.A.R.V.I.S. Brain into one cohesive hands-free runtime."""

    def __init__(self, config: JarvisConfig, dry_run: bool = False) -> None:
        self.config = config
        self.config.ensure_dirs()
        self.dry_run = dry_run
        self.emergency_stop_event = asyncio.Event()

        self.memory = MemoryStore(config.memory_db_path)
        self.guardrails = GuardrailEngine(
            audit_db_path=config.audit_db_path,
            allowed_paths=config.allowed_paths,
            hands_free_mode=config.hands_free_mode,
            voice_confirm_passphrase=config.voice_confirm_passphrase,
        )
        self.router = TaskRouter(
            guardrails=self.guardrails,
            emergency_stop_event=self.emergency_stop_event,
            progress_interval_seconds=config.default_progress_interval_seconds,
        )
        self.windows_sys = WindowsSystemController(memory=self.memory, dry_run=dry_run)
        self.driver = MockDesktopDriver() if (dry_run or sys.platform != "win32") else WindowsDesktopDriver()
        sw, sh = self.driver.screen_size()
        self.overlay = HandsFreeOverlay(
            ScreenGridMapper(screen_width=sw, screen_height=sh),
            enabled=config.hud_enabled and not dry_run,
        )
        self.hands_free = HandsFreeInputController(
            config=config,
            driver=self.driver,
            overlay=self.overlay,
        )
        self.computer_use = ComputerUseAgent(
            config=config,
            driver=self.driver,
            guardrails=self.guardrails,
            emergency_stop_event=self.emergency_stop_event,
        )
        self.media = MediaController(dry_run=dry_run)
        self.calendar_mail = CalendarMailService(
            db_path=config.data_dir / "jarvis_calendar.db",
            google_credentials_file=config.google_credentials_file,
            google_token_file=config.google_token_file,
        )
        self.smart_home = SmartHomeService(
            base_url=config.home_assistant_url,
            token=config.home_assistant_token,
        )

        register_all_tools(
            self.router,
            memory=self.memory,
            windows_sys=self.windows_sys,
            hands_free=self.hands_free,
            computer_use=self.computer_use,
            media=self.media,
            calendar_mail=self.calendar_mail,
            smart_home=self.smart_home,
        )

    def _start_emergency_hotkey_listener(self, loop: asyncio.AbstractEventLoop) -> Any:
        """Optional fallback hotkey Ctrl+Alt+Shift+Esc (in addition to voice '全部停下來')."""
        if sys.platform != "win32":
            return None
        try:
            from pynput import keyboard  # type: ignore

            def _trigger_stop() -> None:
                print("\n[緊急停止] 已觸發緊急中止熱鍵！正在停止所有背景與 GUI 任務...", flush=True)
                self.overlay.set_status("J.A.R.V.I.S. 緊急停止中")
                loop.call_soon_threadsafe(self.router.cancel_all)

            listener = keyboard.GlobalHotKeys({"<ctrl>+<alt>+<shift>+<esc>": _trigger_stop})
            listener.start()
            return listener
        except Exception:
            return None

    async def run_voice_loop(self) -> None:
        """Run 100% hands-free Jarvis with offline wake-word standby and live HUD."""
        if not self.config.gemini_api_key or self.config.gemini_api_key == "your_gemini_api_key_here":
            raise SystemExit(
                "尚未設定 GEMINI_API_KEY。請複製 .env.example 為 .env 並填入你的 Gemini API Key。"
            )

        loop = asyncio.get_running_loop()
        audio_io = AudioIO(
            input_rate=self.config.input_sample_rate,
            output_rate=self.config.output_sample_rate,
            channels=self.config.audio_channels,
            chunk_ms=self.config.audio_chunk_ms,
        )
        audio_io.start(loop)
        self.overlay.start()
        hotkey_listener = self._start_emergency_hotkey_listener(loop)

        name = self.config.assistant_name
        tool_count = len(self.router._tools)
        print("========================================================")
        print(f"  「{name}」全免手觸全電腦語音控制系統 已啟動")
        print(f"  語音模型：{self.config.live_model} | 視覺 GUI 模型：{self.config.computer_use_model}")
        print(f"  已載入全電腦控制工具：{tool_count} 項（鍵盤/滑鼠/格線/多步視覺GUI/視窗/終端機/檔案/音量/記憶/服務）")
        print(f"  高風險授權：{'純語音安全口令（免碰滑鼠）' if self.config.hands_free_mode else '螢幕彈窗確認'}")
        print("  純語音煞車：隨時說「全部停下來」或「緊急停止」（Ctrl+C 結束）")
        print("========================================================")

        try:
            while True:
                self.router.reset_emergency_stop()
                if self.config.wake_word_enabled:
                    self.overlay.set_status(f"{name} 待命中 — 請說 {self.config.wake_word_name.replace('_', ' ')}")
                    detector = WakeWordDetector(
                        wake_word=self.config.wake_word_name,
                        threshold=self.config.wake_word_threshold,
                        sample_rate=self.config.input_sample_rate,
                    )
                    woken = await detector.wait_for_wake_word(
                        audio_io.mic_queue,
                        on_ready=lambda: print(
                            f"\n[待命中] 請說「{self.config.wake_word_name.replace('_', ' ')}」喚醒{name}...",
                            flush=True,
                        ),
                    )
                    if not woken:
                        break
                    print("[已喚醒] 正在連線 Gemini Live 雙向語音...", flush=True)

                self.overlay.set_status(f"{name} 全電腦語音控制中")
                session = JarvisLiveSession(
                    config=self.config,
                    memory=self.memory,
                    router=self.router,
                    audio_io=audio_io,
                )
                self.router._progress_notifier = session.notify_progress
                greeting = (
                    f"請用一句簡短自然的話說『{name}上線了，整台電腦都可以直接用語音控制，想做什麼直接說。』"
                    if self.config.persona_style == "neutral"
                    else f"請用簡短一句賈維斯風格向{self.config.user_title}報到，表示全語音操控已上線待命。"
                )
                await session.run(initial_greeting=greeting)

                if not self.config.wake_word_enabled:
                    break
        except KeyboardInterrupt:
            print(f"\n[{name}] 收到關閉指令，正在安全下線...", flush=True)
        finally:
            self.router.cancel_all()
            self.overlay.stop()
            audio_io.stop()
            if hotkey_listener is not None:
                hotkey_listener.stop()

    async def run_text_console(self) -> None:
        """Interactive text console to test tools, memory, guardrails, and grid without a mic."""
        print(f"=== 「{self.config.assistant_name}」文字除錯模式（已載入 {len(self.router._tools)} 個工具）===")
        print("指令：/tools 查看工具 | /memory 查看記憶 | /call <工具名> <JSON參數> | /quit 離開\n")
        while True:
            try:
                line = await asyncio.to_thread(input, "你 > ")
            except (EOFError, KeyboardInterrupt):
                break
            line = line.strip()
            if not line:
                continue
            if line in {"/quit", "/exit"}:
                break
            if line == "/tools":
                print("已註冊工具：", ", ".join(sorted(self.router._tools.keys())))
                continue
            if line == "/memory":
                print(self.memory.build_context_summary())
                continue
            if line == "/prompt":
                print(build_jarvis_system_prompt(self.config, self.memory))
                continue
            if line.startswith("/call "):
                parts = line[6:].strip().split(" ", 1)
                tool_name = parts[0]
                raw_args = parts[1] if len(parts) > 1 else "{}"
                try:
                    args = json.loads(raw_args)
                except json.JSONDecodeError as exc:
                    print(f"JSON 參數格式錯誤：{exc}")
                    continue
                res = await self.router.execute(tool_name, args)
                print("結果 >", json.dumps(res, ensure_ascii=False, indent=2, default=str))
                continue
            print("提示：目前為無麥克風測試模式，請使用 /call <工具名> <JSON參數>，或用 --mode voice 啟動完整語音。")


def cli_entry() -> None:
    parser = argparse.ArgumentParser(description="Windows 10/11 全免手觸全電腦語音控制大腦")
    parser.add_argument(
        "--mode",
        choices=["voice", "text"],
        default="voice",
        help="voice = 完整雙向語音；text = 本機文字工具測試模式",
    )
    parser.add_argument(
        "--persona",
        choices=["neutral", "jarvis"],
        default=None,
        help="neutral = 阿奇無角色扮演俐落全控；jarvis = 賈維斯管家風格",
    )
    parser.add_argument("--name", default=None, help="自訂語音助理名稱（例如 阿奇）")
    parser.add_argument("--voice", default=None, help="覆蓋 Gemini Live 語音名稱（例如 Aoede / Charon）")
    parser.add_argument("--no-wake-word", action="store_true", help="啟動後直接連線語音，不等待喚醒詞")
    parser.add_argument("--no-hud", action="store_true", help="關閉桌面透明狀態 HUD")
    parser.add_argument("--dry-run", action="store_true", help="模擬執行系統與 GUI 操作")
    parser.add_argument("--env", default=None, help="指定 .env 檔案路徑")
    args = parser.parse_args()

    config = JarvisConfig.from_env(args.env)
    if args.persona:
        config.persona_style = args.persona
    if args.name:
        config.assistant_name = args.name
    if args.voice:
        config.voice_name = args.voice
    if args.no_wake_word:
        config.wake_word_enabled = False
    if args.no_hud:
        config.hud_enabled = False

    runtime = JarvisRuntime(config, dry_run=args.dry_run)
    if args.mode == "text":
        asyncio.run(runtime.run_text_console())
    else:
        asyncio.run(runtime.run_voice_loop())


if __name__ == "__main__":
    cli_entry()
