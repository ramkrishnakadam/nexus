"""Azure access through the user's own `az login`. The token is fetched per call, held in memory
only, registered for redaction, and never stored by Nexus."""
from __future__ import annotations

import asyncio
import os
import re
import shutil

from ..redaction import register_secret
from ..registry import ToolContext, ToolError
from .http import request

ARM = "https://management.azure.com"
GRAPH_URL = f"{ARM}/providers/Microsoft.ResourceGraph/resources?api-version=2022-10-01"
_EXTRA_PATHS = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]
_GUID = re.compile(r"^[0-9a-fA-F-]{36}$")


def find_az() -> str | None:
    path = os.pathsep.join([os.environ.get("PATH", ""), *_EXTRA_PATHS])
    return shutil.which("az", path=path)


async def get_token(ctx: ToolContext, resource: str = ARM) -> str:
    override = getattr(ctx.services, "az_token", None)  # tests
    if override:
        return override
    az = find_az()
    if not az:
        raise ToolError("Azure CLI not found. Install it (brew install azure-cli) and run `az login`.")
    proc = await asyncio.create_subprocess_exec(
        az, "account", "get-access-token", "--resource", resource, "--query", "accessToken", "-o", "tsv",
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=30)
    except asyncio.TimeoutError:
        proc.kill()
        raise ToolError("`az` timed out. Run `az login` in a terminal and try again.")
    if proc.returncode != 0 or not out.strip():
        raise ToolError("Not signed in to Azure. Run `az login` in a terminal (SSO/MFA opens in your browser).")
    tok = out.decode().strip()
    register_secret(tok)
    return tok


async def bearer(ctx: ToolContext, resource: str = ARM) -> dict:
    return {"Authorization": f"Bearer {await get_token(ctx, resource)}"}


def q(value: str) -> str:
    """Escape a value for a Resource Graph (KQL) string literal."""
    return str(value).replace("\\", "\\\\").replace("'", "\\'")[:200]


async def graph(ctx: ToolContext, query: str, subscriptions: list[str] | None = None) -> list[dict]:
    body: dict = {"query": query, "options": {"resultFormat": "objectArray", "$top": 200}}
    if subscriptions:
        body["subscriptions"] = [s for s in subscriptions if _GUID.match(s)]
    d = await request(ctx, "POST", GRAPH_URL, headers=await bearer(ctx), json_body=body)
    return d.get("data", []) if isinstance(d, dict) else []


def valid_guid(v: str) -> str:
    if not _GUID.match(v or ""):
        raise ToolError("subscription id must be a GUID")
    return v
