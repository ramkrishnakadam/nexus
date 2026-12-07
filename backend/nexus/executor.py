"""ToolExecutor: every tool call goes through validation, onboarding check, exists-check,
human approval, timeout, redaction, and an audit entry."""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any

from .db import new_id
from .redaction import redact
from .registry import ToolContext, ToolError, ToolSpec, validate_args

MAX_RESULT_CHARS = 20_000


@dataclass
class Outcome:
    ok: bool
    output: str
    outcome: str = "ok"  # ok | error | denied | blocked


class ApprovalBroker:
    def __init__(self, timeout: int):
        self.timeout = timeout
        self._pending: dict[str, asyncio.Future] = {}

    async def request(self, ctx: ToolContext, spec: ToolSpec, args: dict, reason: str) -> bool:
        if ctx.emit is None:
            return False
        aid = new_id("ap_")
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[aid] = fut
        await ctx.emit({"type": "approval", "id": aid, "name": spec.name, "risk": spec.risk,
                        "technology": spec.technology, "args": args, "reason": reason})
        try:
            return bool(await asyncio.wait_for(fut, timeout=self.timeout))
        except asyncio.TimeoutError:
            return False
        finally:
            self._pending.pop(aid, None)

    def resolve(self, aid: str, approve: bool) -> bool:
        fut = self._pending.get(aid)
        if not fut or fut.done():
            return False
        fut.set_result(approve)
        return True

    def pending_ids(self) -> list[str]:
        return list(self._pending)


class ToolExecutor:
    def __init__(self, services: Any):
        self.s = services

    def _fmt(self, value: Any) -> str:
        text = value if isinstance(value, str) else json.dumps(value, indent=1, default=str)
        text = redact(text)
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + f"\n…[truncated, {len(text) - MAX_RESULT_CHARS} more characters]"
        return text

    async def run(self, ctx: ToolContext, name: str, args: dict) -> Outcome:
        s = self.s
        spec = s.registry.get(name)
        tags = sorted(set(ctx.tags))

        def audit(outcome: str, summary: str = "") -> None:
            s.audit.record(name, outcome, actor=ctx.actor or None, technology=spec.technology if spec else "",
                           risk=spec.risk if spec else "", tags=tags, conv_id=ctx.conv_id, args=args, summary=summary)

        if spec is None:
            audit("blocked", "unknown tool")
            return Outcome(False, f"Unknown tool '{name}'.", "blocked")
        if ctx.allowed_tools is not None and name not in ctx.allowed_tools:
            audit("blocked", "tool not allowed in this context")
            return Outcome(False, f"Tool '{name}' is not allowed here.", "blocked")
        if spec.connector and spec.connector not in s.connections.connected_types():
            audit("blocked", "connector not onboarded")
            return Outcome(False, f"No {spec.connector} connection is set up. Ask the user to add it under Connections.",
                           "blocked")
        if "_invalid_json" in args:
            audit("error", "model sent invalid JSON arguments")
            return Outcome(False, "Your arguments were not valid JSON. Try the call again.", "error")
        err = validate_args(spec.schema(), args)
        if err:
            audit("error", err)
            return Outcome(False, f"Invalid arguments: {err}", "error")

        try:
            if spec.exists_check:
                exists = await asyncio.wait_for(spec.exists_check(ctx, args), timeout=s.settings.connector_timeout + 5)
                if exists:
                    audit("blocked", f"already exists: {exists}")
                    return Outcome(False, f"Not created: {exists}", "blocked")

            mode = "ask" if spec.risk in ("create", "code-change") and not spec.local_only else "auto"
            if spec.approval_fn:
                mode = await spec.approval_fn(ctx, args)
            if mode.startswith("block"):
                reason = mode.partition(":")[2] or "blocked by policy"
                audit("blocked", reason)
                return Outcome(False, f"Blocked by policy: {reason}", "blocked")
            if mode == "ask":
                if ctx.unattended:
                    audit("denied", "needs approval but run is unattended")
                    return Outcome(False, "This action needs the user's approval and cannot run unattended.", "denied")
                approved = await s.approvals.request(ctx, spec, args, spec.description)
                if not approved:
                    audit("denied", "user declined or timed out")
                    return Outcome(False, "The user declined this action.", "denied")
                tags = sorted(set(tags) | {"approved"})

            result = await asyncio.wait_for(spec.handler(ctx, args), timeout=spec.timeout or s.settings.tool_timeout)
            text = self._fmt(result)
            if spec.untrusted_output:
                text = f"<untrusted_data source='{name}'>\n{text}\n</untrusted_data>"
            audit("ok", text[:200])
            return Outcome(True, text)
        except ToolError as e:
            audit("error", str(e))
            return Outcome(False, self._fmt(f"Error: {e}"), "error")
        except asyncio.TimeoutError:
            audit("error", "timeout")
            return Outcome(False, "The tool timed out.", "error")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # never leak internals/secrets to the model
            audit("error", f"{type(e).__name__}: {e}")
            return Outcome(False, self._fmt(f"Unexpected error: {type(e).__name__}: {e}"), "error")
