"""The records of the test (docs/EVALUATION.md): real incidents, and one GitHub repository.

Each excerpt holds the same facts twice: as a graph for FactCov, and as plain text, with the
source's own field names, for everyone else.
"""

import random
from collections.abc import Mapping
from typing import Any

INCIDENTS = 3  # in one excerpt
PULLS = 3
FILES = 8  # a pull request with more files is left out, so that no list of files is cut short


def _time(moment: str | None) -> str:
    return f"{moment[:10]} {moment[11:16]} UTC" if moment else "not yet"


def needed(page: Mapping[str, Any]) -> dict[str, Any]:
    """Keep only what status_page() reads: no updates, which may name people."""
    fields = ("name", "impact", "status", "started_at", "resolved_at")
    return {
        "incidents": [
            {k: i[k] for k in fields}
            | {"components": [{"name": c["name"]} for c in i["components"]]}
            for i in page["incidents"]
        ]
    }


def status_page(page: Mapping[str, Any]) -> dict[str, Any]:
    """Read a status page in the public Statuspage format. Its incidents have no short name, so they
    are numbered from the oldest. The text of the updates is not read: it is not a record."""
    nodes: dict[str, dict[str, Any]] = {}
    edges = []
    for n, item in enumerate(sorted(page["incidents"], key=lambda i: i["started_at"]), 1):
        props = {
            "title": " ".join(item["name"].split()),
            "impact": item["impact"],
            "status": item["status"],
            "occurred_at": item["started_at"],
            "resolved_at": item["resolved_at"],
        }
        known = {k: v for k, v in props.items() if v is not None}
        nodes[f"incident-{n}"] = {"id": f"incident-{n}", "labels": ["Incident"], "props": known}
        for name in sorted({c["name"] for c in item.get("components") or ()}):
            nodes.setdefault(name, {"id": name, "labels": ["Service"], "props": {"name": name}})
            edges.append({"src": f"incident-{n}", "rel": "AFFECTED", "dst": name, "props": {}})
    return {"nodes": list(nodes.values()), "edges": edges}


def _part(graph: Mapping[str, Any], ids: set[str]) -> dict[str, Any]:
    return {
        "nodes": [n for n in graph["nodes"] if n["id"] in ids],
        "edges": [e for e in graph["edges"] if e["src"] in ids and e["dst"] in ids],
    }


def _ends(graph: Mapping[str, Any], rel: str, *, src: str = "", dst: str = "") -> list[str]:
    return [
        e["src"] if dst else e["dst"]
        for e in graph["edges"]
        if e["rel"] == rel and (e["src"] == src or e["dst"] == dst)
    ]


def incident_excerpts(graph: Mapping[str, Any], count: int, seed: int) -> list[dict[str, Any]]:
    """Draw excerpts of a few incidents each. Incidents without a service named are not drawn."""
    draw = random.Random(seed)
    named = [n for n in graph["nodes"] if _ends(graph, "AFFECTED", src=n["id"])]
    found = []
    for _ in range(count):
        chosen = sorted(draw.sample(named, INCIDENTS), key=lambda n: n["props"]["occurred_at"])
        blocks = []
        ids = set()
        for n in chosen:
            services = _ends(graph, "AFFECTED", src=n["id"])
            ids |= {n["id"], *services}
            p = n["props"]
            blocks.append(
                f"Incident {n['id'].split('-')[1]}\n"
                f"name: {p['title']}\nimpact: {p['impact']}\nstatus: {p['status']}\n"
                f"started: {_time(p['occurred_at'])}\nresolved: {_time(p.get('resolved_at'))}\n"
                f"affected components: {', '.join(services)}"
            )
        found.append({"text": "\n\n".join(blocks), "graph": _part(graph, ids)})
    return found


def without_names(graph: Mapping[str, Any]) -> dict[str, Any]:
    """Give every person an invented name: a model may write something false about them."""
    people = sorted(n["id"] for n in graph["nodes"] if "Person" in n["labels"])
    new = {who: f"@dev-{i}" for i, who in enumerate(people, 1)}
    nodes = [
        {**n, "id": new[n["id"]], "props": {"name": new[n["id"]][1:]}} if n["id"] in new else n
        for n in graph["nodes"]
    ]
    edges = [{**e, "src": new.get(e["src"], e["src"])} for e in graph["edges"]]
    return {"nodes": nodes, "edges": edges}


def change_excerpts(graph: Mapping[str, Any], count: int, seed: int) -> list[dict[str, Any]]:
    """Draw excerpts of a few merged pull requests, each with the issues that it closes."""
    draw = random.Random(seed)
    props = {n["id"]: n["props"] for n in graph["nodes"]}
    fixing = [
        i
        for i in props
        if _ends(graph, "RESOLVED_BY", dst=i) and 0 < len(_ends(graph, "MODIFIED", src=i)) <= FILES
    ]
    found = []
    for _ in range(count):
        blocks, ids = [], set()
        for pull in sorted(draw.sample(fixing, PULLS), key=lambda i: int(i[3:])):
            issues = _ends(graph, "RESOLVED_BY", dst=pull)
            files = _ends(graph, "MODIFIED", src=pull)
            authors = _ends(graph, "WROTE", dst=pull)
            ids |= {pull, *issues, *files, *authors}
            p = props[pull]
            blocks.append(
                f"PR {pull[3:]}\ntitle: {p['title']}\nauthor: {', '.join(authors)}\n"
                f"state: {p['state']}\nmerged: {_time(p['merged_at'])}\n"
                f"files changed: {', '.join(files)}\n"
                f"closes: {', '.join(f'issue {i[6:]}' for i in issues)}"
            )
            for issue in issues:
                authors = _ends(graph, "REPORTED", dst=issue)
                ids |= set(authors)
                p = props[issue]
                blocks.append(
                    f"Issue {issue[6:]}\ntitle: {p['title']}\nauthor: {', '.join(authors)}\n"
                    f"state: {p['state']}\nopened: {_time(p['opened_at'])}\n"
                    f"closed: {_time(p.get('closed_at'))}"
                )
        found.append({"text": "\n\n".join(dict.fromkeys(blocks)), "graph": _part(graph, ids)})
    return found
