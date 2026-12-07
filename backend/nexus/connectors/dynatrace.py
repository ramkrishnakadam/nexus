from __future__ import annotations

from ..connections import ConnectorType, Field
from ..registry import ToolContext, ToolError, ToolSpec
from .http import pick, request

T = "dynatrace"


def _conn(ctx: ToolContext, a: dict):
    c = ctx.connection(T, a.get("connection"))
    env, tok = (c.settings.get("env_url") or "").rstrip("/"), c.secret("api_token")
    if not env or not tok:
        raise ToolError("Dynatrace connection needs an environment URL and an API token")
    return env, {"Authorization": f"Api-Token {tok}"}


async def list_problems(ctx, a):
    env, h = _conn(ctx, a)
    d = await request(ctx, "GET", f"{env}/api/v2/problems", headers=h,
                      params={"problemSelector": f"status(\"{a.get('status', 'open')}\")", "from": a.get("from", "now-24h"), "pageSize": 30})
    return [pick(p, "problemId", "displayId", "title", "severityLevel", "impactLevel", "status", "startTime") for p in d.get("problems", [])]


async def query_metric(ctx, a):
    env, h = _conn(ctx, a)
    d = await request(ctx, "GET", f"{env}/api/v2/metrics/query", headers=h,
                      params={"metricSelector": a["metric_selector"], "from": a.get("from", "now-2h")})
    return d.get("result", d)


CONNECTOR = ConnectorType(
    T, "Dynatrace",
    [Field("env_url", "Environment URL", required=True, placeholder="https://abc12345.live.dynatrace.com"),
     Field("api_token", "API token (problems.read, metrics.read)", secret=True, required=True)],
    help="Read-only: problems and metrics.",
    tools=[
        ToolSpec("dt_list_problems", "List Dynatrace problems", {"properties": {
            "status": {"type": "string", "enum": ["open", "closed"]}, "from": {"type": "string", "description": "e.g. now-24h"}}},
                 "read", list_problems, T, T),
        ToolSpec("dt_query_metric", "Query a Dynatrace metric", {"properties": {
            "metric_selector": {"type": "string", "description": "Metric selector"}, "from": {"type": "string"}},
            "required": ["metric_selector"]}, "read", query_metric, T, T),
    ])
