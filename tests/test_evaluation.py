"""The tools of the final test (docs/EVALUATION.md), on an invented status page."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from eval.proof import records, score, systems
from eval.proof.__main__ import draw, label_page, left_out

PAGE = json.loads((ROOT / "tests/fixtures/status_page.json").read_text(encoding="utf-8"))


def test_the_graph_and_the_text_of_an_excerpt_say_the_same():
    graph = records.status_page(PAGE)
    for excerpt in records.incident_excerpts(graph, 5, seed=1):
        incidents = [n for n in excerpt["graph"]["nodes"] if n["labels"] == ["Incident"]]
        assert len(incidents) == records.INCIDENTS
        for n in incidents:
            number, p = n["id"].split("-")[1], n["props"]
            block = next(
                b for b in excerpt["text"].split("\n\n") if b.startswith(f"Incident {number}\n")
            )
            services = [e["dst"] for e in excerpt["graph"]["edges"] if e["src"] == n["id"]]
            assert f"affected components: {', '.join(services)}" in block
            assert f"name: {p['title']}\nimpact: {p['impact']}\nstatus: {p['status']}" in block
            assert p["occurred_at"][:10] in block
            assert ("resolved: not yet" in block) == ("resolved_at" not in p)


def test_incidents_are_numbered_from_the_oldest():
    graph = records.status_page(PAGE)
    times = [n["props"]["occurred_at"] for n in graph["nodes"] if n["labels"] == ["Incident"]]
    assert times == sorted(times)


def test_nobody_is_named():
    graph = {
        "nodes": [
            {"id": "@real", "labels": ["Person"], "props": {"name": "real"}},
            {"id": "pr-1", "labels": ["PR"], "props": {}},
        ],
        "edges": [{"src": "@real", "rel": "WROTE", "dst": "pr-1", "props": {}}],
    }
    changed = records.without_names(graph)
    assert "real" not in json.dumps(changed)
    assert changed["edges"][0]["src"] == changed["nodes"][0]["id"] == "@dev-1"


def test_factcov_reads_a_true_and_a_false_sentence_of_an_excerpt():
    excerpt = records.incident_excerpts(records.status_page(PAGE), 1, seed=1)[0]
    n = next(n for n in excerpt["graph"]["nodes"] if n["labels"] == ["Incident"])
    number, p = n["id"].split("-")[1], n["props"]
    start = f"Incident {number} started on"
    good, bad = systems.factcov(
        excerpt["graph"], [f"{start} {p['occurred_at'][:10]}.", f"{start} 2020-01-01."]
    )
    assert good["proved"] and not good["refuted"]
    assert bad["refuted"] and not bad["proved"]


def test_word_match_wants_every_word_in_the_records():
    text = "Incident 4\nname: Slow search"
    good, bad = systems.word_match(text, ["Incident 4 was a slow search.", "Incident 4 was a bug."])
    assert good["proved"]
    assert not bad["proved"]
    assert "bug" not in "".join("Incident 4 was a bug."[a:b] for a, b in bad["green"])


def test_only_sentences_that_name_a_record_are_drawn():
    assert left_out("Incident 4 was slow.") is None
    assert left_out("It was slow.") == "names no record by its number"
    assert left_out("Incident 4:") == "not a full sentence"
    reports = [{"report": " ".join(f"Incident {i} was slow." for i in range(9)) + " It ended."}]
    drawn, out = draw(reports, 3, seed=1)
    assert len(drawn) == 3
    assert out == {
        "names no record by its number": 1,
        "over 5 of one report": 4,
        "usable, but not drawn": 2,
    }
    assert draw(reports, 3, seed=1) == (drawn, out)


def test_a_sentence_cannot_break_the_label_page():
    page = label_page([{"id": "a", "sentence": "</script><b>x", "records": "r"}], "first")
    data = page.split('id="data">')[1].split("</script>")[0]
    assert json.loads(data)["cases"][0]["sentence"] == "</script><b>x"


def test_wilson_agrees_with_published_values():
    # Newcombe (1998), table I: 81 of 263, and 0 of 20
    assert score.wilson(81, 263) == pytest.approx((0.2553, 0.3662), abs=1e-4)
    assert score.wilson(0, 20) == pytest.approx((0.0, 0.1611), abs=1e-4)


def test_scores_count_the_right_sentences():
    cases = [{"id": i, "sentence": "Incident 4 was slow."} for i in "abcde"]
    labels = {
        "a": {"label": "true", "marked": []},
        "b": {"label": "true", "marked": []},
        "c": {"label": "wrong", "marked": [3]},
        "d": {"label": "added", "marked": [1, 3]},
        "e": {"label": "unclear", "marked": []},
    }
    everything, nothing = [[0, 20]], []
    said = [
        {"proved": True, "refuted": False, "green": everything},
        {"proved": False, "refuted": True, "green": nothing},
        {"proved": True, "refuted": False, "green": everything},
        {"proved": False, "refuted": False, "green": [[0, 11]]},  # "Incident 4 "
        {"proved": True, "refuted": False, "green": everything},
    ]
    found = score.score(cases, labels, said)
    assert (found["bad_proved"]["count"], found["bad_proved"]["of"]) == (1, 2)
    assert (found["true_proved"]["count"], found["true_proved"]["of"]) == (1, 2)
    assert (found["true_refuted"]["count"], found["true_refuted"]["of"]) == (1, 2)
    assert found["unclear"] == 1
    left = found["marked_words_left_green"]
    assert (left["count"], left["of"]) == (2, 3)  # "slow" in c, "4" in d


def test_a_target_is_settled_only_by_the_whole_interval():
    def result(bad, true):
        return {"bad_proved": score.share(*bad), "true_proved": score.share(*true)}

    assert [*score.targets(result((0, 100), (90, 100))).values()] == ["met", "met"]
    assert [*score.targets(result((2, 100), (52, 100))).values()] == ["not settled", "not settled"]
    assert [*score.targets(result((20, 100), (20, 100))).values()] == ["missed", "missed"]


def test_agreement_leaves_out_what_only_one_person_labelled():
    first = {i: {"label": x} for i, x in zip("abcde", ["true", "true", "wrong", "wrong", "added"])}
    second = {i: {"label": x} for i, x in zip("abcd", ["true", "wrong", "wrong", "wrong"])}
    # Worked by hand: 3 of 4 agree, chance is 1/2 * 1/4 + 1/2 * 3/4 = 1/2
    assert score.agreement(first, second) == {"sentences": 4, "raw": 0.75, "kappa": 0.5}
