"""Centralized configuration for J.A.R.V.I.S. / Archi 1.6 Brain."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_VOICE = "Charon"

# 30 classic Gemini Live prebuilt voice names (lowercase -> canonical)
_CLASSIC_VOICES: dict[str, str] = {
    v.lower(): v
    for v in (
        "Achernar", "Achird", "Algenib", "Algieba", "Alnilam", "Aoede",
        "Autonoe", "Callirrhoe", "Charon", "Despina", "Enceladus", "Erinome",
        "Fenrir", "Gacrux", "Iapetus", "Kore", "Laomedeia", "Leda", "Orus",
        "Puck", "Pulcherrima", "Rasalgethi", "Sadachbia", "Sadaltager",
        "Schedar", "Sulafat", "Umbriel", "Vindemiatrix", "Zephyr", "Zubenelgenubi",
    )
}

# Extended Voice Library locale-prefixed voice IDs (e.g. en-gb-concierge-1, en-us-olin, zh-cn-concierge-1)
_EXTENDED_VOICE_RE = re.compile(
    r"^(?:am-et|ar-001|ar-eg|bn-in|cs-cz|de-ch|de-de|el-gr|en-au|en-ca|en-gb|en-ie|en-in|"
    r"en-ke|en-nz|en-ph|en-us|en-za|es-419|es-es|fa-ir|fil-ph|fr-ca|fr-fr|gu-in|hi-in|"
    r"id-id|it-it|ja-jp|jv-id|kn-in|ko-kr|ml-in|mr-in|ms-my|ne-np|nl-nl|pa-in|pl-pl|"
    r"pt-br|pt-pt|ro-ro|ru-ru|sw-ke|ta-in|te-in|th-th|tr-tr|uk-ua|ur-pk|vi-vn|yue-hk|zh-cn)"
    r"-[a-z]+(?:-[0-9]{1,2})?$"
)


def normalize_voice_name(raw_name: str | None) -> tuple[str, bool]:
    """Validate and normalize a Gemini voice name; fall back to 'Charon' if invalid.

    Returns `(canonical_voice_name, fell_back_to_default)`.
    """
    if not raw_name or not isinstance(raw_name, str):
        return DEFAULT_VOICE, True
    cleaned = raw_name.strip()
    if not cleaned:
        return DEFAULT_VOICE, True
    low = cleaned.lower()
    if low in _CLASSIC_VOICES:
        return _CLASSIC_VOICES[low], False
    if _EXTENDED_VOICE_RE.match(low):
        return low, False
    return DEFAULT_VOICE, True


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_paths(value: str | None) -> list[Path]:
    if not value or not value.strip():
        return [Path.home()]
    sep = ";" if ";" in value else os.pathsep
    paths = [Path(p.strip()).expanduser().resolve() for p in value.split(sep) if p.strip()]
    return paths or [Path.home()]


@dataclass
class JarvisConfig:
    """Runtime settings loaded from environment variables or defaults (Archi 1.6)."""

    # Gemini API & voice settings (Section 二: model=gemini-live-1, voice=Charon, invalid -> Charon)
    gemini_api_key: str = ""
    live_model: str = "gemini-live-1"
    computer_use_model: str = "gemini-helium"
    voice_name: str = DEFAULT_VOICE
    voice_fallback_used: bool = False
    assistant_name: str = "賈維斯"
    persona_style: str = "jarvis"
    persona_tone: str = "冷靜、沉穩、俐落、有禮貌，偶爾冷幽默一句"
    persona_file: Path | None = None
    user_title: str = "先生"
    language: str = "zh-TW"

    # Audio settings (16kHz in, 24kHz out, 16-bit PCM)
    input_sample_rate: int = 16000
    output_sample_rate: int = 24000
    audio_channels: int = 1
    audio_chunk_ms: int = 80

    # Wake word settings (Section 三.0: 喊「賈維斯」才開始聽，60 秒無語音回待命)
    wake_word_enabled: bool = True
    wake_word_name: str = "賈維斯"
    wake_word_threshold: float = 0.25
    idle_sleep_seconds: int = 60

    # Echo cancellation & barge-in settings (Section 三.1)
    echo_suppression_enabled: bool = True
    barge_in_rms_threshold: int = 380  # Low enough to hear quiet user speech after AEC subtraction
    barge_in_loud_speaker_ratio: float = 0.32
    echo_tail_ms: int = 280
    barge_in_confirm_ms: int = 260  # < 0.5s stop, rejects <220ms cough/typing/door/"嗯"/"喔"

    # Session continuity & 7-day memory settings (Section 三.2)
    session_resumption_enabled: bool = True
    context_compression_enabled: bool = True
    context_compression_trigger_tokens: int = 24000
    context_compression_target_tokens: int = 12000
    memory_retention_days: int = 7
    recent_turns_inject_limit: int = 20

    # Red-line safety settings (Section 四: 30s single-action mic-voice "確認", NO passphrase)
    hands_free_mode: bool = True
    confirm_timeout_seconds: float = 30.0
    hud_enabled: bool = True

    # Cost & monthly budget settings (Section 七: default US$35, 80% alert, 100% stop & fallback)
    monthly_budget_usd: float = 35.0

    # Storage & runtime settings
    data_dir: Path = field(default_factory=lambda: Path("./data"))
    allowed_paths: list[Path] = field(default_factory=lambda: [Path.home()])
    # Local protected folders/files for quote templates & accounting ledgers (A1.5, never committed to GitHub)
    protected_quote_ledger_paths: list[Path] = field(default_factory=list)
    max_gui_steps: int = 20
    gui_step_delay_seconds: float = 0.6
    default_progress_interval_seconds: int = 0

    # External service connectors
    home_assistant_url: str = ""
    home_assistant_token: str = ""
    google_credentials_file: str = ""
    google_token_file: Path = field(default_factory=lambda: Path("./data/google_token.json"))

    def __post_init__(self) -> None:
        canonical, fell_back = normalize_voice_name(self.voice_name)
        self.voice_name = canonical
        self.voice_fallback_used = fell_back
        if not self.live_model or not self.live_model.strip():
            self.live_model = "gemini-live-1"
        if not self.user_title or not self.user_title.strip():
            self.user_title = "先生"
        if not self.persona_tone or not self.persona_tone.strip():
            self.persona_tone = "冷靜、沉穩、俐落、有禮貌，偶爾冷幽默一句"

    @property
    def memory_db_path(self) -> Path:
        return self.data_dir / "jarvis_memory.db"

    @property
    def audit_db_path(self) -> Path:
        return self.data_dir / "jarvis_audit.db"

    @property
    def sensitive_names_path(self) -> Path:
        return self.data_dir / "sensitive_names.txt"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def update_voice_settings(
        self,
        *,
        voice_name: str | None = None,
        live_model: str | None = None,
        persona_tone: str | None = None,
        user_title: str | None = None,
    ) -> dict[str, object]:
        """Update voice/model/tone/title settings at runtime; invalid voice falls back to Charon."""
        fell_back = False
        if voice_name is not None:
            canonical, fell_back = normalize_voice_name(voice_name)
            self.voice_name = canonical
            self.voice_fallback_used = fell_back
        if live_model is not None and live_model.strip():
            self.live_model = live_model.strip()
        if persona_tone is not None and persona_tone.strip():
            self.persona_tone = persona_tone.strip()
        if user_title is not None and user_title.strip():
            self.user_title = user_title.strip()
        return {
            "voice_name": self.voice_name,
            "voice_fallback_to_charon": fell_back,
            "live_model": self.live_model,
            "persona_tone": self.persona_tone,
            "user_title": self.user_title,
        }

    @classmethod
    def from_env(cls, env_file: str | Path | None = None) -> "JarvisConfig":
        if env_file:
            load_dotenv(env_file, override=True)
        else:
            load_dotenv(override=True)

        # 安裝版固定用 1.6 自己的資料夾，不會被舊設定檔帶回 1.5 的資料夾
        data_dir = Path(os.getenv("ARCHIE16_DATA_DIR") or os.getenv("JARVIS_DATA_DIR", "./data")).expanduser()
        raw_persona_file = os.getenv("JARVIS_PERSONA_FILE", "").strip()
        raw_voice = os.getenv("JARVIS_VOICE_NAME", DEFAULT_VOICE)
        canonical_voice, fell_back = normalize_voice_name(raw_voice)

        raw_prot = os.getenv("JARVIS_PROTECTED_QUOTE_LEDGER_PATHS", "").strip()
        prot_paths: list[Path] = []
        if raw_prot:
            sep = ";" if ";" in raw_prot else os.pathsep
            prot_paths.extend(Path(p.strip()).expanduser().resolve() for p in raw_prot.split(sep) if p.strip())
        prot_file = data_dir / "protected_paths.txt"
        if prot_file.exists():
            try:
                for line in prot_file.read_text(encoding="utf-8").splitlines():
                    cleaned = line.strip()
                    if cleaned and not cleaned.startswith("#"):
                        prot_paths.append(Path(cleaned).expanduser().resolve())
            except OSError:
                pass

        cfg = cls(
            gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
            live_model=os.getenv("JARVIS_LIVE_MODEL", "gemini-live-1").strip() or "gemini-live-1",
            computer_use_model=os.getenv("JARVIS_COMPUTER_USE_MODEL", "gemini-helium").strip() or "gemini-helium",
            voice_name=canonical_voice,
            voice_fallback_used=fell_back,
            assistant_name=os.getenv("JARVIS_ASSISTANT_NAME", "賈維斯").strip() or "賈維斯",
            persona_style=os.getenv("JARVIS_PERSONA_STYLE", "jarvis").strip().lower() or "jarvis",
            persona_tone=os.getenv(
                "JARVIS_PERSONA_TONE", "冷靜、沉穩、俐落、有禮貌，偶爾冷幽默一句"
            ).strip(),
            persona_file=Path(raw_persona_file).expanduser() if raw_persona_file else None,
            user_title=os.getenv("JARVIS_USER_TITLE", "先生").strip() or "先生",
            language=os.getenv("JARVIS_LANGUAGE", "zh-TW"),
            wake_word_enabled=_parse_bool(os.getenv("JARVIS_WAKE_WORD_ENABLED"), True),
            wake_word_name=os.getenv("JARVIS_WAKE_WORD_NAME", "賈維斯").strip() or "賈維斯",
            wake_word_threshold=float(os.getenv("JARVIS_WAKE_WORD_THRESHOLD", "0.25")),
            idle_sleep_seconds=int(os.getenv("JARVIS_IDLE_SLEEP_SECONDS", "60")),
            echo_suppression_enabled=_parse_bool(os.getenv("JARVIS_ECHO_SUPPRESSION"), True),
            barge_in_rms_threshold=int(os.getenv("JARVIS_BARGE_IN_RMS_THRESHOLD", "380")),
            barge_in_loud_speaker_ratio=float(os.getenv("JARVIS_BARGE_IN_SPEAKER_RATIO", "0.32")),
            echo_tail_ms=int(os.getenv("JARVIS_ECHO_TAIL_MS", "280")),
            barge_in_confirm_ms=int(os.getenv("JARVIS_BARGE_IN_CONFIRM_MS", "260")),
            session_resumption_enabled=_parse_bool(os.getenv("JARVIS_SESSION_RESUMPTION"), True),
            context_compression_enabled=_parse_bool(os.getenv("JARVIS_CONTEXT_COMPRESSION"), True),
            context_compression_trigger_tokens=int(
                os.getenv("JARVIS_COMPRESSION_TRIGGER_TOKENS", "24000")
            ),
            context_compression_target_tokens=int(
                os.getenv("JARVIS_COMPRESSION_TARGET_TOKENS", "12000")
            ),
            memory_retention_days=int(os.getenv("JARVIS_MEMORY_RETENTION_DAYS", "7")),
            recent_turns_inject_limit=int(os.getenv("JARVIS_RECENT_TURNS_LIMIT", "20")),
            hands_free_mode=_parse_bool(os.getenv("JARVIS_HANDS_FREE_MODE"), True),
            confirm_timeout_seconds=float(os.getenv("JARVIS_CONFIRM_TIMEOUT_SECONDS", "30.0")),
            hud_enabled=_parse_bool(os.getenv("JARVIS_HUD_ENABLED"), True),
            monthly_budget_usd=float(os.getenv("JARVIS_MONTHLY_BUDGET_USD", "35.0")),
            data_dir=data_dir,
            allowed_paths=_parse_paths(os.getenv("JARVIS_ALLOWED_PATHS")),
            protected_quote_ledger_paths=prot_paths,
            max_gui_steps=int(os.getenv("JARVIS_MAX_GUI_STEPS", "20")),
            home_assistant_url=os.getenv("HOME_ASSISTANT_URL", "").rstrip("/"),
            home_assistant_token=os.getenv("HOME_ASSISTANT_TOKEN", ""),
            google_credentials_file=os.getenv("GOOGLE_CREDENTIALS_FILE", ""),
            google_token_file=Path(
                os.getenv("GOOGLE_TOKEN_FILE", str(data_dir / "google_token.json"))
            ).expanduser(),
        )
        cfg.voice_fallback_used = fell_back
        return cfg
