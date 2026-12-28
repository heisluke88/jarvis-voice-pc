"""Centralized configuration for J.A.R.V.I.S. Brain."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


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
    """Runtime settings loaded from environment variables or defaults."""

    # Gemini API settings
    gemini_api_key: str = ""
    live_model: str = "gemini-live-1"
    computer_use_model: str = "gemini-helium"
    voice_name: str = "Charon"
    assistant_name: str = "J.A.R.V.I.S."
    persona_style: str = "jarvis"  # "neutral" (阿奇直球全控) or "jarvis" (賈維斯管家)
    user_title: str = "先生"
    language: str = "zh-TW"

    # Audio settings (Gemini Live API standard: 16kHz in, 24kHz out, 16-bit PCM)
    input_sample_rate: int = 16000
    output_sample_rate: int = 24000
    audio_channels: int = 1
    audio_chunk_ms: int = 80

    # Wake word & hands-free settings
    wake_word_enabled: bool = True
    wake_word_name: str = "hey_jarvis"
    wake_word_threshold: float = 0.55
    idle_sleep_seconds: int = 45
    hands_free_mode: bool = True
    voice_confirm_passphrase: str = "賈維斯授權"
    hud_enabled: bool = True

    # Storage & safety settings
    data_dir: Path = field(default_factory=lambda: Path("./data"))
    allowed_paths: list[Path] = field(default_factory=lambda: [Path.home()])
    max_gui_steps: int = 20
    gui_step_delay_seconds: float = 0.6
    default_progress_interval_seconds: int = 0  # 0 = quiet by default (like Antigravity Voice mode)

    # External service connectors
    home_assistant_url: str = ""
    home_assistant_token: str = ""
    google_credentials_file: str = ""
    google_token_file: Path = field(default_factory=lambda: Path("./data/google_token.json"))

    @property
    def memory_db_path(self) -> Path:
        return self.data_dir / "jarvis_memory.db"

    @property
    def audit_db_path(self) -> Path:
        return self.data_dir / "jarvis_audit.db"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_env(cls, env_file: str | Path | None = None) -> "JarvisConfig":
        if env_file:
            load_dotenv(env_file, override=True)
        else:
            load_dotenv(override=True)

        data_dir = Path(os.getenv("JARVIS_DATA_DIR", "./data")).expanduser()
        return cls(
            gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
            live_model=os.getenv("JARVIS_LIVE_MODEL", "gemini-live-1"),
            computer_use_model=os.getenv("JARVIS_COMPUTER_USE_MODEL", "gemini-helium"),
            voice_name=os.getenv("JARVIS_VOICE_NAME", "Charon"),
            assistant_name=os.getenv("JARVIS_ASSISTANT_NAME", "J.A.R.V.I.S."),
            persona_style=os.getenv("JARVIS_PERSONA_STYLE", "jarvis").strip().lower(),
            user_title=os.getenv("JARVIS_USER_TITLE", "先生"),
            language=os.getenv("JARVIS_LANGUAGE", "zh-TW"),
            wake_word_enabled=_parse_bool(os.getenv("JARVIS_WAKE_WORD_ENABLED"), True),
            wake_word_name=os.getenv("JARVIS_WAKE_WORD_NAME", "hey_jarvis"),
            wake_word_threshold=float(os.getenv("JARVIS_WAKE_WORD_THRESHOLD", "0.55")),
            idle_sleep_seconds=int(os.getenv("JARVIS_IDLE_SLEEP_SECONDS", "45")),
            hands_free_mode=_parse_bool(os.getenv("JARVIS_HANDS_FREE_MODE"), True),
            voice_confirm_passphrase=os.getenv("JARVIS_VOICE_PASSPHRASE", "賈維斯授權"),
            hud_enabled=_parse_bool(os.getenv("JARVIS_HUD_ENABLED"), True),
            data_dir=data_dir,
            allowed_paths=_parse_paths(os.getenv("JARVIS_ALLOWED_PATHS")),
            max_gui_steps=int(os.getenv("JARVIS_MAX_GUI_STEPS", "20")),
            home_assistant_url=os.getenv("HOME_ASSISTANT_URL", "").rstrip("/"),
            home_assistant_token=os.getenv("HOME_ASSISTANT_TOKEN", ""),
            google_credentials_file=os.getenv("GOOGLE_CREDENTIALS_FILE", ""),
            google_token_file=Path(
                os.getenv("GOOGLE_TOKEN_FILE", str(data_dir / "google_token.json"))
            ).expanduser(),
        )
