"""Incidents typed as plain lines, for the live page and `--store records.txt`."""

import json

import pytest

from factcov import notes
from factcov.cli import main
from factcov.explorer import checker, coloured

RECORDS = """\
INC-42: Customers could not log in
severity: major
status: Resolved
started: 2026-01-05 9:15
resolved: 2026-01-05 13:00+01:00
services: Login, Search, Login
caused by: PR 412
fixed by: PR #415

- Incident 7
- title: Slow [beta] checkout
- sev: 2
- status: monitoring
- started: 2026-01-07
- resolved: not yet
"""
REPORT = {
    "INC-42 affected Login and Search.": "SUPPORTED",
    "INC-42 started at 09:15 UTC on 5 January 2026 and was resolved at 12:00 UTC.": "SUPPORTED",
    "PR 412 caused INC-42.": "SUPPORTED",
    "INC-42 was a minor incident.": "CONTRADICTED",
    "INC-42 was caused by PR 415.": "CONTRADICTED",
    "INC-42 was resolved at 13:00 UTC.": "CONTRADICTED",
    "Incident 7 was a SEV-2 incident.": "SUPPORTED",
    "Incident 7 is resolved.": "CONTRADICTED",
    "INC-42 was caused by a storm.": "UNDETERMINED",
}


def test_a_report_is_checked_against_typed_records():
    with checker(notes.read(RECORDS)) as records:
        parts = coloured(records, " ".join(REPORT))["parts"]
    assert {p["sentence"]: p["verdict"] for p in parts if isinstance(p, dict)} == REPORT


def test_every_line_becomes_a_fact():
    graph = notes.read(RECORDS)
    props = {n["id"]: n["props"] for n in graph["nodes"]}
    assert props["inc-42"] == {
        "key": "INC-42",
        "title": "Customers could not log in",
        "impact": "major",
        "status": "resolved",
        "occurred_at": "2026-01-05T09:15:00Z",
        "resolved_at": "2026-01-05T12:00:00Z",
    }
    assert props["incident-7"] == {
        "key": "Incident 7",
        "title": "Slow (beta) checkout",
        "sev": "SEV-2",
        "status": "monitoring",
        "occurred_at": "2026-01-07",
    }
    assert [(e["rel"], e["dst"]) for e in graph["edges"]] == [
        ("AFFECTED", "Login"),
        ("AFFECTED", "Search"),
        ("CAUSED_BY", "pr-412"),
        ("RESOLVED_BY", "pr-415"),
    ]


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("", "no incident"),
        ("title: Login down", "own line first"),
        ("Login was down", "start an incident"),
        ("INC-42\nINC-42", "twice"),
        ("INC-42\nowner: Ann", "“owner” is not a field"),
        ("INC-42\nstarted: yesterday", "write a time as"),
        ("INC-42\nstarted: 2026-13-45 09:15", "write a time as"),
        ("INC-42\ncause: a storm", "numbered change"),
        ("INC-42\nstarted: 2026-01-05 09:15\nresolved: 2026-01-05 08:00", "ends before it starts"),
        ("\n".join(f"INC-{n}" for n in range(201)), "more than 200"),
    ],
)
def test_a_line_that_cannot_be_read_is_an_error(text, says):
    with pytest.raises(ValueError, match=says):
        notes.read(text)


def test_an_end_on_the_day_of_the_start_is_fine():
    notes.read("INC-42\nstarted: 2026-01-05 09:15\nresolved: 2026-01-05")


def test_the_command_line_reads_the_same_file(tmp_path, capsys):
    (tmp_path / "records.txt").write_text(RECORDS)
    (tmp_path / "report.md").write_text(" ".join(REPORT))
    args = ["check", str(tmp_path / "report.md"), "--store", str(tmp_path / "records.txt")]
    assert main([*args, "--json"]) == 1
    said = json.loads(capsys.readouterr().out)
    with checker(notes.read(RECORDS)) as records:
        page = coloured(records, " ".join(REPORT))
    assert round(said["coverage"], 4) == page["coverage"]
