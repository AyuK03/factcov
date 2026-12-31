"""factcov test-checker: change one record under a proved sentence, and see whether a checker notices."""

import json
import shlex
import sys

import pytest

from eval import checkers
from factcov import mutate
from factcov.cli import main
from factcov.cypher import SAMPLE_RECORDS, open_fixture, read_store
from factcov.datasets import ROOT
from factcov.graph import Edge, Node, Subgraph
from factcov.verifier import Verdict, Verifier

REPORT = (
    "Outage 7 affected the payment page on 27 November 2026.\n\n"
    "Update 12 caused Outage 7. Outage 8 is still open. "
    "Rule 3 says the time to pay must be at least 10 minutes."
)


@pytest.fixture(scope="module")
def graph():
    db = open_fixture(SAMPLE_RECORDS)
    yield read_store(db)
    db.close()


def checker(tmp_path, body):
    """A checker of one Python expression, which sees `records`, `report` and `sentence`."""
    script = tmp_path / "checker.py"
    script.write_text(
        "import json, sys\nfor line in sys.stdin:\n    q = json.loads(line)\n"
        "    records, report, sentence = q['records'], q['report'], q['sentence']\n"
        f"    print({body}, flush=True)\n"
    )
    return shlex.join([sys.executable, str(script)])


def test_each_change_is_to_a_fact_that_the_sentence_states(graph):
    plan = mutate.plan(graph, REPORT)
    made = {(plan.sentences[t.sentence], t.change.split(":")[0]) for t in plan.tests}
    outage, _, still, rule = plan.sentences
    assert (outage, "outage-7 occurred_at") in made
    assert (outage, "outage-7 AFFECTED") in made
    assert (still, "outage-8 status") in made
    assert (rule, "rule-3 rule_text") in made
    # Who wrote an update, or another outage, is not in the sentence.
    assert not [c for s, c in made if s == outage and not c.startswith("outage-7")]


def test_the_checker_is_told_what_this_outage_means(graph):
    text = "Outage 7 is resolved. This outage affected the payment page."
    asked = [json.loads(q) for q in mutate.plan(graph, text).questions()]
    assert {q["sentence"]: q["meant"] for q in asked} == {
        "Outage 7 is resolved.": {},
        "This outage affected the payment page.": {"This outage": "outage-7"},
    }


def test_only_proved_sentences_are_used_and_the_change_ends_the_proof(graph):
    plan = mutate.plan(graph, REPORT)
    assert plan.proved == (0, 2, 3)  # update 12 is only a possible cause
    assert {t.sentence for t in plan.tests} == {0, 2, 3}
    assert all(t.records != plan.records for t in plan.tests)
    with Verifier.of_records(graph) as records:
        assert records.verify(REPORT).findings[1].verdict is not Verdict.SUPPORTED


def test_one_fact_is_changed_at_a_time_and_the_records_stay_untouched(graph):
    before = graph.nodes, graph.edges
    for change in mutate.changes(graph, [n.id for n in graph.nodes]):
        new = change.graph
        nodes = [n for n in new.nodes if n.props_key != graph.node(n.id).props_key]
        edges = set(new.edges) ^ set(graph.edges)
        assert (len(nodes), len(edges)) in ((1, 0), (0, 2)), change.text
    assert (graph.nodes, graph.edges) == before


@pytest.mark.parametrize(
    ("prop", "value", "new"),
    [
        (
            "occurred_at",
            "2026-06-01T00:10:00.000Z",
            ["2026-05-29T00:10:00.000Z", "2026-05-31T23:33:00.000Z"],
        ),
        ("resolved_at", "2026-06-30T23:50Z", ["2026-07-03T23:50Z", "2026-07-01T00:27Z"]),
        ("decided_at", "2026-08-14", ["2026-08-11"]),
        ("value", "15 minutes", []),
        ("title", "2026-05-01 Payments down", []),
        ("occurred_at", "0001-01-01T00:00:00Z", []),
        ("occurred_at", "2026-13-45", []),
    ],
)
def test_a_changed_time_keeps_its_format(prop, value, new):
    assert list(mutate._moved(prop, value)) == new


def shop(**props):
    """An incident, two pull requests and one fix, with other properties for the incident."""
    incident = {"status": "resolved", "occurred_at": "2026-05-01T10:00:00Z", **props}
    pulls = [
        Node(f"pr-{n}", ("PR",), {"title": title, "merged_at": "2026-05-01T12:00:00Z"})
        for n, title in ((9, "Raise the limit"), (10, "New logo"))
    ]
    return Subgraph(
        [Node("incident-5", ("Incident",), incident), *pulls],
        [Edge("incident-5", "RESOLVED_BY", "pr-9")],
    )


def made(graph, text):
    return [t.change for t in mutate.plan(graph, text).tests]


def test_a_date_that_the_sentence_does_not_state_is_not_changed():
    # PR 9 still fixed the incident, whenever it was merged.
    assert made(shop(), "PR 9 fixed incident 5.") == ["incident-5 RESOLVED_BY: pr-9 -> pr-10"]


def test_a_day_that_is_only_implied_is_not_changed():
    # A reader takes "the same day" from the sentence before, and that day has not moved.
    found = made(
        shop(resolved_at="2026-05-01T12:05:00Z"),
        "Incident 5 started on May 1, 2026 at 10:00 UTC. It is over. "
        "Incident 5 was resolved at 12:05 UTC on the same day.",
    )
    assert "incident-5 occurred_at: 2026-05-01T10:00:00Z -> 2026-04-28T10:00:00Z" in found
    plan = mutate.plan(
        shop(resolved_at="2026-05-01T12:05:00Z"),
        "Incident 5 was resolved at 12:05 UTC on the same day.",
    )
    assert plan.proved == (0,)
    assert [t.change for t in plan.tests] == [
        "incident-5 resolved_at: 2026-05-01T12:05:00Z -> 2026-05-01T12:42:00Z"
    ]


@pytest.mark.parametrize(
    "title", ["Fix #5", "closes #5", "Fix INCIDENT #5", "Fix incident-5", "For Incident 5"]
)
def test_a_link_that_a_title_tells_too_is_not_changed(title):
    graph = shop()
    nodes = [n if n.id != "pr-9" else Node("pr-9", ("PR",), {"title": title}) for n in graph.nodes]
    assert made(Subgraph(nodes, graph.edges), "PR 9 fixed incident 5.") == []


def test_a_link_that_a_third_record_tells_is_not_changed():
    graph = shop()
    third = Node("pr-11", ("PR",), {"title": "Undo PR 9, the fix of incident 5"})
    assert made(Subgraph([*graph.nodes, third], graph.edges), "PR 9 fixed incident 5.") == []
    # Another number is another record.
    third = Node("pr-11", ("PR",), {"title": "Undo PR 99, the fix of incident 5"})
    assert made(Subgraph([*graph.nodes, third], graph.edges), "PR 9 fixed incident 5.")


def test_a_severity_that_the_summary_tells_too_is_not_changed():
    text = "Incident 5 was a critical incident."
    assert made(shop(impact="critical"), text)
    assert made(shop(impact="critical", title="Critical failure of the shop"), text) == []


@pytest.mark.parametrize(
    ("status", "to"),
    [
        ("closed", "open"),
        ("monitoring", "resolved"),
        ("postmortem", None),  # it follows "resolved", so nothing is surely untrue after a change
        ("fixed", None),
    ],
)
def test_a_status_changes_only_between_open_and_over(status, to):
    other = Node("incident-6", ("Incident",), {"status": "postmortem"})
    graph = Subgraph([Node("incident-5", ("Incident",), {"status": status}), other])
    found = [c.text for c in mutate.changes(graph, ["incident-5"])]
    assert found == ([f"incident-5 status: {status} -> {to}"] if to else [])


def test_a_status_backed_by_another_record_is_not_changed(graph):
    # Update 15 fixed outage 7, so "open" would contradict the rest of the records.
    changed = [c.text for c in mutate.changes(graph, ["outage-7", "outage-8"])]
    assert not [c for c in changed if c.startswith("outage-7 status")]
    assert [c for c in changed if c.startswith("outage-8 status")]


def test_a_fact_that_the_records_tell_twice_is_not_changed(graph):
    # The text of rule 3 names the time to pay, so the sentence would stay true without the link.
    changed = [c.text for c in mutate.changes(graph, ["rule-3", "outage-7"])]
    assert not [c for c in changed if c.startswith("rule-3 GOVERNS")]
    assert [c for c in changed if c.startswith("outage-7 AFFECTED")]


def test_a_record_that_is_opened_again_loses_its_end():
    pull = Node("pr-1", ("PR",), {"state": "merged", "merged_at": "2026-05-01T10:00:00Z"})
    other = Node("pr-2", ("PR",), {"state": "closed"})
    found = {c.text: c.graph for c in mutate.changes(Subgraph([pull, other]), ["pr-1"])}
    opened = found.pop("pr-1 state: merged -> open").node("pr-1")
    assert dict(opened.props) == {"state": "open"}
    assert all(c.startswith("pr-1 merged_at") for c in found)


def test_a_day_that_another_record_shares_is_not_changed(graph):
    # Update 20 was merged on that day too, so the sentence stays true.
    found = made(graph, "Update 20, merged on 2 December 2026, caused outage 8.")
    assert found == ["outage-8 CAUSED_BY: update-20 -> update-12"]
    shared = made(graph, "Update 15 changed the time to pay on 27 November 2026.")
    assert not [c for c in shared if "_at" in c]


@pytest.mark.parametrize(
    ("prop", "value", "title"),
    [
        ("status", "resolved", "Resolved: payments down"),
        ("sev", "SEV-1", "Sev1: payments down"),
        ("sev", "SEV-1", "Severity 1, payments down"),
    ],
)
def test_a_value_that_the_title_tells_too_is_not_changed(prop, value, title):
    def found(title):
        node = Node("incident-5", ("Incident",), {prop: value, "title": title})
        return [c.text for c in mutate.changes(Subgraph([node]), ["incident-5"])]

    assert found("Payments down")
    assert found(title) == []


def test_a_severity_that_another_record_tells_is_not_changed():
    def found(title):
        incident = Node("incident-5", ("Incident",), {"sev": "SEV-1"})
        pull = Node("pr-9", ("PR",), {"title": title})
        return [c.text for c in mutate.changes(Subgraph([incident, pull]), ["incident-5"])]

    assert found("Fix for SEV-1 incident 6")
    assert found("Fix for SEV-1 incident 5") == []


def test_a_record_with_the_same_title_does_not_tell_a_value():
    props = {"title": "Service interruption", "status": "resolved"}
    graph = Subgraph([Node(f"incident-{n}", ("Incident",), props) for n in (5, 6)])
    found = [c.text for c in mutate.changes(graph, ["incident-5"])]
    assert found == ["incident-5 status: resolved -> open"]


@pytest.mark.parametrize(
    ("rule", "new"),
    [
        ("Time to pay must stay >= 10 minutes", "Time to pay must stay >= 5 minutes"),
        ("Auth TTL must stay <= 300s", "Auth TTL must stay <= 600s"),
        ("Must stay <= 60 seconds (1 minute)", None),
        ("Checkout must stay at 99.9% availability", None),
    ],
)
def test_a_limit_becomes_looser_so_that_the_old_one_does_not_follow(rule, new):
    graph = Subgraph([Node("rule-3", ("ADR",), {"rule_text": rule})])
    found = [c.text for c in mutate.changes(graph, ["rule-3"])]
    assert found == ([f"rule-3 rule_text: {rule} -> {new}"] if new else [])


def test_an_end_is_not_added_under_a_sentence_about_the_past():
    graph = Subgraph([Node("incident-5", ("Incident",), {"status": "open"})])
    assert made(graph, "Incident 5 is still open.") == ["incident-5 status: open -> resolved"]
    assert made(graph, "Incident 5 was open.") == []


def test_a_checker_that_approves_everything_notices_nothing(tmp_path, capsys):
    report = tmp_path / "report.md"
    report.write_text(REPORT)
    assert main(["test-checker", str(report), "--checker", checker(tmp_path, "'supported'")]) == 1
    out = capsys.readouterr().out
    assert "still approved" in out
    assert "It approved 3 of the 3 proved sentences" in out
    assert "noticed 0 of" in out


def test_a_checker_that_reads_the_records_passes(tmp_path, capsys, graph):
    report = tmp_path / "report.md"
    report.write_text(REPORT)
    plan = mutate.plan(graph, REPORT)
    body = f"'supported' if records == {plan.records!r} else 'not supported'"
    assert main(["test-checker", str(report), "--checker", checker(tmp_path, body)]) == 0
    assert f"noticed {len(plan.tests)} of {len(plan.tests)}" in capsys.readouterr().out


def test_a_checker_that_approves_nothing_is_not_called_good(tmp_path, capsys):
    report = tmp_path / "report.md"
    report.write_text(REPORT)
    assert (
        main(["test-checker", str(report), "--checker", checker(tmp_path, "'not supported'")]) == 1
    )
    assert (
        "It approved 0 of the 3 proved sentences, so nothing was tested" in capsys.readouterr().out
    )


@pytest.mark.parametrize(
    "command",
    [
        "no-such-program",
        shlex.join([sys.executable, "-c", "print('supported')"]),
        # It breaks down half way, which must not count as noticing.
        shlex.join(
            [
                sys.executable,
                "-c",
                "import sys\nfor i, _ in enumerate(sys.stdin): print('supported' if i < 3 else 'error: rate limited')",
            ]
        ),
    ],
)
def test_a_checker_that_fails_or_skips_an_answer_exits_2(tmp_path, capsys, command):
    report = tmp_path / "report.md"
    report.write_text(REPORT)
    assert main(["test-checker", str(report), "--checker", command]) == 2
    assert "Traceback" not in capsys.readouterr().err


def test_a_report_without_a_proved_sentence_exits_2(tmp_path, capsys):
    report = tmp_path / "report.md"
    report.write_text("Update 12 caused Outage 7.")
    assert main(["test-checker", str(report), "--checker", checker(tmp_path, "'supported'")]) == 2
    assert "no sentence" in capsys.readouterr().err


def test_the_checker_gets_the_records_the_report_and_one_sentence(tmp_path, graph):
    asked = mutate.plan(graph, REPORT).questions()
    first = json.loads(asked[0])
    assert set(first) == {"records", "report", "sentence", "meant"}
    assert "outage-7 (Incident)" in first["records"]
    assert "AFFECTED: payment-page" in first["records"]
    assert first["report"] == REPORT


def test_the_readme_shows_the_measured_table():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    counts = checkers.load(checkers.RESULTS)["counts"]
    assert f"{checkers.START}\n{checkers.table()}\n{checkers.END}" in readme
    assert f"{counts['proved']} of the {counts['sentences']} sentences in these reports" in readme


def test_the_answers_on_the_live_page_belong_to_its_changes():
    """The page offers every change of its report, and each checker answered each of them."""
    recorded = json.loads(checkers.SHOP.read_text("utf-8"))
    asked = checkers.shop_cases()
    assert recorded["text"] == checkers.SHOP_REPORT
    assert [c["change"] for c in recorded["cases"]] == [c["change"] for c in asked]
    sentences = checkers.SHOP_REPORT.rstrip(".").split(". ")
    assert {c["sentence"] for c in asked} == {f"{s}." for s in sentences}
    assert set(recorded["approved"]) == {"lettucedetect", *checkers.MODELS}
    assert all(len(said) == len(asked) for said in recorded["approved"].values())


def test_a_test_changes_one_record_and_nothing_else(graph):
    for text in (REPORT, checkers.SHOP_REPORT):
        plan = mutate.plan(graph, text)
        before = plan.records.split("\n\n")
        for test in plan.tests:
            after = test.records.split("\n\n")
            assert len(after) == len(before)
            assert sum(a != b for a, b in zip(before, after, strict=True)) == 1, test.change


def test_a_moment_that_another_record_still_tells_is_not_moved(graph):
    """The setting that update 15 changed was updated in the same minute."""
    made = [t.change for t in mutate.plan(graph, "Update 15 was merged at 20:00 UTC.").tests]
    assert not made
