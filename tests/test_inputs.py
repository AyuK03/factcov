"""A result must be the same whether a text is checked against the facts it needs or against all."""

import random

import pytest

from factcov import explorer
from factcov.live.inputs import Facts, paragraphs
from factcov.live.recheck import check
from factcov.render import make_aliases

INCIDENTS = ["INC-1", "INC-2", "INC-12", "Incident 3", "Outage 7", "TASK-1", "Login outage 2"]
SERVICES = ["Login", "Login v2", "Login-2", "log", "Payment page", "Payment", "web-3", "API (EU)"]
CHANGES = ["PR 1", "PR 12", "PR #7", "Release 3", "Update 15", "pr-9"]
VALUES = {
    "title": ["Login failed", "Payment", "Slow responses", "Slow responses", "Another minor issue"],
    "status": ["resolved", "monitoring", "deferred", "on hold", "open", "payment"],
    "severity": ["minor", "major", "critical", "SEV-1", "SEV-2", "severe", "slow"],
    "started": ["2026-01-05 09:15", "2026-01-05", "2026-02-01 23:50"],
    "resolved": ["2026-02-02 01:00", "2026-02-02"],
    "services": [*SERVICES, "Login, Payment", "web-3, log, API (EU)"],
    "caused by": CHANGES,
    "fixed by": CHANGES,
}
FORMS = [
    "{i} affected {s}.",
    "{i} affected {s} and {s}, and was caused by {c}.",
    "{i} was caused by {c}.",
    "{c} caused {i}.",
    "{c} fixed {i}.",
    "{s} was caused by {c}.",
    "{i} --CAUSED_BY--> {c}.",
    "{i} CAUSED_BY {c}.",
    "{i} was resolved by {c} on 2 February 2026.",
    "{i} is {w}.",
    "{i} was {w}, and {i} is {w}.",
    "{i} was a {v} incident.",
    "{i}, another {v} incident, started on 5 January 2026 at 09:15 UTC.",
    "{i} was another {v} issue that affected {s}.",
    "{i} was resolved at 01:00 UTC.",
    "{i} involved {t}.",
    "{t} affected {s}.",
    "This incident was {v}.",
    "The incident is {w}.",
    "The issue affected {s}.",
    "It was caused by {c}.",
    "It affected {s} and is still {w}.",
    "{i} was followed by another incident.",
    "{i} was another {v} issue.",
    "{i} was another minor incident.",
    "{i} (status={w}) depends on {s}.",
    "{s} depends on {s}.",
    "{i} and {i} affected {s}.",
    "Pull request 12 caused {i}.",
    "TASK-9 is {w}.",
    "INC 99 affected {s}.",
    "{i} started on 5 January 2026 and affected only {s}",
    "{i} [N123] affected {s}.",
    "The record [{n}] is {w}.",
    "{i} [{n}] affected {s}.",
]


def world(rng: random.Random) -> dict[tuple[str, str], str]:
    return {
        (name, field): rng.choice(values)
        for name in rng.sample(INCIDENTS, rng.randint(0, len(INCIDENTS)))
        for field, values in VALUES.items()
        if rng.random() < 0.7
    }


def rows(facts: dict[tuple[str, str], str]) -> list[dict[str, str]]:
    return [{"name": n, "field": f, "value": v} for (n, f), v in sorted(facts.items())]


def spelled(rng: random.Random, name: str) -> str:
    return rng.choice([name, name.lower(), name.upper(), name.replace("-", " "), name])


def text(rng: random.Random, facts: Facts) -> str:
    out = ""
    for _ in range(rng.randint(1, 6)):
        form = rng.choice(FORMS)
        for mark, words in (
            ("{i}", INCIDENTS),
            ("{n}", sorted(make_aliases(facts.nodes).values()) or ["N1"]),
            ("{s}", SERVICES),
            ("{c}", CHANGES),
            ("{t}", VALUES["title"]),
            ("{w}", VALUES["status"]),
            ("{v}", VALUES["severity"]),
        ):
            while mark in form:
                word = rng.choice(words)
                form = form.replace(mark, word if mark == "{n}" else spelled(rng, word), 1)
        out += form + rng.choice([" ", " ", "\n", "\n\n", "\n \n\n"])
    return out


def findings(graph, piece):
    with explorer.checker(graph) as checker:
        return checker.verify(piece).findings


def compare(facts: Facts, whole, report: str) -> int:
    """Check a report both ways. Returns how many sentences were compared."""
    small = [f for p, _ in paragraphs(report) for f in findings(facts.needed(p), p)]
    assert small == list(whole.verify(report).findings), report
    return len(small)


@pytest.mark.parametrize("seed", range(40))
def test_the_needed_facts_give_the_same_result_as_all_facts(seed):
    rng = random.Random(seed)
    facts = Facts(rows(world(rng)))
    with explorer.checker(facts.all()) as whole:
        for _ in range(12):
            compare(facts, whole, text(rng, facts))


@pytest.mark.parametrize(
    ("before", "fact", "report"),
    [
        # A status that only another incident uses, a kind of number, a longer name, a second
        # incident for "another", a title: none of them is about the incident in the text.
        ({}, ("INC-5", "status", "deferred"), "INC-1 is deferred."),
        ({}, ("TASK-1", "severity", "minor"), "TASK-9 affected Login."),
        ({}, ("INC-5", "services", "Login v2"), "INC-1 affected Login v2."),
        (
            {("INC-1", "started"): "2026-01-05"},
            ("INC-5", "severity", "minor"),
            "INC-1 was another minor issue.",
        ),
        (
            {("INC-5", "severity"): "minor"},
            ("INC-5", "title", "Slow search"),
            "INC-1 affected Login. It was not the Slow search one. This incident was minor.",
        ),
    ],
)
def test_a_fact_about_another_incident_can_change_a_result(before, fact, report):
    known = {("INC-1", "services"): "Login", ("INC-1", "severity"): "minor", **before}
    known["INC-1", "status"] = "open"
    name, field, value = fact
    old, new = Facts(rows(known)), Facts(rows({**known, (name, field): value}))
    results = []
    for facts in (old, new):
        with explorer.checker(facts.all()) as whole:
            compare(facts, whole, report)
            results.append([(f.verdict, f.reason) for f in whole.verify(report).findings])
    assert results[0] != results[1]


def test_a_fact_about_something_else_changes_nothing():
    known = {("INC-1", "services"): "Login", ("INC-5", "services"): "Search"}
    report = "INC-1 affected Login."
    old, new = Facts(rows(known)), Facts(rows({**known, ("INC-5", "services"): "Map"}))
    assert old.needed(report) == new.needed(report)


def changes(seed, steps):
    """Change one fact or report at a time. After each, the selective check must equal a full one.
    Returns the paragraphs checked again and those reused."""
    rng = random.Random(seed)
    facts, pieces = world(rng), [{}] * 5
    reports = [text(rng, Facts(rows(facts))) for _ in range(5)]
    again = reused = 0
    for _ in range(steps):
        field = rng.choice(list(VALUES))
        key = rng.choice(INCIDENTS), field
        what = rng.random()
        if what < 0.2:
            reports[rng.randrange(5)] = text(rng, Facts(rows(facts)))
        elif what < 0.4:
            facts.pop(key, None)
        else:
            facts[key] = rng.choice(VALUES[field])
        known = Facts(rows(facts))
        with explorer.checker(known.all()) as whole:
            for n, report in enumerate(reports):
                checked = check(known, report, pieces[n])
                pieces[n] = checked.pieces
                assert checked.result == explorer.coloured(whole, report), (seed, report)
                again, reused = again + checked.again, reused + checked.reused
    return again, reused


@pytest.mark.parametrize("seed", range(6))
def test_after_each_change_the_result_equals_a_full_check(seed):
    again, reused = changes(seed, 30)
    assert again < reused
