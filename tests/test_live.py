"""FactCov Live against a real PostgreSQL, in a schema of its own: FACTCOV_TEST_DB=postgresql://..."""

import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

pytest.importorskip("psycopg")
import psycopg
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from factcov.live import store, web
from factcov.live.worker import Worker

URL = os.environ.get("FACTCOV_TEST_DB")
pytestmark = pytest.mark.skipif(not URL, reason="FACTCOV_TEST_DB is not set")
T = web.TEAM


@pytest.fixture
def db(monkeypatch):
    name = f"test_{uuid.uuid4().hex}"
    with psycopg.connect(URL, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {name}")
        monkeypatch.setattr(store, "URL", f"{URL}?options=-csearch_path%3D{name}")
        monkeypatch.setattr(store, "CHANNEL", name)
        web.prepare()
        with store.connect() as connection:
            yield connection
        admin.execute(f"DROP SCHEMA {name} CASCADE")


def fact(db, field, value, incident="INC-42", event=None):
    return store.add_fact(db, T, event or uuid.uuid4().hex, incident, field, value)


def work(db):
    """Check all that is due. Returns how many reports that took."""
    worker, done = Worker(), 0
    while taken := worker.step(db):
        done += taken
    return done


def value(db, field, incident="inc-42"):
    facts = store.snapshot(db, T)["facts"]
    return next(f["value"] for f in facts if (f["incident"], f["field"]) == (incident, field))


def results(db):
    rows = db.execute("SELECT body FROM log WHERE team = %s AND kind = 'result' ORDER BY seq", [T])
    return [r["body"] for r in rows]


def verdicts(db, report="customer-note"):
    [r] = [r for r in store.snapshot(db, T)["reports"] if r["id"] == report]
    return [p["verdict"] for p in r["result"]["parts"] if isinstance(p, dict)]


def test_a_changed_fact_checks_every_report_again(db):
    assert work(db) == 2
    assert verdicts(db) == ["SUPPORTED"] * 5
    fact(db, "caused by", "PR 409")
    assert work(db) == 2
    assert verdicts(db) == ["SUPPORTED", "UNSUPPORTED", *["SUPPORTED"] * 3]
    assert work(db) == 0


def test_ten_quick_changes_need_one_check_of_each_report(db):
    work(db)
    for n in range(10):
        fact(db, "caused by", f"PR {500 + n}")
    assert work(db) == 2


def test_an_event_sent_twice_counts_once(db):
    first = fact(db, "severity", "minor", event="e1")
    fact(db, "severity", "major")
    assert fact(db, "severity", "minor", event="e1") == (first[0], False)
    assert value(db, "severity") == "major"
    with pytest.raises(store.Conflict):
        fact(db, "severity", "critical", event="e1")


@pytest.mark.parametrize(
    ("field", "value", "says"),
    [
        ("started", "yesterday", "write a time as"),
        ("resolved", "2026-01-04 12:00", "ends before it starts"),
        ("caused by", "a typo", "name a numbered change"),
        ("mood", "bad", "The field must be one of"),
        ("title", "x" * 301, "at most 300"),
        ("title", "a\0b", "plain text"),
        ("title", None, "must be text"),
    ],
)
def test_a_fact_that_would_break_the_check_is_refused(db, field, value, says):
    before = store.snapshot(db, T)
    with pytest.raises(ValueError, match=says):
        fact(db, field, value)
    assert store.snapshot(db, T) == before


def test_a_line_break_cannot_add_a_second_fact(db):
    fact(db, "title", "Slow\nseverity: none")
    assert value(db, "title") == "Slow severity: none"
    assert value(db, "severity") == "major"


def test_all_facts_can_be_removed(db):
    for incident in web.FACTS:
        for field in store.FIELDS:
            fact(db, field, "", incident)
    assert store.snapshot(db, T)["facts"] == []
    work(db)
    assert "SUPPORTED" not in verdicts(db)


def test_a_slow_worker_cannot_bring_back_an_old_result(db):
    version, _, _ = store.read_job(db, T, ["customer-note"])
    fact(db, "caused by", "PR 409")
    work(db)
    now = verdicts(db)
    assert store.finish(db, T, version, [("customer-note", 1, {"parts": []}, {})], {}) == []
    assert verdicts(db) == now


def test_a_report_held_by_a_crashed_worker_is_taken_again(db, monkeypatch):
    monkeypatch.setattr(store, "LEASE", 0)
    held = {r["id"] for r in store.take(db)}  # and never finished
    assert held == {r["id"] for r in store.take(db)} == {"customer-note", "incident-report"}
    assert work(db) == 2


def test_two_workers_never_hold_the_same_report(db):
    first, second = store.take(db, 1), store.take(db, 5)
    assert len(first) == len(second) == 1
    assert first[0]["id"] != second[0]["id"]
    assert store.take(db) == []


def test_only_the_paragraphs_that_a_fact_can_change_are_checked_again(db):
    counts = []
    for field, new, incident in (
        (None, None, None),
        ("caused by", "PR 409", "INC-42"),
        ("severity", "major", "INC-43"),
        ("services", "Payments", "INC-99"),
        ("caused by", "PR 412", "INC-42"),
    ):
        if field:
            fact(db, field, new, incident)
        Worker().step(db)  # a new one each time: what it needs is in the database
        last = results(db)[-1]
        counts.append((last["again"], last["reused"]))
    # Two paragraphs in each of two reports. An unrelated incident costs nothing.
    assert counts == [(4, 0), (2, 2), (2, 2), (0, 4), (2, 2)]
    assert "result" not in results(db)[3]["reports"][0]


def test_a_worker_does_not_trust_its_memory_after_a_new_connection(db, monkeypatch):
    worker = Worker()
    worker.step(db)
    db.execute("UPDATE facts SET value = 'PR 9' WHERE field = 'caused by'")  # as if restored
    db.execute("UPDATE reports SET checked_facts = 0")
    step = Worker.step

    def once(self, connection):
        self.stopping = True
        return step(self, connection)

    monkeypatch.setattr(Worker, "step", once)
    worker.run()
    assert verdicts(db)[1] == "UNSUPPORTED"


@pytest.mark.parametrize(
    ("name", "field", "value"),
    [("INC-1", "caused by", "INC-42"), ("PR 412", "title", "x"), ("INC-7", "fixed by", "INC-7")],
)
def test_one_name_cannot_be_an_incident_and_a_change(db, name, field, value):
    with pytest.raises(ValueError, match="cannot be an incident and"):
        fact(db, field, value, name)


def test_many_writers_and_workers_at_once(db):
    """Numbers without gaps, every fact counted, and the last state checked."""

    def write(n):
        with store.connect() as own:
            return fact(own, "caused by", f"PR {n}")[0]

    def check(_):
        with store.connect() as own:
            work(own)

    start = store.snapshot(db, T)["seq"]
    with ThreadPoolExecutor(12) as pool:
        checks = pool.map(check, range(4))
        numbers = list(pool.map(write, range(600, 640)))
        list(checks)
    work(db)
    assert len(set(numbers)) == 40
    rows = db.execute("SELECT seq, kind FROM log WHERE team = %s ORDER BY seq", [T]).fetchall()
    assert [r["seq"] for r in rows] == list(range(1, len(rows) + 1))
    assert sum(r["kind"] == "fact" and r["seq"] > start for r in rows) == 40
    state = store.snapshot(db, T)
    assert {r["checked_facts"] for r in state["reports"]} == {state["version"]} == {max(numbers)}


def test_an_edit_of_an_older_text_is_refused(db):
    store.save_report(db, T, "customer-note", "INC-42 affected Login.", 1)
    with pytest.raises(store.Conflict):
        store.save_report(db, T, "customer-note", "INC-42 is resolved.", 1)


def until(socket, seen, seq):
    """Read entries up to a number. They must come in order, each once."""
    while seen < seq:
        entry = socket.receive_json()
        assert entry["seq"] == seen + 1
        seen = entry["seq"]
    return entry


def test_a_page_gets_everything_then_changes_and_after_a_break_what_it_missed(db):
    work(db)
    with TestClient(web.app, base_url="http://localhost") as client:
        send = lambda value: client.post(
            "/api/facts",
            json={"event_id": value, "incident": "inc 42", "field": "caused by", "value": value},
        )
        with client.websocket_connect("ws://localhost/live") as page:
            everything = page.receive_json()
            assert everything["kind"] == "everything"
            seq = send("PR 1").json()["seq"]
            assert until(page, everything["seq"], seq)["body"]["value"] == "PR 1"
        last = [send(f"PR {n}").json()["seq"] for n in (2, 3)][-1]
        with client.websocket_connect(f"ws://localhost/live?after={seq}") as page:
            assert until(page, seq, last)["body"]["value"] == "PR 3"
        for unknown in ("99999", "x", "-1"):
            with client.websocket_connect(f"ws://localhost/live?after={unknown}") as page:
                assert page.receive_json()["kind"] == "everything"


def test_a_page_that_was_away_too_long_gets_everything(db, monkeypatch):
    monkeypatch.setattr(web, "KEPT", 3)
    with TestClient(web.app, base_url="http://localhost") as client:
        with client.websocket_connect("ws://localhost/live") as page:
            start = page.receive_json()["seq"]
            for n in range(6):
                last = fact(db, "caused by", f"PR {n}")[0]
            # Slow or not, it ends at the newest number.
            seen = start
            while seen < last:
                seen = page.receive_json()["seq"]
        with client.websocket_connect(f"ws://localhost/live?after={start}") as page:
            assert page.receive_json()["kind"] == "everything"


def test_what_the_server_refuses(db):
    with TestClient(web.app, base_url="http://localhost") as client:
        good = {"event_id": "a", "incident": "INC-42", "field": "severity", "value": "minor"}
        assert client.post("/api/facts", json=good).status_code == 201
        assert client.post("/api/facts", json=good).status_code == 200
        assert client.post("/api/facts", json={**good, "value": "major"}).status_code == 409
        for bad in ("{", "[]", "[" * 20000, "x" * 40000):
            sent = client.post(
                "/api/facts", content=bad, headers={"content-type": "application/json"}
            )
            assert sent.status_code == 422, bad[:5]
        # A form on another website can send text, but not JSON.
        assert client.post("/api/facts", content="{}").status_code == 422
        assert client.get("/", headers={"host": "evil.example"}).status_code == 400
        other = client.websocket_connect(
            "ws://localhost/live", headers={"origin": "https://evil.example"}
        )
        with pytest.raises(WebSocketDisconnect), other as page:
            page.receive_json()
        assert client.get("/").status_code == 200
