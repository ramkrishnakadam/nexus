from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


def default_data_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Nexus"
    if sys.platform.startswith("win"):
        return Path(os.environ.get("APPDATA", str(Path.home()))) / "Nexus"
    return Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "nexus"


def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _e(name: str, default: str) -> str:
    return os.environ.get(f"NEXUS_{name}", default)


@dataclass
class Settings:
    data_dir: Path
    host: str
    port: int
    keyring_service: str
    keyring_backend: str  # "auto" or "file"
    sandbox_retention_days: int
    confirmation_timeout: int
    connector_timeout: int
    terminal_timeout: int
    tool_timeout: int
    max_agent_steps: int
    default_model: str
    user: str
    log_level: str

    @property
    def db_path(self) -> Path:
        return self.data_dir / "nexus.db"

    @property
    def audit_path(self) -> Path:
        return self.data_dir / "audit.db"

    @property
    def sandbox_root(self) -> Path:
        return self.data_dir / "sandboxes"


@lru_cache
def get_settings() -> Settings:
    data_dir = Path(os.environ.get("NEXUS_DATA_DIR") or default_data_dir()).expanduser()
    data_dir.mkdir(parents=True, exist_ok=True)
    _load_env_file(data_dir / "nexus.env")
    return Settings(
        data_dir=data_dir,
        host=_e("HOST", "127.0.0.1"),
        port=int(_e("PORT", "8765")),
        keyring_service=_e("KEYRING_SERVICE", "nexus-bot"),
        keyring_backend=_e("KEYRING_BACKEND", "auto"),
        sandbox_retention_days=int(_e("SANDBOX_RETENTION_DAYS", "14")),
        confirmation_timeout=int(_e("CONFIRMATION_TIMEOUT_SECONDS", "300")),
        connector_timeout=int(_e("CONNECTOR_TIMEOUT_SECONDS", "30")),
        terminal_timeout=int(_e("TERMINAL_TIMEOUT_SECONDS", "120")),
        tool_timeout=int(_e("TOOL_TIMEOUT_SECONDS", "120")),
        max_agent_steps=int(_e("MAX_AGENT_STEPS", "12")),
        default_model=_e("DEFAULT_MODEL", ""),
        user=_e("USER", os.environ.get("USER", "user")),
        log_level=_e("LOG_LEVEL", "INFO"),
    )
