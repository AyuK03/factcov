"""Turn a public GitHub repository into a graph: issues, pull requests, people and files (D-073).

Everything comes from GitHub's public API, which needs no account or key: 60 requests an hour for
each internet address, and 10 searches a minute. One read makes 4 requests and `pulls` more. The
command line fetches with urllib and the live explorer with the browser's own fetch; both run load().

Links are only what GitHub records: a merged pull request that says "Fixes #12" resolves issue 12.
"""

import asyncio
import json
import os
import re
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from urllib.parse import quote

API = "https://api.github.com"
PULLS = 20  # pull requests whose files are read; each costs one request
TITLE = 120  # characters kept of a title
_REPO = re.compile(
    r"(?:(?:https?://)?(?:www\.)?github\.com/)?([A-Za-z0-9][A-Za-z0-9-]*)/([\w.-]+?)"
    r"(?:\.git)?(?:[/?#].*)?"
)

Fetch = Callable[[str], Awaitable[str]]


def parse_repo(text: str) -> str:
    """Read "owner/name" or a GitHub address. Raises ValueError for anything else."""
    match = _REPO.fullmatch(text.strip())
    if match is None or set(match[2]) <= {"."}:
        raise ValueError("Write the repository as owner/name, or paste its GitHub address.")
    return f"{match[1]}/{match[2]}"


def _person(user: Mapping[str, Any] | None) -> str:
    # A deleted account comes back as null; GitHub shows it as "ghost".
    return "@" + (user["login"] if user else "ghost").removesuffix("[bot]")


def _title(text: str) -> str:
    # Brackets would read as citations in the prompt, so "[N12]" in a title must not survive.
    return " ".join(text.replace("[", "(").replace("]", ")").split())[:TITLE]


def _closes(repo: str, pull: Mapping[str, Any]) -> list[int]:
    """The issues of this repository that the pull request says it closes, in GitHub's own words."""
    here = rf"(?:(?:{re.escape(repo)})?#|https://github\.com/{re.escape(repo)}/issues/)(\d+)"
    text = f"{pull['title']}\n{pull['body'] or ''}"
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)  # template hints are not claims
    found = re.findall(
        rf"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+{here}\b", text, re.IGNORECASE
    )
    return sorted(set(map(int, found)))


async def load(name: str, fetch: Fetch, pulls: int = PULLS) -> dict[str, Any]:
    """Read a repository. Return its graph, as explorer.checker() takes it, and what was read."""
    about = json.loads(await fetch(f"{API}/repos/{parse_repo(name)}"))
    repo = about["full_name"]

    def search(what: str) -> str:
        query = quote(f"repo:{repo} {what}")
        return f"{API}/search/issues?q={query}&sort=updated&order=desc&per_page=100"

    recent, fixing, fixed = map(
        json.loads,
        await asyncio.gather(
            fetch(f"{API}/repos/{repo}/issues?state=all&sort=updated&direction=desc&per_page=100"),
            fetch(search("is:pr is:merged linked:issue")),
            fetch(search("is:issue is:closed linked:pr")),
        ),
    )
    linked = {item["number"]: item for item in fixed["items"]}
    items = {item["number"]: item for item in [*fixing["items"], *recent]}
    merged = {
        n: item
        for n, item in items.items()
        if "pull_request" in item and item["pull_request"].get("merged_at")
    }
    closes = {n: _closes(repo, item) for n, item in merged.items()}
    # An older issue is kept only if a pull request read here closes it.
    for number in {i for found in closes.values() for i in found} & linked.keys():
        items.setdefault(number, linked[number])

    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []

    def node(node_id: str, label: str, **props: Any) -> str:
        known = {k: v for k, v in props.items() if v is not None}
        nodes.setdefault(node_id, {"id": node_id, "labels": [label], "props": known})
        return node_id

    def edge(src: str, rel: str, dst: str) -> None:
        edges.append({"src": src, "rel": rel, "dst": dst, "props": {}})

    def is_fixed(number: int) -> bool:
        item = items.get(number)
        return item is not None and "pull_request" not in item and item["state"] == "closed"

    for number, item in sorted(items.items()):
        who = _person(item["user"])
        node(who, "Person", name=who[1:])
        if "pull_request" in item:
            merged_at = item["pull_request"].get("merged_at")
            state = "merged" if merged_at else item["state"]
            pull = node(
                f"pr-{number}", "PR", title=_title(item["title"]), state=state, merged_at=merged_at
            )
            edge(who, "WROTE", pull)
        else:
            issue = node(
                f"issue-{number}",
                "Issue",
                title=_title(item["title"]),
                state=item["state"],
                opened_at=item["created_at"],
                closed_at=item["closed_at"],
            )
            edge(who, "REPORTED", issue)
    fixes = {n: [i for i in found if is_fixed(i)] for n, found in closes.items()}
    for number, issues in sorted(fixes.items()):
        for issue in issues:
            edge(f"issue-{issue}", "RESOLVED_BY", f"pr-{number}")

    # The newest fixes first, then the newest other changes.
    chosen = sorted(merged, key=lambda n: (bool(fixes[n]), n), reverse=True)[:pulls]
    changed = await asyncio.gather(
        *(fetch(f"{API}/repos/{repo}/pulls/{n}/files?per_page=100") for n in chosen)
    )
    paths = {
        n: sorted({f["filename"] for f in json.loads(text)}) for n, text in zip(chosen, changed)
    }
    # A short name such as "core.py" can be asked about if only one file read here has it.
    short = Counter(p.rsplit("/")[-1] for p in {p for found in paths.values() for p in found})
    for number, found in sorted(paths.items()):
        for path in found:
            base = path.rsplit("/")[-1]
            node(path, "File", name=base if short[base] == 1 else None)
            edge(f"pr-{number}", "MODIFIED", path)

    graph = {"nodes": list(nodes.values()), "edges": edges}
    # Closed as done, with no pull request linked to it that GitHub or this read knows of.
    done = [
        n
        for n, i in items.items()
        if is_fixed(n) and i.get("state_reason") == "completed" and n not in linked
    ]
    return {
        "repo": repo,
        "url": about["html_url"],
        "graph": graph,
        "counts": dict(Counter(n["labels"][0] for n in graph["nodes"])),
        "files_read_for": len(chosen),
        "report": example_report(graph),
        "gaps": gaps(graph, done),
    }


def example_report(graph: Mapping[str, Any]) -> str:
    """A short report about the newest fix here, or the newest change. Some of it is true. An
    unrecorded detail, a wrong status and a wrong fix are put in, for the page to show. Nothing false
    is said about a person."""

    def links(rel: str) -> list[tuple[str, str]]:
        return sorted(
            ((e["src"], e["dst"]) for e in graph["edges"] if e["rel"] == rel),
            key=lambda p: [int(re.sub(r"\D", "", x) or 0) for x in reversed(p)],
            reverse=True,
        )

    def called(record: str) -> str:
        return record.replace("pr-", "PR ").replace("issue-", "issue ")

    fixes = links("RESOLVED_BY")
    wrote = {dst: src for src, dst in links("WROTE")}
    if not wrote:
        return ""
    issue, pull = fixes[0] if fixes else (None, max(wrote, key=lambda p: int(p[3:])))
    pull_, issue_ = called(pull), called(issue or "")
    lines = []
    if issue:
        reporter = next(who for who, i in links("REPORTED") if i == issue)
        lines.append(f"{pull_} resolved {issue_}. {reporter} reported {issue_}.")
    lines.append(f"{wrote[pull]} wrote {pull_}, and it was released the same day.")
    if path := next((f for p, f in links("MODIFIED") if p == pull), None):
        lines.append(f"{pull_} modified {path}.")
    if issue:
        if other := next((p for p in wrote if (issue, p) not in fixes), None):
            lines.append(f"{called(other)} resolved {issue_}.")
        lines.append(f"{issue_.capitalize()} is still open.")
    return " ".join(lines)


def gaps(graph: Mapping[str, Any], done: list[int]) -> list[dict[str, Any]]:
    """What the records read here do not say, and what would fill it. Each lists its examples."""
    fixed = {e["src"] for e in graph["edges"] if e["rel"] == "RESOLVED_BY"}
    unexplained = [f"issue-{n}" for n in sorted(done, reverse=True) if f"issue-{n}" not in fixed]
    authors = {e["dst"]: e["src"] for e in graph["edges"] if e["rel"] == "WROTE"}
    changes: dict[str, list[str]] = defaultdict(list)
    for e in graph["edges"]:
        if e["rel"] == "MODIFIED":
            changes[e["dst"]].append(authors[e["src"]])
    alone = [p for p, who in sorted(changes.items()) if len(who) >= 3 and len(set(who)) == 1]
    found = [
        {
            "gap": "Closed as done, with no linked pull request",
            "advice": 'Write "Fixes #123" in the pull request, and GitHub records the link.',
            "examples": unexplained,
        },
        {
            "gap": "Changed three times or more, always by the same person",
            "advice": "Ask a second person to review or make the next change.",
            "examples": alone,
        },
    ]
    return [g for g in found if g["examples"]]


def fetch(url: str) -> str:
    """Fetch for the command line. GITHUB_TOKEN is optional: it only raises GitHub's hourly limit."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "factcov"}
    if token := os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    try:
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise ValueError("no public repository with that name was found on GitHub") from error
        if error.code in (403, 429):
            raise ValueError(
                "GitHub's free limit for this internet address is used up; try again in an hour, "
                "or set GITHUB_TOKEN"
            ) from error
        raise


def read(name: str, pulls: int = PULLS) -> dict[str, Any]:
    """load() for the command line, a few requests at a time."""

    async def run() -> dict[str, Any]:
        slots = asyncio.Semaphore(8)

        async def get(url: str) -> str:
            async with slots:
                return await asyncio.to_thread(fetch, url)

        return await load(name, get, pulls)

    return asyncio.run(run())
