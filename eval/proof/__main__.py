"""The test of docs/EVALUATION.md, in four steps. Each writes into one folder.

    uv run python -m eval.proof fetch FOLDER
    uv run python -m eval.proof write FOLDER --page incidents.json --repo repo.json
    uv run python -m eval.proof judge FOLDER --lettuce ../tools/lettucedetect
    uv run python -m eval.proof score FOLDER --labels first.json second.json

`fetch` saves the real records, once. `write` lets the local model write the reports and makes the pages for the two labellers. `judge`
asks every system. `score` needs both and changes nothing else. Ollama must be running (OLLAMA_HOST).
"""

import argparse
import json
import random
import re
import urllib.request
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from eval.proof import records, score, systems
from factcov import github
from factcov.answer import generate
from factcov.verifier import split_sentences

PAGE = "https://www.githubstatus.com/api/v2/incidents.json"
REPO, PULLS = "psf/black", 40
WRITER = "granite4:micro"
SEED = 20270101
PER_REPORT = 5
SECOND = 50  # sentences that the second person labels too
SETS = {
    "incidents": (
        45,
        150,
        (
            "You are the engineer on call. Write an incident report about these incidents for your "
            "manager: what happened, why, what it meant for users, and how it was fixed."
        ),
    ),
    "changes": (
        15,
        50,
        (
            "You maintain this project. Write a report about these changes for your team: what was "
            "wrong, who fixed it, and what was changed."
        ),
    ),
}
STYLE = (
    "Write about ten sentences of plain prose, without headings or lists. Name each incident, pull "
    "request or issue by its number."
)


def save(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def fetch(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "incidents.json").exists():
        raise SystemExit(f"{folder} already holds records; they are saved only once")
    # The page refuses the default name of urllib.
    request = urllib.request.Request(PAGE, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        page = records.needed(json.load(response))
    graph = records.without_names(github.read(REPO, PULLS)["graph"])
    save(folder / "incidents.json", page)
    save(folder / "repo.json", {"repo": REPO, "graph": graph})


def sentences(report: str) -> list[dict[str, Any]]:
    """Every sentence of a report, with its number and the place where it starts (-1 if it runs over
    a line break, so that it cannot be shown in its report)."""
    found, at = [], 0
    for number, sentence in enumerate(split_sentences(report)):
        start = report.find(sentence, at)
        at = max(at, start + len(sentence))
        found.append({"number": number, "start": start, "sentence": sentence})
    return found


def draw(reports: Sequence[Mapping[str, Any]], count: int, seed: int) -> tuple[list[Any], Counter]:
    """Choose the sentences to label, at most PER_REPORT of a report, and count the others. They stay
    in the order of the reports, so that a person reads each report once."""
    chance = random.Random(seed)
    pool, out = [], Counter()
    for number, report in enumerate(reports):
        found = sentences(report["report"])
        full = [s for s in found if s["start"] >= 0 and re.search(r"[.!?][\"”)*]*$", s["sentence"])]
        kept = chance.sample(full, min(PER_REPORT, len(full)))
        out["not a full sentence"] += len(found) - len(full)
        out[f"over {PER_REPORT} of one report"] += len(full) - len(kept)
        pool += [{"excerpt": number, **s} for s in kept]
    drawn = chance.sample(pool, min(count, len(pool)))
    out["usable, but not drawn"] = len(pool) - len(drawn)
    return sorted(drawn, key=lambda c: (c["excerpt"], c["number"])), out


def label_page(cases: Sequence[Mapping[str, Any]], who: str) -> str:
    data = json.dumps({"who": who, "cases": list(cases)}, ensure_ascii=False)
    page = Path(__file__).with_name("label.html").read_text(encoding="utf-8")
    return page.replace("__DATA__", data.replace("<", "\\u003c"))


def write(folder: Path, page: Path, repo: Path, practice: bool = False) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "sentences.json").exists():
        raise SystemExit(f"{folder} already holds sentences; they are drawn only once")
    graphs = {
        "incidents": records.status_page(load(page)),
        "changes": records.without_names(load(repo)["graph"]),
    }
    excerpts, cases, counts = {}, [], {}
    for name, (reports, count, task) in SETS.items():
        if practice:
            reports, count = reports // 5, count // 5
        make = records.incident_excerpts if name == "incidents" else records.change_excerpts
        excerpts[name] = make(graphs[name], reports, SEED)
        for i, excerpt in enumerate(excerpts[name], 1):
            prompt = f"{task} {STYLE}\n\nRecords:\n\n{excerpt['text']}\n"
            # The checker reads this hyphen as "-", and all systems get the same text.
            excerpt["report"] = generate(prompt, model=WRITER).text.replace("\u2011", "-")
            print(f"{name}: report {i} of {reports}", flush=True)
        drawn, out = draw(excerpts[name], count, SEED)
        counts[name] = {"drawn": len(drawn), "left out": dict(sorted(out.items()))}
        cases += [{"id": f"{name}-{i}", "set": name, **c} for i, c in enumerate(drawn, 1)]
    save(folder / "excerpts.json", excerpts)
    save(folder / "sentences.json", {"counts": counts, "cases": cases})
    shown = [
        {
            "id": c["id"],
            "start": c["start"],
            "sentence": c["sentence"],
            "report": excerpts[c["set"]][c["excerpt"]]["report"],
            "records": excerpts[c["set"]][c["excerpt"]]["text"],
        }
        for c in cases
    ]
    chosen = random.Random(SEED).sample(range(len(shown)), min(SECOND, len(shown)))
    second = [shown[i] for i in sorted(chosen)]
    for who, some in (("first", shown), ("second", second)):
        (folder / f"label-{who}.html").write_text(label_page(some, who), encoding="utf-8")
    print(json.dumps(counts, indent=1))


def judge(folder: Path, lettuce: Path) -> None:
    excerpts, cases = load(folder / "excerpts.json"), load(folder / "sentences.json")["cases"]
    said: dict[str, list[Any]] = {"nothing is proved": [], "word match": [], "factcov": []}
    texts = []
    for c in cases:
        excerpt = excerpts[c["set"]][c["excerpt"]]
        said["nothing is proved"].append({"proved": False, "refuted": False, "green": []})
        said["word match"] += systems.word_match(excerpt["text"], [c["sentence"]])
        said["factcov"].append(systems.factcov(excerpt["graph"], excerpt["report"], c["number"]))
        if said["factcov"][-1]["sentence"] != c["sentence"]:
            raise SystemExit(f"{c['id']}: the checker splits the report in another way")
        texts.append(
            {
                "text": excerpt["text"],
                "report": excerpt["report"],
                "start": c["start"],
                "sentence": c["sentence"],
            }
        )
    said["lettucedetect"] = systems.lettucedetect(lettuce, texts)
    said["qwen3 judge"] = [systems.judge(t["text"], t["sentence"]) for t in texts]
    said["qwen3 judge, sees the report"] = [
        systems.judge(t["text"], t["sentence"], t["report"]) for t in texts
    ]
    save(folder / "said.json", said)


def results(folder: Path, first: Path, second: Path) -> dict[str, Any]:
    cases, said = load(folder / "sentences.json")["cases"], load(folder / "said.json")
    labels, again = load(first)["labels"], load(second)["labels"]
    if missing := [c["id"] for c in cases if c["id"] not in labels]:
        raise SystemExit(f"{len(missing)} sentences have no label, such as {missing[0]}")
    found: dict[str, Any] = {"agreement": score.agreement(labels, again)}
    for name in SETS:
        at = [i for i, c in enumerate(cases) if c["set"] == name]
        found[name] = {
            "labels": Counter(labels[cases[i]["id"]]["label"] for i in at),
            "systems": {
                system: score.score([cases[i] for i in at], labels, [rows[i] for i in at])
                for system, rows in said.items()
            },
        }
        found[name]["targets"] = score.targets(found[name]["systems"]["factcov"])
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    steps = parser.add_subparsers(dest="step", required=True)
    for step in ("fetch", "write", "judge", "score"):
        p = steps.add_parser(step)
        p.add_argument("folder", type=Path)
        if step == "write":
            p.add_argument("--page", type=Path, required=True)
            p.add_argument("--repo", type=Path, required=True)
            p.add_argument("--practice", action="store_true", help="a fifth of the size")
        elif step == "judge":
            p.add_argument("--lettuce", type=Path, required=True)
        elif step == "score":
            p.add_argument("--labels", type=Path, nargs=2, required=True)
    args = parser.parse_args()
    if args.step == "fetch":
        fetch(args.folder)
    elif args.step == "write":
        write(args.folder, args.page, args.repo, args.practice)
    elif args.step == "judge":
        judge(args.folder, args.lettuce)
    else:
        save(args.folder / "results.json", results(args.folder, *args.labels))


if __name__ == "__main__":
    main()
