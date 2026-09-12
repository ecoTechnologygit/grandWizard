from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from typing import Mapping

SUPPORTED_ENVIRONMENTS = frozenset(("local", "production"))
DEFAULT_ENVIRONMENT = "local"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
DEFAULT_TRANSCRIPTION_MODEL = "whisper-1"
DEFAULT_TTS_MODEL = "tts-1"
DEFAULT_TTS_VOICE = "alloy"
DEFAULT_TEXT_MODEL = "gpt-4.1-mini"
DEFAULT_RUNTIME_TEMP_DIR = ""
DEFAULT_CLIP_ENCODER_PRESET = "veryfast"
DEFAULT_CLIP_MAX_EDGE_PX = 0
SUPPORTED_CLIP_ENCODER_PRESETS = frozenset(("ultrafast", "superfast", "veryfast", "faster", "fast", "medium"))

DEFAULT_OWNER_ID = "owner-browser"


@dataclass(frozen=True, slots=True)
class RuntimeSettings:
    grand_wizard_env: str = DEFAULT_ENVIRONMENT
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    owner_id: str = DEFAULT_OWNER_ID
    owner_token: str = field(default="", repr=False)
    admin_firebase_uid: str = ""
    admin_email: str = ""
    firebase_project_id: str = ""
    firebase_storage_bucket: str = ""
    openai_api_key: str = field(default="", repr=False)
    openai_transcription_model: str = DEFAULT_TRANSCRIPTION_MODEL
    openai_text_model: str = DEFAULT_TEXT_MODEL
    openai_tts_model: str = DEFAULT_TTS_MODEL
    openai_tts_voice: str = DEFAULT_TTS_VOICE
    runtime_temp_dir: str = DEFAULT_RUNTIME_TEMP_DIR
    youtube_proxy_url: str = field(default="", repr=False)
    clip_encoder_preset: str = DEFAULT_CLIP_ENCODER_PRESET
    clip_max_edge_px: int = DEFAULT_CLIP_MAX_EDGE_PX

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "RuntimeSettings":
        source = os.environ if env is None else env
        grand_wizard_env = _read_text(source, "GRAND_WIZARD_ENV", DEFAULT_ENVIRONMENT).lower()
        if grand_wizard_env not in SUPPORTED_ENVIRONMENTS:
            raise ValueError("GRAND_WIZARD_ENV must be local or production")

        return cls(
            grand_wizard_env=grand_wizard_env,
            host=_read_text(source, "GRAND_WIZARD_HOST", DEFAULT_HOST),
            port=_read_port(source),
            owner_id=_read_text(source, "GRAND_WIZARD_OWNER_ID", DEFAULT_OWNER_ID),
            owner_token=_read_text(source, "GRAND_WIZARD_OWNER_TOKEN", ""),
            admin_firebase_uid=_read_text(source, "GRAND_WIZARD_ADMIN_FIREBASE_UID", ""),
            admin_email=_read_text(source, "GRAND_WIZARD_ADMIN_EMAIL", ""),
            firebase_project_id=_read_text_any(source, ("GRAND_WIZARD_FIREBASE_PROJECT_ID", "FIREBASE_PROJECT_ID"), ""),
            firebase_storage_bucket=_read_text_any(source, ("GRAND_WIZARD_FIREBASE_STORAGE_BUCKET", "FIREBASE_STORAGE_BUCKET"), ""),
            openai_api_key=_read_text(source, "OPENAI_API_KEY", ""),
            openai_transcription_model=_read_text(source, "OPENAI_TRANSCRIPTION_MODEL", DEFAULT_TRANSCRIPTION_MODEL),
            openai_text_model=_read_text(source, "OPENAI_TEXT_MODEL", DEFAULT_TEXT_MODEL),
            openai_tts_model=_read_text(source, "OPENAI_TTS_MODEL", DEFAULT_TTS_MODEL),
            openai_tts_voice=_read_text(source, "OPENAI_TTS_VOICE", DEFAULT_TTS_VOICE),
            runtime_temp_dir=_read_text(source, "GRAND_WIZARD_TEMP_DIR", DEFAULT_RUNTIME_TEMP_DIR),
            youtube_proxy_url=_read_text(source, "GRAND_WIZARD_YOUTUBE_PROXY_URL", ""),
            clip_encoder_preset=_read_clip_encoder_preset(source),
            clip_max_edge_px=_read_non_negative_int(source, "GRAND_WIZARD_CLIP_MAX_EDGE_PX", DEFAULT_CLIP_MAX_EDGE_PX),
        )

    def with_server_overrides(self, host: str | None = None, port: int | None = None) -> "RuntimeSettings":
        return replace(
            self,
            host=self.host if host is None else host,
            port=self.port if port is None else _validate_port(port, "GRAND_WIZARD_PORT"),
        )

    @property
    def owner_auth_configured(self) -> bool:
        return bool(self.admin_firebase_uid or self.admin_email or self.owner_token)

    @property
    def firebase_admin_auth_configured(self) -> bool:
        return bool(self.admin_firebase_uid or self.admin_email)

    @property
    def firebase_configured(self) -> bool:
        return bool(self.firebase_project_id and self.firebase_storage_bucket)

    @property
    def openai_configured(self) -> bool:
        return bool(self.openai_api_key)


    def safe_config_payload(self) -> dict[str, object]:
        return {
            "environment": self.grand_wizard_env,
            "host": self.host,
            "port": self.port,
            "owner_auth_configured": self.owner_auth_configured,
            "firebase": self._firebase_readiness(),
            "openai": self._openai_readiness(),
        }

    def health_payload(self) -> dict[str, object]:
        return {
            "ok": True,
            "service": "grand-wizard-backend",
            "environment": self.grand_wizard_env,
            "readiness": {
                "owner_auth_configured": self.owner_auth_configured,
                "firebase": self._firebase_readiness(),
                "openai": self._openai_readiness(),
            },
        }

    def _firebase_readiness(self) -> dict[str, bool]:
        return {
            "project_id_configured": bool(self.firebase_project_id),
            "storage_bucket_configured": bool(self.firebase_storage_bucket),
            "ready": self.firebase_configured,
        }

    def _openai_readiness(self) -> dict[str, bool]:
        return {
            "api_key_configured": self.openai_configured,
            "transcription_model_configured": bool(self.openai_transcription_model),
            "tts_model_configured": bool(self.openai_tts_model),
            "text_model_configured": bool(self.openai_text_model),
            "tts_voice_configured": bool(self.openai_tts_voice),
            "ready": self.openai_configured,
        }



def _read_text(env: Mapping[str, str], name: str, default: str) -> str:
    value = env.get(name)
    if value is None:
        return default
    return value.strip()

def _read_text_any(env: Mapping[str, str], names: tuple[str, ...], default: str) -> str:
    for name in names:
        value = env.get(name)
        if value is not None and value.strip() != "":
            return value.strip()
    return default

def _read_port(env: Mapping[str, str]) -> int:
    raw = env.get("GRAND_WIZARD_PORT")
    if raw is None or raw.strip() == "":
        return DEFAULT_PORT
    try:
        port = int(raw)
    except ValueError as exc:
        raise ValueError("GRAND_WIZARD_PORT must be an integer") from exc
    return _validate_port(port, "GRAND_WIZARD_PORT")

def _read_clip_encoder_preset(env: Mapping[str, str]) -> str:
    preset = _read_text(env, "GRAND_WIZARD_CLIP_ENCODER_PRESET", DEFAULT_CLIP_ENCODER_PRESET).lower()
    if preset not in SUPPORTED_CLIP_ENCODER_PRESETS:
        allowed = ", ".join(sorted(SUPPORTED_CLIP_ENCODER_PRESETS))
        raise ValueError(f"GRAND_WIZARD_CLIP_ENCODER_PRESET must be one of: {allowed}")
    return preset


def _read_non_negative_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if value < 0:
        raise ValueError(f"{name} must be non-negative")
    return value




def _validate_port(port: int, name: str) -> int:
    if not 1 <= port <= 65535:
        raise ValueError(f"{name} must be between 1 and 65535")
    return port
