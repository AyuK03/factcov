"""The tables of FactCov Live. Each function is one transaction.

Whoever changes anything first locks the team's row. So log numbers are given out in the order the
changes are saved, without gaps, and a reader that has seen number 7 never misses number 6.
"""

import os
import re
from importlib.resources import files
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from factcov import notes

URL = os.environ.get("FACTCOV_DB", "postgresql://factcov:factcov@127.0.0.1:5433/factcov")
CHANNEL = "factcov"
FIELDS = (
    "title",
    "status",
    "severity",
    "started",
    "resolved",
    "services",
    "caused by",
    "fixed by",
)
LEASE = 30  # seconds a worker has before another one may take the report
BATCH = 25  # reports that a worker takes at once
TEXT, VALUE = 5000, 300  # most characters of a report and of a value
REPORTS, INCIDENTS = 100, 3000  # most of each in a team

Row = dict[str, Any]


class Conflict(Exception):
    """Somebody else changed it first."""


def connect() -> psycopg.Connection[Row]:
    return psycopg.connect(URL, autocommit=True, row_factory=dict_row, connect_timeout=5)


def create(db: psycopg.Connection[Row]) -> None:
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(4242)")  # two servers may start together
        db.execute(files(__package__).joinpath("schema.sql").read_text("utf-8"))


def _lock(db: psycopg.Connection[Row], team: str) -> None:
    db.execute("INSERT INTO teams (team) VALUES (%s) ON CONFLICT DO NOTHING", [team])
    db.execute("SELECT 1 FROM teams WHERE team = %s FOR UPDATE", [team])


def _log(
    db: psycopg.Connection[Row], team: str, kind: str, body: Row, event_id: str | None = None
) -> int:
    row = db.execute("UPDATE teams SET seq = seq + 1 WHERE team = %s RETURNING seq", [team])
    seq = row.fetchone()["seq"]
    db.execute(
        "INSERT INTO log (team, seq, kind, event_id, body) VALUES (%s, %s, %s, %s, %s)",
        [team, seq, kind, event_id, Jsonb(body)],
    )
    db.execute("SELECT pg_notify(%s, %s)", [CHANNEL, team])  # sent when the transaction is saved
    return seq


def _facts(db: psycopg.Connection[Row], team: str) -> list[Row]:
    return db.execute(
        "SELECT incident, name, field, value FROM facts WHERE team = %s "
        "ORDER BY incident, array_position(%s::text[], field)",
        [team, list(FIELDS)],
    ).fetchall()


def _clean(what: str, text: Any, longest: int) -> str:
    """One line of plain text. A line break in a value could otherwise add a fact of its own."""
    if not isinstance(text, str):
        raise ValueError(f"The {what} must be text.")  # noqa: TRY004
    text = " ".join(text.split())
    if len(text) > longest or not text.isprintable():
        raise ValueError(f"The {what} must be plain text of at most {longest} characters.")
    return text


def _refs(
    db: psycopg.Connection[Row], team: str, key: str, name: str, known: dict[str, str], field: str
) -> list[str]:
    """Refuse an incident that cannot be read, and return what its new fact refers to."""

    def read(facts: dict[str, str]) -> dict[str, Any]:
        return notes.read("\n".join([name, *(f"{f}: {v}" for f, v in facts.items())]))

    try:
        read({f: known[f] for f in FIELDS if f in known})
        edges = read({field: known[field]})["edges"] if field in known else []
    except ValueError as error:
        raise ValueError(str(error).rpartition("”: ")[2]) from None
    refs = sorted({e["dst"] for e in edges})
    # One id, one kind of thing. Else its kind would depend on which fact is read first.
    both = db.execute(
        "SELECT incident FROM facts WHERE team = %s AND incident = ANY(%s) "
        "UNION SELECT %s WHERE %s = ANY(%s) "
        "  OR EXISTS (SELECT 1 FROM facts WHERE team = %s AND %s = ANY(refs)) ORDER BY incident LIMIT 1",
        [team, refs, key, key, refs, team, key],
    ).fetchone()
    if both:
        raise ValueError(f"{both['incident']} cannot be an incident and a service or change.")
    count = db.execute(
        "SELECT count(DISTINCT incident) AS n FROM facts WHERE team = %s AND incident <> %s",
        [team, key],
    )
    if count.fetchone()["n"] >= INCIDENTS:
        raise ValueError(f"There are already {INCIDENTS} incidents.")
    return refs


def add_fact(
    db: psycopg.Connection[Row], team: str, event_id: Any, incident: Any, field: Any, value: Any
) -> tuple[int, bool]:
    """Save a fact; an empty value removes it. Returns its log number, and whether it is new: the
    same event sent again changes nothing. A fact that cannot be read is refused here, because it
    would stop the check of every report."""
    event_id = _clean("event id", event_id, 100)
    incident, value = _clean("incident", incident, 60), _clean("value", value, VALUE)
    if not event_id:
        raise ValueError("The event id is missing.")
    if field not in FIELDS:
        raise ValueError(f"The field must be one of: {', '.join(FIELDS)}.")
    try:
        key, name = notes.numbered(incident)
    except ValueError:
        raise ValueError("Name the incident with a number, such as INC-42.") from None
    with db.transaction():
        _lock(db, team)
        old = db.execute(
            "SELECT seq, body FROM log WHERE team = %s AND event_id = %s", [team, event_id]
        ).fetchone()
        if old:
            if [old["body"][k] for k in ("incident", "field", "value")] != [key, field, value]:
                raise Conflict("This event id was used for another fact.")
            return old["seq"], False
        rows = db.execute(
            "SELECT name, field, value FROM facts WHERE team = %s AND incident = %s", [team, key]
        ).fetchall()
        now = {f["field"]: f["value"] for f in rows}
        was, name = now.pop(field, ""), rows[0]["name"] if rows else name
        refs = _refs(db, team, key, name, {**now, field: value} if value else now, field)
        body = {"incident": key, "name": name, "field": field, "value": value, "was": was}
        seq = _log(db, team, "fact", body, event_id)
        if value == was:
            return seq, True  # nothing to check again
        if value:
            db.execute(
                "INSERT INTO facts (team, incident, name, field, value, refs) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (team, incident, field) "
                "DO UPDATE SET value = EXCLUDED.value, refs = EXCLUDED.refs",
                [team, key, name, field, value, refs],
            )
        else:
            db.execute(
                "DELETE FROM facts WHERE team = %s AND incident = %s AND field = %s",
                [team, key, field],
            )
        db.execute("UPDATE teams SET facts = %s WHERE team = %s", [seq, team])
        return seq, True


def save_report(
    db: psycopg.Connection[Row], team: str, report: str, text: Any, based_on: Any, title: str = ""
) -> int:
    """Save a new text of a report. `based_on` is the revision that was edited, 0 for a new report:
    an edit of an older one is refused, so nobody's words are overwritten unseen."""
    report = _clean("report's name", report, 60)
    if not isinstance(text, str) or not text.strip() or len(text) > TEXT:
        raise ValueError(f"A report must be text of 1 to {TEXT} characters.")
    text = text.replace("\r\n", "\n")
    if re.search("[\0\ud800-\uf8ff]", text):  # broken and private characters, see inputs.py
        raise ValueError("The report holds a character that is not text.")
    with db.transaction():
        _lock(db, team)
        old = db.execute(
            "SELECT revision, title FROM reports WHERE team = %s AND id = %s", [team, report]
        ).fetchone()
        if based_on != (old["revision"] if old else 0):
            raise Conflict("Somebody changed this report after you opened it.")
        count = db.execute("SELECT count(*) AS n FROM reports WHERE team = %s", [team])
        if not old and count.fetchone()["n"] >= REPORTS:
            raise ValueError(f"There are already {REPORTS} reports.")
        title, revision = old["title"] if old else title or report, based_on + 1
        db.execute(
            "INSERT INTO reports (team, id, title, text, revision) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (team, id) DO UPDATE SET text = EXCLUDED.text, "
            "revision = EXCLUDED.revision, attempts = 0, due_at = now()",
            [team, report, title, text, revision],
        )
        body = {"id": report, "title": title, "text": text, "revision": revision}
        _log(db, team, "report", body)
        return revision


def take(db: psycopg.Connection[Row], most: int = BATCH) -> list[Row]:
    """Take reports of one team that are due. No two workers get the same one (SKIP LOCKED), and one
    that a crashed worker held is due again after LEASE seconds."""
    due = "r.due_at <= now() AND (r.checked_revision < r.revision OR r.checked_facts < t.facts)"
    return db.execute(
        "UPDATE reports SET attempts = attempts + 1, due_at = now() + make_interval(secs => %s) "
        "WHERE (team, id) IN (SELECT r.team, r.id FROM reports r JOIN teams t USING (team) "
        f"  WHERE {due} AND r.team = (SELECT r.team FROM reports r JOIN teams t USING (team) "
        f"    WHERE {due} ORDER BY r.due_at, r.team LIMIT 1) "
        "  ORDER BY r.due_at, r.id LIMIT %s FOR UPDATE OF r SKIP LOCKED) "
        "RETURNING team, id, attempts",
        [LEASE, most],
    ).fetchall()


def read_job(
    db: psycopg.Connection[Row], team: str, reports: list[str], known: int = -1
) -> tuple[int, list[Row] | None, list[Row]]:
    """The number of the facts, the facts, and the reports, as they were at one moment. The facts are
    None if they are still those of number `known`."""
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        row = db.execute("SELECT facts FROM teams WHERE team = %s", [team]).fetchone()
        texts = db.execute(
            "SELECT id, text, revision, pieces FROM reports WHERE team = %s AND id = ANY(%s) ORDER BY id",
            [team, reports],
        ).fetchall()
        return row["facts"], None if row["facts"] == known else _facts(db, team), texts


def finish(
    db: psycopg.Connection[Row],
    team: str,
    version: int,
    results: list[tuple[str, int, Row, Row]],
    counts: Row,
) -> list[str]:
    """Save the results (report, revision, result, pieces) of a batch, and return the reports saved. Where
    a newer result is there, the old one is dropped: a slow worker must not bring it back. One log
    entry tells of the batch, and holds only the results that differ from the last ones."""
    with db.transaction():
        _lock(db, team)
        rows = db.execute(
            "SELECT id, result, pieces, checked_revision AS r, checked_facts AS f FROM reports "
            "WHERE team = %s AND id = ANY(%s)",
            [team, [r[0] for r in results]],
        ).fetchall()
        old = {row["id"]: row for row in rows}
        told, same, new = [], [], []
        for report, revision, result, pieces in results:
            was = old[report]
            if (
                was["r"] > revision
                or was["f"] > version
                or (was["r"], was["f"]) == (revision, version)
            ):
                continue
            entry = {"id": report, "revision": revision}
            if was["result"] != result:
                entry["result"] = result
            if was["result"] == result and was["pieces"] == pieces:
                same.append([revision, version, team, report])
            else:
                new.append([Jsonb(result), Jsonb(pieces), revision, version, team, report])
            told.append(entry)
        done = (
            "checked_revision = %s, checked_facts = %s, attempts = 0, due_at = now() "
            "WHERE team = %s AND id = %s"
        )
        with db.cursor() as many:
            many.executemany(f"UPDATE reports SET {done}", same)
            many.executemany(f"UPDATE reports SET result = %s, pieces = %s, {done}", new)
        if told:
            _log(db, team, "result", {"version": version, "reports": told, **counts})
        return [entry["id"] for entry in told]


def put_back(db: psycopg.Connection[Row], team: str, report: str, attempts: int) -> None:
    """After a failed check: try again later, and later each time, up to a minute."""
    db.execute(
        "UPDATE reports SET due_at = now() + make_interval(secs => %s) WHERE team = %s AND id = %s",
        [min(60, 2**attempts), team, report],
    )


def snapshot(db: psycopg.Connection[Row], team: str) -> Row:
    """Everything a page shows, at one moment of the log."""
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        row = db.execute("SELECT seq, facts FROM teams WHERE team = %s", [team]).fetchone()
        reports = db.execute(
            "SELECT id, title, text, revision, result, checked_revision, checked_facts "
            "FROM reports WHERE team = %s ORDER BY id",
            [team],
        ).fetchall()
        return {
            "seq": row["seq"] if row else 0,
            "version": row["facts"] if row else 0,
            "facts": _facts(db, team),
            "reports": reports,
        }
