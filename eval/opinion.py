"""How much does a second opinion add to the rules? One run on fresh reports of two AI writers.

    uv run python -m eval.opinion write   # once: the reports, and the sentences to label
    uv run python -m eval.opinion ask     # once: the rules, the model, and the changed facts
    uv run python -m eval.opinion alone   # the same model without the rules

The labels are written into opinion_labels.json between the two steps, before any answer is seen.
Needs Ollama (OLLAMA_HOST).
"""

import json
import random
import shlex
import sys
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from eval.checkers import ROOT
from eval.proof import records
from eval.proof.__main__ import SETS, STYLE, draw, load, save
from factcov import mutate, opinion
from factcov.answer import generate
from factcov.explorer import _subgraph
from factcov.verifier import Verdict, Verifier

FOLDER = ROOT / "eval" / "results"
REPORTS, LABELS, SAID, ALONE = (
    FOLDER / f"opinion_{n}.json" for n in ("reports", "labels", "said", "alone")
)
COUNT, SEED = 15, 77
SERVICES = {
    "granite4:micro": "Ticket Sales|Timetable|Boarding Passes|Port Displays|Vehicle Booking|"
    "Crew Rota|Refund Desk|Weather Alerts|Passenger App",
    "qwen3:8b": "Appointments|Lab Results|Prescriptions|Video Visits|Patient Portal|Billing|"
    "Bed Planner|Text Reminders|Staff Directory",
}
TITLES = {
    "granite4:micro": "{} offline|Wrong times in {}|{} rejecting logins|Slow {}|"
    "Duplicate bookings|{} unavailable on phones|Missing data in {}|Network trouble",
    "qwen3:8b": "{} not loading|{} out of date|Errors when saving in {}|Lost connection to {}|"
    "Long delays|Reminders sent twice|{} down at the north site|Partial outage",
}
COMMAND = [sys.executable, str(ROOT / "examples/ollama_checker.py"), "qwen3:8b", "--think"]


def page(services: list[str], titles: list[str], seed: int) -> dict[str, Any]:
    """An invented status page, in the public Statuspage format."""
    chance = random.Random(seed)
    at, found = datetime(2026, 2, 3, 6, tzinfo=UTC), []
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


def write() -> None:
    if REPORTS.exists():
        raise SystemExit(f"{REPORTS} exists; the reports are written only once")
    reports = []
    for n, (writer, services) in enumerate(SERVICES.items()):
        titles = TITLES[writer].split("|")
        graph = records.status_page(page(services.split("|"), titles, SEED + n))
        for excerpt in records.incident_excerpts(graph, COUNT, SEED + n):
            prompt = f"{SETS['incidents'][2]} {STYLE}\n\nRecords:\n\n{excerpt['text']}\n"
            said = generate(prompt, model=writer, think=False if "qwen3" in writer else None)
            excerpt["report"] = said.text.replace("\u2011", "-").strip()
            reports.append({"writer": writer, **excerpt})
            print(f"report {len(reports)}", flush=True)
    drawn, left = draw(reports, 10**6, SEED)
    save(REPORTS, {"left out": dict(left), "reports": reports, "sentences": drawn})
    print(len(drawn), "sentences drawn")


def some(questions: list[str], drawn: set[str]) -> list[bool]:
    """Ask the model about the drawn sentences only, to save time."""
    mine = [q for q in questions if json.loads(q)["sentence"] in drawn]
    answers = iter(mutate.ask(shlex.join(COMMAND), mine) if mine else [])
    return [json.loads(q)["sentence"] in drawn and next(answers) for q in questions]


def ask() -> None:
    if SAID.exists():
        raise SystemExit(f"{SAID} exists; this is run only once")
    data, labels = load(REPORTS), load(LABELS)
    if len(labels) != len(data["sentences"]):
        raise SystemExit("label every sentence first")
    said, started = [], time.perf_counter()
    for number, report in enumerate(data["reports"]):
        graph = _subgraph(report["graph"])
        with Verifier.of_records(graph) as rules:
            findings = rules.verify(report["report"]).findings
        mine = {c["number"]: i for i, c in enumerate(data["sentences"]) if c["excerpt"] == number}
        for i, f in enumerate(findings):
            if i in mine and f.verdict is Verdict.SUPPORTED:
                said.append({"case": mine[i], "by": "rules", "approved": True, "reason": f.reason})
        drawn = {data["sentences"][i]["sentence"] for i in mine.values()}
        for o in opinion.second_opinion(graph, report["report"], lambda qs, d=drawn: some(qs, d)):
            if o.sentence in mine:
                said.append({"case": mine[o.sentence], "by": "opinion", **vars(o)})
        print(f"report {number + 1}: {time.perf_counter() - started:.0f}s", flush=True)
        save(FOLDER / "opinion_partial.json", said)
    (FOLDER / "opinion_partial.json").unlink()
    save(SAID, sorted(said, key=lambda s: s["case"]))


def alone() -> None:
    """The same model without the rules, at once and thinking first, on the same sentences."""
    data, labels = load(REPORTS), load(LABELS)
    asked = [i for i, label in enumerate(labels) if label in ("true", "wrong", "added")]
    questions = []
    for i in asked:
        case = data["sentences"][i]
        report = data["reports"][case["excerpt"]]
        with Verifier.of_records(_subgraph(report["graph"])) as rules:
            finding = rules.verify(report["report"]).findings[case["number"]]
        questions.append(
            json.dumps(
                {
                    "records": report["text"],
                    "report": report["report"],
                    "sentence": case["sentence"],
                    "meant": dict(finding.meant),
                }
            )
        )
    said: dict[str, Any] = {"cases": asked}
    for name, command in (("at once", COMMAND[:-1]), ("thinking first", COMMAND)):
        said[name] = mutate.ask(shlex.join(command), questions)
        print(name, sum(said[name]), "approved", flush=True)
        save(ALONE, said)


if __name__ == "__main__":
    {"write": write, "ask": ask, "alone": alone}[sys.argv[1]]()
