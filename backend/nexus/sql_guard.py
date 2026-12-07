"""SELECT-only SQL guard."""
from __future__ import annotations

import re

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|merge|truncate|grant|revoke|call|exec|execute|copy|"
    r"replace|upsert|vacuum|attach|detach|pragma|set|use|into|load|unload|optimize|msck)\b", re.I)
_ALLOWED_START = re.compile(r"^\s*\(*\s*(select|with|show|describe|desc|explain)\b", re.I)


class SqlGuardError(ValueError):
    pass


def _strip(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"'(?:[^']|'')*'", "''", sql)
    sql = re.sub(r'"(?:[^"]|"")*"', '""', sql)
    sql = re.sub(r"`[^`]*`", "``", sql)
    return sql


def check_select_only(sql: str) -> str:
    if not sql or not sql.strip():
        raise SqlGuardError("empty query")
    clean = _strip(sql).strip().rstrip(";").strip()
    if ";" in clean:
        raise SqlGuardError("only one statement is allowed")
    if not _ALLOWED_START.match(clean):
        raise SqlGuardError("only SELECT / WITH / SHOW / DESCRIBE / EXPLAIN queries are allowed")
    m = _FORBIDDEN.search(clean)
    if m:
        raise SqlGuardError(f"'{m.group(1).upper()}' is not allowed: queries must be read-only")
    return sql.strip().rstrip(";")


# ---- Cypher (Neo4j) ----------------------------------------------------
_CYPHER_FORBIDDEN = re.compile(
    r"\b(create|merge|delete|detach|set|remove|drop|load\s+csv|foreach|call\s*\{|grant|deny|revoke|alter|"
    r"apoc\.(?:create|merge|refactor|periodic|cypher|trigger|load|export|import))\b", re.I)
_CYPHER_START = re.compile(r"^\s*(match|optional\s+match|with|return|unwind|show|call\s+db\.(labels|relationshipTypes|"
                           r"propertyKeys|schema\.\w+)|explain)\b", re.I)


def check_cypher_read_only(q: str) -> str:
    clean = _strip(q or "").strip().rstrip(";").strip()
    if not clean:
        raise SqlGuardError("empty query")
    if ";" in clean:
        raise SqlGuardError("only one statement is allowed")
    if not _CYPHER_START.match(clean):
        raise SqlGuardError("only MATCH / RETURN / WITH / UNWIND / SHOW and read-only db.* procedures are allowed")
    m = _CYPHER_FORBIDDEN.search(clean)
    if m:
        raise SqlGuardError(f"'{m.group(1).upper()}' is not allowed: queries must be read-only")
    return q.strip().rstrip(";")


# ---- MongoDB -----------------------------------------------------------
_MONGO_FORBIDDEN = {"$out", "$merge", "$where", "$function", "$accumulator", "$unionWith", "$currentOp",
                    "$listSessions", "$collStats", "$planCacheStats"}


def check_mongo_read_only(obj) -> None:
    """Reject write stages and server-side JavaScript anywhere in a filter or pipeline."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in _MONGO_FORBIDDEN:
                raise SqlGuardError(f"'{k}' is not allowed in read-only queries")
            check_mongo_read_only(v)
    elif isinstance(obj, list):
        for v in obj:
            check_mongo_read_only(v)
