"""Transactional badge registration on local SQLite or a shared libSQL endpoint."""
import http.client
import json
import os
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit


def decode(raw):
    state = json.loads(raw)
    if not isinstance(state, dict) or not isinstance(state.get("devices"), dict):
        raise ValueError("Invalid device registry")
    if type(state.setdefault("auto_approve", True)) is not bool:
        raise ValueError("Invalid device approval setting")
    if any(not isinstance(entry, dict) for entry in state["devices"].values()):
        raise ValueError("Invalid device registration")
    return state


class SQLiteRegistry:
    """Compare-and-swap the policy and registrations together, including revocations."""
    schema = ("CREATE TABLE IF NOT EXISTS jarvis_registry "
              "(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, data TEXT NOT NULL)")
    select = "SELECT revision, data FROM jarvis_registry WHERE id=1"

    def __init__(self):
        self.ready = False
        self.init_lock = threading.Lock()

    def snapshot(self):
        if not self.ready:
            with self.init_lock:
                if not self.ready:
                    self.execute(self.schema)
                    self.execute("INSERT OR IGNORE INTO jarvis_registry VALUES (1,0,?)",
                                 ('{"devices":{},"auto_approve":true}',))
                    self.ready = True
        rows = self.execute(self.select)
        if len(rows) != 1:
            raise OSError("Missing device registry")
        return int(rows[0][0]), decode(rows[0][1])

    def read(self):
        return self.snapshot()[1]

    def change(self, update):
        for _ in range(8):
            revision, state = self.snapshot()
            result = update(state)
            rows = self.execute("UPDATE jarvis_registry SET revision=revision+1, data=? "
                                "WHERE id=1 AND revision=? RETURNING revision", (json.dumps(state), revision))
            if rows:
                return result
        raise OSError("Concurrent device registry changes; retry")


class LocalSQLiteRegistry(SQLiteRegistry):
    def __init__(self, path):
        super().__init__()
        path = Path(path)
        self.path = path.with_suffix(".sqlite3") if path.suffix == ".json" else path

    def execute(self, sql, args=()):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, "rb") as file:
            if sql == self.schema:
                header = file.read(16)
                if header and header != b"SQLite format 3\x00":
                    raise OSError("Invalid SQLite device registry header")
        try:
            with closing(sqlite3.connect(self.path, timeout=4)) as db, db:
                return db.execute(sql, args).fetchall()
        except sqlite3.Error as exc:
            raise OSError("Device registry unavailable") from exc


class CloudSQLiteRegistry(SQLiteRegistry):
    def __init__(self, url, token):
        super().__init__()
        endpoint = urlsplit(url)
        if (endpoint.scheme not in {"libsql", "https"} or not endpoint.hostname or endpoint.username is not None
                or endpoint.path.strip("/") or endpoint.query or endpoint.fragment or not token):
            raise ValueError("Configure TURSO_DATABASE_URL and TURSO_AUTH_TOKEN for the shared SQLite registry")
        self.host, self.port, self.token = endpoint.hostname, endpoint.port, token

    def execute(self, sql, args=()):
        # BEGIN IMMEDIATE routes authorization reads to the writer. A regional
        # replica can still have the old decision after another worker revokes it.
        statements = ["BEGIN IMMEDIATE", sql, "COMMIT"] if sql == self.select else [sql]
        requests = []
        for statement in statements:
            params = [{"type": "integer" if isinstance(a, int) else "text", "value": str(a)}
                      for a in args] if statement == sql else []
            requests.append({"type": "execute", "stmt": {"sql": statement, "args": params}})
        requests.append({"type": "close"})
        connection = http.client.HTTPSConnection(self.host, self.port, timeout=4)
        try:
            connection.request("POST", "/v2/pipeline", json.dumps({"requests": requests}),
                               {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                raise OSError("Shared SQLite registry unavailable")
            results = json.load(response)["results"]
            if len(results) != len(requests) or any(r["type"] != "ok" for r in results):
                raise OSError("Shared SQLite registry rejected the transaction")
            rows = results[statements.index(sql)]["response"]["result"]["rows"]
            return [[column["value"] for column in row] for row in rows]
        except (http.client.HTTPException, KeyError, TypeError, ValueError) as exc:
            raise OSError("Invalid response from shared SQLite registry") from exc
        finally:
            connection.close()
