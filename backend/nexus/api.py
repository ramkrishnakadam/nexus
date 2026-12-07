from __future__ import annotations

import asyncio
import json
import mimetypes
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from .db import new_id, now
from .llm.providers import KINDS
from .memory import MemoryRejected
from .redaction import redact_obj
from .sandbox import SandboxError
from .skills import SkillError
from .terminal import MODES, check_command, run_command

router = APIRouter(prefix="/api")


def S(request: Request):
    return request.app.state.services


# ---- bodies -----------------------------------------------------------
class ProviderIn(BaseModel):
    kind: str
    name: str | None = None
    api_key: str | None = None
    base_url: str | None = None
    default_model: str = ""


class ProviderPatch(BaseModel):
    name: str | None = None
    base_url: str | None = None
    default_model: str | None = None


class KeyIn(BaseModel):
    value: str = Field(min_length=1, max_length=4096)


class ConvIn(BaseModel):
    title: str = "New chat"
    model: str = ""
    project_id: str | None = None


class ConvPatch(BaseModel):
    title: str | None = None
    pinned: bool | None = None
    project_id: str | None = None
    clear_project: bool = False


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    models: list[str] = Field(min_length=1, max_length=4)


class ApprovalIn(BaseModel):
    approve: bool


class ConnIn(BaseModel):
    type: str
    name: str = ""


class ConnPatch(BaseModel):
    name: str | None = None
    is_default: bool | None = None
    settings: dict[str, str] | None = None


class NameIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class TextIn(BaseModel):
    text: str


class SkillIn(BaseModel):
    name: str
    description: str = ""
    instructions: str
    tools: list[str] = []


class TermIn(BaseModel):
    command: str
    shell: str | None = None
    conversation_id: str | None = None


class TermSettings(BaseModel):
    mode: str | None = None
    enabled: bool | None = None


# ---- health / registry ------------------------------------------------
@router.get("/health")
def health(request: Request):
    s = S(request)
    return {"ok": True, "version": "0.1.0", "credential_store": s.creds.backend_name,
            "providers": len(s.providers.list()), "connections": len(s.connections.list())}


@router.get("/registry")
def registry(request: Request):
    s = S(request)
    on = s.connections.connected_types()
    return [{"name": t.name, "description": t.description, "risk": t.risk, "technology": t.technology,
             "available": not t.connector or t.connector in on} for t in s.registry.all()]


# ---- providers (the multi-model core) ---------------------------------
@router.get("/provider-kinds")
def provider_kinds():
    return [k.__dict__ for k in KINDS.values()]


@router.get("/providers")
def providers(request: Request):
    return S(request).providers.list()


@router.post("/providers")
def add_provider(body: ProviderIn, request: Request):
    try:
        return S(request).providers.add(body.kind, body.name, body.api_key, body.base_url, body.default_model)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.patch("/providers/{pid}")
def patch_provider(pid: str, body: ProviderPatch, request: Request):
    try:
        S(request).providers.update(pid, body.name, body.base_url, body.default_model)
    except KeyError:
        raise HTTPException(404, "not found")
    return {"ok": True}


@router.put("/providers/{pid}/key")
def set_key(pid: str, body: KeyIn, request: Request):
    try:
        S(request).providers.set_key(pid, body.value)
    except KeyError:
        raise HTTPException(404, "not found")
    return {"ok": True}


@router.delete("/providers/{pid}")
def del_provider(pid: str, request: Request):
    S(request).providers.remove(pid)
    return {"ok": True}


@router.post("/providers/{pid}/test")
async def test_provider(pid: str, request: Request):
    return await S(request).providers.test(pid)


@router.get("/models")
async def models(request: Request):
    return await S(request).providers.list_all_models()


# ---- conversations ----------------------------------------------------
@router.get("/conversations")
def conversations(request: Request):
    return S(request).db.all("SELECT * FROM conversations ORDER BY pinned DESC, updated DESC")


@router.post("/conversations")
def new_conversation(body: ConvIn, request: Request):
    return S(request).chat.create(body.title, body.model, body.project_id)


@router.patch("/conversations/{cid}")
def patch_conversation(cid: str, body: ConvPatch, request: Request):
    s = S(request)
    if not s.chat.get(cid):
        raise HTTPException(404, "not found")
    # renaming, pinning and moving don't change activity order
    if body.title is not None:
        s.db.execute("UPDATE conversations SET title=? WHERE id=?", (body.title.strip()[:80] or "Chat", cid))
    if body.pinned is not None:
        s.db.execute("UPDATE conversations SET pinned=? WHERE id=?", (1 if body.pinned else 0, cid))
    if body.clear_project:
        s.db.execute("UPDATE conversations SET project_id=NULL WHERE id=?", (cid,))
    elif body.project_id is not None:
        s.db.execute("UPDATE conversations SET project_id=? WHERE id=?", (body.project_id, cid))
    return s.chat.get(cid)


@router.delete("/conversations/{cid}")
def del_conversation(cid: str, request: Request):
    s = S(request)
    s.db.execute("DELETE FROM messages WHERE conv_id=?", (cid,))
    s.db.execute("DELETE FROM conversations WHERE id=?", (cid,))
    s.sandboxes.remove_conversation(cid)
    s.audit.record("conversation_delete", "ok", conv_id=cid, tags=["chat"])
    return {"ok": True}


@router.get("/conversations/{cid}/messages")
def get_messages(cid: str, request: Request):
    s = S(request)
    if not s.chat.get(cid):
        raise HTTPException(404, "not found")
    return s.chat.messages(cid)


@router.post("/conversations/{cid}/messages")
async def send_message(cid: str, body: MessageIn, request: Request):
    s = S(request)
    if not s.chat.get(cid):
        raise HTTPException(404, "not found")
    q: asyncio.Queue = asyncio.Queue()

    async def emit(ev: dict) -> None:
        await q.put(ev)

    async def run() -> None:
        try:
            await s.chat.turn(cid, body.content, list(dict.fromkeys(body.models)), emit)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            await q.put({"type": "error", "message": f"{type(e).__name__}: {e}"})
            await q.put({"type": "done"})
        finally:
            await q.put(None)

    task = asyncio.create_task(run())

    async def gen():
        try:
            while True:
                ev = await q.get()
                if ev is None:
                    break
                yield f"data: {json.dumps(redact_obj(ev), default=str)}\n\n"
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/approvals/{aid}")
def approve(aid: str, body: ApprovalIn, request: Request):
    if not S(request).approvals.resolve(aid, body.approve):
        raise HTTPException(404, "no such pending approval")
    return {"ok": True}


# ---- projects ---------------------------------------------------------
@router.get("/projects")
def projects(request: Request):
    return S(request).db.all("SELECT * FROM projects ORDER BY created")


@router.post("/projects")
def new_project(body: NameIn, request: Request):
    pid = new_id("p")
    S(request).db.execute("INSERT INTO projects(id,name,created) VALUES(?,?,?)", (pid, body.name.strip(), now()))
    return {"id": pid, "name": body.name.strip()}


@router.patch("/projects/{pid}")
def rename_project(pid: str, body: NameIn, request: Request):
    S(request).db.execute("UPDATE projects SET name=? WHERE id=?", (body.name.strip(), pid))
    return {"ok": True}


@router.delete("/projects/{pid}")
def del_project(pid: str, request: Request):
    s = S(request)  # deleting a project keeps its chats
    s.db.execute("UPDATE conversations SET project_id=NULL WHERE project_id=?", (pid,))
    s.db.execute("DELETE FROM projects WHERE id=?", (pid,))
    return {"ok": True}


# ---- connections ------------------------------------------------------
@router.get("/connection-types")
def connection_types(request: Request):
    s = S(request)
    counts: dict[str, int] = {}
    for c in s.connections.list():
        counts[c["type"]] = counts.get(c["type"], 0) + 1
    return [{"type": t.type, "label": t.label, "help": t.help, "count": counts.get(t.type, 0),
             "tools": [x.name for x in t.tools]} for t in s.connector_types.values()]


@router.get("/connections")
def connections(request: Request):
    return S(request).connections.list()


@router.post("/connections")
def add_connection(body: ConnIn, request: Request):
    try:
        return S(request).connections.add(body.type, body.name)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.patch("/connections/{cid}")
def patch_connection(cid: str, body: ConnPatch, request: Request):
    try:
        return S(request).connections.update(cid, body.name, body.is_default, body.settings)
    except KeyError:
        raise HTTPException(404, "not found")


@router.delete("/connections/{cid}")
def del_connection(cid: str, request: Request):
    S(request).connections.remove(cid)
    return {"ok": True}


@router.put("/credentials/{cid}/{fname}")
def set_credential(cid: str, fname: str, body: KeyIn, request: Request):
    try:
        S(request).connections.set_secret(cid, fname, body.value)
    except KeyError:
        raise HTTPException(404, "not found")
    return {"ok": True}  # write-only: the value is never returned


@router.delete("/credentials/{cid}/{fname}")
def del_credential(cid: str, fname: str, request: Request):
    S(request).connections.delete_secret(cid, fname)
    return {"ok": True}


# ---- audit ------------------------------------------------------------
@router.get("/audit")
def audit(request: Request, limit: int = 100, action: str = "", technology: str = "", risk: str = "",
          outcome: str = "", tag: str = "", hours: float = 0):
    since = time.time() - hours * 3600 if hours else 0
    return S(request).audit.query(limit=limit, action=action, technology=technology, risk=risk,
                                  outcome=outcome, tag=tag, since=since)


@router.get("/audit/verify")
def audit_verify(request: Request):
    s = S(request)
    res = s.audit.verify()
    s.audit.record("audit_verify", "ok" if res["ok"] else "error", tags=["audit"], summary=str(res)[:200])
    return res


# ---- files ------------------------------------------------------------
@router.get("/conversations/{cid}/files")
def files(cid: str, request: Request):
    return S(request).sandboxes.list(cid)


@router.get("/conversations/{cid}/file")
def get_file(cid: str, path: str, request: Request):
    s = S(request)
    try:
        p = s.sandboxes.resolve(cid, path)
    except SandboxError as e:
        raise HTTPException(400, str(e))
    if not p.is_file():
        raise HTTPException(404, "not found")
    mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    inline = mime in ("image/png", "image/jpeg", "image/gif", "image/webp", "text/plain")
    return FileResponse(p, media_type=mime, headers={
        "Content-Disposition": f'{"inline" if inline else "attachment"}; filename="{p.name}"',
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})


# ---- terminal ---------------------------------------------------------
@router.get("/terminal")
def terminal(request: Request):
    s = S(request)
    return {"mode": s.db.kv_get("terminal.mode", "auto-readonly"), "enabled": s.db.kv_get("terminal.enabled", True),
            "modes": list(MODES), "history": list(s.terminal_history)}


@router.put("/terminal/settings")
def terminal_settings(body: TermSettings, request: Request):
    s = S(request)
    if body.mode is not None:
        if body.mode not in MODES:
            raise HTTPException(400, "bad mode")
        s.db.kv_set("terminal.mode", body.mode)
    if body.enabled is not None:
        s.db.kv_set("terminal.enabled", body.enabled)
    s.audit.record("terminal_settings", "ok", risk="config", tags=["config"], args=body.model_dump())
    return terminal(request)


@router.post("/terminal/run")
async def terminal_run(body: TermIn, request: Request):
    """Commands you type yourself: still never allowed to be destructive or reveal credentials."""
    s = S(request)
    g = check_command(body.command)
    if g.blocked:
        s.audit.record("terminal_run (you)", "blocked", risk="execute", tags=["terminal"], args=body.command, summary=g.reason)
        raise HTTPException(400, g.reason)
    cwd = s.sandboxes.folder(body.conversation_id) if body.conversation_id else s.settings.data_dir / "terminal"
    r = await run_command(body.command, cwd, s.settings.terminal_timeout, body.shell)
    s.audit.record("terminal_run (you)", "ok", risk="execute", tags=["terminal"], args=body.command,
                   summary=f"exit {r.exit_code}")
    entry = {"ts": time.time(), "who": "you", "command": body.command, "exit_code": r.exit_code,
             "output": r.output, "timed_out": r.timed_out, "conv_id": body.conversation_id or ""}
    s.terminal_history.appendleft(entry)
    return entry


# ---- memory -----------------------------------------------------------
@router.get("/memory")
def memory(request: Request):
    return S(request).memory.list()


@router.post("/memory")
def add_memory(body: TextIn, request: Request):
    try:
        return S(request).memory.add_by_user(body.text)
    except MemoryRejected as e:
        raise HTTPException(400, str(e))


@router.post("/memory/{mid}/confirm")
def confirm_memory(mid: int, request: Request):
    return S(request).memory.confirm(mid)


@router.delete("/memory/{mid}")
def del_memory(mid: int, request: Request):
    S(request).memory.delete(mid)
    return {"ok": True}


# ---- skills -----------------------------------------------------------
@router.get("/skills")
def skills(request: Request):
    return S(request).skills.latest()


@router.post("/skills")
def save_skill(body: SkillIn, request: Request):
    try:
        return S(request).skills.save(body.name, body.description, body.instructions, body.tools)
    except SkillError as e:
        raise HTTPException(400, str(e))


@router.get("/skills/{name}/versions")
def skill_versions(name: str, request: Request):
    return S(request).skills.versions(name)


@router.post("/skills/{name}/rollback/{version}")
def skill_rollback(name: str, version: int, request: Request):
    try:
        return S(request).skills.rollback(name, version)
    except SkillError as e:
        raise HTTPException(400, str(e))


@router.post("/skills/{name}/active")
def skill_active(name: str, body: ApprovalIn, request: Request):
    S(request).skills.set_active(name, body.approve)
    return {"ok": True}
