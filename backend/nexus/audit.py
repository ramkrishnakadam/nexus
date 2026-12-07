"""Append-only, hash-chained audit log. SQLite triggers block UPDATE and DELETE."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path

from .redaction import redact, redact_obj

GENESIS = "0" * 64

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, actor TEXT NOT NULL,
  action TEXT NOT NULL, technology TEXT NOT NULL DEFAULT '', risk TEXT NOT NULL DEFAULT '',
  tags TEXT NOT NULL DEFAULT '[]', outcome TEXT NOT NULL, conv_id TEXT NOT NULL DEFAULT '',
  args TEXT NOT NULL DEFAULT '', summary TEXT NOT NULL DEFAULT '',
  prev_hash TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
"""

_FIELDS = ("ts", "actor", "action", "technology", "risk", "tags", "outcome", "conv_id", "args", "summary")


def _digest(prev: str, row: dict) -> str:
    payload = json.dumps([row[f] for f in _FIELDS], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256((prev + payload).encode()).hexdigest()


class AuditLog:
    def __init__(self, path: Path, user: str = "user"):
        self.user = user
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self.conn.executescript(SCHEMA)

    def record(self, action: str, outcome: str, *, actor: str | None = None, technology: str = "",
               risk: str = "", tags: list[str] | None = None, conv_id: str = "",
               args: object = None, summary: str = "") -> int:
        row = {
            "ts": round(time.time(), 3),
            "actor": actor or self.user,
            "action": action,
            "technology": technology,
            "risk": risk,
            "tags": json.dumps(sorted(tags or [])),
            "outcome": outcome,
            "conv_id": conv_id,
            "args": redact(json.dumps(redact_obj(args), default=str))[:2000] if args is not None else "",
            "summary": redact(summary or "")[:1000],
        }
        with self.lock:
            last = self.conn.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
            prev = last["hash"] if last else GENESIS
            h = _digest(prev, row)
            cur = self.conn.execute(
                f"INSERT INTO audit({','.join(_FIELDS)},prev_hash,hash) VALUES({','.join('?' * (len(_FIELDS) + 2))})",
                [row[f] for f in _FIELDS] + [prev, h])
            return int(cur.lastrowid)

    def query(self, *, limit: int = 100, action: str = "", technology: str = "", risk: str = "",
              outcome: str = "", tag: str = "", since: float = 0, conv_id: str = "") -> list[dict]:
        where, params = ["ts >= ?"], [since]
        for col, val in (("action", action), ("technology", technology), ("risk", risk),
                         ("outcome", outcome), ("conv_id", conv_id)):
            if val:
                where.append(f"{col} = ?")
                params.append(val)
        if tag:
            where.append("tags LIKE ?")
            params.append(f'%"{tag}"%')
        sql = f"SELECT * FROM audit WHERE {' AND '.join(where)} ORDER BY seq DESC LIMIT ?"
        with self.lock:
            rows = [dict(r) for r in self.conn.execute(sql, params + [max(1, min(limit, 500))]).fetchall()]
        for r in rows:
            r["tags"] = json.loads(r["tags"])
        return rows

    def verify(self) -> dict:
        prev = GENESIS
        count = 0
        with self.lock:
            rows = self.conn.execute("SELECT * FROM audit ORDER BY seq").fetchall()
        for r in rows:
            d = dict(r)
            if d["prev_hash"] != prev or _digest(prev, d) != d["hash"]:
                return {"ok": False, "entries": count, "broken_at": d["seq"]}
            prev = d["hash"]
            count += 1
        return {"ok": True, "entries": count, "head": prev}
