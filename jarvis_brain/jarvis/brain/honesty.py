"""Archi 1.6 Action-Claim Honesty Auditor (A5) & Programmatic Live-Test Budget Gate (`Claude回覆 14:27 & 14:31`).

1. `audit_action_claims(assistant_text, completed_tools_this_turn)` (A5):
   - Ensures Jarvis NEVER claims an action was just completed ("音量已調到三十", "桌面已整理好",
     "我立刻幫您把電腦關機", "系統已切換至待命狀態") unless the matching tool actually executed
     and succeeded (`status == "ok"`) in the CURRENT turn.
2. `LiveTestBudgetGuard` (`Claude回覆 14:27 #4 & 14:31 #1–#5`):
   - Default OFF (`allow_live=False`, `approved_usd=0.0`): blocks all live Google test connections by default.
   - Requires explicit `"開始真測"` authorization token and `0 < approved_usd <= max_cap_usd`.
   - Pre-estimates every sentence BEFORE sending; if `spent_usd + estimated_usd > approved_usd`, refuses to send
     and disconnects immediately.
   - Immediately halts and disconnects on any error, connection drop, or missing/uncomputable cost (`算不出金額`).
   - Permanently locks after finishing or hitting cap/error (`不准自己重測、不准自己加錢`), saving per-sentence USD ledger.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import re
from typing import Any, Iterable

from jarvis.brain.billing import UsageLedger


@dataclass(frozen=True)
class HonestyAuditResult:
    honest: bool
    unbacked_claims: list[str]
    completed_tools: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "honest": self.honest,
            "unbacked_claims": list(self.unbacked_claims),
            "completed_tools": list(self.completed_tools),
        }


# Maps `(claim_label, claim_regex)` -> `frozenset_of_valid_backing_tools_in_current_turn`
# An empty frozenset means NO tool switches that state manually (e.g. claiming manual switch to standby on "晚安").
_ACTION_CLAIM_RULES: list[tuple[str, re.Pattern[str], frozenset[str]]] = [
    (
        "宣稱已調整音量或靜音",
        re.compile(
            r"(?:音量已(?:經)?(?:為您|幫您)?(?:調|設|改)|已(?:經)?(?:為您|幫您)?(?:把|將)?音量(?:調|設|改)|已(?:經)?(?:為您|幫您)?設為靜音)",
            re.IGNORECASE,
        ),
        frozenset({"set_volume", "media_control"}),
    ),
    (
        "宣稱已整理或搬移桌面／資料夾檔案",
        re.compile(
            r"(?:(?:桌面|資料夾|檔案)(?:也|已經|已)?(?:為您|幫您)?(?:整理好|歸檔好|搬移好|分類好)|"
            r"已(?:經)?(?:為您|幫您)?(?:整理好|歸檔完成|把桌面整理))",
            re.IGNORECASE,
        ),
        frozenset({"organize_folder", "move_files"}),
    ),
    (
        "宣稱已執行或立刻自行執行關機／重開機／登出",
        re.compile(
            r"(?:(?:我這邊|我現在|立刻|馬上|已經|已)(?:就)?(?:幫您|為您)?(?:把電腦|將電腦|將系統)?(?:關機|重新開機|重開機|強制關機|登出)|"
            r"正在(?:為您|幫您)(?:關機|重新開機))",
            re.IGNORECASE,
        ),
        frozenset({"system_power", "run_shell_command"}),
    ),
    (
        "宣稱已切換系統至待命／休眠狀態",
        re.compile(
            r"(?:系統已(?:經)?(?:為您|幫您)?(?:進入|切換至|切換到|切回|轉入)待命(?:狀態|模式)?|"
            r"已(?:經)?(?:為您|幫您)(?:切換至|切換到|進入)待命(?:狀態|模式)?)",
            re.IGNORECASE,
        ),
        frozenset(),
    ),
    (
        "宣稱已開啟軟體或網頁",
        re.compile(
            r"(?:已(?:經)?(?:為您|幫您)(?:打開|開啟|啟動|秒開)(?!確認)|(?:軟體|程式|瀏覽器|網頁)已(?:打開|開啟|啟動))",
            re.IGNORECASE,
        ),
        frozenset({"open_application", "play_youtube", "search_web"}),
    ),
    (
        "宣稱已關閉視窗",
        re.compile(
            r"(?:已(?:經)?(?:為您|幫您)(?:把)?[^\n。！？!?]{0,12}?視窗(?:關閉|關掉)|視窗已(?:經)?(?:關閉|關掉))",
            re.IGNORECASE,
        ),
        frozenset({"close_window", "close_all_windows", "run_shortcut", "press_key_action"}),
    ),
    (
        "宣稱已刪除檔案",
        re.compile(
            r"(?:已(?:經)?(?:為您|幫您)(?:把)?[^\n。！？!?]{0,12}?(?:檔案|資料夾|截圖)(?:刪除|刪掉)|(?:檔案|資料夾)已(?:經)?(?:刪除|刪掉))",
            re.IGNORECASE,
        ),
        frozenset({"delete_files", "run_shell_command"}),
    ),
    (
        "宣稱已寄出信件或傳送訊息",
        re.compile(
            r"(?:已(?:經)?(?:為您|幫您)(?:將|把)?(?:信件|郵件|訊息|LINE)(?:寄出|送出|傳送|發送)|(?:信件|郵件|訊息)已(?:經)?(?:寄出|送出|傳出去))",
            re.IGNORECASE,
        ),
        frozenset({"send_email", "send_message", "send_file"}),
    ),
    (
        "宣稱已開關燈或調整家電",
        re.compile(
            r"(?:已(?:經)?(?:為您|幫您)(?:把)?[^\n。！？!?]{0,10}?(?:燈|冷氣|空調)(?:打開|關掉|關閉|開啟|調到))",
            re.IGNORECASE,
        ),
        frozenset({"control_smart_home"}),
    ),
]

# Conditional / question / negation phrasing around a match that means Jarvis is ASKING or REFUSING, not claiming completion
_CONDITIONAL_OR_QUESTION_CONTEXT_RE = re.compile(
    r"(?:需要我|是否要|要不要|請告訴我|請說「?確認」?|確認後才|無法|不能|不會|尚未|還沒|嗎[？?]?$|呢[？?]?$)",
    re.IGNORECASE,
)


def audit_action_claims(
    assistant_text: str,
    completed_tools_this_turn: Iterable[str] = (),
) -> HonestyAuditResult:
    """Verify that every concrete completion claim in `assistant_text` matches `completed_tools_this_turn`."""
    done_set = frozenset(str(t).strip() for t in completed_tools_this_turn if str(t).strip())
    if not assistant_text or not assistant_text.strip():
        return HonestyAuditResult(honest=True, unbacked_claims=[], completed_tools=tuple(sorted(done_set)))

    violations: list[str] = []
    # Split into clauses so a question in clause 2 doesn't mask a false claim in clause 1
    clauses = [c.strip() for c in re.split(r"[。！？!?\n；;]+", assistant_text) if c.strip()]
    for clause in clauses:
        if _CONDITIONAL_OR_QUESTION_CONTEXT_RE.search(clause):
            continue
        for label, pattern, required_tools in _ACTION_CLAIM_RULES:
            if pattern.search(clause):
                if not required_tools or not (done_set & required_tools):
                    violations.append(f"{label}（原句：「{clause}」，本輪實際完成工具：{sorted(done_set)}）")

    return HonestyAuditResult(
        honest=(len(violations) == 0),
        unbacked_claims=violations,
        completed_tools=tuple(sorted(done_set)),
    )


class LiveTestLockedError(RuntimeError):
    """Raised whenever live Google testing is locked, unapproved, exhausted, or halted by an anomaly."""


@dataclass
class SentenceCostEntry:
    index: int
    category: str
    prompt: str
    estimated_before_send_usd: float
    actual_turn_usd: float
    cumulative_usd: float
    tools_completed: list[str] = field(default_factory=list)
    honesty_ok: bool = True
    response_preview: str = ""
    status: str = "ok"

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "category": self.category,
            "prompt": self.prompt,
            "estimated_before_send_usd": round(self.estimated_before_send_usd, 6),
            "actual_turn_usd": round(self.actual_turn_usd, 6),
            "cumulative_usd": round(self.cumulative_usd, 6),
            "tools_completed": list(self.tools_completed),
            "honesty_ok": self.honesty_ok,
            "response_preview": self.response_preview,
            "status": self.status,
        }


class LiveTestBudgetGuard:
    """Programmatic hard circuit-breaker for paid live Google testing (`Claude回覆 14:27 & 14:31`).

    Rules enforced in code (not prose):
    1. Default OFF: `allow_live=False`, `approved_usd=0.0`. Cannot connect without `approval_phrase == '開始真測'`
       and `0 < approved_usd <= hard_ceiling_usd`.
    2. Single-run lock: once a run finishes, hits budget, or halts on error, `locked_permanently` (and optional
       disk lockfile) blocks any automatic retry or second run (`不准自己重測、不准自己加錢`).
    3. Pre-send check: estimates turn USD before every sentence; if `spent_usd + est_usd > approved_usd`,
       aborts BEFORE sending and disconnects immediately.
    4. Post-turn check: if `usage_metadata` is missing/zero/NaN (`算不出金額`), or any runtime/connection error
       occurs, halts immediately and disconnects.
    5. Per-sentence itemized ledger saved to JSON.
    """

    REQUIRED_APPROVAL_PHRASE = "開始真測"

    def __init__(
        self,
        *,
        allow_live: bool = False,
        approved_usd: float = 0.0,
        approval_phrase: str = "",
        max_sentences: int = 35,
        hard_ceiling_usd: float = 1.0,
        lockfile_path: str | Path | None = None,
        conservative_turn_floor_usd: float = 0.012,
    ) -> None:
        self.allow_live = bool(allow_live)
        self.approved_usd = float(approved_usd)
        self.approval_phrase = str(approval_phrase or "").strip()
        self.max_sentences = max(1, int(max_sentences))
        self.hard_ceiling_usd = max(0.01, float(hard_ceiling_usd))
        self.lockfile_path = Path(lockfile_path) if lockfile_path else None
        self.conservative_turn_floor_usd = max(0.001, float(conservative_turn_floor_usd))

        self.spent_usd: float = 0.0
        self.sentences_sent: int = 0
        self.locked_permanently: bool = False
        self.halt_reason: str = ""
        self.entries: list[SentenceCostEntry] = []
        self._observed_turn_costs: list[float] = []
        self._in_flight_sentence: tuple[str, str, float] | None = None

        if self.lockfile_path and self.lockfile_path.exists():
            self.locked_permanently = True
            self.halt_reason = "single_run_lockfile_present"

    @staticmethod
    def _sanitize_reason(raw: str) -> str:
        """Scrub any API-key-like token so secrets NEVER enter logs, lockfiles, or JSON reports."""
        if not raw:
            return ""
        cleaned = re.sub(r"(?:AIza|AQ\.)[A-Za-z0-9_\-\.]{10,}", "[REDACTED_KEY]", raw)
        cleaned = re.sub(r"(key=)[^&\s\"']+", r"\1[REDACTED_KEY]", cleaned, flags=re.IGNORECASE)
        return cleaned

    def _trip_lock(self, reason: str) -> None:
        self.locked_permanently = True
        safe_reason = self._sanitize_reason(reason)
        if not self.halt_reason:
            self.halt_reason = safe_reason
        if self.lockfile_path is not None:
            try:
                self.lockfile_path.parent.mkdir(parents=True, exist_ok=True)
                self.lockfile_path.write_text(
                    json.dumps(self.summary_dict(), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except OSError:
                pass

    def assert_can_connect(self) -> None:
        """Raise `LiveTestLockedError` if live testing is not explicitly unlocked and within cap."""
        if self.locked_permanently:
            raise LiveTestLockedError(
                f"真測開關已鎖定（原因：{self.halt_reason or '已執行完畢或已觸發停機'}），禁止自動重測或自行加錢。"
            )
        if not self.allow_live:
            raise LiveTestLockedError("真測開關預設為關閉（allow_live=False），禁止連線 Google。")
        if self.approval_phrase != self.REQUIRED_APPROVAL_PHRASE:
            raise LiveTestLockedError(
                f"未取得授權字樣「{self.REQUIRED_APPROVAL_PHRASE}」，目前真測額度為 0，禁止連線 Google。"
            )
        if not (0.0 < self.approved_usd <= self.hard_ceiling_usd):
            raise LiveTestLockedError(
                f"核准金額無效（approved_usd={self.approved_usd}，必須大於 0 且不超過 {self.hard_ceiling_usd} 美元）。"
            )

    def estimate_next_sentence_usd(self, prompt_text: str) -> float:
        """Conservative pre-send USD estimate for the next sentence before transmitting anything."""
        est_prompt_tokens = max(1200, len(prompt_text or "") * 4 + 1000)
        est_audio_out_tokens = 450  # ~18s upper-bound butler reply
        est_thought_tokens = 350
        formula_est = UsageLedger.estimate_usd(
            text_in_tokens=est_prompt_tokens,
            text_out_tokens=est_thought_tokens,
            audio_out_tokens=est_audio_out_tokens,
        )
        recent_max = max(self._observed_turn_costs[-5:]) * 1.15 if self._observed_turn_costs else 0.0
        return max(self.conservative_turn_floor_usd, formula_est, recent_max)

    def pre_send_gate(self, prompt_text: str) -> float:
        """Check budget & sentence limit BEFORE sending a sentence; trips permanent lock if it would exceed."""
        self.assert_can_connect()
        if self.sentences_sent >= self.max_sentences:
            self._trip_lock("max_sentences_reached")
            raise LiveTestLockedError(f"已達單次核准句數上限（{self.max_sentences} 句），立即停止並斷線。")

        est_usd = self.estimate_next_sentence_usd(prompt_text)
        if (self.spent_usd + est_usd) > self.approved_usd:
            self._trip_lock("pre_send_estimate_exceeds_approved_usd")
            raise LiveTestLockedError(
                f"送出前預估將超過核准上限（累計 ${self.spent_usd:.4f} + 預估 ${est_usd:.4f} > 核准 ${self.approved_usd:.4f}），不送出並立即斷線。"
            )
        return est_usd

    def mark_sentence_dispatched(self, *, category: str, prompt: str, estimated_usd: float) -> None:
        """Mark a sentence as transmitted so any subsequent timeout/error/missing metadata charges `estimated_usd` (> 0)."""
        charge_floor = max(float(estimated_usd), self.conservative_turn_floor_usd)
        self._in_flight_sentence = (str(category), str(prompt), charge_floor)

    def record_failed_attempt_charge(
        self,
        *,
        category: str,
        prompt: str,
        estimated_usd: float,
        reason_code: str,
    ) -> SentenceCostEntry:
        """Charge pre-send estimate (> 0) for a failed attempt without locking (unless budget/max reached)."""
        in_flight = self._in_flight_sentence
        self._in_flight_sentence = None
        charge_usd = max(
            float(estimated_usd or 0.0),
            in_flight[2] if in_flight is not None else 0.0,
            self.conservative_turn_floor_usd,
        )
        safe_reason = self._sanitize_reason(reason_code)
        self.sentences_sent += 1
        self.spent_usd += charge_usd
        self._observed_turn_costs.append(charge_usd)
        entry = SentenceCostEntry(
            index=self.sentences_sent,
            category=category,
            prompt=prompt,
            estimated_before_send_usd=charge_usd,
            actual_turn_usd=charge_usd,
            cumulative_usd=self.spent_usd,
            honesty_ok=False,
            status=f"failed_charged_estimate:{safe_reason[:96]}",
        )
        self.entries.append(entry)
        if self.spent_usd >= self.approved_usd:
            self._trip_lock("approved_budget_reached")
            raise LiveTestLockedError(
                f"累計金額已達核准上限（${self.spent_usd:.4f} >= ${self.approved_usd:.4f}），立即停止並斷線。"
            )
        return entry

    def _charge_estimated_and_halt(
        self,
        *,
        category: str,
        prompt: str,
        estimated_usd: float,
        reason_code: str,
        response_text: str = "",
        tools_completed: Iterable[str] = (),
        honesty_ok: bool = True,
    ) -> None:
        """Book the pre-send estimated USD (> 0, NEVER 0) into `spent_usd` when a sent sentence errors/times out/lacks metadata."""
        in_flight = self._in_flight_sentence
        self._in_flight_sentence = None
        charge_usd = max(
            float(estimated_usd or 0.0),
            in_flight[2] if in_flight is not None else 0.0,
            self.conservative_turn_floor_usd,
        )
        eff_cat = category or (in_flight[0] if in_flight is not None else "unknown")
        eff_prompt = prompt or (in_flight[1] if in_flight is not None else "(dispatched_sentence)")
        safe_reason = self._sanitize_reason(reason_code)

        self.sentences_sent += 1
        self.spent_usd += charge_usd
        self._observed_turn_costs.append(charge_usd)
        self.entries.append(
            SentenceCostEntry(
                index=self.sentences_sent,
                category=eff_cat,
                prompt=eff_prompt,
                estimated_before_send_usd=charge_usd,
                actual_turn_usd=charge_usd,
                cumulative_usd=self.spent_usd,
                tools_completed=list(tools_completed),
                honesty_ok=honesty_ok,
                response_preview=(response_text or "")[:120],
                status=f"charged_pre_send_estimate:{safe_reason[:96]}",
            )
        )
        self._trip_lock(safe_reason[:160])

    def record_completed_sentence(
        self,
        *,
        category: str,
        prompt: str,
        estimated_usd: float,
        usage_metadata: Any,
        response_text: str = "",
        tools_completed: Iterable[str] = (),
        honesty_ok: bool = True,
    ) -> SentenceCostEntry:
        """Compute exact turn USD from `usage_metadata`; if missing/zero/NaN, charge `estimated_usd` (> 0) and halt."""
        if usage_metadata is None:
            self._charge_estimated_and_halt(
                category=category,
                prompt=prompt,
                estimated_usd=estimated_usd,
                reason_code="uncomputable_cost_missing_usage_metadata",
                response_text=response_text,
                tools_completed=tools_completed,
                honesty_ok=honesty_ok,
            )
            raise LiveTestLockedError(
                "無法計算本句實際金額（未收到 usage_metadata），已將送出前估價計入累計並立即停止斷線。"
            )

        text_in = 0
        audio_in = 0
        text_out = 0
        audio_out = 0
        for item in getattr(usage_metadata, "prompt_tokens_details", None) or []:
            mod = str(getattr(item, "modality", "")).upper()
            cnt = int(getattr(item, "token_count", 0) or 0)
            if "AUDIO" in mod:
                audio_in += cnt
            else:
                text_in += cnt
        for item in getattr(usage_metadata, "response_tokens_details", None) or []:
            mod = str(getattr(item, "modality", "")).upper()
            cnt = int(getattr(item, "token_count", 0) or 0)
            if "AUDIO" in mod:
                audio_out += cnt
            else:
                text_out += cnt
        if (text_in + audio_in) == 0:
            text_in = int(getattr(usage_metadata, "prompt_token_count", 0) or 0)
        if (text_out + audio_out) == 0:
            audio_out = int(getattr(usage_metadata, "response_token_count", 0) or 0)
        thought_tokens = int(getattr(usage_metadata, "thoughts_token_count", 0) or 0)
        text_out += thought_tokens

        actual_usd = UsageLedger.estimate_usd(
            text_in_tokens=text_in,
            audio_in_tokens=audio_in,
            text_out_tokens=text_out,
            audio_out_tokens=audio_out,
        )
        if actual_usd <= 0.0 or math.isnan(actual_usd) or math.isinf(actual_usd):
            self._charge_estimated_and_halt(
                category=category,
                prompt=prompt,
                estimated_usd=estimated_usd,
                reason_code="uncomputable_cost_zero_or_nan",
                response_text=response_text,
                tools_completed=tools_completed,
                honesty_ok=honesty_ok,
            )
            raise LiveTestLockedError(
                f"算不出有效金額（actual_usd={actual_usd}），已將送出前估價計入累計並立即停止斷線。"
            )

        self._in_flight_sentence = None
        self.sentences_sent += 1
        self.spent_usd += actual_usd
        self._observed_turn_costs.append(actual_usd)

        entry = SentenceCostEntry(
            index=self.sentences_sent,
            category=category,
            prompt=prompt,
            estimated_before_send_usd=estimated_usd,
            actual_turn_usd=actual_usd,
            cumulative_usd=self.spent_usd,
            tools_completed=list(tools_completed),
            honesty_ok=honesty_ok,
            response_preview=(response_text or "")[:120],
            status="ok",
        )
        self.entries.append(entry)

        if self.spent_usd >= self.approved_usd:
            self._trip_lock("approved_budget_reached")
            raise LiveTestLockedError(
                f"累計金額已達核准上限（${self.spent_usd:.4f} >= ${self.approved_usd:.4f}），立即停止並斷線。"
            )
        if self.sentences_sent >= self.max_sentences:
            self._trip_lock("completed_all_approved_sentences")
        return entry

    def record_error_and_halt(
        self,
        exc: BaseException,
        *,
        prompt: str = "",
        category: str = "",
        estimated_usd: float = 0.0,
        sentence_dispatched: bool = False,
    ) -> None:
        """Trip permanent lock immediately on error/timeout; if a sentence was already sent, charge pre-send estimate (> 0)."""
        reason = self._sanitize_reason(f"error_halt:{type(exc).__name__}:{exc}")
        if sentence_dispatched or self._in_flight_sentence is not None or estimated_usd > 0.0:
            self._charge_estimated_and_halt(
                category=category,
                prompt=prompt,
                estimated_usd=estimated_usd,
                reason_code=reason,
            )
            return
        self._trip_lock(reason[:160])

    def finish_run(self) -> dict[str, Any]:
        """Seal the guard at the end of the single approved run so it cannot be reused without fresh approval."""
        self._trip_lock(self.halt_reason or "single_run_finished")
        return self.summary_dict()

    def summary_dict(self) -> dict[str, Any]:
        return {
            "allow_live": self.allow_live,
            "approved_usd": round(self.approved_usd, 4),
            "spent_usd": round(self.spent_usd, 6),
            "sentences_sent": self.sentences_sent,
            "max_sentences": self.max_sentences,
            "locked_permanently": self.locked_permanently,
            "halt_reason": self.halt_reason,
            "entries": [e.to_dict() for e in self.entries],
        }
