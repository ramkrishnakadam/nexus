from __future__ import annotations

from typing import Any

import httpx

from ..redaction import redact
from ..registry import ToolContext, ToolError, ToolSpec


async def request(ctx: ToolContext, method: str, url: str, *, headers: dict | None = None,
                  auth: tuple[str, str] | None = None, params: dict | None = None,
                  json_body: Any = None, expect_json: bool = True) -> Any:
    s = ctx.services
    if not url.startswith(("https://", "http://")):
        raise ToolError("connection URL must start with https://")
    try:
        async with httpx.AsyncClient(timeout=s.settings.connector_timeout,
                                     transport=getattr(s, "http_transport", None),
                                     follow_redirects=False) as c:
            r = await c.request(method, url, headers=headers, auth=auth, params=params, json=json_body)
    except httpx.HTTPError as e:
        raise ToolError(f"request failed: {redact(str(e))}") from e
    if r.status_code in (401, 403):
        raise ToolError(f"{r.status_code}: the credential was rejected or lacks permission")
    if r.status_code >= 400:
        raise ToolError(f"HTTP {r.status_code}: {redact(r.text[:300])}")
    if not expect_json:
        return r.text
    try:
        return r.json()
    except ValueError:
        return r.text[:2000]


def pick(d: dict, *keys: str) -> dict:
    return {k: d.get(k) for k in keys if k in d}


def tool(tech: str, name: str, desc: str, props: dict, required: list, handler, risk: str = "read") -> ToolSpec:
    from ..registry import ToolSpec as _TS

    return _TS(name, desc, {"properties": props, "required": required}, risk, handler, technology=tech, connector=tech)


def S(**kw: str) -> dict:
    """Shorthand for string properties: S(name="description")."""
    return {k: {"type": "string", "description": v} for k, v in kw.items()}


def I(desc: str) -> dict:
    return {"type": "integer", "description": desc}
