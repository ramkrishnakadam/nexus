from __future__ import annotations

from ..connections import ConnectorType, Field
from ..registry import ToolError
from .http import I, S, pick, request, tool

T = "alation"


def _c(ctx, a):
    c = ctx.connection(T, a.get("connection"))
    url, tok = (c.settings.get("url") or "").rstrip("/"), c.secret("api_token")
    if not url or not tok:
        raise ToolError("Alation connection needs a URL and an API access token")
    return url, {"TOKEN": tok, "Accept": "application/json"}


def _limit(a, d=50):
    return min(int(a.get("limit", d)), 200)


async def tables(ctx, a):
    url, h = _c(ctx, a)
    p = {"limit": _limit(a)}
    if a.get("name"):
        p["name__icontains"] = a["name"]
    if a.get("schema_id"):
        p["schema_id"] = a["schema_id"]
    d = await request(ctx, "GET", f"{url}/integration/v2/table/", headers=h, params=p)
    return [pick(t, "id", "name", "title", "description", "schema_id", "ds_id") for t in d]


async def schemas(ctx, a):
    url, h = _c(ctx, a)
    d = await request(ctx, "GET", f"{url}/integration/v2/schema/", headers=h, params={"limit": _limit(a)})
    return [pick(s, "id", "name", "db_comment", "ds_id") for s in d]


async def columns(ctx, a):
    url, h = _c(ctx, a)
    d = await request(ctx, "GET", f"{url}/integration/v2/column/", headers=h,
                      params={"table_id": a["table_id"], "limit": _limit(a, 200)})
    return [pick(c, "id", "name", "column_type", "description", "title") for c in d]


async def datasources(ctx, a):
    url, h = _c(ctx, a)
    d = await request(ctx, "GET", f"{url}/integration/v1/datasource/", headers=h, params={"limit": _limit(a)})
    return [pick(x, "id", "title", "dbtype", "description") for x in d]  # connection details are not returned


CONNECTOR = ConnectorType(
    T, "Alation",
    [Field("url", "Alation URL", required=True, placeholder="https://yourco.alationcloud.com"),
     Field("api_token", "API access token", secret=True, required=True, help="Create under Account Settings → API Access Tokens")],
    help="Read-only catalog: data sources, schemas, tables and columns.",
    tools=[
        tool(T, "alation_list_datasources", "List catalog data sources", {"limit": I("Max results")}, [], datasources),
        tool(T, "alation_list_schemas", "List schemas", {"limit": I("Max results")}, [], schemas),
        tool(T, "alation_list_tables", "Search tables by name", {**S(name="Name contains"), "schema_id": I("Schema id"), "limit": I("Max results")}, [], tables),
        tool(T, "alation_list_columns", "List a table's columns", {"table_id": I("Table id"), "limit": I("Max results")}, ["table_id"], columns),
    ])
