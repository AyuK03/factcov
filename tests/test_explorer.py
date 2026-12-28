"""What the live page shows: the coloured report, and what a removed link changes. Also the drafts
and the arrow notation of the earlier experiment."""

import json

import pytest

from factcov.answer import graph_draft
from factcov.cli import SAMPLE, open_source
from factcov.compiler import compile_question
from factcov.cypher import SAMPLE_RECORDS, open_fixture
from factcov.datasets import ROOT
from factcov.explorer import checker, coloured, read_all
from factcov.verifier import verify


@pytest.fixture(scope="module")
def sample():
    db = open_fixture()
    yield json.loads(json.dumps(read_all(db)))
    db.close()


@pytest.fixture(scope="module")
def team():
    db = open_source(str(ROOT / "data" / "eng_vault.rl"))
    yield db
    db.close()


@pytest.fixture(scope="module")
def small():
    db = open_fixture()
    yield db
    db.close()


@pytest.fixture(scope="module")
def shop():
    """The records behind the sample report."""
    db = open_fixture(SAMPLE_RECORDS)
    yield json.loads(json.dumps(read_all(db)))
    db.close()


def compiled(db, question):
    return compile_question(db, question, max_tokens=450).to_json()


def check(graph, text, cut=()):
    with checker(graph, cut) as records:
        return coloured(records, text)


def said(result):
    return [p for p in result["parts"] if isinstance(p, dict)]


@pytest.mark.parametrize(
    "text",
    [
        "# Outage\n\n- PR 415 resolved INC-88.\n- It was bad!\n\n1. INC-88 is resolved.\n",
        "INC-88 is resolved. INC-88 is resolved.",
        "",
        "...",
    ],
)
def test_the_parts_put_together_are_the_text(sample, text):
    parts = check(sample, text)["parts"]
    joined = [p if isinstance(p, str) else p["sentence"] for p in parts]
    assert "".join(joined) == text
    for p in (p for p in parts if isinstance(p, dict)):
        assert "".join(words for words, _ in p["phrases"]) == p["sentence"]


def test_the_sample_report_reads_in_everyday_words(shop):
    text = SAMPLE.read_text("utf-8")
    result = check(shop, text)
    assert "".join(p if isinstance(p, str) else p["sentence"] for p in result["parts"]) == text
    apart = {
        w: s["verdict"] for s in said(result) for w, c in s["phrases"] if c in ("no", "unsure")
    }
    assert apart == {
        "nobody had tested": "PARTIAL",
        "caused": "PARTIAL",
        "30 minutes": "CONTRADICTED",
        "is still open": "CONTRADICTED",
    }


@pytest.mark.parametrize(
    ("sentence", "verdict"),
    [
        ("Update 20 caused Outage 8.", "SUPPORTED"),
        ("Update 12 caused Outage 8.", "CONTRADICTED"),
        ("Maya wrote Update 12.", "SUPPORTED"),
        ("Leo wrote Update 12.", "CONTRADICTED"),
        ("The time to pay is 900 seconds.", "SUPPORTED"),
        ("Outage 7 started on 28 November 2026.", "CONTRADICTED"),
        ("Outage 7 affected the search page.", "UNSUPPORTED"),
        ("Outage 7 was fixed by Update 99.", "UNSUPPORTED"),
        ("Update 12 caused Outage 7 by deleting the orders.", "PARTIAL"),
    ],
)
def test_what_a_visitor_may_try_on_the_shop(shop, sentence, verdict):
    (found,) = said(check(shop, sentence))
    assert found["verdict"] == verdict, found["reason"]


def test_a_wrapped_line_and_a_special_hyphen_are_found(sample):
    result = check(sample, "\r\n* PR\u2011415\r\n  resolved INC-88.\r\nEnd")
    assert [p if isinstance(p, str) else p["sentence"] for p in result["parts"]] == [
        "\r\n* ",
        "PR-415 resolved INC-88.",
        "\r\n",
        "End",
    ]


@pytest.mark.parametrize(
    ("sentence", "verdict", "apart"),
    [
        (
            "PR 412 caused INC-88 by deleting the production database, and PR 412 changed jwt_ttl.",
            "PARTIAL",
            {"unsure": ["caused", "deleting the production database"]},
        ),
        (
            "PR 415 resolved INC-88 by raising jwt_ttl to 10 minutes.",
            "CONTRADICTED",
            {"no": ["10 minutes"]},
        ),
        ("PR 412 caused INC-88, a minor SEV-3 incident.", "CONTRADICTED", {"no": ["SEV-3"]}),
        ("PR 412 raised jwt_ttl.", "CONTRADICTED", {"no": ["raised"]}),
        ("INC-88 started on 28 November 2026.", "CONTRADICTED", {"no": ["28 November 2026"]}),
        ("jwt_ttl must stay at or above 300s.", "CONTRADICTED", {"no": ["at or above 300s"]}),
        ("INC-88 was resolved by PR 999.", "UNSUPPORTED", {"no": ["PR 999"]}),
        ("PR 999 broke it.", "UNSUPPORTED", {"no": ["PR 999"]}),
        # No single word is wrong here, so the whole sentence is.
        ("PR 420 resolved INC-88.", "UNSUPPORTED", {"no": ["PR 420 resolved INC-88."]}),
    ],
)
def test_only_the_words_in_question_stand_apart(sample, sentence, verdict, apart):
    (found,) = said(check(sample, sentence))
    assert found["verdict"] == verdict, found["reason"]
    for colour, words in apart.items():
        assert [w for w, c in found["phrases"] if c == colour] == words


@pytest.mark.parametrize(
    ("sentence", "verdict"),
    [
        ("INC-88 started at 02:00 UTC on 29 November 2026.", "SUPPORTED"),
        ("INC-88 started at 03:00 UTC on 29 November 2026.", "CONTRADICTED"),
        ("PR 999 did not cause INC-88.", "UNDETERMINED"),
        ("PR 999 may have caused INC-88.", "UNDETERMINED"),
    ],
)
def test_times_before_dates_and_unknown_records(sample, sentence, verdict):
    (found,) = said(check(sample, sentence))
    assert found["verdict"] == verdict, found["reason"]


def test_open_is_wrong_even_if_no_record_is_open():
    issue = {"id": "issue-7", "labels": ["Issue"], "props": {"state": "closed"}}
    (found,) = said(check({"nodes": [issue], "edges": []}, "issue-7 is still open."))
    assert found["verdict"] == "CONTRADICTED"


def test_a_severity_in_words_does_not_stop_the_check():
    incident = {"id": "INC-7", "labels": ["Incident"], "props": {"sev": "major"}}
    (found,) = said(check({"nodes": [incident], "edges": []}, "INC-7 was a SEV-1 incident."))
    assert found["verdict"] == "UNDETERMINED"


def test_removing_a_link_takes_the_proof_away(shop):
    text = SAMPLE.read_text("utf-8")
    whole, link = check(shop, text), ["update-12", "MODIFIED", "time-to-pay"]
    without = check(shop, text, [link])
    changed = [
        a["sentence"][:16]
        for a, b in zip(said(whole), said(without), strict=True)
        if a["verdict"] != b["verdict"]
    ]
    assert changed == ["Update 12 cut th", "Update 12 caused"]
    assert without["coverage"] < whole["coverage"]
    assert check(shop, text) == whole


@pytest.mark.parametrize(
    ("question", "relation", "count"),
    [
        ("What does frontend depend on?", "depends on", 3),
        ("What did pr-330 modify?", "modified", 1),
        ("Who owns checkoutservice?", "owns", 1),
    ],
)
def test_the_answer_states_the_relationship_the_question_asks_about(
    team, question, relation, count
):
    """D-069: links of the type the question names come first, in the prompt and in the draft."""
    lines = graph_draft(compiled(team, question)).strip().split("\n")
    assert len(lines) >= count and all(relation in line for line in lines)


@pytest.mark.parametrize(
    ("sentence", "verdict"),
    [
        ("[N164] Service:frontend --DEPENDS_ON--> [N747] Service:adservice (tier=p2)", "SUPPORTED"),
        ("[N747] Service:adservice --DEPENDS_ON--> [N164] Service:frontend", "UNSUPPORTED"),
        ("[N164] Service:frontend --OWNS--> [N747] Service:adservice", "UNSUPPORTED"),
        ("[N747] Service:adservice <--DEPENDS_ON-- [N164] Service:frontend", "UNDETERMINED"),
        (
            "[N164] Service:frontend --DEPENDS_ON--> [N747] Service:adservice (tier=p0)",
            "CONTRADICTED",
        ),
        ("Service frontend [N164] depends on Service adservice [N747] (tier=p0).", "CONTRADICTED"),
        ("Service frontend [N164] depends on Service adservice [N747] (tier=p2).", "SUPPORTED"),
    ],
)
def test_a_link_copied_in_the_prompts_notation_is_checked(team, sentence, verdict):
    """D-070: small models copy the prompt's arrows; the direction and the values still count."""
    compilation = compiled(team, "What does frontend depend on?")
    assert verify(sentence, compilation).findings[0].verdict == verdict
    with checker(read_all(team)) as records:
        assert records.check(sentence).verdict == verdict


@pytest.mark.parametrize(
    ("store", "question"),
    [
        ("small", "Which PR caused INC-88?"),
        ("small", "Which policy governs jwt_ttl?"),
        ("team", "Which PR caused inc-104?"),
        ("team", "What does frontend depend on?"),
        ("team", "Who owns checkoutservice?"),
    ],
)
def test_no_line_of_a_prompt_is_called_false(request, store, question):
    """D-070: a model that copies the prompt word for word says nothing wrong."""
    compilation = compiled(request.getfixturevalue(store), question)
    assert compilation["edges"]
    for line in compilation["ir"].strip().split("\n")[1:]:
        assert verify(line, compilation).ok, line
