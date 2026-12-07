from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from ..connections import ConnectorType, Field
from ..registry import ToolError
from .azure_cli import bearer, graph
from .http import I, S, request, tool

T = "azure_storage"
_ACCT = re.compile(r"^[a-z0-9]{3,24}$")
_CONT = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,61})[a-z0-9]$")
RES = "https://storage.azure.com/"


def _acct(ctx, a) -> str:
    name = (a.get("account_name") or ctx.connection(T, a.get("connection")).settings.get("default_account") or "").strip()
    if not _ACCT.match(name):
        raise ToolError("account_name must be a storage account name (3-24 lowercase letters/digits)")
    return name


async def _blob(ctx, a, path: str, params: dict, text=True):
    h = {**await bearer(ctx, RES), "x-ms-version": "2023-11-03"}
    return await request(ctx, "GET", f"https://{_acct(ctx, a)}.blob.core.windows.net/{path}", headers=h,
                         params=params, expect_json=False)


async def accounts(ctx, a):
    return await graph(ctx, "Resources | where type =~ 'microsoft.storage/storageaccounts' "
                            "| project name, resourceGroup, location, subscriptionId, kind=kind, sku=sku.name | limit 200")


async def containers(ctx, a):
    xml = await _blob(ctx, a, "", {"comp": "list", "maxresults": 200})
    return [c.findtext("Name") for c in ET.fromstring(xml.lstrip("﻿")).iter("Container")]


async def blobs(ctx, a):
    if not _CONT.match(a["container"]):
        raise ToolError("bad container name")
    p = {"restype": "container", "comp": "list", "maxresults": min(int(a.get("limit", 100)), 500)}
    if a.get("prefix"):
        p["prefix"] = a["prefix"]
    root = ET.fromstring((await _blob(ctx, a, a["container"], p)).lstrip("﻿"))
    return [{"name": b.findtext("Name"), "size": b.findtext("Properties/Content-Length"),
             "modified": b.findtext("Properties/Last-Modified")} for b in root.iter("Blob")]


async def read_blob(ctx, a):
    if not _CONT.match(a["container"]):
        raise ToolError("bad container name")
    text = await _blob(ctx, a, f"{a['container']}/{a['blob'].lstrip('/')}", {})
    return text[:100_000]


ACC = S(account_name="Storage account name (optional if a default is set)")
CONNECTOR = ConnectorType(
    T, "Azure Storage / ADLS",
    [Field("default_account", "Default storage account (optional)")],
    help="Uses your Azure CLI login. Needs a data role such as Storage Blob Data Reader, and a network path to the account (VPN/private endpoint if its firewall denies public access).",
    tools=[
        tool(T, "azstor_list_accounts", "Find storage accounts across your subscriptions", {}, [], accounts),
        tool(T, "azstor_list_containers", "List containers in a storage account", ACC, [], containers),
        tool(T, "azstor_list_blobs", "List blobs / files in a container", {**ACC, **S(container="Container", prefix="Name prefix"),
                                                                           "limit": I("Max results")}, ["container"], blobs),
        tool(T, "azstor_read_blob", "Read a text blob (first 100 KB)", {**ACC, **S(container="Container", blob="Blob path")},
             ["container", "blob"], read_blob),
    ])
