"""Built-in tools: sandbox files, terminal, memory proposals, audit queries."""
from __future__ import annotations

import time
from collections import deque

from .memory import MemoryRejected
from .redaction import contains_secret
from .registry import Registry, ToolContext, ToolError, ToolSpec
from .sandbox import SandboxError
from .terminal import MODES, check_command, run_command


def register_core_tools(reg: Registry, s) -> None:  # s: Services
    history: deque = s.terminal_history

    # ---- sandbox ------------------------------------------------------
    async def sb_list(ctx: ToolContext, a):
        return ctx.sandbox.list(ctx.conv_id)

    async def sb_read(ctx: ToolContext, a):
        try:
            return ctx.sandbox.read(ctx.conv_id, a["path"])
        except SandboxError as e:
            raise ToolError(str(e)) from e

    async def sb_exists(ctx: ToolContext, a):
        try:
            return f"'{a['path']}' already exists in this chat folder" if ctx.sandbox.exists(ctx.conv_id, a["path"]) else None
        except SandboxError as e:
            raise ToolError(str(e)) from e

    async def sb_save(ctx: ToolContext, a):
        if contains_secret(a["content"]):
            raise ToolError("refusing to save: the content looks like it contains a secret")
        try:
            p = ctx.sandbox.save(ctx.conv_id, a["path"], a["content"])
        except SandboxError as e:
            raise ToolError(str(e)) from e
        if ctx.emit:
            await ctx.emit({"type": "file", "path": a["path"]})
        return f"saved {a['path']} ({p.stat().st_size} bytes)"

    # ---- terminal -----------------------------------------------------
    async def term_approval(ctx: ToolContext, a):
        if not s.db.kv_get("terminal.enabled", True):
            return "block:the terminal is turned off"
        g = check_command(a["command"])
        if g.blocked:
            return f"block:{g.reason}"
        mode = s.db.kv_get("terminal.mode", "auto-readonly")
        if mode == "auto" or (mode == "auto-readonly" and g.read_only):
            return "auto"
        return "ask"

    async def term_run(ctx: ToolContext, a):
        timeout = min(int(a.get("timeout_seconds", s.settings.terminal_timeout)), 900)
        cwd = ctx.sandbox.folder(ctx.conv_id) if ctx.conv_id else s.settings.data_dir / "terminal"
        r = await run_command(a["command"], cwd, timeout, a.get("shell"))
        entry = {"ts": time.time(), "who": "assistant", "command": a["command"], "exit_code": r.exit_code,
                 "output": r.output, "timed_out": r.timed_out, "conv_id": ctx.conv_id}
        history.appendleft(entry)
        if ctx.emit:
            await ctx.emit({"type": "terminal", "entry": entry})
        status = "timed out" if r.timed_out else f"exit code {r.exit_code}"
        return f"[{status}]\n{r.output}" + ("\n…[output truncated]" if r.truncated else "")

    # ---- memory -------------------------------------------------------
    async def mem_propose(ctx: ToolContext, a):
        try:
            m = s.memory.propose(a["text"], source="chat")
        except MemoryRejected as e:
            raise ToolError(str(e)) from e
        if ctx.emit:
            await ctx.emit({"type": "memory_proposal", "id": m["id"], "text": m["text"]})
        return "Proposed. It is saved only if the user confirms it in the Memory panel."

    # ---- audit --------------------------------------------------------
    async def audit_query(ctx: ToolContext, a):
        since = time.time() - float(a.get("hours", 24)) * 3600
        rows = s.audit.query(limit=int(a.get("limit", 25)), action=a.get("action", ""),
                             technology=a.get("technology", ""), risk=a.get("risk", ""),
                             outcome=a.get("outcome", ""), tag=a.get("tag", ""), since=since)
        s.audit.record("audit_query", "ok", conv_id=ctx.conv_id, risk="read", tags=["audit"], args=a)
        if not rows:
            return "No matching audit entries."
        return [{"ref": f"[#{r['seq']}]", "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["ts"])),
                 "action": r["action"], "technology": r["technology"], "risk": r["risk"], "outcome": r["outcome"],
                 "tags": r["tags"], "summary": r["summary"]} for r in rows]

    async def audit_verify(ctx: ToolContext, a):
        return s.audit.verify()

    S = {"type": "string"}
    t = lambda *args, **kw: reg.register(ToolSpec(*args, **kw))  # noqa: E731
    t("sandbox_list_files", "List files in this chat's folder.", {"properties": {}}, "read", sb_list)
    t("sandbox_read_file", "Read a text file from this chat's folder (uploads, outputs, saved results).",
      {"properties": {"path": {**S, "description": "Relative path"}}, "required": ["path"]}, "read", sb_read)
    t("sandbox_save_file", "Save a new text file in this chat's folder. Never overwrites.",
      {"properties": {"path": {**S, "description": "Relative path, e.g. report.md"}, "content": S},
       "required": ["path", "content"]}, "create", sb_save, exists_check=sb_exists, local_only=True)
    t("terminal_run", "Run a shell command on the user's computer (runs as the user; destructive and "
      "credential-revealing commands are always blocked). Read-only commands may run automatically; others need approval.",
      {"properties": {"command": {**S, "description": "The command line"},
                      "purpose": {**S, "description": "Why you are running it (shown in the approval card)"},
                      "shell": {**S, "enum": ["default", "pwsh"]},
                      "timeout_seconds": {"type": "integer"}}, "required": ["command", "purpose"]},
      "execute", term_run, approval_fn=term_approval, timeout=960)
    t("memory_propose", "Propose a short, durable fact about the user's preferences or environment to remember. "
      "The user must confirm it. Never include secrets or data.",
      {"properties": {"text": S}, "required": ["text"]}, "create", mem_propose, local_only=True)
    t("audit_query", "Search the tamper-evident audit log. Cite entries as [#seq].",
      {"properties": {"hours": {"type": "number"}, "limit": {"type": "integer"}, "action": S, "technology": S,
                      "risk": S, "outcome": S, "tag": S}}, "read", audit_query)
    t("audit_verify", "Verify the audit log's hash chain.", {"properties": {}}, "read", audit_verify)
