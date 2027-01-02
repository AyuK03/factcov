"""How long one changed fact takes in FactCov Live, with every report checked again and with only the
paragraphs that can depend on it. Made-up incidents; needs an empty PostgreSQL schema:

FACTCOV_TEST_DB=postgresql://factcov:factcov@127.0.0.1:5433/factcov uv run python eval/live_speed.py
"""

import os
import random
import sys
import time
import uuid
from statistics import median

import psycopg

from factcov import explorer
from factcov.live import store
from factcov.live.inputs import Facts
from factcov.live.recheck import check
from factcov.live.worker import Worker

REPORTS = 100


def facts(incidents: int) -> list[store.Row]:
    return [
        {"incident": f"inc-{i}", "name": f"INC-{i}", "field": field, "value": value, "refs": refs}
        for i in range(1, incidents + 1)
        for field, value, refs in (
            ("title", f"Problem {i} with orders", []),
            ("status", "resolved", []),
            ("severity", ("minor", "major")[i % 2], []),
            ("started", f"2026-01-{i % 28 + 1:02} 09:15", []),
            ("resolved", f"2026-01-{i % 28 + 1:02} 12:00", []),
            ("services", f"Service{i % 40}", [f"Service{i % 40}"]),
            ("caused by", f"PR {100000 + i}", [f"pr-{100000 + i}"]),
        )
    ]


def paragraph(i: int) -> str:
    return (
        f"INC-{i} started at 09:15 UTC on {i % 28 + 1} January 2026. This incident was "
        f"{('minor', 'major')[i % 2]}. PR {100000 + i} caused INC-{i}. INC-{i} affected Service{i % 40}."
    )


def full(known: Facts, reports: list[str]) -> float:
    """As in milestone 1: read all records once, then check every report."""
    start = time.perf_counter()
    with explorer.checker(known.all()) as checker:
        results = [explorer.coloured(checker, text) for text in reports]
    took = time.perf_counter() - start
    assert results == [check(known, text, {}).result for text in reports]
    return took


def live(db: psycopg.Connection[store.Row], rows: list[store.Row], reports: list[str], ids: list):
    """Seconds from a saved fact to all results saved, for each change, and the paragraphs checked."""
    team = uuid.uuid4().hex
    store.add_fact(db, team, "first", "INC-1", "status", "resolved")
    db.execute("DELETE FROM facts WHERE team = %s", [team])
    with db.cursor() as many:
        many.executemany(
            "INSERT INTO facts (team, incident, name, field, value, refs) "
            f"VALUES ('{team}', %(incident)s, %(name)s, %(field)s, %(value)s, %(refs)s)",
            rows,
        )
    for n, text in enumerate(reports):
        store.save_report(db, team, f"r{n}", text, 0)
    worker = Worker()
    while worker.step(db):
        pass
    took, again = [], []
    for n, i in enumerate(ids):
        start = time.perf_counter()
        seq, _ = store.add_fact(db, team, f"e{n}", f"INC-{i}", "caused by", f"PR {900000 + n}")
        while worker.step(db):
            pass
        took.append(time.perf_counter() - start)
        done = db.execute(
            "SELECT sum((body->>'again')::int) AS n FROM log WHERE team = %s AND seq > %s",
            [team, seq],
        )
        again.append(done.fetchone()["n"])
    return took, again


def main() -> None:
    url, name = os.environ["FACTCOV_TEST_DB"], f"speed_{uuid.uuid4().hex}"
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {name}")
        store.URL, store.CHANNEL = f"{url}?options=-csearch_path%3D{name}", name
        try:
            with store.connect() as db:
                store.create(db)
                print(f"{REPORTS} reports of 3 paragraphs, one changed fact, milliseconds")
                print(
                    "| Incidents | Reports name | Everything again | Only what changed | Paragraphs |"
                )
                print("| --: | --- | --: | --: | --: |")
                for incidents in map(int, sys.argv[1:] or (200, 1000, 3000)):
                    rng, rows = random.Random(1), facts(incidents)
                    known = Facts(rows)
                    spread = [rng.sample(range(1, incidents + 1), 3) for _ in range(REPORTS)]
                    same = [[1, *rng.sample(range(2, incidents + 1), 2)] for _ in range(REPORTS)]
                    for what, named, ids in (
                        ("different incidents", spread, [s[0] for s in spread[:15]]),
                        ("all the changed one", same, [1] * 15),
                    ):
                        # Each paragraph differs, or one result would serve all the reports.
                        reports = [
                            "\n\n".join(f"{paragraph(i)} Report {n}." for i in x)
                            for n, x in enumerate(named)
                        ]
                        before = full(known, reports)
                        took, again = live(db, rows, reports, ids)
                        print(
                            f"| {incidents} | {what} | {before * 1000:.0f} | "
                            f"{median(took) * 1000:.0f} (slowest {max(took) * 1000:.0f}) | "
                            f"{median(again):.0f} of {3 * REPORTS} |",
                            flush=True,
                        )
        finally:
            admin.execute(f"DROP SCHEMA {name} CASCADE")


if __name__ == "__main__":
    main()
