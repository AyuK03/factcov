"""What the live explorer (site/) asks for: compile a question, draft an answer, check any answer.

scripts/build_site.py runs these functions on relate-db to prepare the examples, and the page runs
them in the visitor's browser, on Relate's WebAssembly build. Both give the same prompt hash.
"""

import os
import re
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import relate

from relatepack.answer import graph_draft
from relatepack.compiler import compile_question
from relatepack.cypher import read_graph, write_graph
from relatepack.graph import Edge, Node, Subgraph
from relatepack.vault import TEXT_INDEX
from relatepack.verifier import verify

BUDGET = 450


def read_all(db: relate.Connection) -> dict[str, list[dict[str, Any]]]:
    """The whole store as JSON, which ask() takes."""
    ids = [r["id"] for r in db.execute("MATCH (n:Entity) RETURN n.id AS id ORDER BY id").fetchall()]
    graph = read_graph(db, ids)
    return {
        "nodes": [
            {"id": n.id, "labels": list(n.labels), "props": dict(n.props)} for n in graph.nodes
        ],
        "edges": [
            {"src": e.src_id, "rel": e.rel_type, "dst": e.dst_id, "props": dict(e.props)}
            for e in graph.edges
        ],
    }


def check(answer: str, compilation: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One verdict per sentence, with its reason."""
    return [
        {
            "sentence": f.sentence,
            "verdict": str(f.verdict),
            "check": str(f.check) if f.check else None,
            "reason": f.reason,
        }
        for f in verify(answer, compilation).findings
    ]


def tricks(answer: str, compilation: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Wrong versions of an answer, for the page's "try to fool it" buttons, each with its verdict.
    The checker must accept none of them (tests/test_explorer.py)."""
    first = answer.split("\n")[0]
    fact = re.fullmatch(r"(\S+ \S+ \[N\d+\]) (.+) (\S+ \S+ \[N\d+\])\.", first)
    if fact is None:
        return []
    start, says, end = fact.groups()
    wrong = {
        "Swap the two sides": f"{end} {says} {start}.",
        "Invent a number": f"{end} affected 4,200 customers.",
        "Cite a missing record": f"{start} {says} Service billing-v2 [N0000].",
        "Leave out the source": re.sub(r" \[N\d+\]", "", first),
    }
    ids = {node_id: alias for alias, node_id in compilation["aliases"].items()}
    for node in compilation["nodes"]:
        label = next(x for x in node["labels"] if x != "Entity")
        other = f"{start} {says} {label} {node['id']} [{ids[node['id']]}]."
        if node["id"] not in first and check(other, compilation)[0]["verdict"] != "SUPPORTED":
            wrong["Name something else"] = other
            break
    return [
        {"name": name, "answer": text, "findings": check(text, compilation)}
        for name, text in wrong.items()
    ]


def _write(db: relate.Connection, graph: Mapping[str, Any], cut: Iterable[Any] = ()) -> None:
    nodes = [Node(n["id"], tuple(n["labels"]), n["props"]) for n in graph["nodes"]]
    edges = [Edge(e["src"], e["rel"], e["dst"], e["props"]) for e in graph["edges"]]
    write_graph(db, Subgraph(nodes, (e for e in edges if e.key not in cut)))
    db.execute(TEXT_INDEX)


def write_store(graph: Mapping[str, Any], out: Path) -> None:
    """Write a graph as a Relate store, replacing the file only once the new one is complete."""
    if out.exists() and not (out.is_file() and out.suffix == ".rl"):
        raise ValueError(f"{out} exists and is not a .rl store")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as work:
        staged = Path(work) / "store.rl"
        db = relate.connect(str(staged))
        try:
            _write(db, graph)
        finally:
            db.close()
        os.replace(staged, out)


def left_out(graph: Mapping[str, Any], compilation: Mapping[str, Any], answer: str) -> int:
    """How many links like the ones the answer states, at the record asked about, did not fit."""
    if len(compilation["anchors"]) != 1 or compilation["intent"] == "causal":
        return 0
    anchor = compilation["anchors"][0]
    alias = {node_id: f"[{a}]" for a, node_id in compilation["aliases"].items()}
    packed = [
        (e["src"], e["rel"], e["dst"])
        for e in compilation["edges"]
        if anchor in (e["src"], e["dst"])
    ]
    said = {
        (rel, src == anchor)
        for src, rel, dst in packed
        if any(alias[src] in line and alias[dst] in line for line in answer.splitlines())
    }
    alike = {
        (e["src"], e["rel"], e["dst"])
        for e in graph["edges"]
        if anchor in (e["src"], e["dst"]) and (e["rel"], e["src"] == anchor) in said
    }
    return len(alike - set(packed))


def ask(
    graph: Mapping[str, Any], question: str, cut: Iterable[Iterable[str]] = ()
) -> dict[str, Any]:
    """Compile and answer a question on a graph, without the links the visitor has cut."""
    cut = {tuple(edge) for edge in cut}
    db = relate.connect(":memory:")
    try:
        _write(db, graph, cut)
        compilation = compile_question(db, question, max_tokens=BUDGET).to_json()
    finally:
        db.close()
    answer = graph_draft(compilation)
    return {
        "compilation": compilation,
        "answer": answer,
        "findings": check(answer, compilation),
        "tricks": tricks(answer, compilation),
        "left_out": left_out(graph, compilation, answer),
    }
