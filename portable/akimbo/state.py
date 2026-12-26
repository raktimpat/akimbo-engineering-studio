"""Private, durable studio state; one OS-locked runner per state directory."""
import contextlib
import fcntl
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

def now():
    return datetime.now(timezone.utc).isoformat()

class Blocked(Exception):
    """Expected fail-closed condition; message must not contain credentials."""

class State:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.directory.stat().st_mode & 0o077:
            raise Blocked("State directory must be private (chmod 700).")
        self.db = self.directory / "studio.sqlite3"
        with self.connect() as c:
            c.executescript("""
              CREATE TABLE IF NOT EXISTS project(id TEXT PRIMARY KEY, phase TEXT NOT NULL,
                data TEXT NOT NULL);
              CREATE UNIQUE INDEX IF NOT EXISTS one_active ON project((1)) WHERE phase != 'released';
              CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, at TEXT NOT NULL,
                role TEXT NOT NULL, kind TEXT NOT NULL, summary TEXT NOT NULL, evidence TEXT);
              CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)
        os.chmod(self.db, 0o600)

    def connect(self):
        c = sqlite3.connect(self.db, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    @contextlib.contextmanager
    def lock(self):
        with (self.directory / "runner.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Blocked("Another runner holds the process lock.") from None
            yield

    def setting(self, key, default=None):
        with self.connect() as c:
            r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set(self, key, value):
        with self.connect() as c:
            c.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, json.dumps(value)))

    def event(self, role, kind, summary, evidence=None):
        with self.connect() as c:
            c.execute("INSERT INTO events(at,role,kind,summary,evidence) VALUES(?,?,?,?,?)",
                      (now(), role, kind, summary[:1000], evidence))

    def active(self):
        with self.connect() as c:
            r = c.execute("SELECT data FROM project WHERE phase!='released'").fetchone()
        return json.loads(r[0]) if r else None

    def save(self, p):
        with self.connect() as c:
            c.execute("INSERT INTO project VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET phase=excluded.phase,data=excluded.data",
                      (p["id"], p["phase"], json.dumps(p)))

    def begin(self, trigger):
        if self.setting("paused", False):
            raise Blocked("Studio paused.")
        if self.setting("run", {}).get("status") == "running":
            raise Blocked("Unclosed run; confirm the process stopped and use recover.")
        self.run_id = uuid.uuid4().hex
        self.set("run", {"id": self.run_id, "status": "running", "trigger": trigger, "started": now(),
                         "heartbeat": now(), "role": "Project Manager", "task": "Starting"})
        self.event("Project Manager", "status", "Delivery cycle started.")

    def heartbeat(self, role, task):
        run = self.setting("run", {})
        if run.get("id") != self.run_id or run.get("status") != "running":
            raise Blocked("Run lock lost.")
        if self.setting("paused", False):
            raise Blocked("Studio paused; stop before external writes.")
        run.update(heartbeat=now(), role=role, task=task)
        self.set("run", run)

    def finish(self, status, summary):
        run = self.setting("run", {})
        if run.get("id") != self.run_id or run.get("status") != "running":
            return
        run.update(status=status, finished=now(), heartbeat=now(), summary=summary[:1000])
        self.set("run", run)
        self.event("Project Manager", "status" if status=="completed" else "blocker", summary)

    def recover(self):
        with self.lock():
            run = self.setting("run", {})
            if run.get("status") != "running":
                raise Blocked("No unclosed run.")
            run.update(status="interrupted", finished=now(), summary="Owner confirmed stopped; process lock acquired.")
            self.set("run", run)
            self.event("Owner", "status", run["summary"])

    def view(self):
        with self.connect() as c:
            projects = [json.loads(r[0]) for r in c.execute("SELECT data FROM project ORDER BY rowid DESC")]
            events = [dict(r) for r in c.execute("SELECT * FROM events ORDER BY id DESC LIMIT 500")]
        # Source/AI output, recovery nonce, and unpublished material never enter the dashboard.
        keys = {"id","title","problem","phase","repo","issue","pr","release","created","visibility"}
        return {"projects": [{k:v for k,v in p.items() if k in keys} for p in projects],
                "events": events, "paused": self.setting("paused",False), "run": self.setting("run"),
                "observed": now()}
