"""Runtime configuration, read once from environment variables."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LLM_PROVIDERS = ("mock", "auto", "anthropic", "openai", "gemini")
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    db_path: str = str(ROOT / "data" / "pawline.db")
    llm_provider: str = "auto"
    public_base_url: str | None = None
    validate_signature: bool = False
    allow_simulator: bool = True
    trust_proxy: bool = False
    allowed_origins: list[str] = field(default_factory=list)
    console_api_key: str | None = field(default=None, repr=False)
    token_rate_limit_per_hour: int = 10
    # Silence after the feline-lily exposure question before the call is transferred anyway.
    transfer_hold_seconds: float = 45.0
    silence_reprompt_seconds: float = 14.0
    # Bounded grace wait for live ConversationRelay agentSpeaking="off" before sending `end`.
    end_playback_grace_seconds: float = 6.0

    twilio_account_sid: str | None = field(default=None, repr=False)
    twilio_auth_token: str | None = field(default=None, repr=False)
    twilio_api_key: str | None = field(default=None, repr=False)
    twilio_api_secret: str | None = field(default=None, repr=False)
    twilio_twiml_app_sid: str | None = field(default=None, repr=False)
    twilio_from_number: str | None = None
    er_vet_number: str | None = None
    # Real clinics the line may name to a caller: inline JSON or a file path (see server/directory.py).
    clinic_directory: str | None = None

    anthropic_api_key: str | None = field(default=None, repr=False)
    anthropic_model: str = "claude-haiku-4-5"
    openai_api_key: str | None = field(default=None, repr=False)
    openai_model: str = "gpt-4.1-mini"
    gemini_api_key: str | None = field(default=None, repr=False)
    gemini_model: str = DEFAULT_GEMINI_MODEL

    tts_provider: str = "Google"
    transcription_provider: str = "Google"
    speech_model: str = "telephony"
    voice_en: str = "en-US-Neural2-F"
    voice_es: str = "es-US-Neural2-A"
    static_dir: str = str(ROOT / "web" / "dist")

    def __post_init__(self) -> None:
        for attr in ("twilio_account_sid", "twilio_auth_token", "twilio_api_key", "twilio_api_secret",
                     "twilio_twiml_app_sid", "twilio_from_number", "er_vet_number"):
            setattr(self, attr, (getattr(self, attr) or "").strip() or None)
        if self.er_vet_number and not re.fullmatch(r"\+[1-9][0-9]{7,14}", self.er_vet_number):
            self.er_vet_number = None

    @property
    def requested_llm_provider(self) -> str:
        provider = self.llm_provider.strip().lower() or "auto"
        return provider if provider in LLM_PROVIDERS else "unsupported"

    @property
    def valid_gemini_model(self) -> bool:
        model = self.gemini_model.removeprefix("models/")
        return bool(re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9._-]*", model) and ".." not in model
                    and not (self.gemini_api_key and self.gemini_api_key in model))

    @property
    def sms_configured(self) -> bool:
        return bool(self.twilio_account_sid and self.twilio_auth_token and self.twilio_from_number)

    @property
    def voice_sdk_configured(self) -> bool:
        return bool(
            self.twilio_account_sid
            and self.twilio_api_key
            and self.twilio_api_secret
            and self.twilio_twiml_app_sid
        )

    @property
    def rest_configured(self) -> bool:
        return bool(self.twilio_account_sid and self.twilio_auth_token)


def load_settings() -> Settings:
    def env(name: str) -> str:
        return os.environ.get(name, "").strip()

    origins = [o.strip().rstrip("/") for o in (env("ALLOWED_ORIGINS") or "").split(",") if o.strip()]
    return Settings(
        db_path=env("PAWLINE_DB_PATH") or str(ROOT / "data" / "pawline.db"),
        llm_provider=(env("LLM_PROVIDER") or "").strip().lower() or "auto",
        public_base_url=(env("PUBLIC_BASE_URL") or "").rstrip("/") or None,
        validate_signature=_bool(env("TWILIO_VALIDATE_SIGNATURE"), False),
        allow_simulator=_bool(env("ALLOW_SIMULATOR"), True),
        trust_proxy=_bool(env("TRUST_PROXY"), False),
        allowed_origins=origins,
        console_api_key=env("CONSOLE_API_KEY") or None,
        token_rate_limit_per_hour=int(env("TOKEN_RATE_LIMIT_PER_HOUR") or 10),
        silence_reprompt_seconds=float(env("PAWLINE_SILENCE_REPROMPT_SEC") or 14.0),
        twilio_account_sid=env("TWILIO_ACCOUNT_SID") or None,
        twilio_auth_token=env("TWILIO_AUTH_TOKEN") or None,
        twilio_api_key=env("TWILIO_API_KEY") or None,
        twilio_api_secret=env("TWILIO_API_SECRET") or None,
        twilio_twiml_app_sid=env("TWILIO_TWIML_APP_SID") or None,
        twilio_from_number=env("TWILIO_FROM_NUMBER") or None,
        er_vet_number=env("ER_VET_NUMBER") or None,
        clinic_directory=env("PAWLINE_CLINIC_DIRECTORY_JSON") or None,
        anthropic_api_key=(env("ANTHROPIC_API_KEY") or "").strip() or None,
        anthropic_model=env("ANTHROPIC_MODEL") or "claude-haiku-4-5",
        openai_api_key=(env("OPENAI_API_KEY") or "").strip() or None,
        openai_model=env("OPENAI_MODEL") or "gpt-4.1-mini",
        gemini_api_key=(env("GEMINI_API_KEY") or "").strip() or None,
        gemini_model=(env("GEMINI_MODEL") or "").strip() or DEFAULT_GEMINI_MODEL,
        tts_provider=env("TTS_PROVIDER") or "Google",
        transcription_provider=env("TRANSCRIPTION_PROVIDER") or "Google",
        speech_model=env("SPEECH_MODEL") or "telephony",
        voice_en=env("TTS_VOICE_EN") or "en-US-Neural2-F",
        voice_es=env("TTS_VOICE_ES") or "es-US-Neural2-A",
        static_dir=env("PAWLINE_STATIC_DIR") or str(ROOT / "web" / "dist"),
    )
