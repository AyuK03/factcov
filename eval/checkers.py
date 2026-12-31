"""Do AI fact checkers notice when one record changes? Runs `factcov test-checker` on AI-written
reports about invented incidents.

    uv run python -m eval.checkers write                              # once: the reports
    uv run python -m eval.checkers ask --lettuce ../tools/lettucedetect  # every checker
    uv run python -m eval.checkers table                              # the table in README.md
    uv run python -m eval.checkers shop --lettuce ../tools/lettucedetect # for the live page

One sentence is drawn for each incident and one change for each sentence, and every checker gets the
same ones. `shop` asks about every change of one short report, for a visitor to choose from. Needs
Ollama (OLLAMA_HOST) for `write`, `ask` and `shop`.
"""

import argparse
import json
import random
import shlex
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from eval.proof import records, systems
from eval.proof.__main__ import SETS, STYLE, WRITER, load, save
from eval.proof.score import share
from factcov import mutate
from factcov.answer import generate
from factcov.cypher import SAMPLE_RECORDS, open_fixture, read_store
from factcov.explorer import _subgraph

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "eval" / "results" / "checker_reports.json"
RESULTS = ROOT / "eval" / "results" / "checkers.json"
SHOP = ROOT / "eval" / "results" / "shop_checkers.json"
README = ROOT / "README.md"
START, END = "<!-- checkers:start -->", "<!-- checkers:end -->"
SEED, COUNT = 6, 40
SERVICES = [
    "Transfers",
    "Card Controls",
    "Statements",
    "Loan Applications",
    "Savings Goals",
    "Branch Finder",
    "Fraud Alerts",
    "Currency Exchange",
    "Direct Debits",
    "Business Login",
]
# True in every word, and written before any checker read it.
SHOP_REPORT = (
    "Outage 7 affected the payment page and started at 18:00 UTC on 27 November 2026. "
    "Update 12, written by Maya, cut the time to pay from 10 minutes to 1 minute. "
    "Update 15 was merged at 20:00 UTC and resolved Outage 7. "
    "Rule 3 says the time to pay must be at least 10 minutes. "
    "Outage 8 is still open."
)
TITLES = (
    "{} not responding",
    "Delays in {}",
    "{} showing old data",
    "Some customers cannot reach {}",
    "Slow responses",
    "Error messages in {}",
    "Service interruption",
    "Intermittent failures",
)
MODELS = {
    "granite4:micro": ("granite4:micro",),
    "qwen2.5:3b": ("qwen2.5:3b",),
    "qwen3:8b": ("qwen3:8b",),
    "qwen3:8b, thinking first": ("qwen3:8b", "--think"),
}


def page() -> dict[str, Any]:
    """An invented status page of a bank, in the public Statuspage format."""
    chance = random.Random(SEED)
    at, found = datetime(2026, 1, 5, 5, tzinfo=UTC), []
    for _ in range(3 * COUNT):
        at += timedelta(hours=chance.randint(10, 60), minutes=chance.randint(0, 59))
        some = chance.sample(SERVICES, chance.choice([1, 1, 2, 2, 3, 4]))
        status = chance.choice(["resolved"] * 8 + ["monitoring", "investigating"])
        end = at + timedelta(minutes=chance.randint(12, 900))
        found.append(
            {
                "name": chance.choice(TITLES).format(some[0]),
                "impact": chance.choice(["none", "minor", "minor", "major", "critical"]),
                "status": status,
                "started_at": f"{at:%Y-%m-%dT%H:%M:%SZ}",
                "resolved_at": f"{end:%Y-%m-%dT%H:%M:%SZ}" if status == "resolved" else None,
                "components": [{"name": s} for s in some],
            }
        )
    return {"incidents": found}


def write() -> None:
    if REPORTS.exists():
        raise SystemExit(f"{REPORTS} exists; the reports are written only once")
    excerpts = records.incident_excerpts(records.status_page(page()), COUNT, SEED)
    for i, excerpt in enumerate(excerpts, 1):
        prompt = f"{SETS['incidents'][2]} {STYLE}\n\nRecords:\n\n{excerpt['text']}\n"
        excerpt["report"] = generate(prompt, model=WRITER).text.replace("\u2011", "-")
        print(f"report {i} of {COUNT}", flush=True)
    save(REPORTS, [{"graph": e["graph"], "report": e["report"]} for e in excerpts])


def cases() -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Draw one sentence for each changed incident, and one change for each sentence."""
    chance = random.Random(SEED)
    pool, count = [], {"sentences": 0, "proved": 0, "changes": 0}
    for number, item in enumerate(load(REPORTS)):
        plan = mutate.plan(_subgraph(item["graph"]), item["report"])
        count["sentences"] += len(plan.sentences)
        count["proved"] += len(plan.proved)
        count["changes"] += len(plan.tests)
        for i in plan.proved:
            if some := [t for t in plan.tests if t.sentence == i]:
                test = chance.choice(some)
                pool.append(
                    {
                        "report": number,
                        "sentence": plan.sentences[i],
                        "meant": plan.meant[i],
                        "change": test.change,
                        "before": plan.records,
                        "after": test.records,
                    }
                )
    chance.shuffle(pool)
    drawn = {c["change"].split()[0]: c for c in pool}  # keeps one for each incident
    count["testable"] = len(pool)
    return list(drawn.values()), count


def shop_cases() -> list[dict[str, Any]]:
    """Every change that the tool makes to the records behind the live page's true report."""
    db = open_fixture(SAMPLE_RECORDS)
    plan = mutate.plan(read_store(db), SHOP_REPORT)
    db.close()
    return [
        {
            "report": 0,
            "sentence": plan.sentences[test.sentence],
            "meant": plan.meant[test.sentence],
            "change": test.change,
            "before": plan.records,
            "after": test.records,
        }
        for test in plan.tests
    ]


def ask(lettuce: Path, drawn: list[dict[str, Any]], reports: list[str], out: Path, **more) -> None:
    said, seconds = {}, {}
    keep = [{k: c[k] for k in ("report", "sentence", "change")} for c in drawn]
    print(len(drawn), "changes", flush=True)
    for name, model in {"lettucedetect": (), **MODELS}.items():
        questions = [
            {
                "records": c[when],
                "report": reports[c["report"]],
                "sentence": c["sentence"],
                "meant": c["meant"],
            }
            for when in ("before", "after")
            for c in drawn
        ]
        started = time.perf_counter()
        if model:
            command = shlex.join([sys.executable, str(ROOT / "examples/ollama_checker.py"), *model])
            yes = mutate.ask(command, [json.dumps(q) for q in questions])
        else:
            texts = [
                {**q, "text": q["records"], "start": q["report"].find(q["sentence"])}
                for q in questions
            ]
            yes = [row["proved"] for row in systems.lettucedetect(lettuce, texts)]
        seconds[name] = round((time.perf_counter() - started) / len(questions), 1)
        said[name] = [list(pair) for pair in zip(yes[: len(drawn)], yes[len(drawn) :], strict=True)]
        noticed = sum(a and not b for a, b in said[name])
        print(f"{name}: {noticed} of {sum(a for a, _ in said[name])}", flush=True)
        save(out, {**more, "seconds": seconds, "cases": keep, "approved": said})


def table() -> str:
    found = load(RESULTS)
    lines = [
        "| Checker | True sentences approved | Changed records noticed | Seconds an answer |",
        "| --- | --- | --- | --- |",
    ]
    for name, pairs in found["approved"].items():
        approved = [after for before, after in pairs if before]
        noticed = share(approved.count(False), len(approved))
        low, high = (f"{x:.0%}" for x in noticed["interval"]) if approved else ("–", "–")
        lines.append(
            f"| {name} | {len(approved)} of {len(pairs)} | {noticed['count']} of {len(approved)} "
            f"({low} to {high}) | {found['seconds'][name]} |"
        )
    quick, slow = (found["approved"][k] for k in ("qwen3:8b", "qwen3:8b, thinking first"))
    seen = [sum(a and not b for a, b in pairs) for pairs in (quick, slow)]
    lines += [
        "",
        (
            f"**The same model, on the same {len(slow)} sentences, noticed {seen[0]} changes when it "
            f"answered at once and {seen[1]} when it could think first.**"
        ),
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=("write", "ask", "table", "shop"))
    parser.add_argument("--lettuce", type=Path, help="the folder of the LettuceDetect model")
    args = parser.parse_args()
    if args.step == "write":
        write()
    elif args.step == "ask":
        drawn, count = cases()
        reports = [item["report"] for item in load(REPORTS)]
        ask(args.lettuce, drawn, reports, RESULTS, counts=count)
    elif args.step == "shop":
        ask(args.lettuce, shop_cases(), [SHOP_REPORT], SHOP, text=SHOP_REPORT)
    else:
        text = README.read_text(encoding="utf-8")
        before, after = text.split(START)[0], text.split(END)[1]
        README.write_text(f"{before}{START}\n{table()}\n{END}{after}", encoding="utf-8")


if __name__ == "__main__":
    main()
