from __future__ import annotations

import asyncio
import re

from ..connections import ConnectorType, Field
from ..registry import ToolError
from ..sql_guard import SqlGuardError, check_select_only
from .http import I, S, tool

T = "teradata"
_ID = re.compile(r"^[A-Za-z0-9_$#]{1,128}$")


def _query(ctx, a, sql: str, params=None):
    try:
        import teradatasql
    except ImportError:
        raise ToolError("Teradata support needs the driver: pip install teradatasql")
    c = ctx.connection(T, a.get("connection"))
    s = c.settings
    if not s.get("host") or not s.get("username") or not c.secret("password"):
        raise ToolError("Teradata connection needs host, username and password")
    kw = {"host": s["host"], "user": s["username"], "password": c.secret("password"), "tmode": "ANSI"}
    if s.get("logmech"):
        kw["logmech"] = s["logmech"]
    with teradatasql.connect(**kw) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params) if params else cur.execute(sql)
            rows = cur.fetchmany(200)
            return {"columns": [d[0] for d in cur.description or []], "rows": [list(r) for r in rows]}


def _ident(v: str) -> str:
    if not _ID.match(v or ""):
        raise ToolError("bad identifier")
    return v


async def run_sql(ctx, a):
    try:
        sql = check_select_only(a["statement"])
    except SqlGuardError as e:
        raise ToolError(f"SQL rejected: {e}") from e
    return await asyncio.to_thread(_query, ctx, a, sql)


async def databases(ctx, a):
    return await asyncio.to_thread(_query, ctx, a, "SELECT TOP 200 DatabaseName, DBKind FROM DBC.DatabasesV ORDER BY 1")


async def tables(ctx, a):
    return await asyncio.to_thread(_query, ctx, a, "SELECT TOP 200 TableName, TableKind FROM DBC.TablesV WHERE DatabaseName = ? ORDER BY 1",
                                   [_ident(a["database"])])


async def columns(ctx, a):
    return await asyncio.to_thread(_query, ctx, a,
        "SELECT ColumnName, ColumnType, Nullable FROM DBC.ColumnsV WHERE DatabaseName = ? AND TableName = ? ORDER BY ColumnId",
        [_ident(a["database"]), _ident(a["table"])])


CONNECTOR = ConnectorType(
    T, "Teradata",
    [Field("host", "Host", required=True), Field("username", "Username", required=True),
     Field("password", "Password", secret=True, required=True), Field("logmech", "Logon mechanism", placeholder="TD2 (default), LDAP…")],
    help="Read-only: SELECT-only SQL (max 200 rows) plus catalog browsing. Use a read-only database user.",
    tools=[
        tool(T, "td_list_databases", "List databases", {}, [], databases),
        tool(T, "td_list_tables", "List tables in a database", S(database="Database name"), ["database"], tables),
        tool(T, "td_describe_table", "List a table's columns", S(database="Database", table="Table"), ["database", "table"], columns),
        tool(T, "td_query", "Run a read-only SELECT (max 200 rows)", S(statement="SELECT query"), ["statement"], run_sql),
    ])
