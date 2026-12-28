"""Tests for three-tier GuardrailEngine and destructive command filtering."""

from pathlib import Path
from typing import Any

import pytest

from jarvis.brain.guardrails import GuardrailEngine, RiskLevel


@pytest.mark.asyncio
async def test_risk_assessment_and_hard_blocks(tmp_path: Path) -> None:
    allowed_dir = tmp_path / "workspace"
    allowed_dir.mkdir()

    confirm_calls: list[tuple[str, RiskLevel]] = []

    async def fake_screen_confirm(
        tool_name: str, reason: str, args: dict[str, Any], risk: RiskLevel
    ) -> bool:
        confirm_calls.append((tool_name, risk))
        return False

    engine = GuardrailEngine(
        audit_db_path=tmp_path / "audit.db",
        allowed_paths=[allowed_dir],
        screen_confirm_cb=fake_screen_confirm,
    )

    # Level 0: read-only auto allowed
    d0 = await engine.authorize("get_current_time", {})
    assert d0.allowed is True
    assert d0.risk_level == RiskLevel.AUTO_ALLOW

    # Hard blocked destructive command
    d_block = await engine.authorize("run_shell_command", {"command": "format C:"})
    assert d_block.allowed is False
    assert d_block.risk_level == RiskLevel.BLOCKED

    # Elevated / destructive shell command -> SCREEN_CONFIRM
    d_rm = await engine.authorize("run_shell_command", {"command": "Remove-Item test.txt"})
    assert d_rm.allowed is False
    assert d_rm.risk_level == RiskLevel.SCREEN_CONFIRM

    # Email send -> SCREEN_CONFIRM
    d_mail = await engine.authorize("send_email", {"to": "a@b.com", "subject": "hi", "body": "x"})
    assert d_mail.allowed is False
    assert d_mail.risk_level == RiskLevel.SCREEN_CONFIRM

    # Path outside allowed workspace -> SCREEN_CONFIRM
    d_out = await engine.authorize("organize_folder", {"folder": str(tmp_path / "outside")})
    assert d_out.allowed is False
    assert d_out.risk_level == RiskLevel.SCREEN_CONFIRM

    assert len(confirm_calls) == 3
    audits = engine.get_recent_audits(limit=10)
    assert len(audits) == 5
