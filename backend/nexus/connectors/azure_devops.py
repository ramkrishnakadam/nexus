"""Azure DevOps: read tools plus the only three allowed code-change tools
(create branch, commit to a feature branch, open a PR). Never touches main."""
from __future__ import annotations

from urllib.parse import quote

from ..connections import ConnectorType, Field
from ..policy import is_protected_branch
from ..redaction import contains_secret
from ..registry import ToolContext, ToolError, ToolSpec
from .http import pick, request

API = "7.1"
ZERO = "0" * 40
T = "azure_devops"


def _base(ctx: ToolContext, args: dict) -> tuple[str, tuple[str, str]]:
    c = ctx.connection(T, args.get("connection"))
    org = (c.settings.get("org_url") or "").rstrip("/")
    pat = c.secret("pat")
    if not org or not pat:
        raise ToolError("Azure DevOps connection needs an organization URL and a PAT")
    return org, ("", pat)


def _repo_url(org: str, a: dict) -> str:
    return f"{org}/{quote(a['project'])}/_apis/git/repositories/{quote(a['repo'])}"


async def _get(ctx, a, path_after_org: str, params: dict | None = None):
    org, auth = _base(ctx, a)
    return await request(ctx, "GET", f"{org}/{path_after_org}", auth=auth, params={"api-version": API, **(params or {})})


async def list_projects(ctx, a):
    d = await _get(ctx, a, "_apis/projects", {"$top": 100})
    return [pick(p, "id", "name", "description", "state") for p in d.get("value", [])]


async def list_repos(ctx, a):
    d = await _get(ctx, a, f"{quote(a['project'])}/_apis/git/repositories")
    return [pick(r, "id", "name", "defaultBranch", "size") for r in d.get("value", [])]


async def list_prs(ctx, a):
    d = await _get(ctx, a, f"{quote(a['project'])}/_apis/git/repositories/{quote(a['repo'])}/pullrequests",
                   {"searchCriteria.status": a.get("status", "active"), "$top": 50})
    return [{"id": p["pullRequestId"], "title": p["title"], "status": p["status"], "source": p["sourceRefName"],
             "target": p["targetRefName"], "by": p["createdBy"]["displayName"]} for p in d.get("value", [])]


async def get_file(ctx, a):
    org, auth = _base(ctx, a)
    params = {"api-version": API, "path": a["path"], "includeContent": "true"}
    if a.get("branch"):
        params.update({"versionDescriptor.version": a["branch"], "versionDescriptor.versionType": "branch"})
    d = await request(ctx, "GET", f"{_repo_url(org, a)}/items", auth=auth, params=params)
    return d.get("content", d) if isinstance(d, dict) else d


async def _branch_sha(ctx, a, branch: str) -> str | None:
    org, auth = _base(ctx, a)
    d = await request(ctx, "GET", f"{_repo_url(org, a)}/refs", auth=auth,
                      params={"api-version": API, "filter": f"heads/{branch}"})
    for r in d.get("value", []):
        if r["name"] == f"refs/heads/{branch}":
            return r["objectId"]
    return None


async def branch_exists(ctx, a):
    if is_protected_branch(a["branch"]):
        raise ToolError("cannot create protected branch names (main, master, develop, release/*)")
    return f"branch '{a['branch']}' already exists" if await _branch_sha(ctx, a, a["branch"]) else None


async def create_branch(ctx, a):
    org, auth = _base(ctx, a)
    src = a.get("from_branch", "main")
    sha = await _branch_sha(ctx, a, src)
    if not sha:
        raise ToolError(f"source branch '{src}' not found")
    await request(ctx, "POST", f"{_repo_url(org, a)}/refs", auth=auth, params={"api-version": API},
                  json_body=[{"name": f"refs/heads/{a['branch']}", "oldObjectId": ZERO, "newObjectId": sha}])
    return {"created": a["branch"], "from": src, "sha": sha}


async def commit_file(ctx, a):
    org, auth = _base(ctx, a)
    branch = a["branch"]
    if is_protected_branch(branch):
        raise ToolError("commits to main/master/develop/release branches are not allowed; use a feature branch")
    if a.get("sandbox_path"):
        try:
            content = ctx.sandbox.read(ctx.conv_id, a["sandbox_path"], limit=1_000_000)
        except Exception as e:
            raise ToolError(str(e)) from e
    else:
        content = a.get("content")
        if content is None:
            raise ToolError("provide 'content' or 'sandbox_path'")
    if contains_secret(content):
        raise ToolError("commit blocked: the file looks like it contains a secret")
    sha = await _branch_sha(ctx, a, branch)
    if not sha:
        raise ToolError(f"branch '{branch}' does not exist; create it first")
    path = "/" + a["path"].lstrip("/")
    try:
        await request(ctx, "GET", f"{_repo_url(org, a)}/items", auth=auth, params={
            "api-version": API, "path": path, "versionDescriptor.version": branch, "versionDescriptor.versionType": "branch"})
        change = "edit"
    except ToolError:
        change = "add"
    body = {"refUpdates": [{"name": f"refs/heads/{branch}", "oldObjectId": sha}],
            "commits": [{"comment": a["message"], "changes": [{
                "changeType": change, "item": {"path": path},
                "newContent": {"content": content, "contentType": "rawtext"}}]}]}
    d = await request(ctx, "POST", f"{_repo_url(org, a)}/pushes", auth=auth, params={"api-version": API}, json_body=body)
    return {"pushed": branch, "change": change, "path": path, "commit": (d.get("commits") or [{}])[0].get("commitId")}


async def pr_exists(ctx, a):
    if is_protected_branch(a["source_branch"]):
        raise ToolError("the source branch must be a feature branch")
    org, auth = _base(ctx, a)
    d = await request(ctx, "GET", f"{_repo_url(org, a)}/pullrequests", auth=auth, params={
        "api-version": API, "searchCriteria.status": "active",
        "searchCriteria.sourceRefName": f"refs/heads/{a['source_branch']}",
        "searchCriteria.targetRefName": f"refs/heads/{a.get('target_branch', 'main')}"})
    prs = d.get("value", [])
    return f"an active PR already exists (#{prs[0]['pullRequestId']})" if prs else None


async def create_pr(ctx, a):
    org, auth = _base(ctx, a)
    d = await request(ctx, "POST", f"{_repo_url(org, a)}/pullrequests", auth=auth, params={"api-version": API},
                      json_body={"sourceRefName": f"refs/heads/{a['source_branch']}",
                                 "targetRefName": f"refs/heads/{a.get('target_branch', 'main')}",
                                 "title": a["title"], "description": a.get("description", "")})
    return {"pull_request_id": d.get("pullRequestId"), "status": d.get("status"),
            "url": f"{org}/{quote(a['project'])}/_git/{quote(a['repo'])}/pullrequest/{d.get('pullRequestId')}"}


def _props(**kw):
    return {k: {"type": "string", "description": v} for k, v in kw.items()}


P_PR = _props(project="Project name", repo="Repository name")


def _t(name, desc, props, required, risk, handler, **kw):
    return ToolSpec(name, desc, {"properties": props, "required": required}, risk, handler,
                    technology=T, connector=T, **kw)


CONNECTOR = ConnectorType(
    T, "Azure DevOps",
    [Field("org_url", "Organization URL", required=True, placeholder="https://dev.azure.com/your-org"),
     Field("pat", "Personal access token", secret=True, required=True, help="Least-privilege PAT (Code: read & write)")],
    help="Read repos and PRs. Code changes are limited to: create branch, commit to a feature branch, open a PR.",
    tools=[
        _t("ado_list_projects", "List Azure DevOps projects", {}, [], "read", list_projects),
        _t("ado_list_repos", "List git repositories in a project", _props(project="Project name"), ["project"], "read", list_repos),
        _t("ado_list_pull_requests", "List pull requests in a repository",
           {**P_PR, "status": {"type": "string", "enum": ["active", "completed", "abandoned", "all"]}},
           ["project", "repo"], "read", list_prs),
        _t("ado_get_file", "Read a text file from a repository", {**P_PR, **_props(path="File path", branch="Branch (optional)")},
           ["project", "repo", "path"], "read", get_file),
        _t("ado_create_branch", "Create a feature branch from another branch", {**P_PR, **_props(
            branch="New branch name", from_branch="Source branch (default main)")},
           ["project", "repo", "branch"], "code-change", create_branch, exists_check=branch_exists),
        _t("ado_commit_to_feature_branch", "Commit one text file to a feature branch (never main). Use 'sandbox_path' to commit a file from the chat folder.",
           {**P_PR, **_props(branch="Feature branch", path="Path in the repo", message="Commit message",
                             content="File content", sandbox_path="File in the chat folder to commit instead of content")},
           ["project", "repo", "branch", "path", "message"], "code-change", commit_file),
        _t("ado_create_pull_request", "Open a pull request from a feature branch", {**P_PR, **_props(
            source_branch="Feature branch", target_branch="Target (default main)", title="PR title", description="PR description")},
           ["project", "repo", "source_branch", "title"], "code-change", create_pr, exists_check=pr_exists),
    ])
