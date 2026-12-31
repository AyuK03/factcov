"""Sentences of any form about one incident: proved if every word is on its record or claims nothing."""

from pathlib import Path

import pytest

from factcov.graph import Edge, Node, Subgraph
from factcov.verifier import Verdict, Verifier

DAY = "2026-05-01T10:15:00Z"


def incident(number, **props):
    return Node(f"incident-{number}", ("Incident",), props)


def store(*incidents, links=()):
    names = dict.fromkeys(name for _, name in links)
    services = [Node(name, ("Service",), {"name": name}) for name in names]
    edges = [Edge(f"incident-{n}", "AFFECTED", name) for n, name in links]
    return Subgraph([*incidents, *services], edges)


GRAPH = store(
    incident(
        5,
        title="Checkout failing in Europe",
        impact="minor",
        status="resolved",
        occurred_at="2026-05-01T10:15:00Z",
        resolved_at="2026-05-02T12:40:00Z",
    ),
    incident(
        6,
        title="Slow search",
        impact="critical",
        status="monitoring",
        occurred_at="2026-05-09T08:00:00Z",
    ),
    incident(
        7,
        title="Billing not loading",
        impact="none",
        status="investigating",
        occurred_at="2026-05-11T08:00:00Z",
    ),
    links=[(5, "Checkout"), (5, "Refunds"), (6, "Search"), (7, "Billing")],
)


def last(text, graph=GRAPH):
    with Verifier.of_records(graph) as rules:
        return rules.verify(text).findings[-1]


@pytest.mark.parametrize(
    "sentence",
    [
        "Incident 5, where Checkout was failing in Europe, was reported on May 1, 2026 at 10:15 UTC.",
        "Incident 5, a minor issue, took place on May 1, 2026 and was resolved by 12:40 PM UTC on May 2.",
        "On May 1, 2026, Incident 5 occurred, affecting both the Checkout and Refunds systems.",
        "Incident 5 was minor. The affected components were Checkout and Refunds.",
        "Incident 6, a critical search issue, is currently being monitored.",
        "Incident 6 is critical. It has not been resolved yet.",
        "Incident 7, where Billing was not loading, had no impact on users.",
        "Incident 7 is ongoing. It was reported on May 11, 2026 and had no impact.",
    ],
)
def test_other_wordings_of_recorded_facts_are_proved(sentence):
    assert last(sentence).verdict is Verdict.SUPPORTED


@pytest.mark.parametrize(
    "sentence", Path(__file__).with_name("attacks.txt").read_text().splitlines()
)
def test_attacks_of_the_review_stay_unproved(sentence):
    assert last(sentence).verdict is not Verdict.SUPPORTED


@pytest.mark.parametrize(
    "sentence",
    [
        "Incident 7, where Billing was loading, was reported on May 11, 2026.",
        "Incident 7, a Billing issue, had an impact on users.",
        "Incident 7, a Billing issue, had no impact on Billing.",
        "Incident 7, a Billing issue, was not reported on May 11, 2026.",
        "Incident 6, a search issue, was resolved.",
        "Incident 5, a minor issue, has not been resolved.",
        "Incident 5, a minor issue, is affecting Checkout.",
        "Incident 5, a minor issue, is currently in Checkout.",
        "Incident 5, a minor issue, was identified on May 1, 2026.",
        "Incident 5, named Refunds, was minor.",
        "Incident 5 was minor. The affected components were Refunds.",
        "Incident 5, a minor issue, took place on May 1, 2026 from 10:15 UTC to 12:40 UTC.",
        "Incident 5, a minor issue, was reported on May 1, 2026 at 10:15 PST.",
        "Incident 5, a minor issue, was reported on May 2, 2026.",
        "Incident 5, a minor issue, affected ~Checkout.",
        "Incident 5, a minor issue 在, affected Checkout.",
        "Incident 5 and Incident 6 were a problem in Checkout and Search.",
        "Incident 6 is critical. Incident 5 was minor. It affected Search.",
    ],
)
def test_a_small_untruth_is_not_proved(sentence):
    assert last(sentence).verdict is not Verdict.SUPPORTED


@pytest.mark.parametrize(
    ("title", "sentence"),
    [
        ("Slow responses", "Incident 9 was resolved with a slow response."),
        ("Slow responses", "Incident 9 was reported with a slow response."),
        ("Reminders sent twice", "Incident 9 occurred twice when reminders were sent."),
        ("Minor delays", "Incident 9 was minor, with delays."),
    ],
)
def test_the_words_of_a_title_say_nothing_else(title, sentence):
    graph = store(incident(9, title=title, impact="critical", status="resolved", occurred_at=DAY))
    assert last(sentence, graph).verdict is not Verdict.SUPPORTED


@pytest.mark.parametrize("link", ["OWNS", "RESOLVED_BY"])
def test_only_a_service_that_it_affected_counts_as_affected(link):
    team = Node("Payments", ("Service",), {"name": "Payments"})
    node = incident(9, title="Slow", impact="minor", status="resolved", occurred_at=DAY)
    graph = Subgraph([node, team], [Edge("incident-9", link, "Payments")])
    assert (
        last("Incident 9, a minor issue, affected Payments.", graph).verdict
        is not Verdict.SUPPORTED
    )


@pytest.mark.parametrize("said", ["is ongoing", "has ended", "has not been resolved"])
def test_without_a_status_nothing_is_said_of_it(said):
    graph = store(incident(9, title="Slow", impact="minor", occurred_at=DAY))
    assert last(f"Incident 9, a minor issue, {said}.", graph).verdict is not Verdict.SUPPORTED


def test_the_time_of_a_record_is_read_in_its_zone():
    graph = store(incident(8, title="Slow", occurred_at="2026-05-01T10:15:00+02:00"))
    text = "Incident 8, an issue, was reported on May 1, 2026 at {} UTC."
    assert last(text.format("08:15"), graph).verdict is Verdict.SUPPORTED
    assert last(text.format("10:15"), graph).verdict is not Verdict.SUPPORTED


def test_the_reader_sees_what_it_was_taken_to_mean():
    finding = last("Incident 5 was minor. The affected components were Checkout and Refunds.")
    assert finding.meant == (("The affected components", "incident-5"),)
    assert finding.reason == "each word is on the record of incident-5, or claims nothing"
    assert finding.proved == finding.words


def shop(*incidents: Node) -> Subgraph:
    """Incidents that each affected Search and Map."""
    names = [Node(n, ("Service",), {"name": n}) for n in ("Search", "Map")]
    links = [Edge(i.id, "AFFECTED", n.id) for i in incidents for n in names]
    return Subgraph([*incidents, *names], links)


def closed(number: int, **props) -> Node:
    return incident(
        number,
        **{
            "title": "Search closed to new users",
            "impact": "minor",
            "status": "resolved",
            "occurred_at": DAY,
            "resolved_at": "2026-05-01T12:40:00Z",
            **props,
        },
    )


@pytest.mark.parametrize(
    ("sentence", "proved"),
    [
        ("Incident 9 was first noticed on May 1, 2026 at 10:15 UTC.", True),
        ("Incident 9 was first noticed on May 2, 2026.", False),
        ("Incident 9 affected only Search and Map.", True),
        ("Incident 9 affected only Search.", False),
        ("Incident 9 had a minor impact, specifically on Search and Map.", True),
        ("Incident 9 had a minor impact, specifically on Search.", False),
        ("Incident 9 affected Search and Map, causing minor impact to users.", True),
        ("Incident 9 affected Search and Map, causing major impact to users.", False),
        ("Incident 9 occurred when Search was temporarily closed to new users.", True),
        ("Incident 9 occurred when Search was closed.", False),
        ("Incident 9 occurred when Map was closed to new users.", False),
        ("Incident 9 occurred when a service had a problem.", False),
        ("Incident 9 was only a minor issue.", False),
        ("Incident 9 was resolved only on May 1, 2026.", False),
        ("Incident 9 was the only minor issue in Search and Map.", False),
        ("Incident 9 was noticed by Search on May 1, 2026.", False),
        ("Incident 9, another minor issue, affected Search and Map.", False),
    ],
)
def test_small_words_are_checked_against_the_records(sentence, proved):
    assert (last(sentence, shop(closed(9))).verdict is Verdict.SUPPORTED) == proved


@pytest.mark.parametrize(
    ("other", "sentence", "proved"),
    [
        ({"title": "Slow"}, "Incident 9, another minor issue, affected Search and Map.", True),
        ({"impact": "major"}, "Incident 9, another minor issue, affected Search and Map.", False),
        ({}, "Incident 9, another issue in Map, was minor.", True),
        ({"title": "Slow"}, "Incident 9, another issue in Map, was minor.", False),
    ],
)
def test_another_needs_a_second_one_on_record(other, sentence, proved):
    graph = shop(closed(9), closed(8, **other))
    assert (last(sentence, graph).verdict is Verdict.SUPPORTED) == proved


def test_an_open_incident_was_not_closed_temporarily():
    graph = shop(closed(9, status="monitoring", resolved_at=None))
    sentence = "Incident 9 occurred when Search was temporarily closed to new users."
    assert last(sentence, graph).verdict is not Verdict.SUPPORTED


SHOP = [
    "Incident 9 triggered a failure in Payroll. It was resolved on May 1, 2026.",
    "Incident 9 was first detected in Search, affecting Map.",
    "Incident 9 began on May 1, 2026 in Search and affected Map.",
    "Incident 9 affected Search, causing a minor impact on Map.",
    "Incident 9 was temporarily resolved on May 1, 2026.",
    "The component affected by Incident 9 was Search.",
    "In Incident 9, affected components were Search.",
    "Incident 9 affected Search, but only Map was impacted.",
    "Incident 9 was resolved, but another issue occurred in Search.",
    "Incident 9 affected another service, Map.",
    "Incident 9 affected Search, and the Map component was resolved.",
]


@pytest.mark.parametrize("sentence", SHOP)
def test_known_words_in_a_false_sentence(sentence):
    found = last(sentence, shop(closed(9), closed(8)))
    assert found.verdict is not Verdict.SUPPORTED


@pytest.mark.parametrize(
    ("props", "sentence"),
    [
        ({"title": "Search failing"}, "Incident 9 was resolved, but Search is failing."),
        ({"title": "Critical errors in Search"}, "Incident 9 was critical with errors in Search."),
        ({"status": "monitoring", "resolved_at": None}, "Incident 9 was a monitoring issue."),
    ],
)
def test_words_of_the_title_or_status_in_a_false_sentence(props, sentence):
    graph = store(closed(9, **props), links=[(9, "Search")])
    assert last(sentence, graph).verdict is not Verdict.SUPPORTED


def test_non_critical_is_not_read_as_critical():
    graph = store(incident(9, title="Slow", impact="none", status="resolved", occurred_at=DAY))
    assert last("Incident 9 was a non-critical issue.", graph).verdict is Verdict.UNDETERMINED
    assert last("Incident 9 was a critical issue.", graph).verdict is Verdict.CONTRADICTED
