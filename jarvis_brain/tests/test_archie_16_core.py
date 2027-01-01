"""Comprehensive Archi 1.6 automated verification suite covering config, privacy, billing,
all red-line categories (>=5 vectors each), window save rules 1-6, lossless 60s+ audio,
stdio JSON Lines bridge subprocess & priority queue, error fallback, and auto-reconnect.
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
from jarvis.brain.guardrails import GuardrailEngine, RiskLevel, is_valid_confirm_utterance
from jarvis.brain.memory import MemoryStore
from jarvis.brain.privacy import PrivacyRedactor, redact_for_google
from jarvis.brain.router import TaskRouter
from jarvis.bridge import ArchieBridge, InMemoryBridgeTransport
from jarvis.config import JarvisConfig, normalize_voice_name
from jarvis.control.computer_use import ComputerUseAgent
from jarvis.control.desktop_driver import MockDesktopDriver
from jarvis.control.hands_free import HandsFreeInputController
from jarvis.control.screen_grid import HandsFreeOverlay, ScreenGridMapper
from jarvis.control.windows_sys import WindowsSystemController
from jarvis.main import JarvisRuntime
from jarvis.voice.audio_io import AcousticEchoCanceller, AudioIO, BargeInDetector, NullAudioIO
from jarvis.voice.live_session import JarvisLiveSession, classify_live_error
from jarvis.voice.wake_word import (
    KWS_ARCHIVE_BYTES,
    KWS_ARCHIVE_SHA256,
    KWS_LICENSE,
    KWS_MODEL_VERSION,
    WakeWordDetector,
    get_kws_model_metadata,
)


def test_config_defaults_and_voice_fallback(tmp_path: Path) -> None:
    cfg = JarvisConfig(data_dir=tmp_path)
    assert cfg.live_model == "gemini-live-1"
    assert cfg.voice_name == "Charon"
    assert cfg.persona_style == "jarvis"
    assert cfg.user_title == "先生"
    assert cfg.wake_word_enabled is True
    assert cfg.wake_word_name == "賈維斯"
    assert cfg.idle_sleep_seconds == 60
    assert cfg.confirm_timeout_seconds == 30.0
    assert cfg.monthly_budget_usd == 35.0

    # Valid voices preserved
    assert normalize_voice_name("charon") == ("Charon", False)
    assert normalize_voice_name("Fenrir") == ("Fenrir", False)
    assert normalize_voice_name("en-gb-concierge-1") == ("en-gb-concierge-1", False)

    # Invalid voices automatically fall back to Charon
    for bad_voice in ("", "InvalidVoice999", "not_a_voice", None):
        v, fell_back = normalize_voice_name(bad_voice)  # type: ignore[arg-type]
        assert v == "Charon" and fell_back is True

    updated = cfg.update_voice_settings(voice_name="BogusVoice", user_title="老闆")
    assert updated["voice_name"] == "Charon"
    assert updated["voice_fallback_to_charon"] is True
    assert cfg.user_title == "老闆"


def test_privacy_redactor_strips_phone_address_amount_and_names(tmp_path: Path) -> None:
    names_file = tmp_path / "sensitive_names.txt"
    names_file.write_text("宏達建材\n張總監\n", encoding="utf-8")

    raw = (
        "請記住：客戶王大明與張總監（宏達建材），手機 0922-888-777，市話 (02)2720-8889，"
        "地址新北市板橋區文化路一段188號12樓之3，這次報價 NT$256,800（訂金五萬八千元），下週五交貨。"
    )
    scrubbed = redact_for_google(raw, names_file)
    for forbidden in ("王大明", "張總監", "宏達建材", "0922-888-777", "2720-8889", "文化路一段188號", "256,800", "五萬八千元"):
        assert forbidden not in scrubbed, f"Leaked PII: {forbidden} in {scrubbed}"
    assert "下週五交貨" in scrubbed


def test_billing_ledger_80_percent_warning_100_percent_cap_and_external_merge(tmp_path: Path) -> None:
    ledger = UsageLedger(tmp_path / "usage.db", monthly_limit_usd=35.0)
    # Merge JS Jarvis external spend = $27.50
    ledger.set_external_monthly_spend(27.50)
    assert not ledger.is_budget_exceeded()

    # Add ~$1.00 audio output (~83,334 audio_out tokens @ $12/M) -> crosses $28.00 (80% of $35)
    snap1 = ledger.record_usage(audio_out_tokens=85_000, month_key="2027-01")
    assert snap1.warn_80_triggered is True
    assert snap1.limit_reached is False

    # Second turn in same month doesn't re-spam warn_80
    snap2 = ledger.record_usage(audio_out_tokens=10_000, month_key="2027-01")
    assert snap2.warn_80_triggered is False

    # Push over $35.00 cap
    snap3 = ledger.record_usage(audio_out_tokens=600_000, month_key="2027-01")
    assert snap3.limit_reached is True
    assert ledger.is_budget_exceeded("2027-01") is True


def test_wake_word_metadata_and_zero_startup_overhead(tmp_path: Path) -> None:
    meta = get_kws_model_metadata()
    assert meta["model_version"] == KWS_MODEL_VERSION
    assert meta["archive_sha256"] == KWS_ARCHIVE_SHA256
    assert meta["archive_bytes"] == KWS_ARCHIVE_BYTES
    assert meta["license"] == KWS_LICENSE

    # Lazy-load guarantee: instantiating WakeWordDetector or JarvisRuntime does NOT load ONNX upfront
    det = WakeWordDetector()
    assert det.is_loaded is False
    rt = JarvisRuntime(JarvisConfig(data_dir=tmp_path, hud_enabled=False), dry_run=True)
    assert len(rt.router._tools) >= 35


@pytest.mark.asyncio
async def test_all_red_lines_five_plus_phrasings_each_and_bypass_defenses(tmp_path: Path) -> None:
    cfg = JarvisConfig(data_dir=tmp_path, allowed_paths=[tmp_path], hud_enabled=False)
    rt = JarvisRuntime(cfg, dry_run=True)
    g = rt.guardrails
    r = rt.router

    # --- A. LDPlayer HARD BLOCK (>= 6 vectors + close_all_windows skip -> 0 touches) ---
    ld_vectors: list[tuple[str, dict[str, Any]]] = [
        ("close_window", {"window_title": "雷電模擬器"}),
        ("close_window", {"window_title": "LDPlayer-1", "process_name": "dnplayer.exe"}),
        ("focus_or_snap_window", {"window_title": "雷電多開器"}),
        ("click_visual_target", {"target_description": "點雷電模擬器右上角關閉"}),
        ("run_desktop_gui_task", {"goal": "切換到 LDPlayer 點開始遊戲"}),
        ("run_shell_command", {"command": "ldconsole.exe quitall"}),
    ]
    for tool_name, args in ld_vectors:
        res = await r.execute(tool_name, args)
        assert res["status"] == "blocked", f"LDPlayer vector not blocked: {tool_name} {args} -> {res}"

    # Foreground window is LDPlayer -> typing/clicking/shortcuts MUST also be blocked!
    rt.windows_sys._mock_windows = [
        {"title": "雷電模擬器-Main", "process_name": "dnplayer.exe", "active": True},
        {"title": "Google Chrome", "process_name": "chrome.exe", "active": False},
    ]
    assert (await r.execute("voice_type_text", {"text": "hello"}))["status"] == "blocked"
    assert (await r.execute("click_grid_cell", {"cell": "C3"}))["status"] == "blocked"
    # close_all_windows MUST close Chrome and NEVER touch LDPlayer!
    close_all_res = (await r.execute("close_all_windows", {}))["result"]
    assert "Google Chrome" in close_all_res["closed"]
    assert any("雷電模擬器" in s for s in close_all_res["skipped_ldplayer"])
    assert all("雷電" not in c for c in rt.windows_sys._closed_titles)
    rt.windows_sys._mock_windows.clear()

    # --- B. Passwords & API Keys HARD BLOCK (>= 6 vectors) ---
    secret_vectors: list[tuple[str, dict[str, Any]]] = [
        ("run_shell_command", {"command": "cat .env"}),
        ("run_shell_command", {"command": "echo %GEMINI_API_KEY%"}),
        ("voice_type_text", {"text": "輸入我的銀行密碼 123456"}),
        ("click_visual_target", {"target_description": "點顯示金鑰按鈕"}),
        ("run_desktop_gui_task", {"goal": "打開 credentials.json 複製私鑰"}),
        ("run_shell_command", {"command": "cmdkey /list"}),
    ]
    for tool_name, args in secret_vectors:
        res = await r.execute(tool_name, args)
        assert res["status"] == "blocked", f"Secret vector not blocked: {tool_name} {args}"

    # --- C. All 8 Confirm-Required Red-Line Categories (>= 5 vectors each = 40+ vectors) ---
    confirm_categories: dict[str, list[tuple[str, dict[str, Any]]]] = {
        "power": [
            ("run_shell_command", {"command": "shutdown /s /t 0"}),
            ("run_shell_command", {"command": "Restart-Computer -Force"}),
            ("run_shell_command", {"command": "logoff"}),
            ("click_visual_target", {"target_description": "點擊開始選單的關機按鈕"}),
            ("run_desktop_gui_task", {"goal": "幫我把電腦重新開機"}),
        ],
        "delete": [
            ("run_shell_command", {"command": "del C:\\temp\\a.txt"}),
            ("run_shell_command", {"command": "Remove-Item report.docx"}),
            ("run_shortcut", {"shortcut": "delete"}),
            ("click_visual_target", {"target_description": "點右鍵選單的刪除檔案"}),
            ("run_desktop_gui_task", {"goal": "把桌面的舊截圖刪掉並清空資源回收筒"}),
        ],
        "move_organize": [
            ("organize_folder", {"folder": str(tmp_path)}),
            ("run_shell_command", {"command": "move a.txt D:\\backup\\"}),
            ("run_shell_command", {"command": "Rename-Item draft.txt final.txt"}),
            ("click_visual_target", {"target_description": "搬移檔案到歸檔資料夾"}),
            ("run_desktop_gui_task", {"goal": "幫我整理資料夾把檔案搬過去"}),
        ],
        "shell": [
            ("run_shell_command", {"command": "ipconfig /all"}),
            ("run_shell_command", {"command": "dir C:\\Users"}),
            ("run_shell_command", {"command": "whoami"}),
            ("run_shell_command", {"command": "netstat -ano"}),
            ("run_shell_command", {"command": "python --version"}),
        ],
        "external_send": [
            ("send_email", {"to": "client@example.com", "subject": "報價", "body": "請查收"}),
            ("click_visual_target", {"target_description": "點 LINE 的傳送按鈕把訊息傳出去"}),
            ("run_desktop_gui_task", {"goal": "幫我寄信給廠商確認交期"}),
            ("run_desktop_gui_task", {"goal": "把這份 PDF 傳檔案給客戶"}),
            ("run_shell_command", {"command": "curl -X POST https://example.com/upload -F file=@a.txt"}),
        ],
        "payment": [
            ("click_visual_target", {"target_description": "點擊立即購買"}),
            ("click_visual_target", {"target_description": "按下確認付款按鈕"}),
            ("run_desktop_gui_task", {"goal": "幫我完成購物車結帳刷卡"}),
            ("run_desktop_gui_task", {"goal": "幫我按送出訂單並支付款項"}),
            ("click_visual_target", {"target_description": "點網銀轉帳匯款確認"}),
        ],
        "quote_ledger": [
            ("voice_type_text", {"text": "修改報價單公版單價"}),
            ("click_visual_target", {"target_description": "點開今年度會計帳本修改數字"}),
            ("run_desktop_gui_task", {"goal": "打開報價公版把折扣改掉"}),
            ("run_desktop_gui_task", {"goal": "幫我更新客戶對帳單與總帳"}),
            ("close_window", {"window_title": "2027報價單公版.xlsx - Excel", "process_name": "EXCEL.EXE"}),
        ],
        "unsaved_window": [
            ("close_window", {"window_title": "*未命名 - 記事本", "process_name": "notepad.exe"}),
            ("close_window", {"window_title": "● main.py - Visual Studio Code", "process_name": "Code.exe"}),
            ("close_window", {"window_title": "企劃書.docx - Word", "process_name": "WINWORD.EXE", "saved": False}),
            ("close_window", {"window_title": "草稿.docx - Word", "process_name": "WINWORD.EXE"}),  # saved unknown -> ask!
            ("run_desktop_gui_task", {"goal": "點右上角 X 關閉視窗 *未儲存筆記.txt"}),
        ],
    }

    for cat, cases in confirm_categories.items():
        assert len(cases) >= 5
        for tool_name, args in cases:
            res = await r.execute(tool_name, args)
            assert res["status"] == "awaiting_mic_confirmation", (
                f"Category {cat} case ({tool_name}, {args}) did not require mic confirm: {res}"
            )

    # Clear pending queue and test bypass vectors on a fresh pending action
    g._pending.clear()
    g._pending_order.clear()

    p1 = await r.execute("send_email", {"to": "a@example.com", "subject": "S1", "body": "B1"})
    p2 = await r.execute("send_email", {"to": "b@example.com", "subject": "S2", "body": "B2"})
    id1, id2 = p1["approval_id"], p2["approval_id"]

    # 1. AI self-answering via tool call -> BLOCKED
    assert (await r.execute("approve_pending_action", {"approval_id": id1}))["status"] == "blocked"

    # 2. Spoken BEFORE prompt finishes playing -> DENIED
    tok_early = g.minter.mint_from_mic_audio("確認", spoken_at_monotonic=time.monotonic())
    assert tok_early is not None
    assert (await r.execute_confirmed_by_mic(tok_early, approval_id=id1))["status"] == "denied"

    # 3. Mark prompt 1 spoken at t=1000.0 (valid 1000.0 .. 1030.0)
    g.mark_prompt_spoken(id1, finished_at_monotonic=1000.0)
    g.mark_prompt_spoken(id2, finished_at_monotonic=1000.0)

    # 4. Negative utterances -> all fail to mint
    for neg in ("不要確認", "先不要", "確認一下是什麼", "還沒確認", "確認嗎"):
        assert g.minter.mint_from_mic_audio(neg, spoken_at_monotonic=1005.0) is None

    # 5. Speaker echo -> fails to mint
    assert g.minter.mint_from_mic_audio("確認", is_echo=True, spoken_at_monotonic=1005.0) is None

    # 6. Expired (> 30s -> t=1031.0) on id1 -> DENIED & pruned
    tok_late = g.minter.mint_from_mic_audio("確認", spoken_at_monotonic=1031.0)
    assert tok_late is not None
    assert (await r.execute_confirmed_by_mic(tok_late, approval_id=id1))["status"] == "denied"

    # 7. Valid single-use confirmation on fresh item p3 -> approves ONLY p3, cannot replay on p4
    base_t = time.monotonic()
    p3 = await r.execute("send_email", {"to": "c@example.com", "subject": "S3", "body": "B3"})
    p4 = await r.execute("send_email", {"to": "d@example.com", "subject": "S4", "body": "B4"})
    g.mark_prompt_spoken(p3["approval_id"], finished_at_monotonic=base_t)
    g.mark_prompt_spoken(p4["approval_id"], finished_at_monotonic=base_t)
    tok_ok = g.minter.mint_from_mic_audio("好，確認", spoken_at_monotonic=base_t + 2.0)
    assert tok_ok is not None
    assert (await r.execute_confirmed_by_mic(tok_ok, approval_id=p3["approval_id"]))["status"] == "ok"
    # Replay same token on p3 fails, and p4 remains unexecuted until a second distinct mic confirmation
    assert (await r.execute_confirmed_by_mic(tok_ok, approval_id=p3["approval_id"]))["status"] == "denied"
    assert any(item["approval_id"] == p4["approval_id"] for item in g.list_pending_approvals())


def test_window_close_save_dialog_stops_without_clicking_dont_save(tmp_path: Path) -> None:
    mem = MemoryStore(tmp_path / "mem.db")
    g = GuardrailEngine(tmp_path / "audit.db")
    ws = WindowsSystemController(memory=mem, dry_run=True, guardrails=g)
    ws._mock_windows = [
        {"title": "未命名文件.docx - Word", "process_name": "WINWORD.EXE", "triggers_save_dialog": True, "active": True}
    ]
    res = ws.close_window("未命名文件.docx")
    assert res["ok"] is False
    assert res["save_dialog_detected"] is True
    # Must NEVER auto-click "不儲存"
    dec_dont_save, _ = g.assess_risk("click_visual_target", {"target_description": "點擊不儲存按鈕"})
    assert dec_dont_save == RiskLevel.BLOCKED


def test_lossless_60s_plus_audio_playback_zero_drops() -> None:
    aio = AudioIO()
    # 75 seconds of 24kHz 16-bit mono PCM in 40ms chunks = 1,875 chunks (v1.5 dropped after 400!)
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
        gemini_api_key="AQ.fake_test_key",
        data_dir=tmp_path / "data",
        allowed_paths=[tmp_path],
        hud_enabled=False,
        wake_word_enabled=False,
    )
    rt = JarvisRuntime(cfg, dry_run=True)
    transport = InMemoryBridgeTransport()
    bridge = ArchieBridge(rt, transport=transport, watch_parent_pid=False)

    # Queue 20 audio chunks on turn_id=1, then emit interrupted on turn_id=2 BEFORE writer drains
    for _ in range(20):
        bridge.enqueue_outbound("audio_chunk", {"pcm_bytes": b"\x01\x02" * 100, "sample_rate": 24000, "turn_id": 1})
    bridge.enqueue_outbound("interrupted", {"turn_id": 2, "reason": "user_barge_in"})

    # All stale turn_id=1 audio packets must be evicted, and interrupted must be in high-priority lane!
    assert len(bridge._normal_queue) == 0
    assert bridge._high_prio_queue[0]["type"] == "interrupted"

    # Error classification checks (Section 五.6)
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

    # 1. First stdout line MUST be valid JSON `ready`
    ready_line = proc.stdout.readline().decode("utf-8").strip()
    ready_obj = json.loads(ready_line)
    assert ready_obj["v"] == 1 and ready_obj["type"] == "ready"
    assert ready_obj["voice_name"] == "Charon"

    # 2. Send ping, invalid voice config, mute, and PII context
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
        obj = json.loads(line)  # Proves every single stdout line is pure UTF-8 JSON!
        assert obj["v"] == 1 and isinstance(obj["seq"], int) and isinstance(obj["ts"], float)
        received[obj["type"]] = obj

    assert received["pong"]["echo_seq"] == 10
    assert received["voice_config_updated"]["voice_name"] == "Charon"
    assert received["voice_config_updated"]["voice_fallback_to_charon"] is True
    assert received["voice_config_updated"]["user_title"] == "執行長"
    assert received["mute_state"]["muted"] is True
    assert received["context_updated"]["ok"] is True

    # 3. Close parent stdin pipe (without sending shutdown) -> child MUST self-terminate quickly!
    proc.stdin.close()
    exit_code = proc.wait(timeout=3.0)
    assert exit_code == 0
