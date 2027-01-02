"""Check the reports that are due. Run as many of these as you like:

python -m factcov.live.worker
"""

import signal
import sys
import time
import traceback

import psycopg

from factcov.live import store
from factcov.live.inputs import Facts
from factcov.live.recheck import check


class Worker:
    def __init__(self) -> None:
        self.stopping = False
        # shortcut: keeps the facts of one team in memory, keep more once there are many teams
        self.team, self.version, self.facts = "", -1, Facts([])

    def step(self, db: psycopg.Connection[store.Row]) -> int:
        """Check the reports that are due, a batch at most. Returns how many it took."""
        due = store.take(db)
        if not due:
            return 0
        team, attempts = due[0]["team"], {d["id"]: d["attempts"] for d in due}
        known = self.version if team == self.team else -1
        version, facts, reports = store.read_job(db, team, list(attempts), known)
        if facts is not None:
            self.team, self.version, self.facts = team, version, Facts(facts)
        results, again, reused = [], 0, 0
        for report in reports:
            try:
                checked = check(self.facts, report["text"], report["pieces"])
            except Exception:  # noqa: BLE001 - one bad report must not stop the worker
                traceback.print_exc()
                store.put_back(db, team, report["id"], attempts[report["id"]])
                continue
            results.append((report["id"], report["revision"], checked.result, checked.pieces))
            again, reused = again + checked.again, reused + checked.reused
        store.finish(db, team, version, results, {"again": again, "reused": reused})
        return len(due)

    def run(self) -> None:
        while not self.stopping:
            try:
                with store.connect() as db:
                    self.version = -1  # a restored database may use the same number again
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
