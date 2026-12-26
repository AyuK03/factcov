"""The published checker results are the current ones, and the README shows exactly those."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("verifier_eval", ROOT / "eval" / "verifier_eval.py")
verifier_eval = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier_eval)


def test_results_and_readme_are_up_to_date():
    """If this fails, run: uv run python eval/verifier_eval.py"""
    results = verifier_eval.run()
    assert verifier_eval.RESULTS.read_text(encoding="utf-8") == verifier_eval.to_text(results)
    readme = verifier_eval.README.read_text(encoding="utf-8")
    assert verifier_eval.with_table(readme, results) == readme


def test_no_false_sentence_is_proved_and_no_true_one_refuted():
    results = json.loads(verifier_eval.RESULTS.read_text(encoding="utf-8"))
    wrong = {True: "refuted", False: "proved"}
    assert [c["sentence"] for c in results["cases"] if c["outcome"] == wrong[c["true"]]] == []
    assert len({c["sentence"] for c in results["cases"]}) == len(results["cases"]) >= 60
