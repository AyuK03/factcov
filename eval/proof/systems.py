"""Everything that judges a sentence of a report against an excerpt. Each returns whether it calls the sentence
proved, whether it calls it false, and which characters it leaves unquestioned (None: it cannot
say)."""

import json
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from factcov.answer import generate
from factcov.explorer import checker, coloured
from factcov.verifier import _NEUTRAL, _WORD, FAILING, Verdict

JUDGE = "qwen3:8b"
JUDGE_PROMPT = """Compare the sentence with the records. Use only the records.

Records:
{records}

{report}Sentence: {sentence}

Answer "supported" if the records show everything the sentence says, "contradicted" if a part of it \
disagrees with the records, and "not in the records" if a part of it is not in the records."""
ANSWERS = ("supported", "contradicted", "not in the records")


def factcov(graph: Mapping[str, Any], report: str, number: int) -> dict[str, Any]:
    """Check a whole report, and return what it says of one sentence."""
    with checker(graph) as records:
        part = [p for p in coloured(records, report)["parts"] if isinstance(p, dict)][number]
    verdict, green, at = Verdict(part["verdict"]), [], 0
    for words, colour in part["phrases"]:
        if colour == "yes":
            green.append([at, at + len(words)])
        at += len(words)
    return {
        "proved": verdict is Verdict.SUPPORTED,
        "refuted": verdict in FAILING,
        "green": green,
        "verdict": str(verdict),
        "reason": part["reason"],
        "sentence": part["sentence"],
    }


def word_match(text: str, sentences: Sequence[str]) -> list[dict[str, Any]]:
    """Proved if every word that carries meaning is somewhere in the excerpt."""
    known = {w.lower() for w in _WORD.findall(text)}
    rows = []
    for sentence in sentences:
        found = [(m, m[0].lower() in known | _NEUTRAL) for m in _WORD.finditer(sentence)]
        green = [list(m.span()) for m, ok in found if ok]
        rows.append({"proved": all(ok for _, ok in found), "refuted": False, "green": green})
    return rows


def judge(text: str, sentence: str, report: str = "") -> dict[str, Any]:
    """Ask the local model. With the report in the prompt it approves far more of what the report
    made up (docs/EVALUATION.md), so that is a system of its own."""
    schema = {
        "type": "object",
        "properties": {"answer": {"type": "string", "enum": list(ANSWERS)}},
        "required": ["answer"],
    }
    if report:
        report = f"The report, which only shows what the sentence refers to:\n{report}\n\n"
    prompt = JUDGE_PROMPT.format(records=text, report=report, sentence=sentence)
    said = generate(prompt, model=JUDGE, schema=schema, think=False).text
    try:
        answer = json.loads(said)["answer"]
    except (ValueError, KeyError, TypeError):
        answer = None  # unreadable, so not proved
    return {
        "proved": answer == ANSWERS[0],
        "refuted": answer == ANSWERS[1],
        "green": None,
        "answer": answer,
    }


def lettucedetect(folder: Path, cases: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Run the open model in its own environment, which the project itself does not need. It reads
    the whole report, and only the words that it marks in the sentence count."""
    out = subprocess.run(
        [folder / "env/bin/python", Path(__file__).with_name("lettuce.py"), folder / "model"],
        input=json.dumps(list(cases)),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    rows = []
    for case, marked in zip(cases, json.loads(out), strict=True):
        green, at, size = [], 0, len(case["sentence"])
        inside = [(max(0, a - case["start"]), min(size, b - case["start"])) for a, b in marked]
        inside = [(a, b) for a, b in inside if a < b]
        for a, b in inside:
            green.append([at, a])
            at = b
        green.append([at, size])
        rows.append({"proved": not inside, "refuted": False, "green": green})
    return rows
