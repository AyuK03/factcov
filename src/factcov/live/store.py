"""The tables of FactCov Live. Each function is one transaction.

Whoever changes anything first locks the team's row. So log numbers are given out in the order the
changes are saved, without gaps, and a reader that has seen number 7 never misses number 6.
"""

import os
from collections.abc import Iterable, Mapping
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
TEXT, VALUE, REPORTS = 5000, 300, 100  # most characters of a report and a value; most reports

Row = dict[str, Any]


class Conflict(Exception):
    """Somebody else changed it first."""


def connect() -> psycopg.Connection[Row]:
    return psycopg.connect(URL, autocommit=True, row_factory=dict_row, connect_timeout=5)


def create(db: psycopg.Connection[Row]) -> None:
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(4242)")  # two servers may start together
        db.execute(files(__package__).joinpath("schema.sql").read_text("utf-8"))


def records(facts: Iterable[Mapping[str, str]]) -> dict[str, list[dict[str, Any]]]:
    """The facts as a graph, as explorer.checker() takes it."""
    incidents: dict[str, list[str]] = {}
    for f in facts:
        incidents.setdefault(f["name"], [f["name"]]).append(f"{f['field']}: {f['value']}")
    if not incidents:
        return {"nodes": [], "edges": []}
    return notes.read("\n".join(line for block in incidents.values() for line in block))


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


def add_fact(
    db: psycopg.Connection[Row], team: str, event_id: Any, incident: Any, field: Any, value: Any
) -> tuple[int, bool]:
    """Save a fact; an empty value removes it. Returns its log number, and whether it is new: the
    same event sent again changes nothing. Facts that cannot all be read together are refused here,
    because one of them would stop the check of every report."""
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
        now = {(f["incident"], f["field"]): f for f in _facts(db, team)}
        was = now.get((key, field), {}).get("value", "")
        name = next((f["name"] for f in now.values() if f["incident"] == key), name)
        now.pop((key, field), None)
        if value:
            now[key, field] = {"incident": key, "name": name, "field": field, "value": value}
        try:
            records(now.values())
        except ValueError as error:
            raise ValueError(str(error).rpartition("”: ")[2]) from None
        body = {"incident": key, "name": name, "field": field, "value": value, "was": was}
        seq = _log(db, team, "fact", body, event_id)
        if value == was:
            return seq, True  # nothing to check again
        if value:
            db.execute(
                "INSERT INTO facts VALUES (%s, %s, %s, %s, %s) "
                "ON CONFLICT (team, incident, field) DO UPDATE SET value = EXCLUDED.value",
                [team, key, name, field, value],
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
    if not isinstance(text, str) or not text.strip() or len(text) > TEXT or "\0" in text:
        raise ValueError(f"A report must be text of 1 to {TEXT} characters.")
    try:
        text.encode()
    except UnicodeEncodeError:
        raise ValueError("The report holds a broken character.") from None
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


def take(db: psycopg.Connection[Row]) -> Row | None:
    """Take a report that is due, or None. No two workers get the same one (SKIP LOCKED), and one
    that a crashed worker held is due again after LEASE seconds."""
    return db.execute(
        "UPDATE reports SET attempts = attempts + 1, due_at = now() + make_interval(secs => %s) "
        "WHERE (team, id) = (SELECT r.team, r.id FROM reports r JOIN teams t USING (team) "
        "  WHERE r.due_at <= now() "
        "    AND (r.checked_revision < r.revision OR r.checked_facts < t.facts) "
        "  ORDER BY r.due_at, r.team, r.id LIMIT 1 FOR UPDATE OF r SKIP LOCKED) "
        "RETURNING team, id, attempts",
        [LEASE],
    ).fetchone()


def read_job(db: psycopg.Connection[Row], team: str, report: str) -> Row:
    """The report and the facts as they were at one moment."""
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        job = db.execute(
            "SELECT r.text, r.revision, t.facts AS version FROM reports r JOIN teams t "
            "USING (team) WHERE team = %s AND id = %s",
            [team, report],
        ).fetchone()
        return {**job, "facts": _facts(db, team)}


def finish(
    db: psycopg.Connection[Row], team: str, report: str, revision: int, version: int, result: Row
) -> bool:
    """Save a result, unless a newer one is there: a slow worker must not bring back an old one.
    The result goes into the log only if it differs from the last one."""
    with db.transaction():
        _lock(db, team)
        old = db.execute(
            "SELECT result, checked_revision AS r, checked_facts AS f FROM reports "
            "WHERE team = %s AND id = %s",
            [team, report],
        ).fetchone()
        if old["r"] > revision or old["f"] > version or (old["r"], old["f"]) == (revision, version):
            return False
        db.execute(
            "UPDATE reports SET result = %s, checked_revision = %s, checked_facts = %s, "
            "attempts = 0, due_at = now() WHERE team = %s AND id = %s",
            [Jsonb(result), revision, version, team, report],
        )
        body = {"id": report, "revision": revision, "version": version}
        _log(
            db,
            team,
            "result",
            body if old["result"] == result else {**body, "result": result},
        )
        return True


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
