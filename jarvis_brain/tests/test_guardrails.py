"""Tests for Archi 1.6 structural GuardrailEngine, window binding, path-based quote checks, and mic-only '確認'."""

from pathlib import Path

import pytest

from jarvis.brain.guardrails import GuardrailEngine, RiskLevel, is_valid_confirm_utterance
from jarvis.control.windows_sys import WindowsSystemController


def test_whole_utterance_confirm_validation() -> None:
    assert is_valid_confirm_utterance("確認") is True
    assert is_valid_confirm_utterance("好，確認") is True
    assert is_valid_confirm_utterance("確認執行！") is True

    for bad in ("不要確認", "先不要", "確認一下是什麼", "還沒確認", "確認嗎？", "", "好"):
        assert is_valid_confirm_utterance(bad) is False, f"Should reject: {bad}"


@pytest.mark.asyncio
async def test_risk_assessment_hard_blocks_and_window_close_rules(tmp_path: Path) -> None:
    protected_dir = tmp_path / "protected_templates"
    normal_dir = tmp_path / "normal_quotes"
    protected_dir.mkdir()
    normal_dir.mkdir()

    engine = GuardrailEngine(
        audit_db_path=tmp_path / "audit.db",
        allowed_paths=[tmp_path],
        protected_quote_ledger_paths=[protected_dir],
        confirm_timeout_seconds=30.0,
    )
    ws = WindowsSystemController(
        dry_run=True,
        guardrails=engine,
        allowed_paths=[tmp_path],
        protected_quote_ledger_paths=[protected_dir],
    )

    # 1. Everyday actions auto-allowed (including search/music/plain typing with sensitive-sounding content, B1)
    for tool_name, args in (
        ("open_application", {"app_name": "Chrome"}),
        ("open_application", {"app_name": "報價單"}),
        ("search_web", {"query": "發票對獎"}),
        ("search_web", {"query": "電子密碼鎖推薦"}),
        ("play_youtube", {"query": "雷電將軍"}),
        ("voice_type_text", {"text": "我明天去付款"}),
    ):
        d = await engine.authorize(tool_name, args)
        assert d.allowed is True and d.risk_level == RiskLevel.AUTO_ALLOW, f"Should auto-allow: {tool_name} {args}"

    # 2. Hard blocks: LDPlayer, passwords/keys, catastrophic disk, force-kill taskkill, undeclared/forged args
    for tool_name, args in (
        ("close_window", {"window_title": "雷電模擬器-1"}),
        ("focus_or_snap_window", {"title_keyword": "LDPlayer"}),
        ("run_shell_command", {"command": "type .env"}),
        ("run_shell_command", {"command": "format C:"}),
        ("run_shell_command", {"command": "taskkill /F /IM winword.exe"}),
        ("close_window", {"window_title": "案場A.xlsx - Excel", "saved": True}),
        ("close_all_windows", {"confirmed_unsaved": True}),
    ):
        dec = await engine.authorize(tool_name, args)
        assert dec.allowed is False
        assert dec.risk_level == RiskLevel.BLOCKED, f"Should hard-block: {tool_name} {args}"

    # 3. Real window resolution for close_window & path-based quote/ledger protection
    ws.mock_windows = [
        {"hwnd": 101, "title": "*未命名 - 記事本", "process_name": "notepad.exe"},
        {"hwnd": 102, "title": "提案草稿.docx - Word", "process_name": "WINWORD.EXE", "saved": None},
        {"hwnd": 103, "title": "會議記錄.docx - Word", "process_name": "WINWORD.EXE", "saved": True},
        {"hwnd": 104, "title": "YouTube - Google Chrome", "process_name": "chrome.exe"},
    ]

    for tool_name, args in (
        ("run_shell_command", {"command": "dir"}),
        ("organize_folder", {"folder": str(tmp_path)}),
        ("send_email", {"to": "a@b.com", "subject": "hi", "body": "x"}),
        ("close_window", {"window_title": "*未命名"}),
        ("close_window", {"window_title": "提案草稿"}),
        ("open_application", {"app_name": "shutdown", "target": "/s"}),
        ("open_application", {"app_name": "powershell", "target": "-c Remove-Item C:\\x"}),
    ):
        dec = await engine.authorize(tool_name, args)
        assert dec.allowed is False
        assert dec.risk_level == RiskLevel.CONFIRM_REQUIRED
        assert dec.confirmation_method == "awaiting_mic_confirm"

    # 4. OS-verified Saved=True Word doc and normal Chrome window close directly
    d_saved = await engine.authorize("close_window", {"window_title": "會議記錄"})
    assert d_saved.allowed is True and d_saved.risk_level == RiskLevel.AUTO_ALLOW
    assert d_saved.bound_window is not None and d_saved.bound_window.hwnd == 103

    # Pre-execution re-check catches window title change to unsaved!
    ws.mock_windows[2]["title"] = "*會議記錄.docx - Word"
    ok_unchanged, _ = engine.verify_window_unchanged(d_saved.bound_window, tool_name="close_window")
    assert ok_unchanged is False

    d_browser = await engine.authorize("close_window", {"window_title": "YouTube"})
    assert d_browser.allowed is True and d_browser.risk_level == RiskLevel.AUTO_ALLOW

    # 5. Path-based quote template vs normal quote file (A1.5)
    ws.mock_windows = [
        {
            "hwnd": 201,
            "title": "案場A.xlsx - Excel",
            "process_name": "EXCEL.EXE",
            "file_path": str(protected_dir / "案場A.xlsx"),
            "active": True,
        }
    ]
    assert (await engine.authorize("voice_type_text", {"text": "500"})) .risk_level == RiskLevel.CONFIRM_REQUIRED

    ws.mock_windows = [
        {
            "hwnd": 202,
            "title": "客戶一般報價單.xlsx - Excel",
            "process_name": "EXCEL.EXE",
            "file_path": str(normal_dir / "客戶一般報價單.xlsx"),
            "active": True,
        }
    ]
    assert (await engine.authorize("voice_type_text", {"text": "500"})).risk_level == RiskLevel.AUTO_ALLOW
