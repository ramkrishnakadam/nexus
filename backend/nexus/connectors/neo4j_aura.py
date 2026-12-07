from __future__ import annotations

from ..connections import ConnectorType, Field
from ..registry import ToolError
from ..sql_guard import SqlGuardError, check_cypher_read_only
from .http import S, request, tool

T = "neo4j"


def _c(ctx, a):
    c = ctx.connection(T, a.get("connection"))
    uri = (c.settings.get("uri") or "").strip()
    host = uri.split("://", 1)[-1].split("/")[0].split(":")[0]
    if not host or not (host.endswith(".databases.neo4j.io")
                        or host in ("localhost", "127.0.0.1")):
        raise ToolError("URI must be your Aura host (xxxx.databases.neo4j.io)")
    scheme = "http" if host in ("localhost", "127.0.0.1") else "https"
    db = c.settings.get("database") or "neo4j"
    return f"{scheme}://{host}{':7474' if scheme == 'http' else ''}/db/{db}/query/v2", (c.settings.get("username") or "neo4j", c.secret("password") or "")


async def _run(ctx, a, cypher: str, params: dict | None = None):
    url, auth = _c(ctx, a)
    d = await request(ctx, "POST", url, auth=auth, json_body={"statement": cypher, "parameters": params or {}})
    data = d.get("data", {})
    fields = data.get("fields", [])
    return {"columns": fields, "rows": data.get("values", [])[:200]}


async def query(ctx, a):
    try:
        cy = check_cypher_read_only(a["cypher"])
    except SqlGuardError as e:
        raise ToolError(f"Cypher rejected: {e}") from e
    return await _run(ctx, a, cy)


async def schema(ctx, a):
    labels = await _run(ctx, a, "CALL db.labels()")
    rels = await _run(ctx, a, "CALL db.relationshipTypes()")
    return {"labels": [r[0] for r in labels["rows"]], "relationship_types": [r[0] for r in rels["rows"]]}


CONNECTOR = ConnectorType(
    T, "Neo4j Aura",
    [Field("uri", "Aura URI", required=True, placeholder="neo4j+s://xxxx.databases.neo4j.io"),
     Field("username", "Username", required=True, placeholder="neo4j"),
     Field("password", "Password", secret=True, required=True),
     Field("database", "Database", placeholder="neo4j")],
    help="Read-only Cypher through Aura's Query API (MATCH / RETURN / WITH / UNWIND only).",
    tools=[
        tool(T, "neo4j_get_schema", "List node labels and relationship types", {}, [], schema),
        tool(T, "neo4j_query", "Run a read-only Cypher query (max 200 rows)", S(cypher="Cypher query"), ["cypher"], query),
    ])
