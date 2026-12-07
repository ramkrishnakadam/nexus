"""Provider catalog and manager: connect any number of frontier models side by side."""
from __future__ import annotations

from dataclasses import dataclass

from ..audit import AuditLog
from ..credentials import CredentialStore
from ..db import Database, new_id, now
from .anthropic import AnthropicClient
from .base import LLMClient, ProviderError
from .openai_compat import OpenAICompatClient


@dataclass(frozen=True)
class ProviderKind:
    kind: str
    label: str
    base_url: str
    needs_key: bool
    base_url_editable: bool
    help: str


KINDS: dict[str, ProviderKind] = {k.kind: k for k in [
    ProviderKind("anthropic", "Anthropic Claude", "https://api.anthropic.com", True, False,
                 "API key from console.anthropic.com"),
    ProviderKind("openai", "OpenAI ChatGPT", "https://api.openai.com/v1", True, False,
                 "API key from platform.openai.com"),
    ProviderKind("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", True, False,
                 "API key from aistudio.google.com"),
    ProviderKind("xai", "xAI Grok", "https://api.x.ai/v1", True, False, "API key from console.x.ai"),
    ProviderKind("openai_compatible", "OpenAI-compatible (Ollama, LM Studio, OpenRouter, Groq, Mistral…)",
                 "http://localhost:11434/v1", False, True,
                 "Any server that speaks the OpenAI chat API. The key is optional for local servers."),
]}


class ProviderManager:
    def __init__(self, db: Database, creds: CredentialStore, audit: AuditLog, timeout: float = 120):
        self.db, self.creds, self.audit, self.timeout = db, creds, audit, timeout
        self.client_overrides: dict[str, LLMClient] = {}  # tests

    @staticmethod
    def _key(pid: str) -> str:
        return f"provider:{pid}:api_key"

    def list(self) -> list[dict]:
        rows = self.db.all("SELECT * FROM providers ORDER BY created")
        for r in rows:
            r["has_key"] = self.creds.exists(self._key(r["id"]))
            r["masked_key"] = self.creds.masked(self._key(r["id"]))
            r["label"] = KINDS[r["kind"]].label if r["kind"] in KINDS else r["kind"]
        return rows

    def get(self, pid: str) -> dict | None:
        return self.db.one("SELECT * FROM providers WHERE id=?", (pid,))

    def add(self, kind: str, name: str | None, api_key: str | None, base_url: str | None,
            default_model: str = "") -> dict:
        k = KINDS.get(kind)
        if not k:
            raise ValueError(f"unknown provider kind '{kind}'")
        if k.needs_key and not api_key:
            raise ValueError(f"{k.label} needs an API key")
        url = (base_url or k.base_url).strip() if k.base_url_editable else k.base_url
        if not url.startswith(("http://", "https://")):
            raise ValueError("base URL must start with http:// or https://")
        taken = {r["id"] for r in self.db.all("SELECT id FROM providers")}
        pid = kind if kind not in taken and kind != "openai_compatible" else new_id(kind + "-")
        self.db.execute("INSERT INTO providers(id,kind,name,base_url,default_model,created) VALUES(?,?,?,?,?,?)",
                        (pid, kind, (name or k.label).strip()[:60], url, default_model, now()))
        if api_key:
            self.creds.set(self._key(pid), api_key.strip())
        self.audit.record("provider_add", "ok", technology="llm", risk="config", tags=["config"],
                          summary=f"{kind} as {pid}")
        return self.get(pid)  # type: ignore[return-value]

    def update(self, pid: str, name: str | None = None, base_url: str | None = None,
               default_model: str | None = None) -> None:
        p = self.get(pid)
        if not p:
            raise KeyError(pid)
        if name is not None:
            self.db.execute("UPDATE providers SET name=? WHERE id=?", (name.strip()[:60], pid))
        if base_url is not None and KINDS[p["kind"]].base_url_editable:
            self.db.execute("UPDATE providers SET base_url=? WHERE id=?", (base_url.strip(), pid))
        if default_model is not None:
            self.db.execute("UPDATE providers SET default_model=? WHERE id=?", (default_model, pid))

    def set_key(self, pid: str, api_key: str) -> None:
        if not self.get(pid):
            raise KeyError(pid)
        self.creds.set(self._key(pid), api_key.strip())
        self.audit.record("provider_key_set", "ok", technology="llm", risk="config", tags=["config"], summary=pid)

    def remove(self, pid: str) -> None:
        self.creds.delete(self._key(pid))
        self.db.execute("DELETE FROM providers WHERE id=?", (pid,))
        self.audit.record("provider_remove", "ok", technology="llm", risk="config", tags=["config"], summary=pid)

    def client(self, pid: str) -> LLMClient:
        if pid in self.client_overrides:
            return self.client_overrides[pid]
        p = self.get(pid)
        if not p:
            raise ProviderError(f"provider '{pid}' is not connected")
        key = self.creds.get(self._key(pid))
        if KINDS[p["kind"]].needs_key and not key:
            raise ProviderError(f"{p['name']} has no API key saved")
        if p["kind"] == "anthropic":
            return AnthropicClient(p["base_url"], key, timeout=self.timeout)
        return OpenAICompatClient(p["base_url"], key, kind=p["kind"], timeout=self.timeout)

    def resolve(self, model_ref: str) -> tuple[LLMClient, str, dict]:
        """'providerId:model' -> (client, model, provider row)."""
        pid, _, model = (model_ref or "").partition(":")
        if not model:
            raise ProviderError("choose a model first (Models panel → connect a provider)")
        p = self.get(pid) or {"id": pid, "name": pid, "kind": "?"}
        return self.client(pid), model, p

    async def list_all_models(self) -> dict:
        out, errors = [], {}
        for p in self.db.all("SELECT * FROM providers ORDER BY created"):
            try:
                models = await self.client(p["id"]).list_models()
            except ProviderError as e:
                errors[p["id"]] = str(e)
                models = [p["default_model"]] if p["default_model"] else []
            for m in models:
                out.append({"ref": f"{p['id']}:{m}", "model": m, "provider": p["id"],
                            "provider_name": p["name"], "kind": p["kind"]})
        return {"models": out, "errors": errors}

    async def test(self, pid: str) -> dict:
        try:
            models = await self.client(pid).list_models()
            return {"ok": True, "models": len(models)}
        except ProviderError as e:
            return {"ok": False, "error": str(e)}
