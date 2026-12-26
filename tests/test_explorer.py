"""The live explorer: its examples, its tricks, and the questions a visitor is likely to type."""

import json
from pathlib import Path

import pytest

from factcov.cli import open_source
from factcov.compiler import compile_question
from factcov.explorer import BUDGET, ask, checker, read_all
from factcov.verifier import verify

ROOT = Path(__file__).resolve().parents[1]
STORES = {"small": "fixture", "team": str(ROOT / "data" / "eng_vault.rl")}
EXAMPLES = json.loads((ROOT / "site" / "examples.json").read_text("utf-8"))


@pytest.fixture(scope="module")
def graphs():
    found = {}
    for name, store in STORES.items():
        db = open_source(store)
        found[name] = json.loads(json.dumps(read_all(db)))
        db.close()
    return found


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda e: e["question"])
def test_every_example_matches_the_command_line_and_no_trick_passes(graphs, example):
    result = ask(graphs[example["graph"]], example["question"])
    db = open_source(STORES[example["graph"]])
    direct = compile_question(db, example["question"], max_tokens=BUDGET).to_json()
    db.close()
    assert result["compilation"]["sha256"] == direct["sha256"]
    for f in result["findings"]:  # a cause that no record names is only possible
        assert f["verdict"] == "SUPPORTED" or f["not_checked"] == ["caused"], f
    for trick in result["tricks"]:
        verdicts = [f["verdict"] for f in trick["findings"]]
        assert verdicts and "SUPPORTED" not in verdicts, trick


def test_cutting_a_link_changes_the_answer(graphs):
    question = "Which PR caused INC-88?"
    whole = ask(graphs["small"], question)
    link = whole["compilation"]["prevention"]["links"][0]
    cut = ask(graphs["small"], question, [link])
    assert "pr-412" in whole["answer"]
    assert cut["answer"].startswith("Not enough information")


@pytest.mark.parametrize(
    ("question", "relation", "count"),
    [
        ("What does frontend depend on?", "depends on", 3),
        ("What did pr-330 modify?", "modified", 1),
        ("Who owns checkoutservice?", "owns", 1),
    ],
)
def test_the_answer_states_the_relationship_the_question_asks_about(
    graphs, question, relation, count
):
    """D-069: links of the type the question names come first, in the prompt and in the draft."""
    lines = ask(graphs["team"], question)["answer"].strip().split("\n")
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
def test_a_link_copied_in_the_prompts_notation_is_checked(graphs, sentence, verdict):
    """D-070: small models copy the prompt's arrows; the direction and the values still count."""
    compilation = ask(graphs["team"], "What does frontend depend on?")["compilation"]
    assert verify(sentence, compilation).findings[0].verdict == verdict
    with checker(graphs["team"]) as records:
        assert records.check(sentence).verdict == verdict


@pytest.mark.parametrize("graph", ["small", "team"])
def test_no_line_of_a_prompt_is_called_false(graphs, graph):
    """D-070: a model that copies the prompt word for word says nothing wrong."""
    for example in (e for e in EXAMPLES if e["graph"] == graph):
        compilation = ask(graphs[graph], example["question"])["compilation"]
        for line in compilation["ir"].strip().split("\n")[1:]:
            assert verify(line, compilation).ok, line
