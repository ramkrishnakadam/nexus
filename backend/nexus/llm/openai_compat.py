"""OpenAI-compatible chat completions client.

Covers OpenAI (ChatGPT), Google Gemini (OpenAI-compatible endpoint), xAI Grok,
and anything else that speaks this protocol (Ollama, LM Studio, OpenRouter, Groq, Mistral, ...).
"""
from __future__ import annotations

import json
import uuid
from typing import AsyncIterator

import httpx

from .base import ProviderError, StreamEvent, ToolDef, http_error_message


def to_wire_messages(system: str, messages: list[dict]) -> list[dict]:
    out: list[dict] = []
    if system:
        out.append({"role": "system", "content": system})
    for m in messages:
        if m["role"] == "user":
            out.append({"role": "user", "content": m["content"]})
        elif m["role"] == "assistant":
            msg: dict = {"role": "assistant", "content": m.get("content") or None}
            if m.get("tool_calls"):
                msg["tool_calls"] = [
                    {"id": c["id"], "type": "function",
                     "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
                    for c in m["tool_calls"]]
            out.append(msg)
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
    return out


class OpenAICompatClient:
    def __init__(self, base_url: str, api_key: str | None, kind: str = "openai_compatible", timeout: float = 120):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.kind = kind
        self.timeout = timeout
        self.transport: httpx.AsyncBaseTransport | None = None  # tests inject a mock

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self.timeout, transport=self.transport)

    async def list_models(self) -> list[str]:
        async with self._client() as c:
            try:
                r = await c.get(f"{self.base_url}/models", headers=self._headers())
            except httpx.HTTPError as e:
                raise ProviderError(f"cannot reach {self.base_url}: {e}") from e
        if r.status_code >= 400:
            raise ProviderError(http_error_message(r.status_code, r.content))
        data = r.json()
        items = data.get("data", data.get("models", []))
        ids = [(i.get("id") or i.get("name") or "") if isinstance(i, dict) else str(i) for i in items]
        ids = [i.removeprefix("models/") for i in ids if i]
        if self.kind == "openai":
            skip = ("embedding", "whisper", "tts", "dall-e", "moderation", "davinci", "babbage",
                    "audio", "realtime", "transcribe", "image", "search", "instruct")
            ids = [i for i in ids if i.startswith(("gpt-", "o1", "o3", "o4", "chatgpt")) and not any(s in i for s in skip)]
        elif self.kind == "gemini":
            ids = [i for i in ids if i.startswith("gemini") and "embedding" not in i]
        return sorted(set(ids))

    async def stream(self, model: str, system: str, messages: list[dict], tools: list[ToolDef]) -> AsyncIterator[StreamEvent]:
        payload: dict = {"model": model, "stream": True, "messages": to_wire_messages(system, messages)}
        if tools:
            payload["tools"] = [{"type": "function", "function": {
                "name": t.name, "description": t.description, "parameters": t.parameters}} for t in tools]
        acc: dict[object, dict] = {}
        async with self._client() as c:
            try:
                async with c.stream("POST", f"{self.base_url}/chat/completions", json=payload,
                                    headers=self._headers()) as r:
                    if r.status_code >= 400:
                        raise ProviderError(http_error_message(r.status_code, await r.aread()))
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if not raw or raw == "[DONE]":
                            continue
                        try:
                            chunk = json.loads(raw)
                        except ValueError:
                            continue
                        if chunk.get("error"):
                            raise ProviderError(str(chunk["error"])[:400])
                        if chunk.get("usage"):
                            u = chunk["usage"]
                            yield StreamEvent("usage", usage={"input": u.get("prompt_tokens", 0),
                                                              "output": u.get("completion_tokens", 0)})
                        for choice in chunk.get("choices", []):
                            delta = choice.get("delta") or {}
                            if delta.get("content"):
                                yield StreamEvent("text", text=delta["content"])
                            for tc in delta.get("tool_calls") or []:
                                key: object = tc.get("index")
                                if key is None:
                                    key = tc.get("id") or len(acc)
                                slot = acc.setdefault(key, {"id": "", "name": "", "args": ""})
                                if tc.get("id"):
                                    slot["id"] = tc["id"]
                                fn = tc.get("function") or {}
                                if fn.get("name"):
                                    slot["name"] += fn["name"]
                                if fn.get("arguments"):
                                    slot["args"] += fn["arguments"]
            except httpx.HTTPError as e:
                raise ProviderError(f"connection error: {e}") from e
        for slot in acc.values():
            try:
                args = json.loads(slot["args"]) if slot["args"].strip() else {}
            except ValueError:
                args = {"_invalid_json": slot["args"][:500]}
            yield StreamEvent("tool_call", call={
                "id": slot["id"] or "call_" + uuid.uuid4().hex[:12], "name": slot["name"], "args": args})
