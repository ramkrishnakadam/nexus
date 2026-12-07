"""Provider-neutral message and event types.

Neutral history messages:
  {"role": "user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [{"id","name","args"}]}
  {"role": "tool", "tool_call_id": str, "name": str, "content": str}
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Protocol


class ProviderError(Exception):
    pass


@dataclass
class ToolDef:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class StreamEvent:
    kind: str  # "text" | "tool_call" | "usage"
    text: str = ""
    call: dict[str, Any] | None = None
    usage: dict[str, int] = field(default_factory=dict)


class LLMClient(Protocol):
    async def list_models(self) -> list[str]: ...

    def stream(self, model: str, system: str, messages: list[dict], tools: list[ToolDef]) -> AsyncIterator[StreamEvent]: ...


def http_error_message(status: int, body: bytes) -> str:
    text = body.decode("utf-8", "replace")[:400]
    hints = {401: "invalid or missing API key", 403: "key lacks access to this model",
             404: "model or endpoint not found", 429: "rate limited or out of quota"}
    return f"HTTP {status} ({hints[status]}): {text}" if status in hints else f"HTTP {status}: {text}"
