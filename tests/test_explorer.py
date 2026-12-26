"""The live explorer: its examples, its tricks, and the questions a visitor is likely to type."""

import json
from pathlib import Path

import pytest

from relatepack.cli import open_source
from relatepack.compiler import compile_question
from relatepack.explorer import BUDGET, ask, check, read_all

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
    assert {f["verdict"] for f in result["findings"]} == {"SUPPORTED"}
    for trick, wrong in result["tricks"].items():
        verdicts = [f["verdict"] for f in check(wrong, result["compilation"])]
        assert verdicts and "SUPPORTED" not in verdicts, (trick, wrong)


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
