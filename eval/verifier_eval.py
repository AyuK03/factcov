"""Check the sentences in verifier_cases.yaml against the sample records.

    uv run python eval/verifier_eval.py

Writes eval/results/verifier_seed.json and the table between the verifier-results markers in
README.md. It needs no model and gives the same files on every run.
"""

import hashlib
import json
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from typing import Any

import yaml

from factcov.cypher import FIXTURE, open_fixture, read_store
from factcov.verifier import FAILING, Verdict, Verifier

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "eval" / "verifier_cases.yaml"
RESULTS = ROOT / "eval" / "results" / "verifier_seed.json"
README = ROOT / "README.md"
START, END = "<!-- verifier-results:start -->", "<!-- verifier-results:end -->"
TITLES = {
    "link": "Who did what to whom",
    "value": "Numbers and dates",
    "detail": "Severity, status, author, protocol",
    "policy": "Rules and limits",
    "addition": "True link, invented addition",
    "combination": "Two facts mixed up in one sentence",
}


def outcome(verdict: Verdict) -> str:
    if verdict in FAILING:
        return "refuted"
    return {Verdict.SUPPORTED: "proved", Verdict.PARTIAL: "partly"}.get(verdict, "unchecked")


def run() -> dict[str, Any]:
    """Check every sentence and count the outcomes."""
    data = yaml.safe_load(CASES.read_text(encoding="utf-8"))
    db = open_fixture()
    try:
        records = read_store(db)
    finally:
        db.close()
    cases = []
    with Verifier.of_records(records) as checker:
        for truth in ("true", "false"):
            for kind, sentences in data[truth == "true"].items():
                for sentence in sentences:
                    f = checker.check(sentence)
                    cases.append(
                        {
                            "true": truth == "true",
                            "kind": kind,
                            "sentence": sentence,
                            "verdict": str(f.verdict),
                            "outcome": outcome(f.verdict),
                            "reason": f.reason,
                        }
                    )

    def counts(kind: str | None) -> dict[str, dict[str, int]]:
        return {
            name: {
                "sentences": sum(found.values()),
                **{o: found[o] for o in ("proved", "partly", "unchecked", "refuted")},
            }
            for name, truth in (("true", True), ("false", False))
            for found in [
                Counter(
                    c["outcome"] for c in cases if c["true"] is truth and kind in (None, c["kind"])
                )
            ]
        }

    return {
        "dataset": "sample records (synthetic)",
        "relate_db": version("relate-db"),
        "cases_sha256": hashlib.sha256(CASES.read_bytes()).hexdigest(),
        "graph_sha256": hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
        "total": counts(None),
        "kinds": {kind: counts(kind) for kind in TITLES},
        "cases": cases,
    }


def table(results: dict[str, Any]) -> str:
    """Render the README table."""
    lines = [
        (
            "| Kind of sentence | False: refuted | False: part or all not checked | False: proved "
            "| True: proved | True: part or all not checked | True: refuted |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    rows = [(TITLES[kind], results["kinds"][kind]) for kind in TITLES]
    for title, r in [*rows, ("**All**", results["total"])]:
        t, f = r["true"], r["false"]
        lines.append(
            f"| {title} | {f['refuted']} of {f['sentences']} | {f['partly'] + f['unchecked']} "
            f"| {f['proved']} | "
            + (
                f"{t['proved']} of {t['sentences']} | {t['partly'] + t['unchecked']} "
                f"| {t['refuted']} |"
                if t["sentences"]
                else "– | – | – |"
            )
        )
    return "\n".join(lines)


def with_table(readme: str, results: dict[str, Any]) -> str:
    before, rest = readme.split(START)
    return f"{before}{START}\n{table(results)}\n{END}{rest.split(END)[1]}"


def to_text(results: dict[str, Any]) -> str:
    return json.dumps(results, indent=2, ensure_ascii=False) + "\n"


def main() -> None:
    results = run()
    RESULTS.write_text(to_text(results), encoding="utf-8")
    README.write_text(with_table(README.read_text(encoding="utf-8"), results), encoding="utf-8")
    print(table(results))
    for case in results["cases"]:
        if case["true"] != (case["outcome"] == "proved"):
            print(f"{case['true']}: {case['verdict']}: {case['sentence']} ({case['reason']})")


if __name__ == "__main__":
    main()
