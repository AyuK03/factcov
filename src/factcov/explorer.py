"""What the live page (site/) asks for: check a report, and say how to colour each word.

scripts/build_site.py runs this on relate-db for the sample report, and the page runs it in the
visitor's browser, on Relate's WebAssembly build. Both must give the same result.
"""

import os
import re
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import relate

from factcov.cypher import read_store, write_graph
from factcov.graph import Edge, Node, Subgraph
from factcov.vault import TEXT_INDEX
from factcov.verifier import FAILING, Report, Verdict, Verifier

# The colour of a sentence, and of the words in it that stand apart.
_COLOURS = {
    Verdict.SUPPORTED: ("yes", "yes"),
    Verdict.PARTIAL: ("yes", "unsure"),
    Verdict.UNDETERMINED: ("unsure", "unsure"),
    Verdict.UNSUPPORTED: ("no", "no"),
    Verdict.CONTRADICTED: ("no", "no"),
}


def read_all(db: relate.Connection) -> dict[str, list[dict[str, Any]]]:
    """The whole store as JSON, which checker() takes."""
    return as_json(read_store(db))


def as_json(graph: Subgraph) -> dict[str, list[dict[str, Any]]]:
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
    """Check text against every record of a graph, without the links the visitor has removed."""
    return Verifier.of_records(_subgraph(graph, {tuple(edge) for edge in cut}))


def coloured(records: Verifier, text: str) -> dict[str, Any]:
    """Check a text and return its coverage and its parts."""
    report = records.verify(text)
    return {"coverage": round(report.coverage, 4), "parts": parts_of(report, text)}


def parts_of(report: Report, text: str) -> list[Any]:
    """A checked text in order, ready to colour: each part is the text between two sentences, or a
    sentence with its verdict and its phrases, [words, colour]. A phrase without a colour stands
    beside the words that a record contradicts, and is not counted as proved."""
    parts: list[Any] = []
    at = 0
    for f in report.findings:
        # The checker joins wrapped lines and reads a non-breaking hyphen as "-".
        words = (re.escape(w).replace(r"\-", "[-\u2011]") for w in f.sentence.split())
        found = re.compile(r"\s+".join(words)).search(text, at)
        start, end = found.span() if found else (at, at)
        rest, apart = _COLOURS[f.verdict]
        places = f.unchecked_at
        if f.verdict in FAILING and f.wrong_at:
            rest, places = "", (f.wrong_at,)
        phrases, done = [], 0
        for a, b in places:
            phrases += [[f.sentence[done:a], rest], [f.sentence[a:b], apart]]
            done = b
        phrases.append([f.sentence[done:], rest])
        parts += [
            text[at:start],
            {
                "sentence": f.sentence,
                "verdict": str(f.verdict),
                "reason": f.reason,
                "meant": [list(m) for m in f.meant],
                "phrases": [p for p in phrases if p[0]],
                "named": list(f.named),
                "paths": [list(p) for p in f.paths],
            },
        ]
        at = end
    return [p for p in [*parts, text[at:]] if p]


def _subgraph(graph: Mapping[str, Any], cut: Iterable[Any] = ()) -> Subgraph:
    nodes = [Node(n["id"], tuple(n["labels"]), n["props"]) for n in graph["nodes"]]
    edges = [Edge(e["src"], e["rel"], e["dst"], e["props"]) for e in graph["edges"]]
    return Subgraph(nodes, (e for e in edges if e.key not in cut))


def write_records(db: relate.Connection, graph: Mapping[str, Any]) -> None:
    write_graph(db, _subgraph(graph))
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
            write_records(db, graph)
        finally:
            db.close()
        os.replace(staged, out)
