"""Test a fact checker the way mutation testing tests a test suite: change one record, so that a
sentence it proved is no longer true, and see whether the checker still approves the sentence.

The fixed rules of verifier.py choose the changes. A change is used only if a sentence was proved
before it and no longer is, if the sentence states the changed fact itself, and if no other record
behind it, or text about it, still tells the old one. So the rules are the measure here, and their
own score would mean nothing.
"""

import json
import re
import shlex
import subprocess
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from factcov.graph import Edge, Node, Subgraph
from factcov.quantities import find_days
from factcov.time_order import parse_time
from factcov.verifier import _CLOCK, Finding, Verdict, Verifier, _hours

# A value to change to, if no other record of the kind has another one.
_OTHER = {
    "sev": ("SEV-1", "SEV-3"),
    "impact": ("minor", "major"),
    "author": ("someone-else",),
    "tier": (0, 2),
}
# Other status words are not changed: "postmortem" does not make "resolved" untrue.
_OPEN = {"open", "investigating", "identified", "monitoring"}
_OVER = {"resolved", "closed", "merged"}
_ENDS = {"resolved_at", "closed_at", "merged_at"}  # what an open record does not have


@dataclass(frozen=True)
class Test:
    sentence: int
    change: str
    records: str  # the records after the change


@dataclass(frozen=True)
class Plan:
    report: str
    sentences: tuple[str, ...]
    meant: tuple[dict[str, str], ...]  # by sentence: "This incident", and the record it means
    proved: tuple[int, ...]  # the sentences that the rules prove
    records: str
    tests: tuple[Test, ...]

    def questions(self) -> list[str]:
        """One JSON line for each proved sentence, then one for each test."""
        asked = [(i, self.records) for i in self.proved]
        asked += [(t.sentence, t.records) for t in self.tests]
        return [
            json.dumps(
                {
                    "records": records,
                    "report": self.report,
                    "sentence": self.sentences[i],
                    "meant": self.meant[i],
                },
                ensure_ascii=False,
            )
            for i, records in asked
        ]


def _moved(prop: str, value: Any) -> Iterator[str]:
    """Another day, and another time of the day. An end moves forward, so that it stays an end."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d(T\d\d:\d\d.*)?", value):
        return
    way = 1 if prop in ("resolved_at", "closed_at", "valid_to") else -1
    for step in [timedelta(days=3)] + [timedelta(minutes=37)] * ("T" in value):
        try:
            new = (datetime.fromisoformat(value) + way * step).isoformat()
        except (ValueError, OverflowError):
            return
        # Written like the original, so that a checker cannot tell a change by its look.
        yield new[:16] + value[16:] if "T" in value else new[:10]


def _states(text: str, old: str, new: str) -> bool:
    """Whether a text gives the day or the time of day that a change moves. A sentence that only
    implies it ("the same day", "fixed") can stay true."""
    if old[11:16] != new[11:16]:
        return any(_hours(m) == old[11:16] for m in _CLOCK.finditer(text))
    return any(d.same(parse_time(old, "", "")) for d in find_days(text))


def _text(node: Node, but: str = "") -> str:
    return " ".join(str(v) for k, v in node.props.items() if k not in ("id", but))


def _has(text: str, names: Iterable[Any]) -> bool:
    either = "|".join(re.escape(str(n)) for n in names)
    return bool(re.search(rf"(?<!\w)(?:{either})(?!\w)", text, re.IGNORECASE))


def _mentions(by: Node, node: Node) -> bool:
    """Whether a record is this one, or names it in its text: "incident 5" and "#5" as well."""
    # A title that both have is no mention of the other.
    keys = [k for k in ("name", "key", "title") if by.props.get(k) != node.props.get(k)]
    names = {node.id} | {node.props[k] for k in keys if node.props.get(k)}
    if number := re.fullmatch(r"([A-Za-z]+)-(\d+)", node.id):
        names |= {f"{number[1]} {number[2]}", f"{number[1]} #{number[2]}"}
        if re.search(rf"#{number[2]}(?!\d)", _text(by)):
            return True
    return by.id == node.id or _has(_text(by), names)


def _told(graph: Subgraph, node: Node, prop: str) -> bool:
    """Whether a text gives this value too: that of the record, or of another one that names it."""
    value = str(node.props[prop])
    names = [value]
    if prop == "sev" and (digit := re.search(r"\d", value)):
        names += [
            f"{word}{gap}{digit[0]}" for word in ("sev", "severity") for gap in ("", " ", "-")
        ]
    return any(
        _has(_text(n, prop if n is node else ""), names) and _mentions(n, node) for n in graph.nodes
    )


def _looser(rule: str) -> str | None:
    """A rule with a looser limit, so that the old limit does not follow from the new one."""
    numbers = list(re.finditer(r"\d+(?:\.\d+)?", rule))
    least = re.search(r">|\bat least\b|\bminimum\b", rule, re.IGNORECASE)
    most = re.search(r"<|\bat most\b|\bmaximum\b|\bup to\b", rule, re.IGNORECASE)
    if len(numbers) != 1 or bool(least) == bool(most):
        return None
    [number] = numbers
    new = f"{float(number[0]) * (0.5 if least else 2):g}"
    return None if new == number[0] else rule[: number.start()] + new + rule[number.end() :]


def _others(graph: Subgraph, node: Node, prop: str) -> Iterator[Any]:
    """Other values that a property of a record could have had, if no text tells the old one too."""
    value = node.props[prop]
    for new in _moved(prop, value):
        if not _states(_text(node, prop), value, new):
            yield new
    if prop == "rule_text" and (looser := _looser(str(value))):
        yield looser
    if prop not in (*_OTHER, "status", "state") or _told(graph, node, prop):
        return
    if prop in _OTHER:
        used = [n.props.get(prop) for n in graph.nodes if n.labels == node.labels]
        known = [v for v in (*used, *_OTHER[prop]) if v is not None]
        yield from [v for v in known if str(v).lower() != str(value).lower()][:1]
    elif any(e.rel_type == "RESOLVED_BY" for e in graph.edges_at(node.id)):
        return  # the link would still say that it is over
    elif str(value).lower() in _OPEN:
        yield "resolved"
    elif str(value).lower() in _OVER:
        yield "open"


@dataclass(frozen=True)
class Change:
    text: str
    graph: Subgraph
    node: Node  # the record as it was
    old: str  # the value or the id that is gone
    moved: tuple[str, str] | None = None  # the old and the new time, if it is one
    ended: bool = False

    def breaks(self, sentence: str, behind: Iterable[Node]) -> bool:
        """Whether a sentence that was proved by the records `behind` is untrue after the change, and
        not only unproved."""
        if self.ended:  # "was open" stays true
            return bool(re.search(r"\b(?:is|are|remains?|still|now|currently)\b", sentence))
        if not self.moved:
            return True
        old, new = self.moved
        part = slice(11, 16) if old[11:16] != new[11:16] else slice(10)
        shared = any(
            str(v)[part] == old[part]
            for n in behind
            if n.id != self.node.id
            for k, v in n.props.items()
            if list(_moved(k, v))
        )
        return not shared and _states(sentence, old, new)


def changes(graph: Subgraph, ids: Iterable[str]) -> Iterator[Change]:
    """Change one fact at a time of the records named by `ids`: a time, a severity, status, tier or
    author, the limit of a rule, or the record that a link leads to. A fact that another record or
    text tells too is left alone, since a sentence about it would stay true."""
    for node in (graph.node(i) for i in ids):
        for prop, value in node.props.items():
            if value is None or prop == "id":
                continue
            for new in _others(graph, node, prop):
                props = {**node.props, prop: new}
                if new == "open":
                    props = {k: v for k, v in props.items() if k not in _ENDS}
                nodes = [n if n.id != node.id else Node(n.id, n.labels, props) for n in graph.nodes]
                moved = (value, new) if list(_moved(prop, value)) else None
                text = f"{node.id} {prop}: {value} -> {new}"
                yield Change(
                    text, Subgraph(nodes, graph.edges), node, str(value), moved, new == "resolved"
                )
        for edge in graph.edges_at(node.id):
            end = graph.node(edge.dst_id)
            if edge.src_id != node.id or any(
                _mentions(n, node) and _mentions(n, end) for n in graph.nodes
            ):
                continue
            linked = {e.dst_id for e in graph.edges_at(node.id) if e.rel_type == edge.rel_type}
            for other in graph.nodes:
                if other.labels == end.labels and other.id not in linked | {node.id}:
                    edges = [e if e != edge else replace(e, dst_id=other.id) for e in graph.edges]
                    text = f"{node.id} {edge.rel_type}: {edge.dst_id} -> {other.id}"
                    yield Change(text, Subgraph(graph.nodes, edges), node, edge.dst_id)
                    break


def as_text(graph: Subgraph, ids: Iterable[str]) -> str:
    """The records as plain lines, for a checker to read."""

    def end(edge: Edge) -> str:
        props = ", ".join(f"{k}: {v}" for k, v in edge.props.items() if v is not None)
        return edge.dst_id + (f" ({props})" if props else "")

    blocks = []
    for node in (graph.node(i) for i in sorted(ids)):
        kind = ", ".join(x for x in node.labels if x != "Entity")
        lines = [f"{node.id} ({kind})"]
        lines += [f"{k}: {v}" for k, v in node.props.items() if k != "id" and v is not None]
        links: dict[str, list[str]] = {}
        for edge in graph.edges_at(node.id):
            if edge.src_id == node.id:
                links.setdefault(edge.rel_type, []).append(end(edge))
        lines += [f"{rel}: {', '.join(ends)}" for rel, ends in links.items()]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def question(graph: Subgraph, ids: Iterable[str], report: str, finding: Finding) -> str:
    """The JSON line that asks a checker about one sentence."""
    shown = {*ids} | {e.dst_id for i in ids for e in graph.edges_at(i)}
    return json.dumps(
        {
            "records": as_text(graph, shown),
            "report": report,
            "sentence": finding.sentence,
            "meant": dict(finding.meant),
        },
        ensure_ascii=False,
    )


def plan(graph: Subgraph, report: str) -> Plan:
    """Find the sentences that the rules prove, and every change that ends such a proof."""
    with Verifier.of_records(graph) as rules:
        before = rules.verify(report).findings
    proved = tuple(i for i, f in enumerate(before) if f.verdict is Verdict.SUPPORTED)
    behind = [{*f.named, *sum(f.paths, ())} for f in before]
    used = sorted(set().union(*(behind[i] for i in proved)))
    named = set().union(*behind)
    shown = named | {e.other(i) for i in named for e in graph.edges_at(i)}
    tests = []
    for change in changes(graph, used):
        with Verifier.of_records(change.graph) as rules:
            after = rules.verify(report).findings
        shows = shown | {e.dst_id for i in shown for e in change.graph.edges_at(i)}
        tests += [
            Test(i, change.text, as_text(change.graph, shows))
            for i in proved
            if after[i].verdict is not Verdict.SUPPORTED
            and change.breaks(before[i].sentence, (graph.node(x) for x in behind[i]))
        ]
    return Plan(
        report,
        tuple(f.sentence for f in before),
        tuple(dict(f.meant) for f in before),
        proved,
        as_text(graph, shown),
        tuple(tests),
    )


def ask(command: str, questions: list[str]) -> list[bool]:
    """Give a checker one JSON line a question, and read one line an answer: "supported" or "not
    supported". Anything else stops the test, so that a checker that breaks down does not pass."""
    done = subprocess.run(
        shlex.split(command),
        input="".join(q + "\n" for q in questions),
        stdout=subprocess.PIPE,
        encoding="utf-8",
        check=False,
    )
    if done.returncode:
        raise ValueError(f"the checker stopped with exit code {done.returncode}")
    answers = [a.strip().lower() for a in done.stdout.splitlines()]
    for a in answers:
        if a not in ("supported", "not supported"):
            raise ValueError(f'the checker said "{a[:80]}", not "supported" or "not supported"')
    if len(answers) != len(questions):
        raise ValueError(f"the checker gave {len(answers)} answers to {len(questions)} questions")
    return [a == "supported" for a in answers]
