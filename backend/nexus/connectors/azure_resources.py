from __future__ import annotations

from ..connections import ConnectorType, Field
from .azure_cli import ARM, bearer, graph, q, valid_guid
from .http import I, S, pick, request, tool

T = "azure_resources"


async def subs(ctx, a):
    d = await request(ctx, "GET", f"{ARM}/subscriptions?api-version=2022-12-01", headers=await bearer(ctx))
    return [pick(s, "subscriptionId", "displayName", "state") for s in d.get("value", [])]


async def search(ctx, a):
    where = []
    for arg, col in (("name", "name"), ("resource_group", "resourceGroup"), ("location", "location"), ("type", "type")):
        if a.get(arg):
            op = "contains" if arg == "name" else "=~"
            where.append(f"{col} {op} '{q(a[arg])}'")
    query = "Resources" + "".join(f" | where {w}" for w in where) + \
        f" | project name, type, resourceGroup, location, subscriptionId | limit {min(int(a.get('limit', 50)), 200)}"
    return await graph(ctx, query)


async def count_by_type(ctx, a):
    return await graph(ctx, "Resources | summarize count=count() by type | order by count desc | limit 100")


async def resource_groups(ctx, a):
    sid = a.get("subscription_id") or ctx.connection("azure_resources", a.get("connection")).settings.get("default_subscription")
    if sid:
        valid_guid(sid)
        return await graph(ctx, f"ResourceContainers | where type =~ 'microsoft.resources/subscriptions/resourcegroups' "
                                f"| where subscriptionId == '{sid}' | project name, location, subscriptionId | limit 200")
    return await graph(ctx, "ResourceContainers | where type =~ 'microsoft.resources/subscriptions/resourcegroups' "
                            "| project name, location, subscriptionId | limit 200")


async def key_vaults(ctx, a):  # names only; secret values are never read
    return await graph(ctx, "Resources | where type =~ 'microsoft.keyvault/vaults' "
                            "| project name, resourceGroup, location, subscriptionId | limit 200")


CONNECTOR = ConnectorType(
    T, "Azure Resources",
    [Field("default_subscription", "Default subscription ID (optional)")],
    help="Uses your Azure CLI login (`az login`); nothing to paste. Searches resources across every subscription you can access. Secret values are never read.",
    tools=[
        tool(T, "azres_list_subscriptions", "List Azure subscriptions you can access", {}, [], subs),
        tool(T, "azres_search_resources", "Search resources across subscriptions by name, type, resource group or region",
             {**S(name="Name contains", type="Resource type, e.g. microsoft.storage/storageaccounts",
                  resource_group="Resource group", location="Region"), "limit": I("Max results (default 50)")}, [], search),
        tool(T, "azres_count_resources_by_type", "Count resources by type across all subscriptions", {}, [], count_by_type),
        tool(T, "azres_list_resource_groups", "List resource groups", S(subscription_id="Subscription GUID (optional)"), [], resource_groups),
        tool(T, "azres_list_key_vaults", "List Key Vault names (never secret values)", {}, [], key_vaults),
    ])
