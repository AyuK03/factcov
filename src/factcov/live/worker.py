"""Check the reports that are due. Run as many of these as you like:

python -m factcov.live.worker
"""

import signal
import sys
import time
import traceback
from typing import Any

import psycopg

from factcov import explorer
from factcov.live import store
from factcov.verifier import Verifier


class Worker:
    def __init__(self) -> None:
        self.stopping = False
        # shortcut: keeps the records of one team in memory, keep more once there are many teams
        self.loaded: tuple[tuple[str, int], Verifier] | None = None

    def checker(self, team: str, job: dict[str, Any]) -> Verifier:
        """The records, loaded once for all reports that are checked against the same facts."""
        key = (team, job["version"])
        if not self.loaded or self.loaded[0] != key:
            fresh = explorer.checker(store.records(job["facts"]))
            if self.loaded:
                self.loaded[1].close()
            self.loaded = key, fresh
        return self.loaded[1]

    def step(self, db: psycopg.Connection[store.Row]) -> bool:
        """Check one report. False if none is due."""
        due = store.take(db)
        if not due:
            return False
        team, report = due["team"], due["id"]
        try:
            job = store.read_job(db, team, report)
            result = explorer.coloured(self.checker(team, job), job["text"])
            store.finish(db, team, report, job["revision"], job["version"], result)
        except psycopg.OperationalError:
            raise
        except Exception:  # noqa: BLE001 - one bad report must not stop the worker
            traceback.print_exc()
            store.put_back(db, team, report, due["attempts"])
        return True

    def run(self) -> None:
        while not self.stopping:
            try:
                with store.connect() as db:
                    db.execute(f"LISTEN {store.CHANNEL}")
                    while not self.stopping:
                        if not self.step(db):
                            # Also looks once a second, for reports that a crashed worker held.
                            for _ in db.notifies(timeout=1, stop_after=1):
                                pass
            except psycopg.OperationalError as error:
                print(f"worker: the database is away, trying again: {error}", file=sys.stderr)
                time.sleep(1)

    def stop(self, *_: object) -> None:
        self.stopping = True


if __name__ == "__main__":
    worker = Worker()
    signal.signal(signal.SIGTERM, worker.stop)
    signal.signal(signal.SIGINT, worker.stop)
    worker.run()
