"""The MCP server, through an in-memory MCP client: tools, resources and offline use."""

import json

import anyio
import pytest
from mcp.client.client import Client

from factcov import mcp_server


def call(coro_fn):
    return anyio.run(coro_fn)


@pytest.fixture(autouse=True)
def seed_store(monkeypatch):
    monkeypatch.setenv("FACTCOV_STORE", "fixture")


def test_tools_and_resources_are_listed():
    async def run():
        async with Client(mcp_server.server) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            templates = await client.list_resource_templates()
            resources = await client.list_resources()
            return tools, templates, resources

    tools, templates, resources = call(run)
    assert tools == {"check_report"}
    assert [str(r.uri) for r in resources.resources] == ["factcov://schema"]
    assert [t.uri_template for t in templates.resource_templates] == ["factcov://node/{node_id}"]


def test_check_a_report_over_mcp():
    async def run():
        async with Client(mcp_server.server) as client:
            text = "PR 415 resolved INC-88. PR 415 caused INC-88. PR 420 caused INC-91 by accident."
            return (await client.call_tool("check_report", {"text": text})).structured_content

    found = call(run)
    verdicts = [s["verdict"] for s in found["sentences"]]
    assert verdicts == ["SUPPORTED", "CONTRADICTED", "PARTIAL"]
    assert found["sentences"][2]["not_checked"] == ["accident"]
    assert not found["ok"] and 0 < found["coverage"] < 1


def test_schema_and_node_resources():
    async def run():
        async with Client(mcp_server.server) as client:
            schema = await client.read_resource("factcov://schema")
            node = await client.read_resource("factcov://node/INC-88")
            return json.loads(schema.contents[0].text), json.loads(node.contents[0].text)

    schema, node = call(run)
    assert schema["labels"]["Incident"] >= 1 and "AFFECTED" in schema["relationship_types"]
    assert "Incident" in node["labels"]
    assert ["INC-88", "AFFECTED", "svc-checkout"] in node["links"]
