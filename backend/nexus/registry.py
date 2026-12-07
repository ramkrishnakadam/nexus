"""Typed capability registry (knowledge layer 1) and tool context."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .policy import validate_registration


class ToolError(Exception):
    """A tool failed in an expected way; the message is shown to the model."""


@dataclass
class ResolvedConnection:
    id: str
    name: str
    type: str
    settings: dict[str, str]
    _secret: Callable[[str], str | None]

    def secret(self, field_name: str) -> str | None:
        return self._secret(field_name)


@dataclass
class ToolContext:
    services: Any
    conv_id: str = ""
    emit: Callable[[dict], Awaitable[None]] | None = None
    unattended: bool = False
    tags: list[str] = field(default_factory=list)
    actor: str = ""
    allowed_tools: set[str] | None = None  # set when a skill or plan limits the tools

    @property
    def sandbox(self):
        return self.services.sandboxes

    def connection(self, ctype: str, ref: str | None = None) -> ResolvedConnection:
        c = self.services.connections.resolve(ctype, ref)
        if not c:
            raise ToolError(f"No {ctype} connection is set up. Add one under Connections first.")
        return c


Handler = Callable[[ToolContext, dict], Awaitable[Any]]
ExistsCheck = Callable[[ToolContext, dict], Awaitable[str | None]]  # returns a message if it already exists
ApprovalFn = Callable[[ToolContext, dict], Awaitable[str]]  # "auto" | "ask" | "block:<reason>"


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    risk: str
    handler: Handler
    technology: str = "core"
    connector: str | None = None  # connector type this tool belongs to
    exists_check: ExistsCheck | None = None
    local_only: bool = False  # only touches Nexus's own per-chat folder / proposals
    approval_fn: ApprovalFn | None = None
    untrusted_output: bool = False  # output comes from outside (web, MCP, agents)
    timeout: int | None = None

    def schema(self) -> dict[str, Any]:
        params = {"type": "object", "properties": dict(self.parameters.get("properties", {})),
                  "required": list(self.parameters.get("required", []))}
        if self.connector:
            params["properties"].setdefault("connection", {
                "type": "string", "description": "Connection id or name (optional; defaults to the ★ connection)"})
        return params


class Registry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        validate_registration(spec.name, spec.risk, spec.exists_check is not None, spec.local_only)
        if spec.name in self._tools:
            raise ValueError(f"duplicate tool {spec.name}")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def all(self) -> list[ToolSpec]:
        return list(self._tools.values())

    def visible(self, connected_types: set[str]) -> list[ToolSpec]:
        """Tools filtered by onboarding status: a connector's tools exist only once it has a connection."""
        return [t for t in self._tools.values() if not t.connector or t.connector in connected_types]


def validate_args(schema: dict, args: dict) -> str | None:
    props = schema.get("properties", {})
    for r in schema.get("required", []):
        if r not in args or args[r] in (None, ""):
            return f"missing required argument '{r}'"
    types = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}
    for k, v in args.items():
        if k not in props:
            return f"unknown argument '{k}'"
        want = props[k].get("type")
        if want and want in types:
            ok = isinstance(v, types[want]) and not (want in ("integer", "number") and isinstance(v, bool))
            if not ok:
                return f"argument '{k}' must be {want}"
        if "enum" in props[k] and v not in props[k]["enum"]:
            return f"argument '{k}' must be one of {props[k]['enum']}"
        if isinstance(v, str) and len(v) > 200_000:
            return f"argument '{k}' is too large"
    return None
