"""Build the live explorer into build/site, ready for GitHub Pages.

    uv run python scripts/build_site.py
    python -m http.server -d build/site

It copies site/, adds Relate's official WebAssembly build, Python for the browser and
the fonts (all checked by SHA-256), this package's own
source, the sample records, a saved copy of one real repository (for when GitHub's hourly limit is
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

from factcov import github
from factcov.cli import SAMPLE
from factcov.cypher import SAMPLE_RECORDS, open_fixture
from factcov.explorer import checker, coloured, read_all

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


def results() -> dict[str, object]:
    """The regression results the page shows; no number is typed by hand."""
    return {"total": json.loads((RESULTS / "verifier_seed.json").read_text("utf-8"))["total"]}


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
    graph = read_all(db)
    db.close()
    text = SAMPLE.read_text("utf-8")
    with checker(graph) as records:
        write_json("sample.json", {"text": text, "result": coloured(records, text)})
    write_json("graphs.json", {"sample": graph})
    today = datetime.now(UTC).strftime("%d %B %Y").lstrip("0")
    write_json("repo.json", {**github.read(SAVED_REPO), "read_on": today})
    write_json("results.json", results())
    size = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
    print(f"built {OUT.relative_to(ROOT)} ({size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
