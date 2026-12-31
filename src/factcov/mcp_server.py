"""FactCov as an MCP server: an AI app checks a report against the records of a Relate store.

    uv run python -m factcov.mcp_server            # stdio, for an MCP client
    FACTCOV_STORE=repo.rl uv run python -m factcov.mcp_server

One tool, check_report. Resources: factcov://schema and factcov://node/{id}, to look up a record.
Everything is read-only, and no model is called.
"""

import json
import os
from pathlib import Path
from typing import Any

import relate
from mcp.server.mcpserver import MCPServer

from factcov import adapters
from factcov.cypher import SAMPLE_RECORDS, open_fixture, plain, read_store
from factcov.datasets import ROOT
from factcov.store import open_store
from factcov.verifier import Verifier

DEFAULT_STORE = ROOT / "data" / "eng_vault.rl"
NEIGHBOURS = 25


def store_path() -> str:
    """The store this server reads: FACTCOV_STORE, or D1 when run from a clone, else the
    sample records, which ship inside the package so an installed server always answers."""
    if chosen := os.environ.get("FACTCOV_STORE"):
        return chosen
    return str(DEFAULT_STORE) if DEFAULT_STORE.exists() else "sample"


def _open() -> relate.Connection:
    path = store_path()
    if path == "sample":
        return open_fixture(SAMPLE_RECORDS)
    if path.endswith(".txt"):
        return adapters.open_source(path)
    return open_fixture() if path == "fixture" else open_store(Path(path))


server = MCPServer(
    name="factcov",
    instructions=(
        "Before you hand over an incident report, call check_report with its text. Fix every "
        "sentence that is CONTRADICTED or UNSUPPORTED, and tell the user which words are in "
        "not_checked: no record speaks to them."
    ),
)


@server.tool(description="Check each sentence of a report against the records.")
def check_report(text: str) -> dict[str, Any]:
    """Return a verdict per sentence with its reason and the words no record speaks to, and the
    share of words that records prove."""
    db = _open()
    try:
        records = read_store(db)
    finally:
        db.close()
    with Verifier.of_records(records) as checker:
        return checker.verify(text).to_json()


@server.resource("factcov://schema", mime_type="application/json")
def schema() -> str:
    """The store's labels and relationship types, with counts."""
    db = _open()
    try:
        found = adapters.schema(db)
    finally:
        db.close()
    return json.dumps(
        {
            "store": store_path(),
            "labels": found.labels,
            "relationship_types": found.relationship_types,
        },
        indent=1,
    )


@server.resource("factcov://node/{node_id}", mime_type="application/json")
def node(node_id: str) -> str:
    """One node's properties and up to NEIGHBOURS of its links, sorted."""
    db = _open()
    try:
        rows = db.execute(
            "MATCH (n:Entity {id: $id}) RETURN labels(n) AS labels, properties(n) AS props",
            {"id": node_id},
        ).fetchall()
        if not rows:
            raise ValueError(f"no node with id {node_id!r}")
        links = db.execute(
            "MATCH (n:Entity {id: $id})-[r]-(m:Entity) "
            "RETURN startNode(r).id AS src, type(r) AS rel, endNode(r).id AS dst "
            "ORDER BY src, rel, dst LIMIT $k",
            {"id": node_id, "k": NEIGHBOURS},
        ).fetchall()
    finally:
        db.close()
    props = {k: v for k, v in plain(dict(rows[0]["props"])).items() if k != "embedding"}
    return json.dumps(
        {
            "id": node_id,
            "labels": rows[0]["labels"],
            "properties": props,
            "links": [[r["src"], r["rel"], r["dst"]] for r in links],
        },
        indent=1,
        ensure_ascii=False,
    )


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
