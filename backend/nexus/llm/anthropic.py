"""Anthropic Messages API client (Claude)."""
from __future__ import annotations

import json
from typing import AsyncIterator

import httpx

from .base import ProviderError, StreamEvent, ToolDef, http_error_message

API_VERSION = "2023-06-01"


def to_wire_messages(messages: list[dict]) -> list[dict]:
    out: list[dict] = []
    for m in messages:
        if m["role"] == "user":
            out.append({"role": "user", "content": m["content"]})
        elif m["role"] == "assistant":
            blocks: list[dict] = []
            if m.get("content"):
                blocks.append({"type": "text", "text": m["content"]})
            for c in m.get("tool_calls") or []:
                blocks.append({"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]})
            if blocks:
                out.append({"role": "assistant", "content": blocks})
        elif m["role"] == "tool":
            block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
            prev = out[-1] if out else None
            if prev and prev["role"] == "user" and isinstance(prev["content"], list):
                prev["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
    return out


class AnthropicClient:
    def __init__(self, base_url: str, api_key: str | None, timeout: float = 120, max_tokens: int = 8192):
        self.base_url = (base_url or "https://api.anthropic.com").rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.transport: httpx.AsyncBaseTransport | None = None

    def _headers(self) -> dict:
        return {"x-api-key": self.api_key or "", "anthropic-version": API_VERSION,
                "content-type": "application/json"}

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self.timeout, transport=self.transport)

    async def list_models(self) -> list[str]:
        async with self._client() as c:
            try:
                r = await c.get(f"{self.base_url}/v1/models", headers=self._headers(), params={"limit": 100})
            except httpx.HTTPError as e:
                raise ProviderError(f"cannot reach Anthropic: {e}") from e
        if r.status_code >= 400:
            raise ProviderError(http_error_message(r.status_code, r.content))
        return [m["id"] for m in r.json().get("data", [])]

    async def stream(self, model: str, system: str, messages: list[dict], tools: list[ToolDef]) -> AsyncIterator[StreamEvent]:
        payload: dict = {"model": model, "max_tokens": self.max_tokens, "stream": True,
                         "messages": to_wire_messages(messages)}
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = [{"name": t.name, "description": t.description, "input_schema": t.parameters}
                                for t in tools]
        blocks: dict[int, dict] = {}
        usage = {"input": 0, "output": 0}
        async with self._client() as c:
            try:
                async with c.stream("POST", f"{self.base_url}/v1/messages", json=payload,
                                    headers=self._headers()) as r:
                    if r.status_code >= 400:
                        raise ProviderError(http_error_message(r.status_code, await r.aread()))
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        try:
                            ev = json.loads(line[5:].strip())
                        except ValueError:
                            continue
                        t = ev.get("type")
                        if t == "message_start":
                            usage["input"] = (ev.get("message", {}).get("usage") or {}).get("input_tokens", 0)
                        elif t == "content_block_start":
                            b = ev["content_block"]
                            if b.get("type") == "tool_use":
                                blocks[ev["index"]] = {"id": b["id"], "name": b["name"], "json": ""}
                        elif t == "content_block_delta":
                            d = ev["delta"]
                            if d.get("type") == "text_delta":
                                yield StreamEvent("text", text=d["text"])
                            elif d.get("type") == "input_json_delta" and ev["index"] in blocks:
                                blocks[ev["index"]]["json"] += d.get("partial_json", "")
                        elif t == "content_block_stop" and ev["index"] in blocks:
                            b = blocks.pop(ev["index"])
                            try:
                                args = json.loads(b["json"]) if b["json"].strip() else {}
                            except ValueError:
                                args = {"_invalid_json": b["json"][:500]}
                            yield StreamEvent("tool_call", call={"id": b["id"], "name": b["name"], "args": args})
                        elif t == "message_delta":
                            usage["output"] = (ev.get("usage") or {}).get("output_tokens", usage["output"])
                        elif t == "error":
                            raise ProviderError(str(ev.get("error"))[:400])
            except httpx.HTTPError as e:
                raise ProviderError(f"connection error: {e}") from e
        yield StreamEvent("usage", usage=usage)
