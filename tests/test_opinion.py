"""The second opinion: which sentences a model is asked about, and which of its approvals count."""

import json
import shlex
import sys

import pytest

from factcov import opinion
from factcov.cli import main
from factcov.graph import Edge, Node, Subgraph
from factcov.verifier import Verdict, Verifier


def incident(number, **props):
    return Node(f"incident-{number}", ("Incident",), props)


GRAPH = Subgraph(
    [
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
        *(Node(name, ("Service",), {"name": name}) for name in ("Checkout", "Refunds", "Search")),
    ],
    [
        Edge("incident-5", "AFFECTED", "Checkout"),
        Edge("incident-5", "AFFECTED", "Refunds"),
        Edge("incident-6", "AFFECTED", "Search"),
    ],
)


def doubt(sentence):
    with Verifier.of_records(GRAPH) as rules:
        [finding] = rules.verify(sentence).findings
    assert finding.verdict is not Verdict.SUPPORTED, "the rules prove it, so nobody is asked"
    return opinion.doubt(GRAPH, finding)


@pytest.mark.parametrize(
    "sentence",
    [
        "Incident 5, where Checkout was failing in Europe, was reported on May 1, 2026 at 10:15 UTC.",
        "Incident 5, a minor issue, was first seen on 1 May 2026.",
    ],
)
def test_other_wordings_of_recorded_facts_reach_the_model(sentence):
    assert doubt(sentence) is None


@pytest.mark.parametrize(
    ("sentence", "why"),
    [
        ("Incident 5, a problem, was reported on May 2, 2026.", "May 2, 2026"),  # it ended then
        ("Incident 5, a problem, was reported on May 1, 2026 at 12:40 UTC.", "12:40"),
        ("Incident 5, a problem, was reported on May 3, 2026.", "May 3, 2026"),
        ("Incident 5, a critical problem, was reported on May 1, 2026.", "disagree"),
        ("Incident 5, a problem with Search, was reported on May 1, 2026.", "Search"),
        ("Incident 5, a problem with Payroll, was reported on May 1, 2026.", "Payroll"),
        ("Incident 5, a problem for 5 people, was reported on May 1, 2026.", '"5"'),
        ("Incident 5, a problem for two people, was reported on May 1, 2026.", "two"),
        ("Incident 5, a problem caused by a typo, was reported on May 1, 2026.", "caused"),
        ("Incident 5, a problem that is not over, was reported on May 1, 2026.", "not"),
        ("Incident 5, a problem that didn't last, was reported on May 1, 2026.", "n't"),
        ("Incident 5 and Incident 6 were problems on May 1, 2026.", "one incident"),
        ("Incident 6, a problem, was resolved on May 9, 2026.", ""),  # it is not over
        (
            "Incident 5, a problem that annoyed engineers during lunch, was reported on May 1, 2026.",
            "no record has these words",
        ),
    ],
)
def test_one_wrong_or_invented_part_keeps_a_sentence_from_the_model(sentence, why):
    assert why in (doubt(sentence) or pytest.fail("the model would be asked"))


SENTENCE = "Incident 5, a minor issue, was first seen on 1 May 2026."


def opinions(answer, report=SENTENCE):
    asked = []

    def ask(questions):
        asked.append([json.loads(q) for q in questions])
        return [answer(q) for q in asked[-1]]

    return list(opinion.second_opinion(GRAPH, report, ask)), asked


def test_an_approval_counts_if_every_changed_fact_ends_it():
    [said], asked = opinions(
        lambda q: "impact: minor" in q["records"] and "2026-05-01T10" in q["records"]
    )
    assert said.approved
    assert said.reason == "approved, and taken back for 2 of 2 changed facts"
    assert [len(a) for a in asked] == [1, 2]


def test_an_approval_that_survives_a_change_does_not_count():
    [said], _ = opinions(lambda q: "impact: minor" in q["records"])  # it ignores the day
    assert not said.approved
    assert "still approves it after a change: incident-5 occurred_at" in said.reason
    [said], _ = opinions(lambda q: True)
    assert not said.approved


def test_a_time_that_the_sentence_does_not_state_is_not_changed():
    # It ended on the day it began, and the sentence is about the beginning.
    times = {"occurred_at": "2026-05-01T08:00:00Z", "resolved_at": "2026-05-01T09:00:00Z"}
    node = incident(7, title="Slow", **times)
    asked = []

    def ask(questions):
        asked.append([json.loads(q)["records"] for q in questions])
        return ["occurred_at: 2026-05-01" in records for records in asked[-1]]

    report = "Incident 7, a nuisance, was reported on May 1, 2026."
    [said] = opinion.second_opinion(Subgraph([node]), report, ask)
    assert said.approved
    assert len(asked[1]) == 1


def test_a_model_that_says_no_is_not_asked_again():
    [said], asked = opinions(lambda q: False)
    assert not said.approved
    assert len(asked) == 1


def test_nobody_is_asked_about_proved_or_doubtful_sentences():
    said, asked = opinions(
        lambda q: pytest.fail("asked"),
        "Incident 5 occurred on May 1, 2026 at 10:15 UTC. It was caused by a typo.",
    )
    assert asked == []
    assert [(o.sentence, o.approved) for o in said] == [(1, False)]


def test_the_command_shows_an_opinion_and_still_says_not_proved(tmp_path, capsys):
    report = tmp_path / "report.md"
    # The sample outage 7 began on 27 November 2026.
    report.write_text("Outage 7, a nuisance, was first seen on 27 November 2026.")
    body = (
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    seen = 'occurred_at: 2026-11-27' in json.loads(line)['records']\n"
        "    print('supported' if seen else 'not supported')\n"
    )
    command = shlex.join([sys.executable, "-c", body])
    code = main(["check", str(report), "--second-opinion", command])
    said = capsys.readouterr().out
    assert "AI opinion: supported (approved, and taken back for 1 of 1 changed facts)" in said
    assert not said.startswith("proved")
    assert main(["check", str(report), "--json", "--second-opinion", command]) == code
    [sentence] = json.loads(capsys.readouterr().out)["sentences"]
    assert sentence["ai_opinion"]["approved"]
    assert sentence["verdict"] != "supported"
