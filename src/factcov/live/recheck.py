"""Check a report again after a change, but only the paragraphs whose needed facts are new.

The result of each paragraph is kept with its report, under a key made of everything it can depend
on: the paragraph, the facts it needs (inputs.py) and the code of the checker. So nothing has to be
thrown away when a fact changes. The paragraph then asks for another key, and any worker, also one
that has just started, can use what another one found.
"""

import hashlib
import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from factcov import explorer
from factcov.live.inputs import Facts, Graph, paragraphs

Pieces = dict[str, list[Any]]  # key -> [words, words proved, parts]


@dataclass(frozen=True)
class Checked:
    result: dict[str, Any]  # as explorer.coloured() gives it
    pieces: Pieces  # to be given to the next check of this report
    again: int  # paragraphs that were checked
    reused: int  # paragraphs whose result was known


def check(facts: Facts, text: str, known: Pieces) -> Checked:
    words = proved = again = reused = 0
    pieces: Pieces = {}
    parts: list[Any] = []
    for paragraph, blank in paragraphs(text):
        if paragraph.strip():
            graph = facts.needed(paragraph)
            key = hashlib.sha256(json.dumps([_code(), paragraph, graph]).encode()).hexdigest()
            found = known.get(key) or pieces.get(key)
            if found:
                reused += 1
            else:
                found = _look(graph, paragraph)
                again += 1
            pieces[key] = found
            words, proved = words + found[0], proved + found[1]
            parts += found[2]
        else:
            parts.append(paragraph)
        parts.append(blank)
    coverage = round(proved / words, 4) if words else 0.0
    return Checked({"coverage": coverage, "parts": _joined(parts)}, pieces, again, reused)


@cache
def _code() -> str:
    """Changes whenever the package does, so a new version never shows what an old one found."""
    package, digest = Path(explorer.__file__).parent, hashlib.sha256()
    for path in sorted(p for p in package.rglob("*") if p.suffix in (".py", ".yaml")):
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _look(graph: Graph, paragraph: str) -> list[Any]:
    with explorer.checker(graph) as checker:
        report = checker.verify(paragraph)
    words = sum(f.words for f in report.findings)
    proved = sum(f.proved for f in report.findings)
    return [words, proved, explorer.parts_of(report, paragraph)]


def _joined(parts: list[Any]) -> list[Any]:
    """Without empty pieces, and with text that stands side by side in one piece."""
    out: list[Any] = []
    for part in parts:
        if isinstance(part, str) and out and isinstance(out[-1], str):
            out[-1] += part
        elif part:
            out.append(part)
    return out
