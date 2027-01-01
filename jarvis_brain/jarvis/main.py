"""Archi 1.6 / J.A.R.V.I.S. Brain main entry point (`--mode voice | bridge | text`)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from jarvis.brain.billing import UsageLedger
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
    """Assembles every layer of Archi 1.6 / J.A.R.V.I.S. Brain into one cohesive runtime."""

    def __init__(self, config: JarvisConfig, dry_run: bool = False) -> None:
        self.config = config
        self.config.ensure_dirs()
        self.dry_run = dry_run
        self.emergency_stop_event = asyncio.Event()

        self.memory = MemoryStore(
            config.memory_db_path,
            sensitive_names_file=config.sensitive_names_path,
        )
        self.billing = UsageLedger(
            config.data_dir / "jarvis_usage.db",
            monthly_limit_usd=config.monthly_budget_usd,
        )
        self.guardrails = GuardrailEngine(
            audit_db_path=config.audit_db_path,
            allowed_paths=config.allowed_paths,
            confirm_timeout_seconds=config.confirm_timeout_seconds,
        )
        self.router = TaskRouter(
            guardrails=self.guardrails,
            emergency_stop_event=self.emergency_stop_event,
            progress_interval_seconds=config.default_progress_interval_seconds,
        )
        self.windows_sys = WindowsSystemController(
            memory=self.memory,
            dry_run=dry_run,
            guardrails=self.guardrails,
        )
        self.guardrails.set_window_inspectors(
            active_window_provider=self.windows_sys.get_active_window_info,
            office_saved_checker=self.windows_sys.check_office_window_saved,
        )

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
            guardrails=self.guardrails,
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
        """Optional fallback hotkey Ctrl+Alt+Shift+Esc (in addition to voice '停' / '全部停下來')."""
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
        """Run standalone hands-free Jarvis with offline '賈維斯' wake-word standby (60s idle sleep)."""
        if not self.config.gemini_api_key or self.config.gemini_api_key == "your_gemini_api_key_here":
            raise SystemExit(
                "尚未設定 GEMINI_API_KEY。請複製 .env.example 為 .env 並填入您的 Gemini API Key。"
            )

        loop = asyncio.get_running_loop()
        audio_io = AudioIO(
            input_rate=self.config.input_sample_rate,
            output_rate=self.config.output_sample_rate,
            channels=self.config.audio_channels,
            chunk_ms=self.config.audio_chunk_ms,
            echo_suppression_enabled=self.config.echo_suppression_enabled,
            barge_in_rms_threshold=self.config.barge_in_rms_threshold,
            barge_in_confirm_ms=self.config.barge_in_confirm_ms,
        )
        audio_io.start(loop)
        self.overlay.start()
        hotkey_listener = self._start_emergency_hotkey_listener(loop)

        name = self.config.assistant_name
        tool_count = len(self.router._tools)
        detector: WakeWordDetector | None = None

        print("========================================================")
        print(f"  「{name}」1.6 全免手觸電腦語音控制系統 已啟動")
        print(f"  語音模型：{self.config.live_model} | 聲音：{self.config.voice_name} | 稱呼：{self.config.user_title}")
        print(f"  已載入控制工具：{tool_count} 項 | 紅線確認：僅接受麥克風親口說「確認」（30 秒單次有效）")
        print(f"  本地喚醒詞：{'開啟（「' + self.config.wake_word_name + '」，閒置 ' + str(self.config.idle_sleep_seconds) + ' 秒回待命）' if self.config.wake_word_enabled else '關閉（直接連線）'}")
        print("  語音煞車：隨時說「停」或「全部停下來」（Ctrl+C 結束）")
        print("========================================================")

        try:
            while True:
                self.router.reset_emergency_stop()
                if self.billing.is_budget_exceeded():
                    spent = self.billing.get_monthly_spent_usd()
                    print(
                        f"\n[費用上限] 本月已達 {spent:.2f} / {self.config.monthly_budget_usd:.2f} 美元上限，停止連線並請改用備用大腦。",
                        flush=True,
                    )
                    break

                if self.config.wake_word_enabled:
                    self.overlay.set_status(f"{name} 待命中 — 請說「{self.config.wake_word_name}」")
                    if detector is None:
                        detector = WakeWordDetector(
                            wake_word=self.config.wake_word_name,
                            threshold=self.config.wake_word_threshold,
                            sample_rate=self.config.input_sample_rate,
                        )
                    woken = await detector.wait_for_wake_word(
                        audio_io.mic_queue,
                        on_ready=lambda: print(
                            f"\n[待命中] 請喊「{self.config.wake_word_name}」喚醒（待命音訊僅在本機處理，不送 Google）...",
                            flush=True,
                        ),
                    )
                    if not woken:
                        break
                    print("[已喚醒] 正在連線 Gemini Live 雙向語音...", flush=True)

                self.overlay.set_status(f"{name} 語音控制中")
                session = JarvisLiveSession(
                    config=self.config,
                    memory=self.memory,
                    router=self.router,
                    audio_io=audio_io,
                    billing=self.billing,
                )
                self.router._progress_notifier = session.notify_progress
                greeting = (
                    f"請用簡短一句賈維斯風格向{self.config.user_title}報到，表示系統已待命。"
                    if self.config.persona_style != "neutral"
                    else f"請用一句簡短自然的話說『{name}在，請說。』"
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

    async def run_bridge_loop(self) -> None:
        """Run headless stdio JSON Lines bridge for JS Jarvis (`--mode bridge`)."""
        from jarvis.bridge import ArchieBridge, StdioJsonLinesTransport

        transport = StdioJsonLinesTransport(redirect_global_stdout=True)
        bridge = ArchieBridge(self, transport=transport, watch_parent_pid=True)
        await bridge.run()

    async def run_text_console(self) -> None:
        """Interactive text console to inspect tools, memory, guardrails, and prompt without a mic."""
        print(f"=== 「{self.config.assistant_name}」1.6 文字除錯模式（已載入 {len(self.router._tools)} 個工具）===")
        print("指令：/tools 查看工具 | /memory 查看記憶 | /prompt 查看系統提示詞 | /call <工具名> <JSON參數> | /quit 離開\n")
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
            print("提示：目前為文字測試模式，請使用 /call <工具名> <JSON參數>，或用 --mode voice / --mode bridge 啟動。")


def cli_entry() -> None:
    parser = argparse.ArgumentParser(description="阿奇 1.6 / 賈維斯 全電腦語音控制大腦")
    parser.add_argument(
        "--mode",
        choices=["voice", "bridge", "text"],
        default="voice",
        help="voice = 單獨執行完整雙向語音；bridge = 供賈維斯接入之 stdio JSON Lines 模式；text = 文字工具測試模式",
    )
    parser.add_argument(
        "--persona",
        choices=["jarvis", "neutral"],
        default=None,
        help="jarvis = 固定賈維斯管家風格（預設）；neutral = 一般簡潔助理",
    )
    parser.add_argument("--name", default=None, help="自訂語音助理名稱（預設：賈維斯）")
    parser.add_argument("--voice", default=None, help="覆蓋 Gemini Live 語音名稱（預設：Charon，無效自動退回 Charon）")
    parser.add_argument("--title", default=None, help="覆蓋對老闆的稱呼（預設：先生）")
    parser.add_argument("--no-wake-word", action="store_true", help="啟動後直接連線語音，不等待「賈維斯」喚醒詞")
    parser.add_argument("--no-hud", action="store_true", help="關閉桌面透明狀態 HUD")
    parser.add_argument("--dry-run", action="store_true", help="模擬執行系統與 GUI 操作（不開真視窗）")
    parser.add_argument("--env", default=None, help="指定 .env 檔案路徑")
    args = parser.parse_args()

    # In bridge mode, redirect Python stdout -> stderr immediately before anything else runs
    if args.mode == "bridge":
        raw_stdout = sys.__stdout__
        sys.stdout = sys.stderr
        _ = raw_stdout  # preserved on sys.__stdout__ for StdioJsonLinesTransport

    config = JarvisConfig.from_env(args.env)
    if args.persona:
        config.persona_style = args.persona
    if args.name:
        config.assistant_name = args.name
    if args.voice:
        config.update_voice_settings(voice_name=args.voice)
    if args.title:
        config.update_voice_settings(user_title=args.title)
    if args.no_wake_word or args.mode == "bridge":
        config.wake_word_enabled = False
    if args.no_hud or args.mode == "bridge":
        config.hud_enabled = False

    runtime = JarvisRuntime(config, dry_run=args.dry_run)
    if args.mode == "bridge":
        asyncio.run(runtime.run_bridge_loop())
    elif args.mode == "text":
        asyncio.run(runtime.run_text_console())
    else:
        asyncio.run(runtime.run_voice_loop())


if __name__ == "__main__":
    cli_entry()
