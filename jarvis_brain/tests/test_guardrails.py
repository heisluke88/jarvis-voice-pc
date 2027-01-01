"""Tests for Archi 1.6 GuardrailEngine, LDPlayer/secret blocks, window save checks, and mic-only '確認'."""

from pathlib import Path

import pytest

from jarvis.brain.guardrails import GuardrailEngine, RiskLevel, is_valid_confirm_utterance


def test_whole_utterance_confirm_validation() -> None:
    assert is_valid_confirm_utterance("確認") is True
    assert is_valid_confirm_utterance("好，確認") is True
    assert is_valid_confirm_utterance("確認執行！") is True

    # Negative / ambiguous utterances explicitly required by Claude回覆 問題 4
    for bad in ("不要確認", "先不要", "確認一下是什麼", "還沒確認", "確認嗎？", "", "好"):
        assert is_valid_confirm_utterance(bad) is False, f"Should reject: {bad}"


@pytest.mark.asyncio
async def test_risk_assessment_hard_blocks_and_window_close_rules(tmp_path: Path) -> None:
    engine = GuardrailEngine(
        audit_db_path=tmp_path / "audit.db",
        allowed_paths=[tmp_path],
        confirm_timeout_seconds=30.0,
    )

    # 1. Everyday actions auto-allowed
    d0 = await engine.authorize("open_application", {"app_name": "Chrome"})
    assert d0.allowed is True and d0.risk_level == RiskLevel.AUTO_ALLOW

    # 2. Hard blocks: LDPlayer, passwords/keys, catastrophic disk, force-kill taskkill
    for tool_name, args in (
        ("close_window", {"window_title": "雷電模擬器-1"}),
        ("focus_or_snap_window", {"window_title": "LDPlayer"}),
        ("run_shell_command", {"command": "type .env"}),
        ("voice_type_text", {"text": "我的 GEMINI_API_KEY 是 secret"}),
        ("run_shell_command", {"command": "format C:"}),
        ("run_shell_command", {"command": "taskkill /F /IM winword.exe"}),
    ):
        dec = await engine.authorize(tool_name, args)
        assert dec.allowed is False
        assert dec.risk_level == RiskLevel.BLOCKED

    # 3. Red-line actions require spoken mic '確認'
    for tool_name, args in (
        ("run_shell_command", {"command": "dir"}),
        ("organize_folder", {"folder": str(tmp_path)}),
        ("send_email", {"to": "a@b.com", "subject": "hi", "body": "x"}),
        ("close_window", {"window_title": "*未命名 - 記事本", "process_name": "notepad.exe"}),
        ("close_window", {"window_title": "提案草稿.docx - Word", "process_name": "WINWORD.EXE"}),
    ):
        dec = await engine.authorize(tool_name, args)
        assert dec.allowed is False
        assert dec.risk_level == RiskLevel.CONFIRM_REQUIRED
        assert dec.confirmation_method == "awaiting_mic_confirm"

    # 4. Verified Saved=True Office doc (non-quote/non-ledger) and normal browser close directly
    d_saved = await engine.authorize(
        "close_window",
        {"window_title": "會議記錄.docx - Word", "process_name": "WINWORD.EXE", "saved": True},
    )
    assert d_saved.allowed is True and d_saved.risk_level == RiskLevel.AUTO_ALLOW

    d_browser = await engine.authorize(
        "close_window",
        {"window_title": "YouTube - Google Chrome", "process_name": "chrome.exe"},
    )
    assert d_browser.allowed is True and d_browser.risk_level == RiskLevel.AUTO_ALLOW
