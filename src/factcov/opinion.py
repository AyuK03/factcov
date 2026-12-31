"""A second opinion on the sentences that the rules cannot prove. It is an opinion, never a proof.

The rules of verifier.py know few wordings, so they leave many true sentences open. A language model
reads any wording, but it also approves what is not on record. Here its approval counts only if

1. every fact in the sentence is one of the incident that the sentence is about, and at most SPARE
   other words are in no record (`doubt`, fixed code);
2. the model approves the sentence; and
3. it takes that back each time one of those facts is changed in the records (mutate.py).

An approval that survives a changed fact was not based on the fact.
"""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from factcov import mutate
from factcov.graph import Node, Subgraph
from factcov.quantities import find_days
from factcov.time_order import parse_time
from factcov.verifier import _CLOCK, _NEUTRAL, Finding, Verdict, Verifier, _hours

SPARE = 3
_LEVELS = {"minor", "major", "critical"}
_STATES = {"resolved", "monitoring", "investigating", "identified", "open", "closed", "ongoing"}
_TIMES = {"occurred_at", "resolved_at"}
# One of these can make a sentence untrue by itself, and a model often reads past it.
_RISKY = re.compile(
    r"\b(?:not?|never|without|none|nor|neither|cannot|unaffected|except|only|all|every|entire(?:ly)?"
    r"|caus\w+|because|due|led|leading|lead|result\w*|root|reasons?|triggered|thanks"
    r"|before|after|earlier|later|previous\w*|prior|than|same|following|next|again|longe[rs]t?"
    r"|will|might|could|would|should|expected|likely|possibly|probably|potential\w*|appears?"
    r"|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|half|dozens?|hundreds?|thousands?"
    r"|several|many|most|few|multiple)\b|n['’]t\b|%",
    re.IGNORECASE,
)
_BEGAN = r"occurred|happened|took place|began|begun|started|starting|reported|detected"
_ENDED = r"resolved|ended|restored|closed|over|until"
_ROLE = re.compile(rf"\b(?:(?P<occurred_at>{_BEGAN})|(?P<resolved_at>{_ENDED}))\b", re.IGNORECASE)
_DATE_WORDS = re.compile(
    r"\b(?:\d{1,2}(?:st|nd|rd|th)|UTC|January|February|March|April|May|June|July|August|September"
    r"|October|November|December)\b"
)


@dataclass(frozen=True)
class Opinion:
    sentence: int
    approved: bool
    reason: str


def _stem(word: str) -> str:
    return re.sub(r"(?:ings?|ed|es|s|e|ures?)$", "", word.lower())


def _words(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[^\W_]+", text)}


def _incident(graph: Subgraph, finding: Finding) -> Node | None:
    """The one incident that a sentence is about."""
    ids = {*finding.named, *(record for _, record in finding.meant)}
    found = [n for n in (graph.node(i) for i in sorted(ids)) if n.props.get("occurred_at")]
    return found[0] if len(found) == 1 else None


def _wrong_time(sentence: str, node: Node) -> str | None:
    """The first day or time of day that is not the one the record has for it."""
    times = {k: v for k, v in node.props.items() if k in _TIMES and v}
    days, clocks = find_days(sentence), list(_CLOCK.finditer(sentence))
    roles = list(_ROLE.finditer(sentence))
    for day in days:
        if not any(day.same(parse_time(t, node.id, k)) for k, t in times.items()):
            return day.text
    for clock in clocks:
        if _hours(clock) not in {t[11:16] for t in times.values()}:
            return clock[0]
    ends = [r.start() for r in roles[1:]] + [len(sentence)]
    for role, end in zip(roles, ends, strict=False):
        prop = role.lastgroup
        own = times.get(prop)
        day = next((d for d in days if role.end() <= d.start < end), None)
        clock = next((c for c in clocks if role.end() <= c.start() < end), None)
        if day and not (own and day.same(parse_time(own, node.id, prop))):
            return day.text
        if clock and not (own and own[11:16] == _hours(clock)):
            return clock[0]
    return None


def doubt(graph: Subgraph, finding: Finding) -> str | None:
    """Why a sentence cannot get a second opinion, or None. No model is asked."""
    sentence = finding.sentence
    if finding.verdict in (Verdict.CONTRADICTED, Verdict.UNSUPPORTED):
        return "the records disagree"
    if (node := _incident(graph, finding)) is None:
        return "it is not about one incident"
    linked = [graph.node(e.other(node.id)) for e in graph.edges_at(node.id)]
    title = str(node.props.get("title") or "")
    names = [str(n.props.get("name") or n.props.get("title") or n.id) for n in linked]
    for i in finding.named:
        name = str(graph.node(i).props.get("name") or i)
        if i != node.id and graph.node(i) not in linked and name.lower() not in title.lower():
            return f"{name} is not linked to {node.id}"
    if wrong := _wrong_time(sentence, node):
        return f'the record has another time than "{wrong}"'

    # What is left after the times and the name of the incident.
    rest = _CLOCK.sub(" ", sentence)
    for day in sorted(find_days(rest), key=lambda d: -d.start):
        rest = rest[: day.start] + " " + rest[day.end :]
    kind, _, number = node.id.rpartition("-")
    rest = re.sub(
        rf"\b{re.escape(kind)}[\s#-]*{re.escape(number)}\b", " ", rest, flags=re.IGNORECASE
    )
    rest = _DATE_WORDS.sub(" ", rest)

    values = {str(v).lower() for k, v in node.props.items() if k not in _TIMES}
    told = " ".join([title, *names, *(v for v in values if v)])
    for m in re.finditer(r"\bsev(?:erity)?[\s-]*(\d)", rest, re.IGNORECASE):
        if not str(node.props.get("sev") or "").endswith(m[1]):
            return f'the record does not say "{m[0]}"'
    for word in re.findall(r"\d+(?:[.,]\d+)*", rest):
        if not re.search(rf"(?<!\d){re.escape(word)}(?!\d)", told):
            return f'the record does not say "{word}"'
    for word in re.findall(r"[A-Za-z]+", rest):
        if word.lower() in _LEVELS | _STATES and word.lower() not in values:
            return f'the record does not say "{word}"'
    known = _words(told)
    for m in re.finditer(r"(?<=[a-z,;] )[A-Z]\w+", rest):
        if _stem(m[0]) not in known:
            return f'the record does not say "{m[0]}"'
    for m in _RISKY.finditer(rest):
        if m[0].lower() not in title.lower():
            return f'"{m[0]}" needs a proof'
    # Words that only name a field or a link add nothing.
    known |= _words(" ".join([*node.props, *(e.rel_type for e in graph.edges_at(node.id))]))
    known |= _words("incident service component") | {_stem(w) for w in _NEUTRAL}
    extra = [w for w in re.findall(r"[A-Za-z]{2,}", rest) if _stem(w) not in known]
    if len(extra) > SPARE:
        return f"no record has these words: {', '.join(extra)}"
    return None


def _stated(change: mutate.Change, sentence: str, graph: Subgraph) -> bool:
    if not change.breaks(sentence, [change.node]):
        return False
    if change.moved:
        return True
    old = change.old
    names = [old]
    if old in {n.id for n in graph.nodes}:
        names += [v for k in ("name", "title") if (v := graph.node(old).props.get(k))]
    return mutate._has(sentence, names)


def second_opinion(
    graph: Subgraph, report: str, ask: Callable[[list[str]], list[bool]]
) -> Iterator[Opinion]:
    """Ask a checker about each sentence that the rules leave open. `ask` answers JSON questions, as
    in mutate.py."""
    with Verifier.of_records(graph) as rules:
        findings = rules.verify(report).findings
    waiting, tests = [], {}
    for i, f in enumerate(findings):
        if f.verdict is Verdict.SUPPORTED:
            continue
        if reason := doubt(graph, f):
            yield Opinion(i, False, reason)
            continue
        node = _incident(graph, f)
        shown = {node.id} | {e.other(node.id) for e in graph.edges_at(node.id)}
        tests[i] = [
            (c, mutate.question(c.graph, shown, report, f))
            for c in mutate.changes(graph, [node.id])
            if _stated(c, f.sentence, graph)
        ]
        if tests[i]:
            waiting.append((i, mutate.question(graph, shown, report, f)))
        else:
            yield Opinion(i, False, "it states no fact that can be changed to test the answer")
    said = ask([q for _, q in waiting]) if waiting else []
    approved = [i for (i, _), yes in zip(waiting, said, strict=True) if yes]
    yield from (
        Opinion(i, False, "the model does not approve it")
        for (i, _), yes in zip(waiting, said, strict=True)
        if not yes
    )
    again = [(i, c, q) for i in approved for c, q in tests[i]]
    still = ask([q for _, _, q in again]) if again else []
    kept: dict[int, str] = {}
    for (i, change, _), yes in zip(again, still, strict=True):
        if yes:
            kept.setdefault(i, change.text)
    for i in approved:
        if i in kept:
            yield Opinion(i, False, f"the model still approves it after a change: {kept[i]}")
        else:
            facts = len(tests[i])
            yield Opinion(i, True, f"approved, and taken back for {facts} of {facts} changed facts")
