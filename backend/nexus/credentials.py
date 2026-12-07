"""Write-only credential store: OS keychain via `keyring`, with a 0600 file fallback."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from .redaction import forget_secret, register_secret

log = logging.getLogger("nexus.credentials")


class CredentialStore:
    def __init__(self, service: str, fallback_path: Path, backend: str = "auto"):
        self.service = service
        self.fallback_path = fallback_path
        self._use_keyring = False
        if backend != "file":
            try:
                import keyring

                keyring.get_password(service, "__probe__")
                self._use_keyring = True
            except Exception as e:  # no backend available
                log.warning("keyring unavailable (%s); using protected file store", e)

    @property
    def backend_name(self) -> str:
        return "os-keychain" if self._use_keyring else "file (0600)"

    # --- file fallback -------------------------------------------------
    def _read_file(self) -> dict[str, str]:
        try:
            return json.loads(self.fallback_path.read_text())
        except (OSError, ValueError):
            return {}

    def _write_file(self, data: dict[str, str]) -> None:
        self.fallback_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.fallback_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)

    # --- API -----------------------------------------------------------
    def set(self, key: str, value: str) -> None:
        register_secret(value)
        if self._use_keyring:
            import keyring

            keyring.set_password(self.service, key, value)
        else:
            d = self._read_file()
            d[key] = value
            self._write_file(d)

    def get(self, key: str) -> str | None:
        if self._use_keyring:
            import keyring

            v = keyring.get_password(self.service, key)
        else:
            v = self._read_file().get(key)
        register_secret(v)
        return v

    def delete(self, key: str) -> None:
        forget_secret(self.get(key))
        if self._use_keyring:
            import keyring

            try:
                keyring.delete_password(self.service, key)
            except Exception:
                pass
        else:
            d = self._read_file()
            d.pop(key, None)
            self._write_file(d)

    def exists(self, key: str) -> bool:
        return bool(self.get(key))

    def masked(self, key: str) -> str | None:
        v = self.get(key)
        if not v:
            return None
        return "••••••••" + (v[-4:] if len(v) >= 12 else "")
