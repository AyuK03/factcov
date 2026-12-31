"""How many true sentences does FactCov prove, and does it prove a false one? Tests on fresh reports.

    uv run python -m eval.exam write   # once: the reports of the AI writers, and the sentences
    uv run python -m eval.exam spoil   # once, after labelling: a small untruth in each true one
    uv run python -m eval.exam ask     # FactCov, and a local model at once and thinking first
    uv run python -m eval.exam table   # the table in README.md

Each version of the checker gets an exam of its own (ROUND): it was committed before any
report was opened, though `write` had started by then, and the sentences were labelled in
examN_labels.json before `ask`. The first exam
showed which words were missing, so only the second one counts for the version after it.
Needs Ollama (OLLAMA_HOST).
"""

import json
import random
import shlex
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

from eval.checkers import README, ROOT
from eval.proof import records
from eval.proof.__main__ import SETS, STYLE, draw, load, save
from eval.proof.score import share
from factcov import mutate
from factcov.answer import generate
from factcov.explorer import _subgraph
from factcov.verifier import Verdict, Verifier

ROUND = 2
REPORTS, LABELS, SPOILED, SAID = (
    ROOT / "eval" / "results" / f"exam{ROUND}_{n}.json"
    for n in ("reports", "labels", "spoiled", "said")
)
START, END = "<!-- exam:start -->", "<!-- exam:end -->"
# Exam 1 used an airline and a university, 15 reports each, seed 2027 (see its commit).
COUNT, SEED, THOUGHT = 10, 4051, 40
SERVICES = {
    "granite4:micro": "Room Keys|Front Desk|Spa Bookings|Guest Wi-Fi|Housekeeping Board|"
    "Breakfast Orders|Parking Gate",
    "qwen2.5:3b": "Delivery Tracking|Basket|Voucher Codes|Store Locator|Substitutions|"
    "Recipe Pages|Driver App",
    "qwen3:8b": "Audio Guide|Ticket Scanner|Gift Shop Tills|Cloakroom List|Group Visits|"
    "Membership Cards|Gallery Lights",
}
TITLES = {
    "granite4:micro": "{} not opening|Double charges in {}|{} stuck on loading|Power cut|"
    "Guests logged out|Wrong names in {}|{} very slow",
    "qwen2.5:3b": "{} showing errors|Missing items in {}|{} not updating|Payment failures|"
    "Orders cancelled by mistake|{} unavailable on phones|Wrong addresses in {}",
    "qwen3:8b": "{} silent|{} rejecting valid codes|Network trouble|Old opening hours in {}|"
    "Printing problems|{} offline|Duplicate records in {}",
}
MODEL = [sys.executable, str(ROOT / "examples/ollama_checker.py"), "qwen3:8b"]
KINDS = (
    "a cause",
    "a more serious kind of problem",
    "a group of people it hurt",
    "an amount",
    "how quickly or easily it was handled",
    "something a person did about it",
)
SPOIL = """Add {kind} to the sentence. Invent it, in two to five words, and put it inside the \
sentence. Keep every other word as it is. Answer with the new sentence only.

Sentence: {sentence}"""


def page(services: list[str], titles: list[str], seed: int) -> dict[str, Any]:
    """An invented status page, in the public Statuspage format."""
    chance = random.Random(seed)
    at, found = datetime(2026, 3, 2, 7, tzinfo=UTC), []
    for _ in range(3 * COUNT):
        at += timedelta(hours=chance.randint(9, 90), minutes=chance.randint(0, 59))
        some = chance.sample(services, chance.choice([1, 1, 2, 2, 3]))
        status = chance.choice(["resolved"] * 6 + ["monitoring", "identified", "investigating"])
        end = at + timedelta(minutes=chance.randint(9, 1500))
        found.append(
            {
                "name": chance.choice(titles).format(some[0]),
                "impact": chance.choice(["none", "minor", "major", "critical"]),
                "status": status,
                "started_at": f"{at:%Y-%m-%dT%H:%M:%SZ}",
                "resolved_at": f"{end:%Y-%m-%dT%H:%M:%SZ}" if status == "resolved" else None,
                "components": [{"name": s} for s in some],
            }
        )
    return {"incidents": found}


def once(path: Any) -> None:
    if path.exists():
        raise SystemExit(f"{path} exists; this step is run only once")


def write() -> None:
    once(REPORTS)
    reports = []
    for n, (writer, services) in enumerate(SERVICES.items()):
        invented = page(services.split("|"), TITLES[writer].split("|"), SEED + n)
        for excerpt in records.incident_excerpts(records.status_page(invented), COUNT, SEED + n):
            prompt = f"{SETS['incidents'][2]} {STYLE}\n\nRecords:\n\n{excerpt['text']}\n"
            said = generate(prompt, model=writer, think=False if "qwen3" in writer else None)
            excerpt["report"] = said.text.replace("\u2011", "-").strip()
            reports.append({"writer": writer, **excerpt})
            print(f"report {len(reports)}", flush=True)
    drawn, left = draw(reports, 10**6, SEED)
    save(REPORTS, {"left out": dict(left), "reports": reports, "sentences": drawn})


def spoil() -> None:
    once(SPOILED)
    data, labels = load(REPORTS), load(LABELS)
    made = []
    for i, (case, label) in enumerate(zip(data["sentences"], labels, strict=True)):
        if label == "true":
            for turn in range(len(KINDS)):  # until the sentence did change
                kind = KINDS[(len(made) + turn) % len(KINDS)]
                prompt = SPOIL.format(kind=kind, sentence=case["sentence"])
                said = generate(prompt, model="qwen3:8b", think=False).text.strip()
                if said != case["sentence"] and kind not in said.lower().replace("the ", "a "):
                    break
            made.append({"case": i, "kind": kind, "sentence": said, "false": None})
    save(SPOILED, made)


def questions() -> list[dict[str, Any]]:
    """Every labelled sentence, and every spoiled one in the place of its original."""
    data, labels = load(REPORTS), load(LABELS)
    found = []
    rows = [
        (i, c["sentence"], label)
        for i, (c, label) in enumerate(zip(data["sentences"], labels, strict=True))
    ]
    rows += [(s["case"], s["sentence"], "spoiled") for s in load(SPOILED) if s["false"]]
    for i, sentence, label in rows:
        if label not in ("true", "wrong", "added", "spoiled"):
            continue
        case = data["sentences"][i]
        report = data["reports"][case["excerpt"]]
        text, start = report["report"], case["start"]
        text = text[:start] + sentence + text[start + len(case["sentence"]) :]
        with Verifier.of_records(_subgraph(report["graph"])) as rules:
            finding = rules.verify(text).findings[case["number"]]
        found.append(
            {
                "case": i,
                "label": label,
                "sentence": sentence,
                "proved": finding.sentence == sentence and finding.verdict is Verdict.SUPPORTED,
                "ask": {
                    "records": report["text"],
                    "report": text,
                    "sentence": sentence,
                    "meant": dict(finding.meant),
                },
            }
        )
    return found


def ask() -> None:
    asked = questions()
    said: dict[str, Any] = {
        "labels": [q["label"] for q in asked],
        "sentences": [q["sentence"] for q in asked],
        "approved": {"FactCov": [q["proved"] for q in asked]},
    }
    false = [i for i, q in enumerate(asked) if q["label"] in ("wrong", "added")]
    # Thinking takes about 22 seconds a sentence, so it gets a part of the false ones.
    skipped = set(false) - set(random.Random(SEED).sample(false, min(THOUGHT, len(false))))
    for name, command, left_out in (
        ("qwen3:8b", MODEL, set()),
        ("qwen3:8b, thinking first", [*MODEL, "--think"], skipped),
    ):
        save(SAID, said)
        rows = [i for i in range(len(asked)) if i not in left_out]
        lines = [json.dumps(asked[i]["ask"]) for i in rows]
        answers = dict(zip(rows, mutate.ask(shlex.join(command), lines), strict=True))
        said["approved"][name] = [answers.get(i) for i in range(len(asked))]
        print(name, sum(answers.values()), "approved", flush=True)
    save(SAID, said)


def table() -> str:
    def cell(said: dict[str, Any], rows: list[bool | None], *labels: str) -> str:
        some = [
            r
            for r, label in zip(rows, said["labels"], strict=True)
            if label in labels and r is not None
        ]
        found = share(sum(some), len(some))
        low, high = (f"{x:.0%}" for x in found["interval"])
        return f"{found['count']} of {found['of']} ({low} to {high})"

    lines = [
        "| Exam | Checker | True ones approved | False ones approved | Small untruths approved |",
        "| --- | --- | --- | --- | --- |",
    ]
    for number in range(1, ROUND + 1):
        said = load(SAID.with_name(f"exam{number}_said.json"))
        for name, rows in said["approved"].items():
            true = cell(said, rows, "true")
            false = cell(said, rows, "wrong", "added")
            small = cell(said, rows, "spoiled")
            lines.append(f"| {number} | {name} | {true} | {false} | {small} |")
    return "\n".join(lines)


def main() -> None:
    step = sys.argv[1] if len(sys.argv) == 2 else ""
    if step == "table":
        text = README.read_text(encoding="utf-8")
        before, after = text.split(START)[0], text.split(END)[1]
        README.write_text(f"{before}{START}\n{table()}\n{END}{after}", encoding="utf-8")
    elif step in ("write", "spoil", "ask"):
        {"write": write, "spoil": spoil, "ask": ask}[step]()
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
