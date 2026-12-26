"""What the live explorer (site/) asks for: compile a question, draft an answer, check any text.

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

from factcov.answer import graph_draft
from factcov.compiler import compile_question
from factcov.cypher import read_store, write_graph
from factcov.graph import Edge, Node, Subgraph
from factcov.vault import TEXT_INDEX
from factcov.verifier import Verifier, verify

BUDGET = 450


def read_all(db: relate.Connection) -> dict[str, list[dict[str, Any]]]:
    """The whole store as JSON, which ask() takes."""
    graph = read_store(db)
    return {
        "nodes": [
            {"id": n.id, "labels": list(n.labels), "props": dict(n.props)} for n in graph.nodes
        ],
        "edges": [
            {"src": e.src_id, "rel": e.rel_type, "dst": e.dst_id, "props": dict(e.props)}
            for e in graph.edges
        ],
    }


def checker(graph: Mapping[str, Any], cut: Iterable[Iterable[str]] = ()) -> Verifier:
    """Check text against every record of a graph, without the links the visitor has cut."""
    return Verifier.of_records(_subgraph(graph, {tuple(edge) for edge in cut}))


def tricks(answer: str, records: Verifier) -> list[dict[str, Any]]:
    """Wrong versions of an answer, for the page's "try to fool it" buttons, each with its verdict.
    The checker must accept none of them in full (tests/test_explorer.py)."""
    first = answer.split("\n")[0]
    fact = re.fullmatch(r"(\S+ \S+) \[N\d+\] (.+) (\S+ \S+) \[N\d+\]\.", first)
    if fact is None:
        return []
    start, says, end = fact.groups()
    wrong = {
        "Slip in a made-up detail": f"{start} {says} {end} and deleted the customer database.",
        "Swap the two sides": f"{end} {says} {start}.",
        "Invent a number": f"{end} affected 4,200 customers.",
        "Name a missing record": f"{start} {says} PR 99999.",
    }
    for node in records.graph.nodes:
        label = next((x for x in node.labels if x != "Entity"), "Entity")
        other = f"{start} {says} {label} {node.id}."
        if node.id not in first and not records.verify(other).ok:
            wrong["Name something else"] = other
            break
    return [
        {"name": name, "answer": text, "findings": records.verify(text).to_json()["sentences"]}
        for name, text in wrong.items()
    ]


def _subgraph(graph: Mapping[str, Any], cut: Iterable[Any] = ()) -> Subgraph:
    nodes = [Node(n["id"], tuple(n["labels"]), n["props"]) for n in graph["nodes"]]
    edges = [Edge(e["src"], e["rel"], e["dst"], e["props"]) for e in graph["edges"]]
    return Subgraph(nodes, (e for e in edges if e.key not in cut))


def _write(db: relate.Connection, graph: Mapping[str, Any], cut: Iterable[Any] = ()) -> None:
    write_graph(db, _subgraph(graph, cut))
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
    with checker(graph, cut) as records:
        wrong = tricks(answer, records)
    return {
        "compilation": compilation,
        "answer": answer,
        "findings": verify(answer, compilation).to_json()["sentences"],
        "tricks": wrong,
        "left_out": left_out(graph, compilation, answer),
    }
