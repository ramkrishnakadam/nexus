from __future__ import annotations

import re

from ..connections import ConnectorType, Field
from ..registry import ToolError
from .azure_cli import ARM, bearer, graph, q
from .http import S, pick, request, tool

T = "azure_eventhubs"
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,255}$")
API = "2024-01-01"


async def _ns(ctx, a) -> dict:
    name = a.get("namespace") or ctx.connection(T, a.get("connection")).settings.get("default_namespace")
    if not name or not _NAME.match(name):
        raise ToolError("provide a valid namespace name")
    rows = await graph(ctx, f"Resources | where type =~ 'microsoft.eventhub/namespaces' and name =~ '{q(name)}' "
                            f"| project name, resourceGroup, subscriptionId")
    if not rows:
        raise ToolError(f"namespace '{name}' not found in your subscriptions")
    return rows[0]


def _url(ns: dict, tail: str = "") -> str:
    return (f"{ARM}/subscriptions/{ns['subscriptionId']}/resourceGroups/{ns['resourceGroup']}/providers/"
            f"Microsoft.EventHub/namespaces/{ns['name']}{tail}")


async def namespaces(ctx, a):
    return await graph(ctx, "Resources | where type =~ 'microsoft.eventhub/namespaces' "
                            "| project name, resourceGroup, location, subscriptionId, sku=sku.name | limit 200")


async def hubs(ctx, a):
    ns = await _ns(ctx, a)
    d = await request(ctx, "GET", _url(ns, "/eventhubs"), headers=await bearer(ctx), params={"api-version": API})
    return [{"name": h["name"], **pick(h["properties"], "partitionCount", "status", "createdAt")} for h in d.get("value", [])]


async def hub(ctx, a):
    if not _NAME.match(a["eventhub"]):
        raise ToolError("bad event hub name")
    ns = await _ns(ctx, a)
    d = await request(ctx, "GET", _url(ns, f"/eventhubs/{a['eventhub']}"), headers=await bearer(ctx), params={"api-version": API})
    p = d.get("properties", {})
    groups = await request(ctx, "GET", _url(ns, f"/eventhubs/{a['eventhub']}/consumergroups"), headers=await bearer(ctx),
                           params={"api-version": API})
    return {"name": d.get("name"), **pick(p, "partitionCount", "partitionIds", "messageRetentionInDays", "status", "createdAt"),
            "consumer_groups": [g["name"] for g in groups.get("value", [])]}


CONNECTOR = ConnectorType(
    T, "Azure Event Hubs",
    [Field("default_namespace", "Default namespace (optional)")],
    help="Uses your Azure CLI login. Lists namespaces, event hubs, partitions and consumer groups. Connection strings are never read.",
    tools=[
        tool(T, "ehub_list_namespaces", "List Event Hubs namespaces across your subscriptions", {}, [], namespaces),
        tool(T, "ehub_list_eventhubs", "List event hubs in a namespace", S(namespace="Namespace name"), [], hubs),
        tool(T, "ehub_get_eventhub", "Get an event hub's partitions, retention and consumer groups",
             S(namespace="Namespace name", eventhub="Event hub name"), ["eventhub"], hub),
    ])
