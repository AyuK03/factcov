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
