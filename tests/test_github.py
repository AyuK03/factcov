"""A GitHub repository becomes a graph that holds only links GitHub records (D-073)."""

import asyncio
import json
from urllib.parse import unquote

import pytest

from factcov import github
from factcov.adapters import open_source
from factcov.answer import graph_draft
from factcov.compiler import compile_question
from factcov.explorer import checker, coloured, write_store
from factcov.verifier import verify


def item(number, title, body="", who="ann", state="closed", merged=None, **more):
    found = {
        "number": number,
        "title": title,
        "body": body,
        "state": state,
        "state_reason": "completed" if state == "closed" else None,
        "user": {"login": who} if who else None,
        "created_at": "2026-01-01T00:00:00Z",
        "closed_at": "2026-01-02T00:00:00Z" if state == "closed" else None,
    }
    if merged is not None:
        found["pull_request"] = {"merged_at": "2026-01-02T00:00:00Z" if merged else None}
    return {**found, **more}


ISSUES = [
    item(1, "Crash on empty input"),
    item(2, "Slow start", state="open"),
    item(3, "Wrong colour [N12]\nin dark mode", who=None),
    item(4, "Typo"),
    item(5, "Not a bug", state_reason="not_planned"),
]
PULLS = [
    item(10, "Handle empty input", "Fixes #1, closes acme/other#4", "bob", merged=True),
    item(11, "Start faster", "fixes #2", "bob", merged=True),  # issue 2 is open again
    item(12, "Try a new colour", "Resolves #3", "cat", merged=False),  # never merged
    item(13, "Docs", "<!-- Fixes #4 -->See #4", "dependabot[bot]", merged=True),
    item(14, "Tidy", "resolved https://github.com/acme/widgets/issues/3", "cat", merged=True),
]
FILES = {
    10: ["src/app.py", ".github/ci.yml"],
    11: ["src/app.py", "web/[id]/page.tsx"],
    13: ["src/app.py", "README.md"],
    14: ["lib/app.py"],
}


def answers(url):
    path = unquote(url).removeprefix(github.API)
    if path.startswith("/search/issues?q=repo:acme/widgets is:pr"):
        return {"items": [PULLS[0], PULLS[4]]}
    if path.startswith("/search/issues?q=repo:acme/widgets is:issue"):
        return {"items": [ISSUES[0], ISSUES[2]]}
    if path.startswith("/repos/acme/widgets/issues?"):
        return [*ISSUES, *PULLS]
    if path.startswith("/repos/acme/widgets/pulls/"):
        return [{"filename": f} for f in FILES[int(path.split("/")[5])]]
    assert path == "/repos/acme/widgets"
    return {"full_name": "acme/widgets", "html_url": "https://github.com/acme/widgets"}


@pytest.fixture(scope="module")
def repo():
    async def fetch(url):
        return json.dumps(answers(url))

    return asyncio.run(github.load("acme/widgets", fetch))


@pytest.fixture(scope="module")
def ask(repo, tmp_path_factory):
    out = tmp_path_factory.mktemp("store") / "widgets.rl"
    write_store(repo["graph"], out)
    db = open_source(out)

    def answer(question):
        compilation = compile_question(db, question, max_tokens=450).to_json()
        return compilation, graph_draft(compilation)

    yield answer
    db.close()


def links(repo, rel):
    return {(e["src"], e["dst"]) for e in repo["graph"]["edges"] if e["rel"] == rel}


@pytest.mark.parametrize(
    "text",
    [
        "acme/widgets",
        " acme/widgets/ ",
        "github.com/acme/widgets",
        "https://github.com/acme/widgets.git",
        "https://www.github.com/acme/widgets/pull/3?a=b#c",
    ],
)
def test_reads_a_name_or_an_address(text):
    assert github.parse_repo(text) == "acme/widgets"


@pytest.mark.parametrize(
    "text", ["", "widgets", "https://gitlab.com/acme/widgets", "a b/c", "a/.."]
)
def test_refuses_anything_else(text):
    with pytest.raises(ValueError, match="owner/name"):
        github.parse_repo(text)


def test_a_fix_is_a_merged_pull_request_that_closes_a_closed_issue_here(repo):
    assert links(repo, "RESOLVED_BY") == {("issue-1", "pr-10"), ("issue-3", "pr-14")}


def test_people_files_and_titles(repo):
    nodes = {n["id"]: n for n in repo["graph"]["nodes"]}
    assert ("@dependabot", "pr-13") in links(repo, "WROTE")
    assert ("@ghost", "issue-3") in links(repo, "REPORTED")  # a deleted account
    assert nodes["issue-3"]["props"]["title"] == "Wrong colour (N12) in dark mode"
    # A short name is offered only when one file has it.
    assert nodes[".github/ci.yml"]["props"] == {"name": "ci.yml"}
    assert nodes["src/app.py"]["props"] == nodes["lib/app.py"]["props"] == {}


def test_only_the_asked_number_of_pull_requests_is_read_in_detail():
    asked = []

    async def fetch(url):
        asked.append(url)
        return json.dumps(answers(url))

    found = asyncio.run(github.load("acme/widgets", fetch, pulls=2))
    assert found["files_read_for"] == 2
    assert [u.split("/")[-2] for u in asked if "/pulls/" in u] == ["14", "10"]  # the fixes first
    assert len(asked) == 4 + 2


@pytest.mark.parametrize(
    ("question", "says"),
    [
        ("Which PR fixed issue-1?", ["issue-1 was resolved by PR pr-10"]),
        ("Which PR fixed issue #1?", ["issue-1 was resolved by PR pr-10"]),
        ("which pull request fixed #1", ["issue-1 was resolved by PR pr-10"]),
        ("Which issue did PR #10 fix?", ["issue-1 was resolved by PR pr-10"]),
        ("Who fixed issue 1?", ["@bob wrote PR pr-10", "issue-1 was resolved by PR pr-10"]),
        ("Who reported #3?", ["@ghost reported Issue issue-3"]),
        ("Which files did pr-10 change?", ["modified File src/app.py", "File .github/ci.yml"]),
        ("What did pr-10 change?", ["modified File src/app.py", "File .github/ci.yml"]),
        ("Who changed src/app.py?", ["@bob wrote PR pr-1", "@dependabot wrote PR pr-13"]),
        ("Who changed .github/ci.yml?", ["@bob wrote PR pr-10"]),
        ("Who changed web/[id]/page.tsx?", ["@bob wrote PR pr-11"]),
        ("What fixed the crash on empty input?", ["issue-1 was resolved by PR pr-10"]),
    ],
)
def test_answers_are_right_and_supported(ask, question, says):
    compilation, answer = ask(question)
    plain = answer
    for alias in compilation["aliases"]:
        plain = plain.replace(f" [{alias}]", "")
    for part in says:
        assert part in plain
    assert {f.verdict for f in verify(answer, compilation).findings} == {"SUPPORTED"}


@pytest.mark.parametrize(
    "question",
    [
        "Which PR fixed issue-2?",  # open again
        "Which PR fixed issue-4?",  # only mentioned
        "Who fixed issue-4?",
        "Who owns src/app.py?",  # GitHub does not say
        "What did pr-12 change?",  # its files were not read
        "Which PR fixed issue-99?",
    ],
)
def test_gives_up_when_nothing_on_record_says_it(ask, question):
    assert ask(question)[1] == "Not enough information.\n"


def test_the_example_report_shows_every_outcome(repo):
    with checker(repo["graph"]) as records:
        parts = coloured(records, repo["report"])["parts"]
    assert [(p["sentence"], p["verdict"]) for p in parts if p != " "] == [
        ("issue-3 was resolved by pr-14.", "SUPPORTED"),
        ("@ghost reported issue-3.", "SUPPORTED"),
        ("@cat wrote pr-14, and it was released the same day.", "PARTIAL"),
        ("pr-14 modified lib/app.py.", "SUPPORTED"),
        ("pr-13 resolved issue-3.", "UNSUPPORTED"),
        ("issue-3 is still open.", "CONTRADICTED"),
    ]


def test_a_repository_without_fixes_or_changes_still_gets_a_report():
    wrote = {"src": "@ann", "rel": "WROTE", "dst": "pr-7", "props": {}}
    assert github.example_report({"nodes": [], "edges": [wrote]}).startswith("@ann wrote pr-7")
    assert github.example_report({"nodes": [], "edges": []}) == ""


def test_gaps(repo):
    # Issue 4 has no link; 5 was not planned; 1 and 3 are fixed; one person never made 3 changes.
    assert [(g["gap"][:14], g["examples"]) for g in repo["gaps"]] == [
        ("Closed as done", ["issue-4"])
    ]


def test_a_store_is_replaced_and_other_files_are_not(repo, ask, tmp_path):
    out = tmp_path / "widgets.rl"
    for _ in range(2):  # the second replaces the first
        write_store(repo["graph"], out)
    db = open_source(out)
    try:
        stored = compile_question(db, "Which PR fixed #1?", max_tokens=450)
    finally:
        db.close()
    assert stored.to_json()["sha256"] == ask("Which PR fixed #1?")[0]["sha256"]
    (tmp_path / "notes.md").write_text("mine")
    with pytest.raises(ValueError, match=r"not a \.rl store"):
        write_store(repo["graph"], tmp_path / "notes.md")
