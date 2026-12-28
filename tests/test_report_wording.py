"""How local models word reports about incidents and changes, and the same sentences made false."""

import pytest

from factcov.explorer import checker, coloured


def node(i, label, **props):
    return {"id": i, "labels": [label], "props": props}


def edge(src, rel, dst):
    return {"src": src, "rel": rel, "dst": dst, "props": {}}


GRAPH = {
    "nodes": [
        node("Search", "Service", name="Search"),
        node("Login", "Service", name="Login"),
        node("Mobile App", "Service", name="Mobile App"),
        node(
            "incident-1",
            "Incident",
            title="Elevated error rates",
            impact="major",
            status="resolved",
            occurred_at="2026-03-08T10:49:00Z",
            resolved_at="2026-03-08T15:35:00Z",
        ),
        node(
            "incident-2",
            "Incident",
            title="Slow responses",
            impact="minor",
            status="investigating",
            occurred_at="2026-03-09T23:10:00Z",
        ),
        node(
            "incident-3",
            "Incident",
            title="Errors in Login",
            impact="critical",
            status="monitoring",
            occurred_at="2026-03-10T23:50:00Z",
            resolved_at="2026-03-11T01:20:00Z",
        ),
        node("@ann", "Person", name="ann"),
        node("@bob", "Person", name="bob"),
        node(
            "pr-12", "PR", title="Fix the pager", state="merged", merged_at="2026-03-05T09:00:00Z"
        ),
        node("pr-13", "PR", title="Fix colours", state="merged", merged_at="2026-03-06T09:00:00Z"),
        node(
            "issue-5",
            "Issue",
            title="The pager hangs",
            state="closed",
            opened_at="2026-03-01T08:00:00Z",
            closed_at="2026-03-05T09:01:00Z",
        ),
        node("src/pager.py", "File", path="src/pager.py"),
    ],
    "edges": [
        edge("incident-1", "AFFECTED", "Search"),
        edge("incident-1", "AFFECTED", "Mobile App"),
        edge("incident-2", "AFFECTED", "Login"),
        edge("incident-3", "AFFECTED", "Login"),
        edge("@ann", "WROTE", "pr-12"),
        edge("@bob", "WROTE", "pr-13"),
        edge("@bob", "REPORTED", "issue-5"),
        edge("issue-5", "RESOLVED_BY", "pr-12"),
        edge("pr-12", "MODIFIED", "src/pager.py"),
    ],
}
TRUE = [
    "Lastly, Incident 1 involved elevated error rates in the Search and Mobile App components.",
    "Incident 1 began at 10:49 UTC on March 8th and lasted until 15:35 UTC on the same day.",
    "The first incident, Incident 1, had a major impact.",
    "Incident 1 started on 2026-03-08 at 10:49 AM UTC and was resolved at 3:35 PM UTC.",
    "Incident 1 had a major impact.",
    "Incident 3, errors in Login, started on March 10, 2026, at 23:50 UTC.",
    "Incident 3 began on March 10th at 23:50 UTC and was resolved by 01:20 UTC the next day.",
    'Incident 3, named "Errors in Login," occurred on March 10, 2026.',
    "Incident 1 was resolved on March 8th.",
    "Incident 2 is still under investigation.",
    "Incident 1 took place on the 8th of March 2026, starting at 10:49 UTC.",
    "Incident 1 occurred on 2026-03-08 from 10:49 UTC to 15:35 UTC.",
    "Incident 3 occurred on 2026-03-10 from 23:50 UTC to 01:20 UTC on 2026-03-11.",
    "Incident 1, which occurred on March 8th, was characterized by elevated error rates.",
    "Incident 2, known as Slow responses, was a minor issue.",
    "Incident 2, a slow response issue, started on March 9, 2026.",
    "Issue 5 was opened by @bob on 2026-03-01.",
    "Issue 5 was fixed by @ann in PR 12.",
    "@ann fixed issue 5 in PR 12.",
    "@ann resolved issue 5.",
    "PR 12 closed issue 5.",
    "Issue 5 was addressed by PR 12.",
    "Issue 5 was closed on 2026-03-05.",
    "@ann opened PR 12.",
    "Incident 1 was major in nature and affected the Search component.",
    "Incident 3 was a critical problem that started on March 10, 2026.",
    "Incident 1 was classified as major.",
    "Incident 2 was a minor outage.",
    "The impact of Incident 2 was minor.",
]
WRONG = [
    "Incident 1 began at 10:49 UTC on March 8th and lasted until 16:35 UTC on the same day.",
    "Incident 1 started on 2026-03-08 at 10:49 PM UTC.",
    "Incident 1 was resolved on March 9th.",
    "Incident 1 had a minor impact.",
    "Incident 1 took place on the 9th of March 2026.",
    "Incident 1 occurred on March 8, 2026, starting at 11:49 UTC.",
    "Incident 1 is still under investigation.",
    "Issue 5 was opened by @ann.",
    "Issue 5 was opened on 2026-03-02.",
    "Issue 5 was closed on 2026-03-06.",
    "Issue 5 was fixed by @bob.",
    "@bob fixed issue 5 in PR 13.",
    "PR 13 closed issue 5.",
    "@ann opened PR 13.",
    "Search caused Incident 1.",
    "Incident 1 was minor in nature.",
    "The impact of Incident 2 was major.",
]
NOT_PROVED = [
    # Said of the wrong place, day or person, or more than the records hold
    "Incident 1 involved elevated error rates in the Search and Login components.",
    "Incident 1 involved elevated error rates only in the Search component.",
    "Incident 1 was due to elevated error rates.",
    "Incident 1 involved slow responses in the Search component.",
    "Incident 3 started at 23:50 UTC and lasted until 01:20 UTC on the same day.",
    "Incident 3 is being investigated.",
    "Incident 2 lasted until March 10th.",
    "Issue 5 was reported by @ann in PR 12.",
    "@ann reviewed issue 5 and closed it in PR 12.",
    "Issue 5 was fixed by @bob in PR 12.",
    "The first incident of the year, Incident 1, had a major impact.",
    "Search was slow until 15:35 UTC, and Incident 1 followed.",
    "Incident 1 was resolved within an hour.",
    "Incident 1 occurred on 2026-03-08 from 10:49 UTC to 15:36 UTC.",
    "Incident 1 occurred on 2026-03-08 from 10:49 UTC to 15:35 UTC on 2026-03-09.",
    "Incident 3 occurred on 2026-03-10 from 23:50 UTC to 01:20 UTC.",
    "Incident 2, which started on March 9, 2026, involved elevated error rates.",
    "Incident 2, a slow response issue for all users, started on March 9, 2026.",
    "Incident 2, a slow issue, started on March 9, 2026.",
    "Incident 1 started on March 8th and was resolved by 15:35 UTC the next day.",
    "Issue 5 was opened by @bob on 2026-03-02.",
    "Incident 3 was more critical.",
    "Incident 3 was critical for the team.",
]
UNCERTAIN = [
    # The words are true or unclear. They must not be called false.
    "For Incident 1, we fixed the code to ensure that the Mobile App works.",
    "PR 12 modified src/pager.py, and it closed issue 5.",
    "Users of Search had errors until 12:00 UTC because of Incident 1.",
    "The cause of Incident 1 was identified as a network problem.",
    "The cause of Incident 1 is unknown, but it is suspected to be Search.",
]


@pytest.fixture(scope="module")
def said():
    with checker(GRAPH) as records:

        def ask(sentence):
            parts = coloured(records, sentence)["parts"]
            (found,) = (p for p in parts if isinstance(p, dict))
            return found["verdict"], found["reason"]

        yield ask


@pytest.mark.parametrize("sentence", TRUE)
def test_common_wording_is_proved(said, sentence):
    verdict, reason = said(sentence)
    assert verdict == "SUPPORTED", reason


@pytest.mark.parametrize("sentence", WRONG)
def test_the_same_wording_made_false_is_refuted(said, sentence):
    verdict, reason = said(sentence)
    assert verdict in {"CONTRADICTED", "UNSUPPORTED"}, reason


@pytest.mark.parametrize("sentence", NOT_PROVED)
def test_what_the_records_do_not_show_is_not_proved(said, sentence):
    verdict, reason = said(sentence)
    assert verdict != "SUPPORTED", reason


@pytest.mark.parametrize("sentence", UNCERTAIN)
def test_what_may_be_true_is_not_called_false(said, sentence):
    verdict, reason = said(sentence)
    assert verdict not in {"CONTRADICTED", "UNSUPPORTED"}, reason


def test_a_made_up_pull_request_is_noticed_even_if_there_are_none():
    nodes = [n for n in GRAPH["nodes"] if n["labels"][0] in {"Incident", "Service"}]
    edges = [e for e in GRAPH["edges"] if e["rel"] == "AFFECTED"]
    with checker({"nodes": nodes, "edges": edges}) as records:
        parts = coloured(records, "Incident 1 was fixed by reverting PR10.")["parts"]
    (found,) = (p for p in parts if isinstance(p, dict))
    assert found["verdict"] == "UNSUPPORTED"
    assert found["reason"] == "PR10 is not in the records"


def read(report):
    with checker(GRAPH) as records:
        return [(f.verdict.value, f.reason) for f in records.verify(report).findings]


ONE = "Incident 1 had a major impact."
MEANT = [
    # The report, and the verdict of its last sentence
    (f"{ONE} This incident affected the Search and Mobile App components.", "SUPPORTED"),
    (f"{ONE} The issue was resolved by 15:35 UTC on the same day.", "SUPPORTED"),
    (f"{ONE} It was a long day. This incident started at 10:49 UTC.", "SUPPORTED"),
    ("Incident 1 began at 10:49 UTC, and the incident was resolved at 15:35 UTC.", "SUPPORTED"),
    ("## Incident 1\n\nThis incident had a major impact.", "SUPPORTED"),
    ("PR 12 closed issue 5. This issue was opened by @bob.", "SUPPORTED"),
    (f"{ONE} The outage started at 10:49 UTC.", "SUPPORTED"),
    (f"{ONE} This incident affected the Login component.", "UNSUPPORTED"),
    (f"{ONE} This incident had a minor impact.", "CONTRADICTED"),
    (f"{ONE} The issue was resolved by 16:35 UTC on the same day.", "CONTRADICTED"),
    (f"{ONE} The root cause of this issue was a bug in the Search component.", "UNSUPPORTED"),
    ("PR 12 closed issue 5. This issue was opened by @ann.", "UNSUPPORTED"),
    ("The first incident, Incident 1, was major. This incident is resolved.", "SUPPORTED"),
    ("Incident 1 was another long incident. This incident is resolved.", "SUPPORTED"),
    ("Incident 2 was minor. Incident 1 followed. This incident was major.", "SUPPORTED"),
]
NOT_MEANT = [
    # Each would be proved if "this incident" were read as the wrong record.
    "This incident had a major impact.",
    f"{ONE}\n\nThis incident had a major impact.",
    f"{ONE} Another incident followed. This incident had a major impact.",
    f"{ONE} The second incident came a day later. This incident had a major impact.",
    f"{ONE} Slow responses came a day later. This incident had a major impact.",
    f"{ONE} Incident 99 followed. This incident had a major impact.",
    f"{ONE}\nLogin outage\nThis incident had a major impact.",
    "Incident 2 was minor and incident 1 followed. This incident had a major impact.",
    f"{ONE} The incident, Incident 2, had a major impact.",
    "Incident 1 was followed by another incident. This incident had a major impact.",
    "Incident 1 came before the third incident. This incident had a major impact.",
    f"{ONE} The incident report had a major impact.",
    f"{ONE} The issue with colours had a major impact.",
    "PR 12 closed issue 5. This incident had a major impact.",
]


@pytest.mark.parametrize("report, verdict", MEANT)
def test_this_incident_is_the_one_named_last(report, verdict):
    assert read(report)[-1][0] == verdict


@pytest.mark.parametrize("report", NOT_MEANT)
def test_this_incident_is_not_guessed(report):
    verdict, reason = read(report)[-1]
    assert verdict != "SUPPORTED", reason


def test_the_result_says_which_incident_was_meant():
    with checker(GRAPH) as records:
        report = records.verify(f"{ONE} This incident had a minor impact.")
    assert [f.meant for f in report.findings] == [(), (("This incident", "incident-1"),)]
    assert report.to_json()["sentences"][1]["meant"] == {"This incident": "incident-1"}
