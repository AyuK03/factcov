"""The server of FactCov Live: takes facts and edits, and tells every open page what changed.

POST /api/facts          {"event_id", "incident", "field", "value"}
PUT  /api/reports/{id}   {"text", "based_on"}
GET  /api/state          everything a page shows, and its log number
WS   /live?after=7       every log entry after number 7, now and from now on
"""

import asyncio
import json
import subprocess
import sys
from collections import deque
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from importlib.resources import files
from typing import Any
from urllib.parse import urlsplit

import psycopg
import uvicorn
from anyio import CapacityLimiter, to_thread
from psycopg.rows import dict_row
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from factcov.live import store

TEAM = "demo"  # shortcut: one team and no sign-in, so the server only answers this computer
BODY = 30_000  # bytes of a request
KEPT = 500  # log entries in memory; a page that missed more gets everything anew
CONNECTIONS = 8  # to the database, at one time

FACTS = {
    "INC-42": {
        "title": "Customers could not log in",
        "status": "resolved",
        "severity": "major",
        "started": "2026-01-05 09:15",
        "resolved": "2026-01-05 12:00",
        "services": "Login",
        "caused by": "PR 412",
        "fixed by": "PR 415",
    },
    "INC-43": {
        "title": "Search was slow",
        "status": "monitoring",
        "severity": "minor",
        "started": "2026-01-06 14:30",
        "services": "Search",
    },
}
REPORTS = {
    "Incident report": (
        "INC-42 started at 09:15 UTC on 5 January 2026 and affected Login. It was a major "
        "incident. PR 412 caused INC-42. PR 415 fixed INC-42.\n\n"
        "INC-43 started at 14:30 UTC on 6 January 2026 and affected Search. It was a minor "
        "incident."
    ),
    "Customer note": (
        "INC-42 affected Login. INC-42 was caused by PR 412. INC-42 is resolved.\n\n"
        "INC-43 affected Search. INC-43 is still being monitored."
    ),
}


def prepare() -> None:
    """Create the tables, and put the example in if the team has nothing yet."""
    with store.connect() as db:
        store.create(db)
        if store.snapshot(db, TEAM)["seq"]:
            return
        for incident, facts in FACTS.items():
            for field, value in facts.items():
                store.add_fact(db, TEAM, f"example {incident} {field}", incident, field, value)
        for title, text in REPORTS.items():
            store.save_report(db, TEAM, title.lower().replace(" ", "-"), text, 0, title)


class Feed:
    """The newest log entries, read once for all open pages. Each page keeps its own place and
    fetches from here at its own speed, so a slow one holds up nobody and fills no queue."""

    def __init__(self) -> None:
        self.entries: deque[store.Row] = deque(maxlen=KEPT)
        self.seq = 0  # the newest entry here
        self.changed = asyncio.Condition()
        self.ready = asyncio.Event()

    @property
    def oldest(self) -> int:
        """A page that has seen this number has missed nothing that is gone from memory."""
        return self.entries[0]["seq"] - 1 if self.entries else self.seq

    def after(self, seq: int) -> list[store.Row]:
        return [e for e in self.entries if e["seq"] > seq]

    async def follow(self) -> None:
        while True:
            with suppress(psycopg.OperationalError):
                async with await psycopg.AsyncConnection.connect(
                    store.URL, autocommit=True, row_factory=dict_row, connect_timeout=5
                ) as db:
                    await db.execute(f"LISTEN {store.CHANNEL}")
                    while True:
                        await self._read(db)
                        # Also looks every few seconds, in case a message was lost.
                        async for _ in db.notifies(timeout=5, stop_after=1):
                            pass
            await asyncio.sleep(1)  # the database is away

    async def _read(self, db: psycopg.AsyncConnection[store.Row]) -> None:
        if not self.ready.is_set():
            row = await (
                await db.execute("SELECT seq FROM teams WHERE team = %s", [TEAM])
            ).fetchone()
            self.seq = row["seq"] if row else 0
            self.ready.set()
        rows = await db.execute(
            "SELECT seq, at, kind, body FROM log WHERE team = %s AND seq > %s ORDER BY seq",
            [TEAM, self.seq],
        )
        new = [{**r, "at": r["at"].isoformat()} for r in await rows.fetchall()]
        if new:
            async with self.changed:
                self.entries.extend(new)
                self.seq = new[-1]["seq"]
                self.changed.notify_all()


async def ask(request: Request | WebSocket, do: Callable[..., Any], *args: Any) -> Any:
    """Run a function of the store in a thread, with a connection of its own."""
    # shortcut: a new connection for each request, use a pool when opening them shows in the timings

    def work() -> Any:
        with store.connect() as db:
            return do(db, TEAM, *args)

    return await to_thread.run_sync(work, limiter=request.app.state.limiter)


async def body_of(request: Request) -> dict[str, Any]:
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise ValueError("Send JSON, with the content type application/json.")
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > BODY:
            raise ValueError("The request is too large.")
    try:
        body = json.loads(data)
    except (ValueError, RecursionError):
        raise ValueError("The request is not JSON.") from None
    if not isinstance(body, dict):
        raise ValueError("Send a JSON object.")  # noqa: TRY004
    return body


async def add_fact(request: Request) -> Response:
    body = await body_of(request)
    values = (body.get(k) for k in ("event_id", "incident", "field", "value"))
    seq, new = await ask(request, store.add_fact, *values)
    return JSONResponse({"seq": seq, "new": new}, 201 if new else 200)


async def save_report(request: Request) -> Response:
    body = await body_of(request)
    based_on = body.get("based_on")
    if type(based_on) is not int:
        raise ValueError("based_on must be the revision that was edited.")
    name = request.path_params["id"]
    revision = await ask(request, store.save_report, name, body.get("text"), based_on)
    return JSONResponse({"revision": revision})


async def state(request: Request) -> Response:
    return JSONResponse(await ask(request, store.snapshot))


async def live(socket: WebSocket) -> None:
    """Send a page what it missed, then everything new. A page that reconnects says the last number
    it has seen; one that is new, or was away too long, first gets everything."""
    origin = urlsplit(socket.headers.get("origin", "")).netloc
    if origin and origin != socket.headers.get("host"):
        await socket.close(1008)  # another website in the visitor's browser
        return
    await socket.accept()
    feed: Feed = socket.app.state.feed
    await feed.ready.wait()
    after = socket.query_params.get("after", "")
    seen = int(after) if after.isascii() and after.isdigit() and len(after) < 19 else -1

    async def send() -> None:
        nonlocal seen
        if seen > feed.seq:
            seen = -1  # numbers of another database
        while True:
            if seen < feed.oldest:
                everything = await ask(socket, store.snapshot)
                await socket.send_json({"kind": "everything", **everything})
                seen = everything["seq"]
            for entry in feed.after(seen):
                await socket.send_json(entry)
                seen = entry["seq"]
            async with feed.changed:
                while feed.seq <= seen:
                    await feed.changed.wait()

    sending = asyncio.create_task(send())
    try:
        while True:
            reading = asyncio.ensure_future(socket.receive_text())
            await asyncio.wait({sending, reading}, return_when=asyncio.FIRST_COMPLETED)
            if sending.done():
                reading.cancel()
                sending.result()
            reading.result()
    except (WebSocketDisconnect, RuntimeError):
        pass  # the page is gone
    except psycopg.OperationalError:
        await socket.close(1013)  # try again later
    finally:
        sending.cancel()


@asynccontextmanager
async def lifespan(app: Starlette):
    app.state.limiter = CapacityLimiter(CONNECTIONS)
    app.state.feed = Feed()
    following = asyncio.create_task(app.state.feed.follow())
    yield
    following.cancel()


def refused(status: int) -> Callable[[Request, Exception], Response]:
    return lambda _, error: JSONResponse({"error": str(error)}, status)


def away(_: Request, __: Exception) -> Response:
    return JSONResponse({"error": "The database is not answering. Try again."}, 503)


app = Starlette(
    routes=[
        Route("/api/facts", add_fact, methods=["POST"]),
        Route("/api/reports/{id}", save_report, methods=["PUT"]),
        Route("/api/state", state),
        WebSocketRoute("/live", live),
        Mount("/", StaticFiles(directory=str(files(__package__).joinpath("page")), html=True)),
    ],
    middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])],
    exception_handlers={
        ValueError: refused(422),
        store.Conflict: refused(409),
        psycopg.OperationalError: away,
    },
    lifespan=lifespan,
)


def main(port: int, workers: int) -> int:
    prepare()
    command = [sys.executable, "-m", "factcov.live.worker"]
    started = [subprocess.Popen(command) for _ in range(workers)]
    print(f"FactCov Live: http://127.0.0.1:{port} with {workers} workers. Ctrl+C stops it.")
    try:
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", ws_max_size=1024)
    finally:
        for process in started:
            process.terminate()
        for process in started:
            process.wait()
    return 0
