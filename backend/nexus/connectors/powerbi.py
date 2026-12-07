from __future__ import annotations

import re

from ..connections import ConnectorType, Field
from ..registry import ToolError
from .azure_cli import bearer
from .http import S, pick, request, tool

T = "powerbi"
API = "https://api.powerbi.com/v1.0/myorg"
RES = "https://analysis.windows.net/powerbi/api"
_ID = re.compile(r"^[0-9a-fA-F-]{36}$")


async def _h(ctx, a):
    tok = ctx.connection(T, a.get("connection")).secret("access_token")
    return {"Authorization": f"Bearer {tok}"} if tok else await bearer(ctx, RES)


def _id(v: str) -> str:
    if not _ID.match(v or ""):
        raise ToolError("id must be a GUID")
    return v


async def workspaces(ctx, a):
    d = await request(ctx, "GET", f"{API}/groups", headers=await _h(ctx, a), params={"$top": 100})
    return [pick(g, "id", "name", "type", "isReadOnly") for g in d.get("value", [])]


async def datasets(ctx, a):
    d = await request(ctx, "GET", f"{API}/groups/{_id(a['workspace_id'])}/datasets", headers=await _h(ctx, a))
    return [pick(x, "id", "name", "configuredBy", "isRefreshable") for x in d.get("value", [])]


async def reports(ctx, a):
    d = await request(ctx, "GET", f"{API}/groups/{_id(a['workspace_id'])}/reports", headers=await _h(ctx, a))
    return [pick(x, "id", "name", "datasetId", "webUrl") for x in d.get("value", [])]


async def refreshes(ctx, a):
    d = await request(ctx, "GET", f"{API}/groups/{_id(a['workspace_id'])}/datasets/{_id(a['dataset_id'])}/refreshes",
                      headers=await _h(ctx, a), params={"$top": 10})
    return [pick(x, "status", "startTime", "endTime", "refreshType") for x in d.get("value", [])]


async def dashboards(ctx, a):
    d = await request(ctx, "GET", f"{API}/groups/{_id(a['workspace_id'])}/dashboards", headers=await _h(ctx, a))
    return [pick(x, "id", "displayName", "webUrl") for x in d.get("value", [])]


W = S(workspace_id="Workspace (group) GUID")
CONNECTOR = ConnectorType(
    T, "Power BI",
    [Field("access_token", "Access token (optional)", secret=True,
           help="Leave empty to use your Azure CLI login (`az login`). Pasted tokens expire in about an hour.")],
    help="Read-only: workspaces, datasets, reports, dashboards and refresh history.",
    tools=[
        tool(T, "pbi_list_workspaces", "List Power BI workspaces", {}, [], workspaces),
        tool(T, "pbi_list_datasets", "List datasets in a workspace", W, ["workspace_id"], datasets),
        tool(T, "pbi_list_reports", "List reports in a workspace", W, ["workspace_id"], reports),
        tool(T, "pbi_list_dashboards", "List dashboards in a workspace", W, ["workspace_id"], dashboards),
        tool(T, "pbi_dataset_refresh_history", "Recent refreshes of a dataset", {**W, **S(dataset_id="Dataset GUID")},
             ["workspace_id", "dataset_id"], refreshes),
    ])
