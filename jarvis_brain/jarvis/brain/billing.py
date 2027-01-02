"""Local usage & monthly budget ledger for Archi 1.6 (Section 七、費用 & Claude回覆 A3).

- Tracks token counts, audio seconds, and estimated USD cost for every session/turn.
- Configurable monthly cap (default US$35.00).
- Emits warning at >= 80% of monthly cap.
- Pre-checks estimated next-turn cost before crossing the cap ("快到上限前先看估計金額，不要等超過才知道"),
  and immediately halts active connections + notifies external host (`fallback_required`) ONCE at cap.
- Supports merging external spend (e.g. from JS Jarvis) into a unified monthly cap.
"""

from __future__ import annotations

import sqlite3
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Official Gemini Live 1 paid-tier rates (USD per 1,000,000 tokens)
RATE_TEXT_IN_PER_M = 0.75
RATE_AUDIO_IN_PER_M = 3.00
RATE_TEXT_OUT_PER_M = 4.50
RATE_AUDIO_OUT_PER_M = 12.00

# Approximate audio token density (~25 tokens/sec on Gemini Live native audio)
AUDIO_TOKENS_PER_SECOND = 25.0


@dataclass
class UsageSnapshot:
    month_key: str
    turn_usd: float
    monthly_spent_usd: float
    monthly_limit_usd: float
    budget_ratio: float
    warn_80_triggered: bool
    limit_reached: bool
    turn_tokens: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "month": self.month_key,
            "turn_usd": round(self.turn_usd, 6),
            "monthly_spent_usd": round(self.monthly_spent_usd, 4),
            "monthly_limit_usd": round(self.monthly_limit_usd, 2),
            "budget_percent": round(self.budget_ratio * 100.0, 2),
            "warn_80_triggered": self.warn_80_triggered,
            "limit_reached": self.limit_reached,
            "turn_tokens": self.turn_tokens,
        }


class UsageLedger:
    """SQLite-backed monthly API cost tracker and hard circuit breaker."""

    def __init__(
        self,
        db_path: str | Path,
        monthly_limit_usd: float = 35.0,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.monthly_limit_usd = max(0.01, float(monthly_limit_usd))
        self._warned_months: set[str] = set()
        self._external_monthly_usd: float = 0.0
        self._recent_normal_turn_costs: list[float] = []
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS usage_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    month_key TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    model TEXT NOT NULL,
                    text_in_tokens INTEGER NOT NULL DEFAULT 0,
                    audio_in_tokens INTEGER NOT NULL DEFAULT 0,
                    text_out_tokens INTEGER NOT NULL DEFAULT 0,
                    audio_out_tokens INTEGER NOT NULL DEFAULT 0,
                    estimated_usd REAL NOT NULL DEFAULT 0.0
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_usage_month ON usage_ledger(month_key);"
            )

    @staticmethod
    def current_month_key(now: datetime | None = None) -> str:
        dt = now or datetime.now(timezone.utc)
        return dt.strftime("%Y-%m")

    def set_external_monthly_spend(self, external_usd: float) -> None:
        """Allow JS Jarvis host to merge its own monthly spend into the shared cap."""
        self._external_monthly_usd = max(0.0, float(external_usd))

    @staticmethod
    def estimate_usd(
        text_in_tokens: int = 0,
        audio_in_tokens: int = 0,
        text_out_tokens: int = 0,
        audio_out_tokens: int = 0,
        audio_in_seconds_fallback: float = 0.0,
        audio_out_seconds_fallback: float = 0.0,
    ) -> float:
        if audio_in_tokens <= 0 and audio_in_seconds_fallback > 0:
            audio_in_tokens = int(round(audio_in_seconds_fallback * AUDIO_TOKENS_PER_SECOND))
        if audio_out_tokens <= 0 and audio_out_seconds_fallback > 0:
            audio_out_tokens = int(round(audio_out_seconds_fallback * AUDIO_TOKENS_PER_SECOND))
        return (
            text_in_tokens * RATE_TEXT_IN_PER_M
            + audio_in_tokens * RATE_AUDIO_IN_PER_M
            + text_out_tokens * RATE_TEXT_OUT_PER_M
            + audio_out_tokens * RATE_AUDIO_OUT_PER_M
        ) / 1_000_000.0

    def get_monthly_spent_usd(self, month_key: str | None = None) -> float:
        mk = month_key or self.current_month_key()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(estimated_usd), 0.0) AS total FROM usage_ledger WHERE month_key = ?",
                (mk,),
            ).fetchone()
        local_sum = float(row["total"]) if row else 0.0
        return local_sum + self._external_monthly_usd

    def remaining_budget_usd(self, month_key: str | None = None) -> float:
        return max(0.0, self.monthly_limit_usd - self.get_monthly_spent_usd(month_key))

    def estimate_next_turn_usd(self, additional_known_usd: float = 0.0) -> float:
        """Estimate the upcoming turn's cost so we stop BEFORE exceeding the cap when near 100%."""
        if self._recent_normal_turn_costs:
            typical = float(statistics.median(self._recent_normal_turn_costs[-10:]))
        else:
            # Typical 1-turn Gemini Live voice exchange (~2k prompt + ~200 audio out tokens ≈ $0.004)
            typical = min(0.005, self.monthly_limit_usd * 0.02)
        return max(typical, float(additional_known_usd))

    def is_budget_exceeded(
        self,
        month_key: str | None = None,
        *,
        projected_extra_usd: float = 0.0,
        precheck_next_turn: bool = False,
    ) -> bool:
        spent = self.get_monthly_spent_usd(month_key)
        if spent >= self.monthly_limit_usd:
            return True
        extra = float(projected_extra_usd)
        if precheck_next_turn:
            extra = max(extra, self.estimate_next_turn_usd())
        return (spent + extra) >= self.monthly_limit_usd

    def record_usage(
        self,
        *,
        model: str = "gemini-live-1",
        text_in_tokens: int = 0,
        audio_in_tokens: int = 0,
        text_out_tokens: int = 0,
        audio_out_tokens: int = 0,
        audio_in_seconds_fallback: float = 0.0,
        audio_out_seconds_fallback: float = 0.0,
        month_key: str | None = None,
    ) -> UsageSnapshot:
        """Record one turn or session usage event and evaluate 80% / 100% thresholds."""
        if audio_in_tokens <= 0 and audio_in_seconds_fallback > 0:
            audio_in_tokens = int(round(audio_in_seconds_fallback * AUDIO_TOKENS_PER_SECOND))
        if audio_out_tokens <= 0 and audio_out_seconds_fallback > 0:
            audio_out_tokens = int(round(audio_out_seconds_fallback * AUDIO_TOKENS_PER_SECOND))

        turn_usd = self.estimate_usd(
            text_in_tokens=text_in_tokens,
            audio_in_tokens=audio_in_tokens,
            text_out_tokens=text_out_tokens,
            audio_out_tokens=audio_out_tokens,
        )
        # Track typical conversational turn sizes (ignore synthetic multi-dollar test jumps >15% of cap)
        if 0.0 < turn_usd <= (0.15 * self.monthly_limit_usd):
            self._recent_normal_turn_costs.append(turn_usd)
            if len(self._recent_normal_turn_costs) > 30:
                self._recent_normal_turn_costs = self._recent_normal_turn_costs[-30:]

        mk = month_key or self.current_month_key()
        now_iso = datetime.now(timezone.utc).isoformat()

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO usage_ledger (
                    month_key, created_at, model,
                    text_in_tokens, audio_in_tokens, text_out_tokens, audio_out_tokens,
                    estimated_usd
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mk,
                    now_iso,
                    model,
                    int(text_in_tokens),
                    int(audio_in_tokens),
                    int(text_out_tokens),
                    int(audio_out_tokens),
                    turn_usd,
                ),
            )

        monthly_total = self.get_monthly_spent_usd(mk)
        ratio = monthly_total / self.monthly_limit_usd
        # Trigger limit_reached either if we hit 100%, OR if remaining budget can't cover one more typical turn
        next_est = self.estimate_next_turn_usd() if self._recent_normal_turn_costs else 0.0
        limit_reached = (monthly_total >= self.monthly_limit_usd) or (
            next_est > 0.0 and (monthly_total + next_est) >= self.monthly_limit_usd
        )
        warn_80 = False
        if ratio >= 0.80 and mk not in self._warned_months:
            self._warned_months.add(mk)
            warn_80 = True

        return UsageSnapshot(
            month_key=mk,
            turn_usd=turn_usd,
            monthly_spent_usd=monthly_total,
            monthly_limit_usd=self.monthly_limit_usd,
            budget_ratio=ratio,
            warn_80_triggered=warn_80,
            limit_reached=limit_reached,
            turn_tokens={
                "text_in": int(text_in_tokens),
                "audio_in": int(audio_in_tokens),
                "text_out": int(text_out_tokens),
                "audio_out": int(audio_out_tokens),
            },
        )
