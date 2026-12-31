"""Build the live explorer into build/site, ready for GitHub Pages.

    uv run python scripts/build_site.py
    python -m http.server -d build/site

It copies site/, adds Relate's official WebAssembly build, Python for the browser and
the fonts (all checked by SHA-256), this package's own
source, the sample records and a copy of them for each fact that a visitor can change, a saved copy of one real repository (for when GitHub's hourly limit is
used up; GITHUB_TOKEN is optional here), and the sample report checked here, so the page has something
to show before the engine has loaded and something to compare it with afterwards.
"""

import hashlib
import json
import shutil
import tarfile
import urllib.request
import zipfile
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

from factcov import github, mutate
from factcov.cli import SAMPLE
from factcov.cypher import SAMPLE_RECORDS, open_fixture, read_store
from factcov.explorer import as_json, checker, coloured
from factcov.graph import Subgraph

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "site"
ENGINE = "https://github.com/relatedb/relate/releases/download/v1.5.0/relate-relate-wasm-1.5.0.tgz"
ENGINE_SHA256 = "e9a50713fa006a5d57601151a59697db828d24205d77616e84e39f7e981a6b98"
VENDORED = ROOT / "scripts" / "vendored.json"
SAVED_REPO = "pallets/click"
RESULTS = ROOT / "eval" / "results"


def download(url: str, sha256: str) -> bytes:
    """A file the page needs, downloaded once and checked."""
    cached = ROOT / "build" / "downloads" / sha256
    if not cached.exists():
        request = urllib.request.Request(url, headers={"User-Agent": "factcov-build"})
        with urllib.request.urlopen(request, timeout=60) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != sha256:
            raise SystemExit(f"{url} does not match its expected SHA-256")
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(data)
    return cached.read_bytes()


def vendored() -> None:
    """Copy Python (Pyodide) and the fonts into the page, so it loads nothing from other sites."""
    for name, file in json.loads(VENDORED.read_text("utf-8")).items():
        path = OUT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(download(file["url"], file["sha256"]))


def write_json(name: str, data: object) -> None:
    text = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    (OUT / name).write_text(text, encoding="utf-8")


def saved(name: str) -> Any:
    return json.loads((RESULTS / name).read_text("utf-8"))


def results() -> dict[str, object]:
    """The results the page shows; no number is typed by hand."""
    exam = saved("exam2_said.json")

    def count(said: list[bool | None], *labels: str) -> list[int]:
        some = [
            s for s, x in zip(said, exam["labels"], strict=True) if x in labels and s is not None
        ]
        return [sum(some), len(some)]

    return {
        "total": saved("verifier_seed.json")["total"],
        "exam": [
            {
                "name": name,
                "true": count(said, "true"),
                "false": count(said, "wrong", "added", "spoiled"),
            }
            for name, said in exam["approved"].items()
        ],
    }


def facts(graph: Subgraph) -> tuple[dict[str, Any], dict[str, Any]]:
    """The facts a visitor can change, what each AI checker said about each change, and the records
    after each change. The answers are recorded; `eval.checkers shop` asked for them."""
    shop, bank = saved("shop_checkers.json"), saved("checkers.json")
    made = {c.text: c.graph for c in mutate.changes(graph, [n.id for n in graph.nodes])}
    plan = mutate.plan(graph, shop["text"])
    asked = [(plan.sentences[t.sentence], t.change) for t in plan.tests]
    if asked != [(c["sentence"], c["change"]) for c in shop["cases"]]:
        raise SystemExit("the changes are not the ones asked about; run eval.checkers shop again")
    with checker(as_json(graph)) as records:
        before = coloured(records, shop["text"])
    changes = []
    for test in plan.tests:
        fact, values = test.change.split(": ", 1)
        record, what = fact.split(" ")
        old, new = values.split(" -> ")
        changes.append(
            {"record": record, "what": what, "old": old, "new": new, "sentence": test.sentence}
        )
    checkers = [
        {
            "name": name,
            "said": said,
            "noticed": sum(a and not b for a, b in bank["approved"][name]),
            "approved": sum(a for a, _ in bank["approved"][name]),
            "seconds": bank["seconds"][name],
        }
        for name, said in shop["approved"].items()
    ]
    shown = {"text": shop["text"], "result": before, "changes": changes, "checkers": checkers}
    return shown, {f"change-{i}": as_json(made[t.change]) for i, t in enumerate(plan.tests)}


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    shutil.copytree(ROOT / "site", OUT)
    vendored()
    with tarfile.open(fileobj=BytesIO(download(ENGINE, ENGINE_SHA256))) as package:
        for member in package.getmembers():
            member.name = member.name.removeprefix("package/")
            if member.name.endswith((".js", ".wasm")):
                package.extract(member, OUT / "engine", filter="data")
    with zipfile.ZipFile(OUT / "engine" / "factcov.zip", "w", zipfile.ZIP_DEFLATED) as code:
        for path in sorted((ROOT / "src" / "factcov").rglob("*")):
            if path.suffix in (".py", ".yaml", ".gz"):
                code.write(path, path.relative_to(ROOT / "src"))
    db = open_fixture(SAMPLE_RECORDS)
    records = read_store(db)
    db.close()
    graph = as_json(records)
    text = SAMPLE.read_text("utf-8")
    with checker(graph) as rules:
        write_json("sample.json", {"text": text, "result": coloured(rules, text)})
    shown, changed = facts(records)
    write_json("facts.json", shown)
    write_json("graphs.json", {"sample": graph, **changed})
    today = datetime.now(UTC).strftime("%d %B %Y").lstrip("0")
    write_json("repo.json", {**github.read(SAVED_REPO), "read_on": today})
    write_json("results.json", results())
    size = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
    print(f"built {OUT.relative_to(ROOT)} ({size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
