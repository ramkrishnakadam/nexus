"""Lakebase (Databricks Postgres). Read-only is enforced three ways: SELECT-only guard,
a read-only transaction, and a statement timeout."""
from __future__ import annotations

import asyncio

from ..connections import ConnectorType, Field
from ..registry import ToolError
from ..sql_guard import SqlGuardError, check_select_only
from .http import S, tool

T = "lakebase"


def _connect(ctx, a):
    try:
        import psycopg
    except ImportError:
        raise ToolError("Lakebase support needs the driver: pip install 'psycopg[binary]'")
    c = ctx.connection(T, a.get("connection"))
    s = c.settings
    if not s.get("host") or not s.get("user") or not c.secret("password"):
        raise ToolError("Lakebase connection needs host, user and password")
    return psycopg.connect(host=s["host"], port=int(s.get("port") or 5432), dbname=s.get("database") or "databricks_postgres",
                           user=s["user"], password=c.secret("password"), sslmode="require", connect_timeout=10,
                           options="-c default_transaction_read_only=on -c statement_timeout=30000", autocommit=False)


def _query(ctx, a, sql: str, params=None):
    with _connect(ctx, a) as conn:
        conn.read_only = True
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchmany(200)
            return {"columns": [d.name for d in cur.description or []], "rows": [list(r) for r in rows]}


async def run_sql(ctx, a):
    try:
        sql = check_select_only(a["statement"])
    except SqlGuardError as e:
        raise ToolError(f"SQL rejected: {e}") from e
    return await asyncio.to_thread(_query, ctx, a, sql)


async def tables(ctx, a):
    return await asyncio.to_thread(_query, ctx, a,
        "SELECT table_schema, table_name, table_type FROM information_schema.tables "
        "WHERE table_schema NOT IN ('pg_catalog','information_schema') ORDER BY 1,2 LIMIT 500")


async def columns(ctx, a):
    return await asyncio.to_thread(_query, ctx, a,
        "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position", (a.get("schema", "public"), a["table"]))


CONNECTOR = ConnectorType(
    T, "Lakebase (Postgres)",
    [Field("host", "Host", required=True), Field("port", "Port", placeholder="5432"),
     Field("database", "Database", placeholder="databricks_postgres"),
     Field("user", "User", required=True), Field("password", "Password / OAuth token", secret=True, required=True)],
    help="Read-only Postgres: SELECT-only guard, read-only transactions, 30 s statement timeout.",
    tools=[
        tool(T, "lakebase_list_tables", "List tables", {}, [], tables),
        tool(T, "lakebase_describe_table", "List a table's columns", S(schema="Schema (default public)", table="Table"), ["table"], columns),
        tool(T, "lakebase_query", "Run a read-only SELECT (max 200 rows)", S(statement="SELECT query"), ["statement"], run_sql),
    ])
