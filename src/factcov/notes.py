"""Read incidents that somebody typed as plain lines, one block for each incident:

    INC-42                              (or "INC-42: Customers could not log in")
    title: Customers could not log in
    status: resolved
    started: 2026-01-05 09:15
    resolved: 2026-01-05 12:00
    services: Login, Search
    caused by: PR 412

The live page and `--store records.txt` both read this. A line that cannot be read is an error, and
not left out: a fact that silently goes missing would turn into a wrong verdict.
"""

import re
from datetime import UTC, datetime
from typing import Any

# What people write, and the property or link it stands for.
FIELDS = {
    **dict.fromkeys(("title", "name", "summary"), "title"),
    "status": "status",
    **dict.fromkeys(("severity", "sev", "impact"), "severity"),
    **dict.fromkeys(("started", "start", "began", "detected"), "occurred_at"),
    **dict.fromkeys(("resolved", "ended", "end", "resolved at"), "resolved_at"),
    **dict.fromkeys(
        ("services", "service", "affected", "affected services", "affected components"), "AFFECTED"
    ),
    **dict.fromkeys(("caused by", "cause"), "CAUSED_BY"),
    **dict.fromkeys(("fixed by", "resolved by"), "RESOLVED_BY"),
}
NAME = re.compile(r"([A-Za-z][A-Za-z ]*?)[ -]?#?(\d+)")
LIMIT = 200  # incidents


def numbered(text: str) -> tuple[str, str]:
    """The id and the name of a numbered record: "INC-42", "Incident 42" or "PR #412"."""
    match = NAME.fullmatch(text.strip())
    if not match:
        raise ValueError
    return f"{'-'.join(match[1].lower().split())}-{match[2]}", text.strip()


def _time(text: str) -> str:
    """A time as the records hold it. Without a zone it is UTC, as the page says."""
    text = re.sub(
        r"(?<!\d)(\d):", r"0\1:", re.sub(r"\s*UTC$", "Z", text.strip(), flags=re.IGNORECASE)
    )
    when = datetime.fromisoformat(text)
    when = when.replace(tzinfo=when.tzinfo or UTC).astimezone(UTC)
    if ":" not in text:
        return f"{when:%Y-%m-%d}"
    return f"{when:%Y-%m-%dT%H:%M:%SZ}"


def read(text: str) -> dict[str, list[dict[str, Any]]]:
    """The incidents as a graph, as explorer.checker() takes it. Raises ValueError with the line
    that cannot be read."""
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    now: dict[str, Any] | None = None

    def link(rel: str, dst: str) -> None:
        edges.append({"src": now["id"], "rel": rel, "dst": dst, "props": {}})

    for number, line in enumerate(text.splitlines(), 1):
        # Brackets would read as citations, as in github.py.
        line = line.strip().lstrip("-*# ").strip().replace("[", "(").replace("]", ")")
        if not line:
            continue
        where = f"Line {number} of the records, “{line[:60]}”"
        field, colon, said = (part.strip() for part in line.partition(":"))
        what = FIELDS.get(field.lower())
        if not colon or (not what and NAME.fullmatch(field)):
            try:
                node_id, key = numbered(field)
            except ValueError:
                raise ValueError(
                    f"{where}: start an incident with a name and a number, such as INC-42."
                ) from None
            if node_id in nodes:
                raise ValueError(f"{where}: this incident is there twice.")
            now = {"id": node_id, "labels": ["Incident"], "props": {"key": key}}
            if said:
                now["props"]["title"] = said
            nodes[node_id] = now
            continue
        if not what:
            raise ValueError(
                f"{where}: “{field}” is not a field. Use title, status, severity, started, resolved, services, caused by or fixed by."
            )
        if now is None:
            raise ValueError(f"{where}: write the incident's own line first, such as INC-42.")
        if said.lower() in ("", "-", "none yet", "not yet", "unknown", "n/a"):
            continue
        if what == "AFFECTED":
            for name in dict.fromkeys(filter(None, (s.strip() for s in said.split(",")))):
                nodes.setdefault(name, {"id": name, "labels": ["Service"], "props": {"name": name}})
                link(what, name)
        elif what.isupper():
            try:
                change, key = numbered(said)
            except ValueError:
                raise ValueError(
                    f"{where}: name a numbered change, such as PR 412. A cause in free words cannot be compared."
                ) from None
            nodes.setdefault(change, {"id": change, "labels": ["PR"], "props": {"key": key}})
            link(what, change)
        elif what.endswith("_at"):
            try:
                now["props"][what] = _time(said)
            except ValueError:
                raise ValueError(f"{where}: write a time as 2026-01-05 09:15, in UTC.") from None
            start, end = (now["props"].get(k) for k in ("occurred_at", "resolved_at"))
            if start and end and end[: len(start)] < start[: len(end)]:
                raise ValueError(f"{where}: {now['props']['key']} ends before it starts.")
        elif what == "severity":
            digit = re.fullmatch(r"(?:sev(?:erity)?)?[ -]?(\d)", said, re.IGNORECASE)
            now["props"]["sev" if digit else "impact"] = (
                f"SEV-{digit[1]}" if digit else said.lower()
            )
        else:
            now["props"][what] = said.lower() if what == "status" else said
    if sum("Incident" in n["labels"] for n in nodes.values()) > LIMIT:
        raise ValueError(
            f"There are more than {LIMIT} incidents. Keep the ones the report is about."
        )
    if not any("Incident" in n["labels"] for n in nodes.values()):
        raise ValueError(
            "There is no incident in the records yet. Start one with a line such as INC-42."
        )
    return {"nodes": list(nodes.values()), "edges": edges}
