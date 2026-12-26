"""Stands in for the `relate-db` package in the browser.

The engine is the same Relate 1.5.0, in the official WebAssembly build that worker.js loads. This
module gives it the few calls RelatePack makes, so src/relatepack runs in the browser unchanged.
"""

import json

import relate_wasm  # registered by worker.js


class Error(Exception):
    """A statement that Relate refused."""


class Cursor:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


class Connection:
    def __init__(self):
        self._db = relate_wasm.open()

    def execute(self, query, params=None):
        result = json.loads(self._db.execute(query, json.dumps(params or {})))
        if result["error"]:
            raise Error(result["error"])
        return Cursor(result["rows"])

    def close(self):
        if self._db is not None:
            self._db.free()
            self._db = None


def connect(path, **_):
    if path != ":memory:":
        raise Error("only :memory: is available in the browser")
    return Connection()
