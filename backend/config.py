"""Configuration management for QNX-Pilot AI."""

from __future__ import annotations

import json
import os
from pathlib import Path
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"
TEMPLATES_DIR = PROJECT_ROOT / "templates_qnx"
BUILD_DIR = PROJECT_ROOT / "build"
RULES_FILE = BACKEND_DIR / "qnx_rules.md"
SETTINGS_FILE = PROJECT_ROOT / "qnx_pilot_settings.json"


def _sdp_from_qnx_target() -> Path | None:
    """Derive the QNX SDP root directory from %QNX_TARGET% if set."""
    qnx_target = os.getenv("QNX_TARGET", "").strip()
    if not qnx_target:
        return None
    path = Path(qnx_target)
    for candidate in (path, *path.parents):
        if (candidate / "qnxsdp-env.bat").exists():
            return candidate
    return None


def detect_qnx_sdp_dir() -> str:
    """Auto-detect the local QNX SDP 8.0 installation directory dynamically."""
    env_sdp = os.getenv("QNX_SDP_DIR", "").strip()
    if env_sdp:
        return env_sdp

    from_target = _sdp_from_qnx_target()
    if from_target is not None:
        return str(from_target)

    candidates = [
        Path.home() / "qnx800",
        Path(r"C:\qnx800"),
    ]
    for candidate in candidates:
        if (candidate / "qnxsdp-env.bat").exists():
            return str(candidate)

    return str(Path.home() / "qnx800")


def detect_qnx_vm_dir() -> str:
    """Auto-detect the local QNX 8.0 QEMU VM directory dynamically."""
    env_vm = os.getenv("QNX_VM_DIR", "").strip()
    if env_vm:
        return env_vm

    candidates = [
        Path.home() / "qnx_vm",
        Path(r"C:\qnx_vm"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)

    return str(Path.home() / "qnx_vm")


class AppSettings(BaseModel):
    """Runtime settings for QNX SDP, QEMU, SSH, and AI providers."""

    # Host environment paths (auto-detected per user/machine)
    qnx_sdp_dir: str = Field(default_factory=detect_qnx_sdp_dir)
    qnx_vm_dir: str = Field(default_factory=detect_qnx_vm_dir)

    # QNX 8.0 SSH target settings
    ssh_host: str = Field(
        default_factory=lambda: os.getenv("QNX_SSH_HOST", "127.0.0.1")
    )
    ssh_port: int = Field(
        default_factory=lambda: int(os.getenv("QNX_SSH_PORT", "2222"))
    )
    ssh_user: str = Field(
        default_factory=lambda: os.getenv("QNX_SSH_USER", "root")
    )
    ssh_password: str = Field(
        default_factory=lambda: os.getenv("QNX_SSH_PASSWORD", "root")
    )
    ssh_connect_timeout: int = Field(default=10, ge=2, le=60)
    exec_timeout: int = Field(default=15, ge=2, le=120)

    # AI Copilot settings ("none" | "gemini" | "groq" | "ollama" | "custom")
    ai_provider: str = Field(
        default_factory=lambda: os.getenv("QNX_AI_PROVIDER", "none")
    )
    gemini_api_key: str = Field(
        default_factory=lambda: os.getenv("GEMINI_API_KEY", "")
    )
    gemini_model: str = Field(
        default_factory=lambda: os.getenv("GEMINI_MODEL", "auto")
    )
    groq_api_key: str = Field(
        default_factory=lambda: os.getenv("GROQ_API_KEY", "")
    )
    groq_model: str = Field(
        default_factory=lambda: os.getenv("GROQ_MODEL", "auto")
    )
    ollama_url: str = Field(
        default_factory=lambda: os.getenv("OLLAMA_URL", "http://localhost:11434")
    )
    ollama_model: str = Field(
        default_factory=lambda: os.getenv("OLLAMA_MODEL", "auto")
    )
    custom_base_url: str = Field(
        default_factory=lambda: os.getenv("CUSTOM_AI_BASE_URL", "")
    )
    custom_api_key: str = Field(
        default_factory=lambda: os.getenv("CUSTOM_AI_API_KEY", "")
    )
    custom_model: str = Field(
        default_factory=lambda: os.getenv("CUSTOM_AI_MODEL", "")
    )

    @property
    def qnxsdp_env_bat(self) -> Path:
        configured = Path(self.qnx_sdp_dir) / "qnxsdp-env.bat" if self.qnx_sdp_dir else None
        if configured and configured.exists():
            return configured

        # Fallback auto-detection across standard Windows QNX SDP 8.0 locations
        fallbacks: list[Path] = []
        from_target = _sdp_from_qnx_target()
        if from_target is not None:
            fallbacks.append(from_target / "qnxsdp-env.bat")
        fallbacks.extend(
            [
                Path.home() / "qnx800" / "qnxsdp-env.bat",
                Path(r"C:\qnx800\qnxsdp-env.bat"),
            ]
        )
        for candidate in fallbacks:
            if candidate.exists():
                return candidate

        return configured or (Path.home() / "qnx800" / "qnxsdp-env.bat")


def load_settings() -> AppSettings:
    """Load persisted settings if present, falling back to env/defaults."""
    settings = AppSettings()
    if SETTINGS_FILE.exists():
        try:
            raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            settings = settings.model_copy(update=raw)
        except Exception:
            # Ignore corrupted local settings file and use defaults
            pass
    return settings


def save_settings(settings: AppSettings) -> None:
    """Persist non-empty runtime settings locally for convenience."""
    SETTINGS_FILE.write_text(
        json.dumps(settings.model_dump(), indent=2),
        encoding="utf-8",
    )


current_settings = load_settings()
