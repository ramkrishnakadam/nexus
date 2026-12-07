"""Skills: versioned instruction packs with rollback. They can only reference registered tools."""
from __future__ import annotations

import json
import re

from .audit import AuditLog
from .db import Database, now
from .registry import Registry

NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{1,40}$")


class SkillError(ValueError):
    pass


class Skills:
    def __init__(self, db: Database, audit: AuditLog, registry: Registry):
        self.db, self.audit, self.registry = db, audit, registry

    def save(self, name: str, description: str, instructions: str, tools: list[str], note: str = "") -> dict:
        if not NAME.match(name or ""):
            raise SkillError("name must be lowercase letters, digits, - or _ (2-41 chars)")
        if not instructions.strip():
            raise SkillError("instructions are required")
        unknown = [t for t in tools if not self.registry.get(t)]
        if unknown:
            raise SkillError(f"unknown tools: {', '.join(unknown)}")
        last = self.db.one("SELECT MAX(version) v, MAX(active) a FROM skills WHERE name=?", (name,))
        ver = (last["v"] or 0) + 1
        active = 1 if last["a"] is None else last["a"]
        self.db.execute(
            "INSERT INTO skills(name,version,description,instructions,tools,active,note,created) VALUES(?,?,?,?,?,?,?,?)",
            (name, ver, description.strip()[:200], instructions.strip()[:8000], json.dumps(tools), active, note, now()))
        self.audit.record("skill_save", "ok", risk="config", tags=["config"], summary=f"{name} v{ver}")
        return {"name": name, "version": ver}

    def latest(self) -> list[dict]:
        rows = self.db.all("SELECT s.* FROM skills s JOIN (SELECT name, MAX(version) v FROM skills GROUP BY name) m "
                           "ON s.name=m.name AND s.version=m.v ORDER BY s.name")
        for r in rows:
            r["tools"] = json.loads(r["tools"])
        return rows

    def versions(self, name: str) -> list[dict]:
        rows = self.db.all("SELECT * FROM skills WHERE name=? ORDER BY version DESC", (name,))
        for r in rows:
            r["tools"] = json.loads(r["tools"])
        return rows

    def rollback(self, name: str, version: int) -> dict:
        old = self.db.one("SELECT * FROM skills WHERE name=? AND version=?", (name, version))
        if not old:
            raise SkillError("version not found")
        res = self.save(name, old["description"], old["instructions"], json.loads(old["tools"]),
                        note=f"rollback to v{version}")
        self.audit.record("skill_rollback", "ok", risk="config", tags=["config"], summary=f"{name} -> v{version}")
        return res

    def set_active(self, name: str, active: bool) -> None:
        self.db.execute("UPDATE skills SET active=? WHERE name=?", (1 if active else 0, name))
        self.audit.record("skill_active", "ok", risk="config", tags=["config"], summary=f"{name}={active}")

    def prompt_block(self) -> str:
        active = [s for s in self.latest() if s["active"]]
        if not active:
            return ""
        parts = [f"### Skill: {s['name']} — {s['description']}\n{s['instructions']}" for s in active]
        return "Active skills (follow when relevant):\n\n" + "\n\n".join(parts)
