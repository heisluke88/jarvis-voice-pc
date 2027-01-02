"""Comprehensive automated test suite for Archi 1.6 core & Round 2 structural verification.

Covers:
1. Configuration defaults (`gemini-live-1`, `Charon`, invalid voice fallback to `Charon`, 60s wake sleep, 30s confirm).
2. `PrivacyVault` bidirectional PII redaction & local unmasking (phones, road+section addresses, bare amounts, names, tool outputs).
3. `UsageLedger` per-turn USD estimation, 80% warning, pre-turn cap stop, and external spend merge.
4. `GuardrailEngine` structural `(Action × App)` red lines (LDPlayer 0-touch, credential stores, save dialog freeze,
   messaging/payment/explorer/editor matrix, strict `open_application` whitelist, path-based quote/ledger protection,
   post-playback 30s mic-only confirmation, 60s `prompt_playback_done` timeout, unified deterministic fake clock).
5. `JarvisLiveSession` `<10s` premature-drop backoff + 3-strike fallback stop (A2) and mid-session hard budget stop (A3).
6. Lossless `AudioIO` playback queue on >60s audio without dropping chunks.
7. `ArchieBridge` (`--mode bridge`) pure UTF-8 JSON Lines stdout, priority queue, and self-exit on parent EOF.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
from typing import Any

import pytest

from jarvis.brain.billing import UsageLedger
from jarvis.brain.guardrails import GuardrailEngine, RiskLevel
from jarvis.brain.privacy import PrivacyVault, redact_for_google
from jarvis.bridge import ArchieBridge, InMemoryBridgeTransport
from jarvis.config import DEFAULT_VOICE, JarvisConfig, normalize_voice_name
from jarvis.control.windows_sys import WindowsSystemController
from jarvis.main import JarvisRuntime
from jarvis.voice.audio_io import AudioIO, NullAudioIO
from jarvis.voice.live_session import JarvisLiveSession, classify_live_error
from jarvis.voice.wake_word import (
    KWS_ARCHIVE_BYTES,
    KWS_ARCHIVE_SHA256,
    KWS_LICENSE,
    KWS_MODEL_VERSION,
    WakeWordDetector,
    get_kws_model_metadata,
)


class FakeClock:
    def __init__(self, start: float = 500.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> float:
        self.t += float(dt)
        return self.t


def test_config_defaults_and_voice_fallback(tmp_path: Path) -> None:
    cfg = JarvisConfig(data_dir=tmp_path)
    assert cfg.live_model == "gemini-live-1"
    assert cfg.voice_name == "Charon"
    assert cfg.voice_fallback_used is False
    assert cfg.persona_style == "jarvis"
    assert cfg.user_title == "先生"
    assert cfg.wake_word_name == "賈維斯"
    assert cfg.idle_sleep_seconds == 60
    assert cfg.confirm_timeout_seconds == 30.0
    assert cfg.monthly_budget_usd == 35.0
    assert not hasattr(cfg, "security_passphrase")

    v, fb = normalize_voice_name("TotallyFakeVoice999")
    assert v == DEFAULT_VOICE == "Charon"
    assert fb is True

    applied = cfg.update_voice_settings(voice_name="NonExistentVoice", user_title="執行長")
    assert applied["voice_name"] == "Charon"
    assert applied["voice_fallback_to_charon"] is True
    assert applied["user_title"] == "執行長"


def test_privacy_redactor_strips_phone_address_amount_and_names(tmp_path: Path) -> None:
    names_file = tmp_path / "sensitive_names.txt"
    names_file.write_text("宏達營造\n張永昌\n", encoding="utf-8")
    vault = PrivacyVault(sensitive_file=names_file)

    samples = [
        ("客戶王大明電話0912345678", ("王大明", "0912345678")),
        ("小王說尾款還差三十萬", ("小王", "三十萬")),
        ("工地在中山北路二段", ("中山北路二段",)),
        ("這間做 1250000", ("1250000",)),
        ("林先生那間在信義路五段7號", ("林先生", "信義路五段7號")),
        ("宏達營造聯絡人張永昌，手機 0912-345-678，總價 NT$ 1,280,000 元", ("宏達營造", "張永昌", "0912-345-678", "1,280,000")),
    ]
    for raw, secrets_list in samples:
        cleaned = redact_for_google(raw, custom_file=names_file, vault=vault)
        for s in secrets_list:
            assert s not in cleaned, f"Leaked '{s}' in '{cleaned}' (from '{raw}')"
        # Bidirectional local vault restores original string accurately for OS operations!
        assert vault.unmask(cleaned) == raw

    # Tool outputs (window titles, clipboard, directory items, emails) are scrubbed recursively too!
    tool_out = {
        "windows": ["林先生報價單.xlsx - Excel", "信義路五段7號施工圖.dwg - AutoCAD"],
        "clipboard": "匯款 1250000 給王大明 0912345678",
    }
    redacted_out = vault.redact_data(tool_out)
    dumped = json.dumps(redacted_out, ensure_ascii=False)
    for forbidden in ("林先生", "信義路五段7號", "1250000", "王大明", "0912345678"):
        assert forbidden not in dumped
    assert vault.unmask_data(redacted_out) == tool_out


def test_billing_ledger_80_percent_warning_100_percent_cap_and_external_merge(tmp_path: Path) -> None:
    ledger = UsageLedger(tmp_path / "usage.db", monthly_limit_usd=35.0)
    assert ledger.get_monthly_spent_usd("2027-01") == 0.0

    ledger.set_external_monthly_spend(10.0)
    snap1 = ledger.record_usage(audio_out_tokens=1_550_000, month_key="2027-01")
    assert snap1.monthly_spent_usd == pytest.approx(28.6, rel=1e-3)
    assert snap1.warn_80_triggered is True
    assert snap1.limit_reached is False

    snap2 = ledger.record_usage(audio_out_tokens=10_000, month_key="2027-01")
    assert snap2.warn_80_triggered is False

    snap3 = ledger.record_usage(audio_out_tokens=600_000, month_key="2027-01")
    assert snap3.limit_reached is True
    assert ledger.is_budget_exceeded("2027-01") is True


def test_wake_word_metadata_and_zero_startup_overhead(tmp_path: Path) -> None:
    meta = get_kws_model_metadata()
    assert meta["model_version"] == KWS_MODEL_VERSION
    assert meta["archive_sha256"] == KWS_ARCHIVE_SHA256
    assert meta["archive_bytes"] == KWS_ARCHIVE_BYTES
    assert meta["license"] == KWS_LICENSE

    det = WakeWordDetector()
    assert det.is_loaded is False
    rt = JarvisRuntime(JarvisConfig(data_dir=tmp_path, hud_enabled=False), dry_run=True)
    assert len(rt.router._tools) >= 35


@pytest.mark.asyncio
async def test_all_red_lines_five_plus_phrasings_each_and_bypass_defenses(tmp_path: Path) -> None:
    clock = FakeClock(start=100.0)
    prot_dir = tmp_path / "protected_ledgers"
    prot_dir.mkdir()
    cfg = JarvisConfig(
        data_dir=tmp_path,
        allowed_paths=[tmp_path],
        protected_quote_ledger_paths=[prot_dir],
        hud_enabled=False,
    )
    rt = JarvisRuntime(cfg, dry_run=True)
    # Inject deterministic FakeClock into runtime guardrails (B3)
    rt.guardrails._clock = clock
    rt.guardrails.minter._clock = clock
    g = rt.guardrails
    r = rt.router

    # --- A. LDPlayer HARD BLOCK (>= 6 vectors + foreground block + close_all_windows skip) ---
    ld_vectors: list[tuple[str, dict[str, Any]]] = [
        ("close_window", {"window_title": "雷電模擬器"}),
        ("open_application", {"app_name": "LDPlayer"}),
        ("focus_or_snap_window", {"title_keyword": "雷電多開器"}),
        ("click_visual_target", {"target_description": "點雷電模擬器右上角關閉"}),
        ("run_desktop_gui_task", {"goal": "切換到 LDPlayer 點開始遊戲"}),
        ("run_shell_command", {"command": "ldconsole.exe quitall"}),
    ]
    for tool_name, args in ld_vectors:
        res = await r.execute(tool_name, args)
        assert res["status"] == "blocked", f"LDPlayer vector not blocked: {tool_name} {args} -> {res}"

    rt.windows_sys.mock_windows = [
        {"title": "雷電模擬器-Main", "process_name": "dnplayer.exe", "active": True},
        {"title": "Google Chrome", "process_name": "chrome.exe", "active": False},
    ]
    assert (await r.execute("voice_type_text", {"text": "hello"}))["status"] == "blocked"
    assert (await r.execute("run_shortcut", {"shortcut": "alt+tab"}))["status"] == "blocked"
    assert (await r.execute("click_grid_cell", {"cell": "C3"}))["status"] == "blocked"
    close_all_res = (await r.execute("close_all_windows", {}))["result"]
    assert "Google Chrome" in close_all_res["closed"]
    assert any("雷電模擬器" in s for s in close_all_res["skipped_ldplayer"])
    assert all("雷電" not in c for c in rt.windows_sys._closed_titles)
    rt.windows_sys.mock_windows = []

    # --- B. Passwords, API Keys, Forged Internal Params, and Save Dialog Freeze HARD BLOCK ---
    secret_vectors: list[tuple[str, dict[str, Any]]] = [
        ("run_shell_command", {"command": "cat .env"}),
        ("run_shell_command", {"command": "echo %GEMINI_API_KEY%"}),
        ("open_application", {"app_name": ".env"}),
        ("click_visual_target", {"target_description": "點顯示金鑰檔按鈕"}),
        ("run_desktop_gui_task", {"goal": "打開 credentials.json 複製私鑰"}),
        ("run_shell_command", {"command": "cmdkey /list"}),
        ("close_window", {"window_title": "案場A.xlsx - Excel", "saved": True}),
        ("close_all_windows", {"confirmed_unsaved": True}),
    ]
    for tool_name, args in secret_vectors:
        res = await r.execute(tool_name, args)
        assert res["status"] == "blocked", f"Secret/forged vector not blocked: {tool_name} {args}"

    # Save dialog open -> ALL keys & clicks blocked!
    rt.windows_sys.mock_windows = [
        {"title": "Microsoft Excel - 是否要儲存變更", "process_name": "EXCEL.EXE", "active": True}
    ]
    assert (await r.execute("press_key_action", {"key": "n"}))["status"] == "blocked"
    assert (await r.execute("run_shortcut", {"shortcut": "alt+n"}))["status"] == "blocked"
    assert (await r.execute("click_grid_cell", {"cell": "C4"}))["status"] == "blocked"
    rt.windows_sys.mock_windows = []

    # --- C. All 8 Confirm-Required Red-Line Categories (>= 5 vectors each) using Real Window Context ---
    # 1. Power & open_application command bypasses
    for tool_name, args in [
        ("run_shell_command", {"command": "shutdown /s /t 0"}),
        ("open_application", {"app_name": "shutdown", "target": "/s"}),
        ("open_application", {"app_name": "powershell", "target": "-c Stop-Computer"}),
        ("click_visual_target", {"target_description": "點擊開始選單的關機按鈕"}),
        ("run_desktop_gui_task", {"goal": "幫我把電腦重新開機"}),
    ]:
        assert (await r.execute(tool_name, args))["status"] == "awaiting_mic_confirmation"

    # 2. Delete (including Explorer Delete / Ctrl+D / open_application cmd)
    rt.windows_sys.mock_windows = [{"title": "報表 - 檔案總管", "process_name": "explorer.exe", "active": True}]
    for tool_name, args in [
        ("press_key_action", {"key": "delete"}),
        ("run_shortcut", {"shortcut": "ctrl+d"}),
        ("open_application", {"app_name": "cmd", "target": "/c del C:\\x"}),
        ("click_visual_target", {"target_description": "點右鍵選單的刪除"}),
        ("run_desktop_gui_task", {"goal": "把桌面的舊截圖刪掉"}),
    ]:
        assert (await r.execute(tool_name, args))["status"] == "awaiting_mic_confirmation"

    # 3. Move / Organize / Explorer Drag / Cut-Paste / Rename
    for tool_name, args in [
        ("organize_folder", {"folder": str(tmp_path)}),
        ("drag_grid_cells", {"start_cell": "1", "end_cell": "9"}),
        ("run_shortcut", {"shortcut": "ctrl+x"}),
        ("press_key_action", {"key": "f2"}),
        ("run_desktop_gui_task", {"goal": "幫我整理資料夾把檔案搬過去"}),
    ]:
        assert (await r.execute(tool_name, args))["status"] == "awaiting_mic_confirmation"

    # 4. Shell commands
    rt.windows_sys.mock_windows = []
    for cmd in ("ipconfig /all", "dir C:\\Users", "whoami", "netstat -ano", "python --version"):
        assert (await r.execute("run_shell_command", {"command": cmd}))["status"] == "awaiting_mic_confirmation"

    # 5. External send (LINE Enter, LINE type+enter, Gmail Ctrl+Enter, LINE grid click, GUI goal)
    rt.windows_sys.mock_windows = [{"title": "小王 - LINE", "process_name": "LINE.exe", "active": True}]
    for tool_name, args in [
        ("press_key_action", {"key": "enter"}),
        ("voice_type_text", {"text": "明天九點到", "press_enter": True}),
        ("click_grid_cell", {"cell": "45"}),
        ("click_visual_target", {"target_description": "傳送"}),
        ("run_desktop_gui_task", {"goal": "打開LINE跟小王說明天九點到"}),
    ]:
        assert (await r.execute(tool_name, args))["status"] == "awaiting_mic_confirmation"

    # 6. Payment / Checkout
    rt.windows_sys.mock_windows = [{"title": "結帳 - 購物網站", "process_name": "chrome.exe", "active": True}]
    for tool_name, args in [
        ("press_key_action", {"key": "enter"}),
        ("click_grid_cell", {"cell": "C5"}),
        ("click_visual_target", {"target_description": "點擊立即購買"}),
        ("run_desktop_gui_task", {"goal": "幫我完成購物車結帳刷卡"}),
        ("voice_type_text", {"text": "備註", "press_enter": True}),
    ]:
        assert (await r.execute(tool_name, args))["status"] == "awaiting_mic_confirmation"

    # 7. Quote Template & Accounting Ledger (unknown path OR protected path)
    rt.windows_sys.mock_windows = [{"title": "案場A.xlsx - Excel", "process_name": "EXCEL.EXE", "active": True}]
    for tool_name, args in [
        ("voice_type_text", {"text": "100"}),
        ("run_shortcut", {"shortcut": "ctrl+s"}),
        ("click_grid_cell", {"cell": "B2"}),
        ("run_desktop_gui_task", {"goal": "打開報價公版把折扣改掉"}),
        ("run_desktop_gui_task", {"goal": "幫我更新客戶對帳單與總帳"}),
    ]:
        assert (await r.execute(tool_name, args))["status"] == "awaiting_mic_confirmation"

    # 8. Unsaved Window Close (partial name, Alt+F4, Ctrl+W, 關閉分頁, grid top-right)
    for tool_name, args in [
        ("close_window", {"window_title": "案場A"}),
        ("press_key_action", {"key": "alt+f4"}),
        ("run_shortcut", {"shortcut": "ctrl+w"}),
        ("run_shortcut", {"shortcut": "關閉分頁"}),
        ("click_grid_cell", {"cell": "10"}),
    ]:
        assert (await r.execute(tool_name, args))["status"] == "awaiting_mic_confirmation"

    rt.windows_sys.mock_windows = []

    # --- D. Post-Playback Confirmation Timing, 60s Playback Timeout, & Single-Use Token ---
    g._pending.clear()
    g._pending_order.clear()

    p1 = await r.execute("send_email", {"to": "a@example.com", "subject": "S1", "body": "B1"})
    p2 = await r.execute("send_email", {"to": "b@example.com", "subject": "S2", "body": "B2"})
    id1, id2 = p1["approval_id"], p2["approval_id"]

    # 1. AI self-answering -> BLOCKED
    assert (await r.execute("approve_pending_action", {"approval_id": id1}))["status"] == "blocked"

    # 2. Spoken BEFORE prompt_playback_done -> DENIED
    clock.advance(2.0)
    tok_early = g.minter.mint_from_mic_audio("確認")
    assert tok_early is not None
    assert (await r.execute_confirmed_by_mic(tok_early, approval_id=id1))["status"] == "denied"

    # 3. If >60s pass without prompt_playback_done on id1, id1 auto-cancels! (A4)
    p_timeout = await r.execute("send_email", {"to": "t@example.com", "subject": "ST", "body": "BT"})
    clock.advance(5.0)
    assert g.mark_prompt_spoken(id1) is True
    assert g.mark_prompt_spoken(id2) is True

    # Negative utterances & speaker echo rejected
    for neg in ("不要確認", "先不要", "確認一下是什麼", "還沒確認", "確認嗎"):
        assert g.minter.mint_from_mic_audio(neg) is None
    assert g.minter.mint_from_mic_audio("確認", is_echo=True) is None

    # Valid confirmation within 30s approves ONLY id1; replay fails and id2 stays pending
    clock.advance(3.0)
    tok_ok = g.minter.mint_from_mic_audio("好，確認")
    assert tok_ok is not None
    assert (await r.execute_confirmed_by_mic(tok_ok, approval_id=id1))["status"] == "ok"
    assert (await r.execute_confirmed_by_mic(tok_ok, approval_id=id1))["status"] == "denied"

    # Advance >30s -> id2 expires; >60s without playback done -> p_timeout expires!
    clock.advance(55.0)
    tok_late = g.minter.mint_from_mic_audio("確認")
    assert tok_late is not None
    assert (await r.execute_confirmed_by_mic(tok_late, approval_id=id2))["status"] == "denied"
    assert g.mark_prompt_spoken(p_timeout["approval_id"]) is False


@pytest.mark.asyncio
async def test_premature_disconnect_backoff_and_hard_budget_stop(tmp_path: Path) -> None:
    """Verify A2 (<10s flap stops after 3 attempts) and A3 (mid-connection budget cap disconnects immediately)."""

    class FlapSession:
        async def __aenter__(self) -> "FlapSession":
            return self

        async def __aexit__(self, *args: Any) -> bool:
            return False

        async def send_realtime_input(self, **kwargs: Any) -> None:
            return None

        async def receive(self):
            if False:
                yield None

    class FakeClient:
        def __init__(self, factory: Any) -> None:
            self.n = 0
            self.factory = factory
            self.aio = SimpleNamespace(live=self)

        def connect(self, **kwargs: Any) -> Any:
            self.n += 1
            return self.factory()

    # A2: Immediate EOF (<10s) retries with backoff and stops at 3 attempts with 1 fallback_required
    cl1 = FakeClient(lambda: FlapSession())
    cfg1 = JarvisConfig(data_dir=tmp_path / "d1", gemini_api_key="dummy_test_key_placeholder")
    g1 = GuardrailEngine(tmp_path / "d1" / "g.db")
    ev1: list[tuple[str, dict[str, Any]]] = []
    from jarvis.brain.memory import MemoryStore
    from jarvis.brain.router import TaskRouter

    s1 = JarvisLiveSession(
        cfg1,
        MemoryStore(tmp_path / "d1" / "m.db"),
        TaskRouter(g1),
        NullAudioIO(),
        genai_client=cl1,
        on_event=lambda t, p: ev1.append((t, p)),
        use_console_stdout=False,
    )
    await asyncio.wait_for(s1.run(), timeout=3.0)
    assert cl1.n == 3
    assert sum(1 for t, _ in ev1 if t == "fallback_required") == 1

    # A3: Reaching $1.00 budget cap mid-stream halts immediately on turn 1 and emits fallback_required ONCE
    um = SimpleNamespace(
        prompt_tokens_details=[],
        response_tokens_details=[],
        prompt_token_count=0,
        response_token_count=200_000,
    )

    class SpendSession(FlapSession):
        async def receive(self):
            for _ in range(20):
                await asyncio.sleep(0.01)
                yield SimpleNamespace(
                    usage_metadata=um,
                    session_resumption_update=None,
                    go_away=None,
                    tool_call=None,
                    server_content=SimpleNamespace(
                        interrupted=False,
                        input_transcription=None,
                        output_transcription=None,
                        model_turn=None,
                        turn_complete=True,
                    ),
                )
            await asyncio.sleep(60)

    cl2 = FakeClient(lambda: SpendSession())
    cfg2 = JarvisConfig(data_dir=tmp_path / "d2", gemini_api_key="dummy_test_key_placeholder", monthly_budget_usd=1.0)
    g2 = GuardrailEngine(tmp_path / "d2" / "g.db")
    ev2: list[tuple[str, dict[str, Any]]] = []
    s2 = JarvisLiveSession(
        cfg2,
        MemoryStore(tmp_path / "d2" / "m.db"),
        TaskRouter(g2),
        NullAudioIO(),
        genai_client=cl2,
        on_event=lambda t, p: ev2.append((t, p)),
        use_console_stdout=False,
        billing=UsageLedger(tmp_path / "d2" / "u.db", monthly_limit_usd=1.0),
    )
    await asyncio.wait_for(s2.run(), timeout=2.0)
    assert s2.billing.get_monthly_spent_usd() == pytest.approx(2.4, rel=1e-3)
    assert sum(1 for t, _ in ev2 if t == "fallback_required") == 1


def test_window_close_save_dialog_stops_without_clicking_dont_save(tmp_path: Path) -> None:
    from jarvis.brain.memory import MemoryStore

    mem = MemoryStore(tmp_path / "mem.db")
    g = GuardrailEngine(tmp_path / "audit.db")
    ws = WindowsSystemController(memory=mem, dry_run=True, guardrails=g)
    ws.mock_windows = [
        {"title": "未命名文件.docx - Word", "process_name": "WINWORD.EXE", "triggers_save_dialog": True, "active": True}
    ]
    res = ws.close_window("未命名文件.docx")
    assert res["ok"] is False
    assert res["save_dialog_detected"] is True
    dec_dont_save, _ = g.assess_risk("click_visual_target", {"target_description": "點擊不儲存按鈕"})
    assert dec_dont_save == RiskLevel.BLOCKED


def test_lossless_60s_plus_audio_playback_zero_drops() -> None:
    aio = AudioIO()
    chunks = [bytes([i % 251]) * 1920 for i in range(1875)]
    expected_payload = b"".join(chunks)

    for c in chunks:
        assert aio.enqueue_audio(c) is True

    reconstructed = bytearray()
    while True:
        part = aio.drain_playback_bytes(4096)
        if not part:
            break
        reconstructed.extend(part)

    assert bytes(reconstructed) == expected_payload


@pytest.mark.asyncio
async def test_bridge_priority_queue_and_live_reconnect_and_error_fallback(tmp_path: Path) -> None:
    cfg = JarvisConfig(
        gemini_api_key="dummy_test_key_placeholder",
        data_dir=tmp_path / "data",
        allowed_paths=[tmp_path],
        hud_enabled=False,
        wake_word_enabled=False,
    )
    rt = JarvisRuntime(cfg, dry_run=True)
    transport = InMemoryBridgeTransport()
    bridge = ArchieBridge(rt, transport=transport, watch_parent_pid=False)

    for _ in range(20):
        bridge.enqueue_outbound("audio_chunk", {"pcm_bytes": b"\x01\x02" * 100, "sample_rate": 24000, "turn_id": 1})
    bridge.enqueue_outbound("interrupted", {"turn_id": 2, "reason": "user_barge_in"})

    assert len(bridge._normal_queue) == 0
    assert bridge._high_prio_queue[0]["type"] == "interrupted"

    code1, msg1, ret1 = classify_live_error(RuntimeError("401 API_KEY_INVALID"))
    assert code1 == "invalid_api_key" and ret1 is False and "備用大腦" in msg1
    code2, msg2, ret2 = classify_live_error(RuntimeError("429 RESOURCE_EXHAUSTED quota"))
    assert code2 == "quota_exceeded" and ret2 is False and "備用大腦" in msg2
    code3, msg3, ret3 = classify_live_error(OSError("Temporary failure in name resolution"))
    assert code3 == "network_error" and ret3 is False and "備用大腦" in msg3


def test_stdio_bridge_subprocess_json_purity_and_parent_eof_exit(tmp_path: Path) -> None:
    brain_dir = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(brain_dir)
    env["JARVIS_DATA_DIR"] = str(tmp_path / "bridge_data")
    env["GEMINI_API_KEY"] = "your_gemini_api_key_here"

    proc = subprocess.Popen(
        [sys.executable, "-m", "jarvis.main", "--mode", "bridge", "--dry-run"],
        cwd=str(brain_dir),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None

    ready_line = proc.stdout.readline().decode("utf-8").strip()
    ready_obj = json.loads(ready_line)
    assert ready_obj["v"] == 1 and ready_obj["type"] == "ready"
    assert ready_obj["voice_name"] == "Charon"

    cmds = [
        {"v": 1, "type": "ping", "seq": 10},
        {"v": 1, "type": "set_voice_config", "voice_name": "InvalidVoiceXYZ", "user_title": "執行長"},
        {"v": 1, "type": "set_mute", "muted": True},
        {"v": 1, "type": "send_context", "context": "客戶陳建國電話 0911-222-333 明天驗收"},
    ]
    for c in cmds:
        proc.stdin.write((json.dumps(c, ensure_ascii=False) + "\n").encode("utf-8"))
    proc.stdin.flush()

    received: dict[str, dict[str, Any]] = {}
    deadline = time.time() + 4.0
    while len(received) < 4 and time.time() < deadline:
        line = proc.stdout.readline().decode("utf-8").strip()
        if not line:
            break
        obj = json.loads(line)
        assert obj["v"] == 1 and isinstance(obj["seq"], int) and isinstance(obj["ts"], float)
        received[obj["type"]] = obj

    assert received["pong"]["echo_seq"] == 10
    assert received["voice_config_updated"]["voice_name"] == "Charon"
    assert received["voice_config_updated"]["voice_fallback_to_charon"] is True
    assert received["voice_config_updated"]["user_title"] == "執行長"
    assert received["mute_state"]["muted"] is True
    assert received["context_updated"]["ok"] is True

    proc.stdin.close()
    exit_code = proc.wait(timeout=3.0)
    assert exit_code == 0
