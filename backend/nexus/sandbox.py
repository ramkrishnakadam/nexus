"""Per-chat sandbox folders. Path traversal is rejected and existing files are never overwritten."""
from __future__ import annotations

import shutil
import time
from pathlib import Path

HIDDEN = {".nexus"}


class SandboxError(ValueError):
    pass


class Sandboxes:
    def __init__(self, root: Path, retention_days: int = 14):
        self.root = root
        self.retention_days = retention_days
        root.mkdir(parents=True, exist_ok=True)

    def folder(self, conv_id: str) -> Path:
        if not conv_id.replace("-", "").replace("_", "").isalnum():
            raise SandboxError("bad conversation id")
        p = self.root / conv_id
        p.mkdir(parents=True, exist_ok=True)
        return p

    def resolve(self, conv_id: str, rel: str) -> Path:
        base = self.folder(conv_id).resolve()
        if not rel or rel.startswith(("/", "\\")) or (len(rel) > 1 and rel[1] == ":"):
            raise SandboxError("path must be relative to the chat folder")
        target = (base / rel).resolve()
        if target != base and base not in target.parents:
            raise SandboxError("path escapes the chat folder")
        if any(part in HIDDEN for part in target.relative_to(base).parts):
            raise SandboxError("that folder is internal")
        return target

    def exists(self, conv_id: str, rel: str) -> bool:
        return self.resolve(conv_id, rel).exists()

    def save(self, conv_id: str, rel: str, content: str | bytes) -> Path:
        target = self.resolve(conv_id, rel)
        if target.exists():
            raise SandboxError(f"'{rel}' already exists; existing files are never overwritten")
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            target.write_text(content, encoding="utf-8")
        else:
            target.write_bytes(content)
        return target

    def read(self, conv_id: str, rel: str, limit: int = 200_000) -> str:
        t = self.resolve(conv_id, rel)
        if not t.is_file():
            raise SandboxError(f"'{rel}' is not a file")
        return t.read_bytes()[:limit].decode("utf-8", "replace")

    def list(self, conv_id: str) -> list[dict]:
        base = self.folder(conv_id)
        out = []
        for p in sorted(base.rglob("*")):
            rel = p.relative_to(base)
            if p.is_file() and not any(part in HIDDEN for part in rel.parts):
                st = p.stat()
                out.append({"path": rel.as_posix(), "size": st.st_size, "modified": st.st_mtime})
        return out

    def remove_conversation(self, conv_id: str) -> None:
        shutil.rmtree(self.root / conv_id, ignore_errors=True)

    def cleanup(self) -> int:
        cutoff = time.time() - self.retention_days * 86400
        n = 0
        for d in self.root.iterdir():
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
                n += 1
        return n
