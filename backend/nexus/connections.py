"""Connections: multiple instances per connector type, secrets in the keychain."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from .audit import AuditLog
from .credentials import CredentialStore
from .db import Database, new_id, now
from .registry import ResolvedConnection


@dataclass
class Field:
    name: str
    label: str
    secret: bool = False
    required: bool = False
    help: str = ""
    placeholder: str = ""


@dataclass
class ConnectorType:
    type: str
    label: str
    fields: list[Field]
    help: str = ""
    tools: list = field(default_factory=list)  # list[ToolSpec]


class ConnectionManager:
    def __init__(self, db: Database, creds: CredentialStore, audit: AuditLog, types: dict[str, ConnectorType]):
        self.db, self.creds, self.audit, self.types = db, creds, audit, types

    @staticmethod
    def _skey(cid: str, fname: str) -> str:
        return f"conn:{cid}:{fname}"

    def _row_to_dict(self, r: dict) -> dict:
        t = self.types.get(r["type"])
        settings = json.loads(r["settings"])
        fields = []
        missing = []
        for f in (t.fields if t else []):
            if f.secret:
                has = self.creds.exists(self._skey(r["id"], f.name))
                fields.append({**f.__dict__, "has_value": has, "masked": self.creds.masked(self._skey(r["id"], f.name))})
            else:
                has = bool(settings.get(f.name))
                fields.append({**f.__dict__, "value": settings.get(f.name, "")})
            if f.required and not has:
                missing.append(f.name)
        return {"id": r["id"], "type": r["type"], "label": t.label if t else r["type"], "name": r["name"],
                "is_default": bool(r["is_default"]), "fields": fields,
                "status": "needs_setup" if missing else "connected", "missing": missing}

    def list(self) -> list[dict]:
        return [self._row_to_dict(r) for r in self.db.all("SELECT * FROM connections ORDER BY created")]

    def connected_types(self) -> set[str]:
        out = set()
        for c in self.list():
            if c["status"] == "connected":
                out.add(c["type"])
        return out

    def add(self, ctype: str, name: str) -> dict:
        if ctype not in self.types:
            raise ValueError(f"unknown connector '{ctype}'")
        existing = self.db.all("SELECT id FROM connections WHERE type=?", (ctype,))
        cid = ctype if not existing and not self.db.one("SELECT 1 FROM connections WHERE id=?", (ctype,)) \
            else f"{ctype}--{new_id()[:6]}"
        self.db.execute("INSERT INTO connections(id,type,name,is_default,settings,created) VALUES(?,?,?,?,?,?)",
                        (cid, ctype, name.strip()[:60] or self.types[ctype].label, 0 if existing else 1, "{}", now()))
        self.audit.record("connection_add", "ok", technology=ctype, risk="config", tags=["config"], summary=cid)
        return self._row_to_dict(self.db.one("SELECT * FROM connections WHERE id=?", (cid,)))  # type: ignore[arg-type]

    def update(self, cid: str, name: str | None = None, is_default: bool | None = None,
               settings: dict | None = None) -> dict:
        r = self.db.one("SELECT * FROM connections WHERE id=?", (cid,))
        if not r:
            raise KeyError(cid)
        if name is not None:
            self.db.execute("UPDATE connections SET name=? WHERE id=?", (name.strip()[:60], cid))
        if is_default:
            self.db.execute("UPDATE connections SET is_default=0 WHERE type=?", (r["type"],))
            self.db.execute("UPDATE connections SET is_default=1 WHERE id=?", (cid,))
        if settings is not None:
            allowed = {f.name for f in self.types[r["type"]].fields if not f.secret}
            cur = json.loads(r["settings"])
            for k, v in settings.items():
                if k in allowed:
                    cur[k] = str(v).strip()
            self.db.execute("UPDATE connections SET settings=? WHERE id=?", (json.dumps(cur), cid))
        return self._row_to_dict(self.db.one("SELECT * FROM connections WHERE id=?", (cid,)))  # type: ignore[arg-type]

    def set_secret(self, cid: str, fname: str, value: str) -> None:
        r = self.db.one("SELECT type FROM connections WHERE id=?", (cid,))
        if not r or not any(f.name == fname and f.secret for f in self.types[r["type"]].fields):
            raise KeyError(f"{cid}/{fname}")
        self.creds.set(self._skey(cid, fname), value.strip())
        self.audit.record("credential_set", "ok", technology=r["type"], risk="config", tags=["config"],
                          summary=f"{cid}/{fname}")

    def delete_secret(self, cid: str, fname: str) -> None:
        self.creds.delete(self._skey(cid, fname))
        self.audit.record("credential_delete", "ok", risk="config", tags=["config"], summary=f"{cid}/{fname}")

    def remove(self, cid: str) -> None:
        r = self.db.one("SELECT * FROM connections WHERE id=?", (cid,))
        if not r:
            return
        for f in self.types[r["type"]].fields:
            if f.secret:
                self.creds.delete(self._skey(cid, f.name))
        self.db.execute("DELETE FROM connections WHERE id=?", (cid,))
        rest = self.db.all("SELECT id FROM connections WHERE type=? ORDER BY created", (r["type"],))
        if rest and not self.db.one("SELECT 1 FROM connections WHERE type=? AND is_default=1", (r["type"],)):
            self.db.execute("UPDATE connections SET is_default=1 WHERE id=?", (rest[0]["id"],))
        self.audit.record("connection_remove", "ok", technology=r["type"], risk="config", tags=["config"], summary=cid)

    def resolve(self, ctype: str, ref: str | None) -> ResolvedConnection | None:
        rows = self.db.all("SELECT * FROM connections WHERE type=? ORDER BY is_default DESC, created", (ctype,))
        if not rows:
            return None
        row = rows[0]
        if ref:
            ref_l = ref.strip().lower()
            match = [r for r in rows if r["id"].lower() == ref_l or r["name"].lower() == ref_l]
            if not match:
                names = ", ".join(f"{r['name']} ({r['id']})" for r in rows)
                from .registry import ToolError
                raise ToolError(f"No {ctype} connection '{ref}'. Available: {names}")
            row = match[0]
        cid = row["id"]
        return ResolvedConnection(cid, row["name"], ctype, json.loads(row["settings"]),
                                  lambda f, _cid=cid: self.creds.get(self._skey(_cid, f)))
