from __future__ import annotations

import asyncio
import json
import re

from ..connections import ConnectorType, Field
from ..registry import ToolError
from ..sql_guard import SqlGuardError, check_mongo_read_only
from .http import I, S, tool

T = "mongodb"
_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,120}$")


def _client(ctx, a):
    try:
        import pymongo
    except ImportError:
        raise ToolError("MongoDB support needs the driver: pip install pymongo")
    c = ctx.connection(T, a.get("connection"))
    uri = c.secret("uri")
    if not uri:
        raise ToolError("MongoDB connection needs a connection string")
    # readPreference=secondaryPreferred keeps load off the primary; the app user should be read-only anyway
    return pymongo.MongoClient(uri, serverSelectionTimeoutMS=10_000, appname="nexus-readonly"), c.settings.get("database", "")


def _names(a, db_default):
    db = a.get("database") or db_default
    if not db or not _NAME.match(db):
        raise ToolError("provide a database name")
    col = a.get("collection", "")
    if col and not _NAME.match(col):
        raise ToolError("bad collection name")
    return db, col


def _json(s, default):
    if not s:
        return default
    try:
        v = json.loads(s)
        check_mongo_read_only(v)
        return v
    except SqlGuardError as e:
        raise ToolError(f"query rejected: {e}") from e
    except ValueError:
        raise ToolError("filter / pipeline must be valid JSON")


def _clean(docs):
    from bson import json_util
    return json.loads(json_util.dumps(docs))


async def list_dbs(ctx, a):
    def work():
        cl, _ = _client(ctx, a)
        try:
            return [d for d in cl.list_database_names() if d not in ("admin", "local", "config")]
        finally:
            cl.close()
    return await asyncio.to_thread(work)


async def list_cols(ctx, a):
    def work():
        cl, dd = _client(ctx, a)
        try:
            return cl[_names(a, dd)[0]].list_collection_names()
        finally:
            cl.close()
    return await asyncio.to_thread(work)


async def find(ctx, a):
    flt = _json(a.get("filter"), {})
    lim = min(int(a.get("limit", 20)), 200)

    def work():
        cl, dd = _client(ctx, a)
        try:
            db, col = _names(a, dd)
            return _clean(list(cl[db][col].find(flt, max_time_ms=20_000).limit(lim)))
        finally:
            cl.close()
    return await asyncio.to_thread(work)


async def aggregate(ctx, a):
    pipe = _json(a["pipeline"], [])
    if not isinstance(pipe, list):
        raise ToolError("pipeline must be a JSON array")
    pipe = pipe[:20] + [{"$limit": 200}]

    def work():
        cl, dd = _client(ctx, a)
        try:
            db, col = _names(a, dd)
            return _clean(list(cl[db][col].aggregate(pipe, maxTimeMS=20_000)))
        finally:
            cl.close()
    return await asyncio.to_thread(work)


DB = S(database="Database (optional if a default is set)")
CONNECTOR = ConnectorType(
    T, "MongoDB / Atlas",
    [Field("uri", "Connection string", secret=True, required=True, help="mongodb+srv://… Use a read-only database user."),
     Field("database", "Default database")],
    help="Read-only find and aggregate. $out, $merge, $where and $function are refused. Use a read-only database user.",
    tools=[
        tool(T, "mongo_list_databases", "List databases", {}, [], list_dbs),
        tool(T, "mongo_list_collections", "List collections", DB, [], list_cols),
        tool(T, "mongo_find", "Find documents (JSON filter, max 200)", {**DB, **S(collection="Collection", filter="JSON filter, e.g. {\"status\":\"open\"}"),
                                                                         "limit": I("Max documents")}, ["collection"], find),
        tool(T, "mongo_aggregate", "Run a read-only aggregation pipeline (JSON array)", {**DB, **S(collection="Collection", pipeline="JSON array of stages")},
             ["collection", "pipeline"], aggregate),
    ])
