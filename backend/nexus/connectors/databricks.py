from __future__ import annotations

from ..connections import ConnectorType, Field
from ..registry import ToolContext, ToolError, ToolSpec
from ..sql_guard import SqlGuardError, check_select_only
from .http import pick, request

T = "databricks"


def _conn(ctx: ToolContext, a: dict):
    c = ctx.connection(T, a.get("connection"))
    host, tok = (c.settings.get("host") or "").rstrip("/"), c.secret("token")
    if not host or not tok:
        raise ToolError("Databricks connection needs a workspace URL and a token")
    return host, {"Authorization": f"Bearer {tok}"}


async def list_clusters(ctx, a):
    host, h = _conn(ctx, a)
    d = await request(ctx, "GET", f"{host}/api/2.0/clusters/list", headers=h)
    return [pick(c, "cluster_id", "cluster_name", "state", "spark_version", "node_type_id") for c in d.get("clusters", [])]


async def list_jobs(ctx, a):
    host, h = _conn(ctx, a)
    d = await request(ctx, "GET", f"{host}/api/2.1/jobs/list", headers=h, params={"limit": 50})
    return [{"job_id": j["job_id"], "name": j.get("settings", {}).get("name")} for j in d.get("jobs", [])]


async def list_warehouses(ctx, a):
    host, h = _conn(ctx, a)
    d = await request(ctx, "GET", f"{host}/api/2.0/sql/warehouses", headers=h)
    return [pick(w, "id", "name", "state", "cluster_size") for w in d.get("warehouses", [])]


async def run_sql(ctx, a):
    try:
        stmt = check_select_only(a["statement"])
    except SqlGuardError as e:
        raise ToolError(f"SQL rejected: {e}") from e
    host, h = _conn(ctx, a)
    body = {"statement": stmt, "warehouse_id": a["warehouse_id"], "wait_timeout": "30s",
            "on_wait_timeout": "CANCEL", "row_limit": 200}
    for k in ("catalog", "schema"):
        if a.get(k):
            body[k] = a[k]
    d = await request(ctx, "POST", f"{host}/api/2.0/sql/statements", headers=h, json_body=body)
    st = d.get("status", {})
    if st.get("state") != "SUCCEEDED":
        raise ToolError(f"query {st.get('state')}: {(st.get('error') or {}).get('message', '')}")
    cols = [c["name"] for c in d.get("manifest", {}).get("schema", {}).get("columns", [])]
    return {"columns": cols, "rows": d.get("result", {}).get("data_array", []), "truncated": d.get("manifest", {}).get("truncated", False)}


def _s(**kw):
    return {k: {"type": "string", "description": v} for k, v in kw.items()}


CONNECTOR = ConnectorType(
    T, "Databricks",
    [Field("host", "Workspace URL", required=True, placeholder="https://adb-123.azuredatabricks.net"),
     Field("token", "Personal access token", secret=True, required=True)],
    help="Read-only: clusters, jobs, SQL warehouses and SELECT-only SQL.",
    tools=[
        ToolSpec("dbx_list_clusters", "List Databricks clusters", {"properties": {}}, "read", list_clusters, T, T),
        ToolSpec("dbx_list_jobs", "List Databricks jobs", {"properties": {}}, "read", list_jobs, T, T),
        ToolSpec("dbx_list_warehouses", "List SQL warehouses", {"properties": {}}, "read", list_warehouses, T, T),
        ToolSpec("dbx_run_sql", "Run a read-only (SELECT) SQL query on a SQL warehouse", {
            "properties": _s(warehouse_id="SQL warehouse id", statement="SELECT query", catalog="Catalog", schema="Schema"),
            "required": ["warehouse_id", "statement"]}, "read", run_sql, T, T),
    ])
