"""Build the live explorer into build/site, ready for GitHub Pages.

    uv run python scripts/build_site.py
    python -m http.server -d build/site

    OLLAMA_HOST=localhost:11434 uv run python scripts/build_site.py --record   # new model replies

It copies site/, adds Relate's official WebAssembly build, Python for the browser and
the fonts (all checked by SHA-256), this package's own
source, the two demo graphs, a saved copy of one real repository (for when GitHub's hourly limit is
used up; GITHUB_TOKEN is optional here), and the examples compiled here, so the page has something to show
before the engine has loaded and something to compare it with afterwards.
"""

import hashlib
import json
import shutil
import sys
import tarfile
import urllib.request
import zipfile
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

from relatepack import github
from relatepack.answer import build_prompt, generate
from relatepack.cli import open_source
from relatepack.explorer import ask, check, read_all

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "site"
ENGINE = "https://github.com/relatedb/relate/releases/download/v1.5.0/relate-relate-wasm-1.5.0.tgz"
ENGINE_SHA256 = "e9a50713fa006a5d57601151a59697db828d24205d77616e84e39f7e981a6b98"
GRAPHS = {"small": "fixture", "team": str(ROOT / "data" / "eng_vault.rl")}
VENDORED = ROOT / "scripts" / "vendored.json"
SAVED_REPO = "pallets/click"
RESULTS = ROOT / "eval" / "results"
EXAMPLES = ROOT / "site" / "examples.json"
sys.path.insert(0, str(ROOT / "eval"))

from make_report import verdict


def download(url: str, sha256: str) -> bytes:
    """A file the page needs, downloaded once and checked."""
    cached = ROOT / "build" / "downloads" / sha256
    if not cached.exists():
        request = urllib.request.Request(url, headers={"User-Agent": "relatepack-build"})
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


def record(graphs: dict[str, dict]) -> None:
    """Ask the local model every example, and keep its words with the hash of the prompt it read."""
    found = json.loads(EXAMPLES.read_text("utf-8"))
    for example in found:
        compilation = ask(graphs[example["graph"]], example["question"])["compilation"]
        reply = generate(build_prompt(compilation))
        example["reply"] = {
            "model": reply.model,
            "answer": reply.text.strip(),
            "sha256": compilation["sha256"],
        }
    EXAMPLES.write_text(json.dumps(found, indent=2, ensure_ascii=False) + "\n", "utf-8")


def examples(graphs: dict[str, dict]) -> list[dict]:
    """Each example compiled here, with the recorded reply of the local model, checked."""
    found = json.loads(EXAMPLES.read_text("utf-8"))
    for example in found:
        example["result"] = ask(graphs[example["graph"]], example["question"])
        compilation, reply = example["result"]["compilation"], example["reply"]
        if reply["sha256"] != compilation["sha256"]:
            raise SystemExit(f"{example['question']}: the prompt changed; run with --record")
        reply["findings"] = check(reply["answer"], compilation)
    return found


def results() -> dict[str, object]:
    """The test-split and verifier results the page shows; no number is typed by hand."""
    runs = [json.loads(p.read_text("utf-8")) for p in sorted(RESULTS.glob("d*-test-*.json"))]
    tables = {}
    for run in runs:
        tables.setdefault((run["dataset"], run["model"]), []).append(run)
    return {
        "tables": [
            {
                "model": model,
                "verdict": verdict(dataset, rows),
                "rows": [
                    {
                        "arm": r["arm_name"],
                        "ours": r["arm"] in "GH",
                        "correct": r["summary"]["accuracy"]["run1"],
                        "tokens": r["summary"]["prompt_tokens"]["median"],
                    }
                    for r in rows
                ],
            }
            for (dataset, model), rows in tables.items()
        ],
        "verifier": json.loads((RESULTS / "verifier_seed.json").read_text("utf-8"))["total"],
    }


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    shutil.copytree(ROOT / "site", OUT)
    vendored()
    with tarfile.open(fileobj=BytesIO(download(ENGINE, ENGINE_SHA256))) as package:
        for member in package.getmembers():
            member.name = member.name.removeprefix("package/")
            if member.name.endswith((".js", ".wasm")):
                package.extract(member, OUT / "engine", filter="data")
    with zipfile.ZipFile(OUT / "engine" / "relatepack.zip", "w", zipfile.ZIP_DEFLATED) as code:
        for path in sorted((ROOT / "src" / "relatepack").rglob("*")):
            if path.suffix in (".py", ".yaml", ".gz"):
                code.write(path, path.relative_to(ROOT / "src"))
    graphs = {}
    for name, store in GRAPHS.items():
        db = open_source(store)
        graphs[name] = read_all(db)
        db.close()
    if "--record" in sys.argv[1:]:
        record(graphs)
    today = datetime.now(UTC).strftime("%d %B %Y").lstrip("0")
    write_json("repo.json", {**github.read(SAVED_REPO), "read_on": today})
    write_json("graphs.json", graphs)
    write_json("examples.json", examples(graphs))
    write_json("results.json", results())
    size = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
    print(f"built {OUT.relative_to(ROOT)} ({size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
