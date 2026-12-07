from __future__ import annotations

import re

from ..connections import ConnectorType, Field
from ..registry import ToolError
from .http import I, S, pick, request, tool

T = "grafana"
_UID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _c(ctx, a):
    c = ctx.connection(T, a.get("connection"))
    url, tok = (c.settings.get("url") or "").rstrip("/"), c.secret("token")
    if not url or not tok:
        raise ToolError("Grafana connection needs a URL and a service-account token (Viewer role)")
    return url, {"Authorization": f"Bearer {tok}"}


async def search(ctx, a):
    url, h = _c(ctx, a)
    p = {"limit": min(int(a.get("limit", 50)), 200), "type": a.get("type", "dash-db")}
    if a.get("query"):
        p["query"] = a["query"]
    d = await request(ctx, "GET", f"{url}/api/search", headers=h, params=p)
    return [pick(x, "uid", "title", "type", "folderTitle", "tags", "url") for x in d]


async def dashboard(ctx, a):
    if not _UID.match(a["uid"]):
        raise ToolError("bad dashboard uid")
    url, h = _c(ctx, a)
    d = (await request(ctx, "GET", f"{url}/api/dashboards/uid/{a['uid']}", headers=h)).get("dashboard", {})
    return {**pick(d, "uid", "title", "tags", "description"),
            "panels": [pick(p, "id", "title", "type") | {"targets": [t.get("expr") or t.get("rawSql") or t.get("query") for t in p.get("targets", [])]}
                       for p in d.get("panels", [])]}


async def datasources(ctx, a):
    url, h = _c(ctx, a)
    d = await request(ctx, "GET", f"{url}/api/datasources", headers=h)
    return [pick(x, "uid", "name", "type", "isDefault") for x in d]  # URLs and credentials are not returned


async def alerts(ctx, a):
    url, h = _c(ctx, a)
    d = await request(ctx, "GET", f"{url}/api/prometheus/grafana/api/v1/rules", headers=h)
    return [{"group": g["name"], "rules": [{"name": r["name"], "state": r.get("state"), "health": r.get("health")} for r in g["rules"]]}
            for grp in d.get("data", {}).get("groups", [])[:50] for g in [grp]]


CONNECTOR = ConnectorType(
    T, "Grafana",
    [Field("url", "Grafana URL", required=True, placeholder="https://grafana.example.com"),
     Field("token", "Service-account token (Viewer)", secret=True, required=True)],
    help="Read-only: dashboards, panels, data sources and alert rule states.",
    tools=[
        tool(T, "grafana_search", "Search dashboards", {**S(query="Text to search", type="dash-db or dash-folder"), "limit": I("Max results")}, [], search),
        tool(T, "grafana_get_dashboard", "Get a dashboard's panels and queries", S(uid="Dashboard uid"), ["uid"], dashboard),
        tool(T, "grafana_list_datasources", "List data sources (no credentials)", {}, [], datasources),
        tool(T, "grafana_list_alert_rules", "List alert rules and their state", {}, [], alerts),
    ])
