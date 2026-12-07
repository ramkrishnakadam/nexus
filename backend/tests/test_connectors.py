import json

import httpx
import pytest

from nexus.registry import ToolContext
from nexus.sql_guard import SqlGuardError, check_cypher_read_only, check_mongo_read_only


def mk(svc, ctype, settings=None, secrets=None, name=None):
    c = svc.connections.add(ctype, name or ctype)
    if settings:
        svc.connections.update(c["id"], settings=settings)
    for k, v in (secrets or {}).items():
        svc.connections.set_secret(c["id"], k, v)
    return c


async def run(svc, tool, args=None):
    ctx = ToolContext(services=svc, conv_id="t1", tags=["chat"])
    return await svc.executor.run(ctx, tool, args or {})


def transport(svc, routes):
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        for (method, frag), resp in routes.items():
            if req.method == method and frag in str(req.url):
                return httpx.Response(200, content=resp if isinstance(resp, (bytes, str)) else json.dumps(resp))
        return httpx.Response(404, text="no route")

    svc.http_transport = httpx.MockTransport(handler)
    svc.az_token = "az-token-abcdefghijklmnopqrstuvwxyz"
    return seen


def test_all_connection_types_available(svc):
    assert {"azure_storage", "azure_eventhubs", "azure_resources", "lakebase", "alation", "grafana", "mongodb",
            "neo4j", "powerbi", "teradata"} <= set(svc.connector_types)
    for ct in svc.connector_types.values():
        for t in ct.tools:
            assert t.risk == "read" or t.name.startswith("ado_"), t.name


def test_azure_connections_need_no_secrets_and_others_need_setup(svc):
    for t in ("azure_storage", "azure_eventhubs", "azure_resources", "powerbi"):
        assert mk(svc, t)["status"] == "connected"
    for t in ("grafana", "alation", "mongodb", "neo4j", "teradata", "lakebase"):
        assert mk(svc, t)["status"] == "needs_setup"
    assert not any(t.name.startswith("grafana") for t in svc.registry.visible(svc.connections.connected_types()))


async def test_azure_resources_search_escapes_and_uses_token(svc):
    mk(svc, "azure_resources")
    seen = transport(svc, {("POST", "ResourceGraph"): {"data": [{"name": "vm1"}]}})
    r = await run(svc, "azres_search_resources", {"name": "x' | project secret", "limit": 5})
    assert r.ok and "vm1" in r.output
    body = json.loads(seen[0].content)
    assert "\\'" in body["query"] and seen[0].headers["authorization"].startswith("Bearer az-token")


async def test_azure_storage_lists_blobs_and_blocks_ssrf(svc):
    mk(svc, "azure_storage")
    xml = '<?xml version="1.0"?><EnumerationResults><Blobs><Blob><Name>a.csv</Name><Properties><Content-Length>5</Content-Length></Properties></Blob></Blobs></EnumerationResults>'
    seen = transport(svc, {("GET", "blob.core.windows.net/data"): xml})
    r = await run(svc, "azstor_list_blobs", {"account_name": "mystore1", "container": "data"})
    assert r.ok and "a.csv" in r.output
    assert seen[0].url.host == "mystore1.blob.core.windows.net"
    bad = await run(svc, "azstor_list_blobs", {"account_name": "evil.com/x", "container": "data"})
    assert not bad.ok


async def test_eventhubs_resolves_namespace_then_lists(svc):
    mk(svc, "azure_eventhubs")
    seen = transport(svc, {
        ("POST", "ResourceGraph"): {"data": [{"name": "ns1", "resourceGroup": "rg", "subscriptionId": "0" * 8 + "-0000-0000-0000-" + "0" * 12}]},
        ("GET", "/eventhubs"): {"value": [{"name": "hub1", "properties": {"partitionCount": 4}}]}})
    r = await run(svc, "ehub_list_eventhubs", {"namespace": "ns1"})
    assert r.ok and "hub1" in r.output and "partitionCount" in r.output


async def test_grafana_never_leaks_token_and_validates_uid(svc):
    mk(svc, "grafana", {"url": "https://g.example.com"}, {"token": "glsa_supersecrettoken123456"})
    seen = transport(svc, {("GET", "/api/search"): [{"uid": "u1", "title": "CPU", "type": "dash-db"}]})
    r = await run(svc, "grafana_search", {"query": "cpu"})
    assert r.ok and "CPU" in r.output and "glsa_" not in r.output
    assert seen[0].headers["authorization"] == "Bearer glsa_supersecrettoken123456"
    assert not (await run(svc, "grafana_get_dashboard", {"uid": "../admin"})).ok


async def test_alation_and_powerbi(svc):
    mk(svc, "alation", {"url": "https://a.example.com"}, {"api_token": "alation-token-123456"})
    mk(svc, "powerbi")
    seen = transport(svc, {("GET", "/integration/v2/table/"): [{"id": 1, "name": "orders"}],
                           ("GET", "/groups"): {"value": [{"id": "g1", "name": "Sales"}]}})
    assert "orders" in (await run(svc, "alation_list_tables", {"name": "ord"})).output
    assert seen[0].headers["token"] == "alation-token-123456"
    assert "Sales" in (await run(svc, "pbi_list_workspaces")).output
    assert not (await run(svc, "pbi_list_datasets", {"workspace_id": "not-a-guid"})).ok


async def test_neo4j_query_api_and_cypher_guard(svc):
    mk(svc, "neo4j", {"uri": "neo4j+s://abc.databases.neo4j.io", "username": "neo4j"}, {"password": "pw-123456"})
    seen = transport(svc, {("POST", "/query/v2"): {"data": {"fields": ["n"], "values": [[1]]}}})
    assert (await run(svc, "neo4j_query", {"cypher": "MATCH (n) RETURN count(n) AS n"})).ok
    assert str(seen[0].url) == "https://abc.databases.neo4j.io/db/neo4j/query/v2"
    for bad in ("MATCH (n) DETACH DELETE n", "CREATE (n)", "MATCH (n) SET n.x=1", "LOAD CSV FROM 'x' AS r RETURN r",
                "CALL apoc.cypher.runWrite('x',{})", "MATCH (n) RETURN n; MATCH (m) DELETE m"):
        assert not (await run(svc, "neo4j_query", {"cypher": bad})).ok, bad
    assert len(seen) == 1  # rejected queries never left the machine


def test_cypher_and_mongo_guards():
    check_cypher_read_only("MATCH (a)-[r]->(b) WHERE a.start > 3 RETURN a LIMIT 5")
    with pytest.raises(SqlGuardError):
        check_cypher_read_only("MERGE (n:X)")
    check_mongo_read_only([{"$match": {"a": 1}}, {"$group": {"_id": "$a"}}])
    for bad in ([{"$out": "x"}], [{"$merge": {"into": "x"}}], {"$where": "1"}, [{"$match": {"$expr": {"$function": {}}}}]):
        with pytest.raises(SqlGuardError):
            check_mongo_read_only(bad)


async def test_database_connectors_reject_writes_before_connecting(svc):
    mk(svc, "mongodb", {"database": "d"}, {"uri": "mongodb://localhost:1"})
    mk(svc, "lakebase", {"host": "h", "user": "u"}, {"password": "p"})
    mk(svc, "teradata", {"host": "h", "username": "u"}, {"password": "p"})
    assert "rejected" in (await run(svc, "mongo_aggregate", {"collection": "c", "pipeline": '[{"$out":"x"}]'})).output
    assert "rejected" in (await run(svc, "mongo_find", {"collection": "c", "filter": '{"$where":"1"}'})).output
    for tool, key in (("lakebase_query", "statement"), ("td_query", "statement")):
        for bad in ("DROP TABLE t", "DELETE FROM t", "SELECT 1; DROP TABLE t", "SELECT * INTO x FROM t"):
            r = await run(svc, tool, {key: bad})
            assert not r.ok and "rejected" in r.output, (tool, bad)
    assert not (await run(svc, "td_list_tables", {"database": "x; DROP TABLE y"})).ok
