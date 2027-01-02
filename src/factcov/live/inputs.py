"""What the result of a paragraph can depend on.

`needed()` picks, from all facts of a team, the few that can matter to a text. Checking the text
against those gives the same result as checking it against everything, so a result may be kept for as
long as they stay the same (recheck.py). tests/test_inputs.py compares the two on random changes.

It follows what verifier.py and wording.py read from the records:

- Records the text names, and everything their links lead to. "Login v2" is another record than
  "Login", so a name counts as soon as its letters are in the text, with more around them or not.
- Incidents whose title is in the text: one that is not named makes "this incident" unclear.
- After "another": a second incident with the same severity or title.
- Words that mean something only because some record uses them, whichever that is: the status
  "deferred", the "TASK" of TASK-9, a kind of link. A stand-in says so, that no text can name. A real
  record would do as well, but then each change to it would count as a change for every text.

shortcut: knows the records that notes.py makes, extend it when there are other kinds
"""

import re
from collections.abc import Iterable, Mapping
from functools import lru_cache
from typing import Any

from factcov import notes

Graph = dict[str, list[dict[str, Any]]]
Fact = Mapping[str, str]

_NOBODY = "\ue000"  # stand-ins start with it; reports and facts cannot hold it
_LAST = "9" * 30  # number of a stand-in such as TASK-999..., sorted after the real ones
_BREAK = re.compile(r"\n\s*\n")
_FULL_STOP = re.compile(
    r"[.!?][\s\"'”’)*_]*$"
)  # as in verifier.py: here it forgets "this incident"


def letters(text: str) -> str:
    """A text without case, spaces, hyphens and "#", which names may be written with or without."""
    return re.sub(r"[\s#\u2011\u0307-]+", "", text.casefold().replace("ı", "i"))


def paragraphs(text: str) -> list[tuple[str, str]]:
    """Split a text where the checker forgets what came before. Each piece comes with the blank lines
    after it, and is checked by itself."""
    found, start = [], 0
    for blank in _BREAK.finditer(text):
        if _FULL_STOP.search(text[start : blank.start()]):
            found.append((text[start : blank.start()], blank[0]))
            start = blank.end()
    return [*found, (text[start:], "")]


@lru_cache(maxsize=20_000)
def _block(lines: tuple[str, ...]) -> Graph:
    """One incident with its services and changes."""
    return notes.read("\n".join(lines))


class Facts:
    """All facts of a team at one moment, ready to be asked what a text needs."""

    def __init__(self, facts: Iterable[Fact]) -> None:
        blocks: dict[str, list[str]] = {}
        for f in facts:
            blocks.setdefault(f["name"], [f["name"]]).append(f"{f['field']}: {f['value']}")
        graphs = [_block(tuple(lines)) for lines in blocks.values()]
        self.nodes: dict[str, dict[str, Any]] = {g["nodes"][0]["id"]: g["nodes"][0] for g in graphs}
        self.links: dict[str, list[dict[str, Any]]] = {}
        for g in graphs:
            for node in g["nodes"][1:]:
                self.nodes.setdefault(node["id"], node)
            self.links[g["nodes"][0]["id"]] = g["edges"]

        self.names: list[tuple[str, str]] = []  # letters of an id, a name or a title, and the id
        self.prefixes: dict[str, str] = {}  # "task" -> Incident
        self.words: dict[str, set[str]] = {"status": set(), "impact": set()}
        for node_id in sorted(self.nodes):
            node = self.nodes[node_id]
            props = node["props"]
            spelled = {node_id, *(props[k] for k in ("name", "key", "title") if props.get(k))}
            self.names += [(letters(x), node_id) for x in spelled]
            if numbered := re.fullmatch(r"([A-Za-z]+)-\d+", node_id):
                self.prefixes[numbered[1].lower()] = node["labels"][0]
            for prop, used in self.words.items():
                if props.get(prop):
                    used.add(props[prop].lower())
        self.kinds = sorted(
            {
                (e["rel"], *(self.nodes[e[end]]["labels"][0] for end in ("src", "dst")))
                for edges in self.links.values()
                for e in edges
            }
        )

    def all(self) -> Graph:
        return {
            "nodes": [self.nodes[i] for i in sorted(self.nodes)],
            "edges": [e for i in sorted(self.links) for e in self.links[i]],
        }

    def needed(self, text: str) -> Graph:
        """The facts that the result of this text can depend on."""
        if re.search(r"N\d", text):
            return self.all()  # may be a citation such as [N570], numbered over all records
        said = letters(text)
        said += "\n" + said.replace("pullrequest", "pr")
        chosen = {node_id for name, node_id in self.names if name in said}
        if "another" in said:
            chosen |= set(self._twins(chosen))
        waiting, edges = sorted(chosen), []
        while waiting:
            for edge in self.links.get(waiting.pop(), ()):
                edges.append(edge)
                if edge["dst"] not in chosen:
                    chosen.add(edge["dst"])
                    waiting.append(edge["dst"])
        edges.sort(key=lambda e: (e["src"], e["rel"], e["dst"]))
        stand_ins, kinds = self._stand_ins(said)
        return {
            "nodes": [*(self.nodes[i] for i in sorted(chosen)), *stand_ins],
            "edges": [*edges, *kinds],
        }

    def _twins(self, chosen: Iterable[str]) -> Iterable[str]:
        """For "another minor issue": an incident of the same kind with the same severity or title."""
        for node_id in sorted(chosen):
            for prop in ("impact", "title"):
                if value := self.nodes[node_id]["props"].get(prop):
                    kind = node_id.rpartition("-")[0]
                    twin = (
                        i
                        for i in sorted(self.nodes)
                        if i != node_id
                        and i.rpartition("-")[0] == kind
                        and self.nodes[i]["props"].get(prop) == value
                    )
                    yield from [i for i in [next(twin, None)] if i]

    def _stand_ins(self, said: str) -> Iterable[list[dict[str, Any]]]:
        nodes = {f"{_NOBODY}{label}": [label] for _, *labels in self.kinds for label in labels}
        made = [{"id": i, "labels": labels, "props": {}} for i, labels in sorted(nodes.items())]
        for prop, used in self.words.items():
            # The first only says that there are such words.
            for n, word in enumerate(
                [_NOBODY] * bool(used) + sorted(w for w in used if letters(w) in said)
            ):
                made.append({"id": f"{_NOBODY}{prop}{n}", "labels": [], "props": {prop: word}})
        for prefix, label in sorted(self.prefixes.items()):
            if re.search(rf"{re.escape(prefix)}\d", said):
                made.append({"id": f"{prefix}-{_LAST}", "labels": [label], "props": {}})
        edges = [
            {"src": f"{_NOBODY}{a}", "rel": rel, "dst": f"{_NOBODY}{b}", "props": {}}
            for rel, a, b in self.kinds
        ]
        return made, edges
