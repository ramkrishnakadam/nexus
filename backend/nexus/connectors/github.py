from __future__ import annotations

import base64

from ..connections import ConnectorType, Field
from ..registry import ToolContext, ToolError, ToolSpec
from .http import pick, request

T = "github"


def _conn(ctx: ToolContext, a: dict):
    c = ctx.connection(T, a.get("connection"))
    tok = c.secret("token")
    if not tok:
        raise ToolError("GitHub connection needs a token (fine-grained, read-only)")
    base = (c.settings.get("api_url") or "https://api.github.com").rstrip("/")
    return base, {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
                  "X-GitHub-Api-Version": "2022-11-28"}, c.settings.get("default_org", "")


async def list_repos(ctx, a):
    base, h, org = _conn(ctx, a)
    owner = a.get("owner") or org
    url = f"{base}/orgs/{owner}/repos" if owner else f"{base}/user/repos"
    d = await request(ctx, "GET", url, headers=h, params={"per_page": 50, "sort": "updated"})
    return [pick(r, "full_name", "description", "private", "default_branch", "pushed_at") for r in d]


async def list_prs(ctx, a):
    base, h, _ = _conn(ctx, a)
    d = await request(ctx, "GET", f"{base}/repos/{a['owner']}/{a['repo']}/pulls", headers=h,
                      params={"state": a.get("state", "open"), "per_page": 30})
    return [{"number": p["number"], "title": p["title"], "state": p["state"], "by": p["user"]["login"],
             "head": p["head"]["ref"], "base": p["base"]["ref"]} for p in d]


async def get_file(ctx, a):
    base, h, _ = _conn(ctx, a)
    params = {"ref": a["ref"]} if a.get("ref") else None
    d = await request(ctx, "GET", f"{base}/repos/{a['owner']}/{a['repo']}/contents/{a['path'].lstrip('/')}",
                      headers=h, params=params)
    if isinstance(d, list):
        return [pick(i, "name", "type", "size") for i in d]
    return base64.b64decode(d.get("content", "")).decode("utf-8", "replace")[:100_000]


async def list_issues(ctx, a):
    base, h, _ = _conn(ctx, a)
    d = await request(ctx, "GET", f"{base}/repos/{a['owner']}/{a['repo']}/issues", headers=h,
                      params={"state": a.get("state", "open"), "per_page": 30})
    return [{"number": i["number"], "title": i["title"], "state": i["state"], "by": i["user"]["login"]}
            for i in d if "pull_request" not in i]


def _s(**kw):
    return {k: {"type": "string", "description": v} for k, v in kw.items()}


R = {"owner": {"type": "string", "description": "Owner or organization"},
     "repo": {"type": "string", "description": "Repository name"}}

CONNECTOR = ConnectorType(
    T, "GitHub",
    [Field("token", "Token (read-only fine-grained PAT)", secret=True, required=True),
     Field("api_url", "API base URL", help="Only for GitHub Enterprise Server", placeholder="https://api.github.com"),
     Field("default_org", "Default organization")],
    help="Read-only: repos, files, pull requests and issues.",
    tools=[
        ToolSpec("gh_list_repos", "List GitHub repositories", {"properties": _s(owner="Organization (optional)")}, "read", list_repos, T, T),
        ToolSpec("gh_list_pull_requests", "List pull requests", {"properties": {**R, **_s(state="open|closed|all")}, "required": ["owner", "repo"]}, "read", list_prs, T, T),
        ToolSpec("gh_list_issues", "List issues", {"properties": {**R, **_s(state="open|closed|all")}, "required": ["owner", "repo"]}, "read", list_issues, T, T),
        ToolSpec("gh_get_file", "Read a file or list a directory", {"properties": {**R, **_s(path="Path", ref="Branch or tag")}, "required": ["owner", "repo", "path"]}, "read", get_file, T, T),
    ])
