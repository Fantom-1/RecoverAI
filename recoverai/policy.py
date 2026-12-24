from dataclasses import asdict, dataclass
import json
import sqlite3
import time


@dataclass(frozen=True)
class Evidence:
    thread: str
    checkpoint: str
    build: str
    pending: tuple[str, ...]
    effects: tuple[str, ...]
    failure: str
    complete: bool = True
    runtime: str = ""

    def route(self):
        if not self.complete or not all((self.thread, self.checkpoint, self.build)):
            return "missing_evidence"
        if self.failure != "TIMEOUT":
            return "inspect"
        if len(self.pending) != 1 or not self.pending[0]:
            return "unsupported"
        if not self.effects or any(x != "read" for x in self.effects):
            return "reconcile"
        return "review"

    def encode(self):
        return json.dumps(asdict(self), sort_keys=True)


class Journal:
    """Single-host proof. One immutable proposal per thread in this experiment."""

    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level="IMMEDIATE")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS plans(
                thread TEXT PRIMARY KEY, evidence TEXT, expires REAL, state TEXT);
            CREATE TABLE IF NOT EXISTS audit(
                id INTEGER PRIMARY KEY, thread TEXT, state TEXT, at REAL);
        """)

    def close(self):
        self.db.close()

    def state(self, thread):
        row = self.db.execute("SELECT state FROM plans WHERE thread=?", (thread,)).fetchone()
        return row[0] if row else "absent"

    def _record(self, thread, state):
        self.db.execute("INSERT INTO audit(thread,state,at) VALUES(?,?,?)",
                        (thread, state, time.time()))
        return state

    def propose(self, evidence):
        state = evidence.route()
        with self.db:
            inserted = self.db.execute("INSERT OR IGNORE INTO plans VALUES(?,?,?,?)",
                                       (evidence.thread, evidence.encode(), time.time()+900, state))
            if inserted.rowcount:
                return self._record(evidence.thread, state)
            return "duplicate"

    def claim(self, current, approved):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT evidence,expires,state FROM plans WHERE thread=?",
                                  (current.thread,)).fetchone()
            if not row or row[2] != "review":
                return "blocked"
            if approved is not True:
                outcome = "rejected"
            elif row[1] <= time.time():
                outcome = "expired"
            elif current.encode() != row[0] or current.route() != "review":
                outcome = "stale"
            else:
                outcome = "dispatched"
            self.db.execute("UPDATE plans SET state=? WHERE thread=?", (outcome, current.thread))
            return self._record(current.thread, outcome)

    def finish(self, thread, *, terminal, verified):
        status = "verified" if terminal is True and verified is True else "unresolved"
        with self.db:
            result = self.db.execute(
                "UPDATE plans SET state=? WHERE thread=? AND state='dispatched'", (status, thread))
            if not result.rowcount:
                return "blocked"
            return self._record(thread, status)
