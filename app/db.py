"""SQLite storage: DAG records, an API-response cache, and rate-limit events."""
from __future__ import annotations

from contextlib import contextmanager
import json
import sqlite3
import threading
import time
from typing import List, Optional

from . import config

_lock = threading.Lock()
_local = threading.local()  # one connection per thread: sharing one across threads crashes SQLite
_generation = 0             # bumped by reset_for_tests so threads reopen against the new path

SCHEMA = """
    CREATE TABLE IF NOT EXISTS records (
        id TEXT PRIMARY KEY,
        pmcid TEXT UNIQUE,
        status TEXT NOT NULL,
        data TEXT NOT NULL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS revisions (
        record_id TEXT NOT NULL REFERENCES records(id),
        version INTEGER NOT NULL, snapshot TEXT NOT NULL,
        PRIMARY KEY(record_id, version)
    );
    CREATE TABLE IF NOT EXISTS perspectives (
        seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL,
        record_id TEXT NOT NULL REFERENCES records(id), payload TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS cache (
        kind TEXT, key TEXT, value TEXT, created_at REAL,
        PRIMARY KEY (kind, key)
    );
    CREATE TABLE IF NOT EXISTS runs (ip TEXT, ts REAL);
"""


def _migrate(c: sqlite3.Connection) -> None:
    cols = {r[1] for r in c.execute("PRAGMA table_info(runs)")}
    if "kind" not in cols:
        try:
            c.execute("ALTER TABLE runs ADD COLUMN kind TEXT DEFAULT 'paper'")
            c.commit()
        except sqlite3.OperationalError as e:
            # Two threads opening their first connection can both see the old schema; one wins.
            if "duplicate column" not in str(e):
                raise


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None or getattr(_local, "gen", None) != _generation:
        c = sqlite3.connect(config.DB_PATH, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")   # readers don't block the writer
        c.execute("PRAGMA busy_timeout=15000")
        c.execute("PRAGMA foreign_keys=ON")
        c.executescript(SCHEMA)
        _migrate(c)
        _local.conn, _local.gen = c, _generation
    return c


def reset_for_tests(path: str) -> None:
    global _generation
    config.DB_PATH = path
    _generation += 1


# --- records ---------------------------------------------------------------

@contextmanager
def transaction(*, write=True):
    """Share a single SQLite transaction across nested backup and revision operations."""
    c = conn()
    if c.in_transaction:
        yield c
        return
    with c:
        c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield c


class RevisionConflict(Exception):
    """The saved record changed while a reviewer was working."""


def _snapshot(rec):
    return {"version": rec.get("revision", 1), "status": rec["status"], "dag": rec["dag"],
            "saved_at": rec.get("revision_at") or rec.get("approved_at") or rec.get("created_at"),
            "action": rec.get("revision_action", "initial"),
            "suggestions": [{"label": m.get("label"), "status": m.get("status")}
                            for m in (rec.get("critique") or {}).get("missing_confounders", [])]}


def revisions(rec):
    with transaction(write=False) as c:
        rows = c.execute("SELECT snapshot FROM revisions WHERE record_id=? AND version<? ORDER BY version",
                         (rec["id"], rec.get("revision", 1))).fetchall()
    return [json.loads(r[0]) for r in rows] + [_snapshot(rec)]


def save_record(rec: dict, *, action="save", expected=None, history=None) -> None:
    """Atomically archive the previous DAG and save its successor."""
    now = time.time()
    with transaction() as c:
        row = c.execute("SELECT data FROM records WHERE id=?", (rec["id"],)).fetchone()
        current = json.loads(row[0]) if row else None
        version = current.get("revision", 1) if current else 0
        if expected is not None and version != expected:
            raise RevisionConflict("Another edit was saved. Reload the record before saving again.")
        if current and current["paper"].get("pmcid") != rec["paper"].get("pmcid"):
            raise RevisionConflict("Record identifier belongs to a different paper.")
        if current and current == rec and not history:
            return
        prior = []
        if current:
            prior.append(_snapshot(current))
        if history:
            # A clean database may already have the initial public JSONL import.
            # Preserve divergent local history rather than overwriting revision numbers.
            existing = revisions(current) if current else []
            if (current and current.get("revision_action") == "dataset import" and version == 1
                    and current["dag"] == rec["dag"] and current["status"] == rec["status"]):
                # The public export may already contain the latest diagram without its history.
                existing = []
            for old, incoming in zip(existing, history):
                if (old["dag"] != incoming["dag"] or old["status"] != incoming["status"]
                        or old.get("suggestions") != incoming.get("suggestions")):
                    raise RevisionConflict("Cannot merge divergent revision histories for " + rec["id"])
            if len(existing) > len(history):
                raise RevisionConflict("Backup predates the local revision history for " + rec["id"])
            prior = history[max(0, version - 1):-1]
            version = len(history) - 1
        rec["revision"] = version + 1
        if not history:
            rec["revision_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
            rec["revision_action"] = action if current or action != "save" else "initial"
        c.execute("""INSERT INTO records (id, pmcid, status, data, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET status=excluded.status, data=excluded.data,
               updated_at=excluded.updated_at""",
              (rec["id"], rec["paper"].get("pmcid"), rec["status"], json.dumps(rec), now, now))
        for item in prior:
            c.execute("INSERT INTO revisions (record_id, version, snapshot) VALUES (?, ?, ?)",
                      (rec["id"], item["version"], json.dumps(item)))


def get_record(rec_id: str) -> Optional[dict]:
    row = conn().execute("SELECT data FROM records WHERE id=?", (rec_id,)).fetchone()
    return json.loads(row["data"]) if row else None


def find_by_pmcid(pmcid: str) -> Optional[dict]:
    row = conn().execute("SELECT data FROM records WHERE pmcid=?", (pmcid,)).fetchone()
    return json.loads(row["data"]) if row else None


def list_records(status: Optional[str] = None) -> List[dict]:
    if status:
        rows = conn().execute(
            "SELECT data FROM records WHERE status=? ORDER BY updated_at DESC", (status,)
        ).fetchall()
    else:
        rows = conn().execute("SELECT data FROM records ORDER BY updated_at DESC").fetchall()
    return [json.loads(r["data"]) for r in rows]


# --- cache -----------------------------------------------------------------

def cache_get(kind: str, key: str) -> Optional[str]:
    row = conn().execute("SELECT value FROM cache WHERE kind=? AND key=?", (kind, key)).fetchone()
    return row["value"] if row else None


def cache_set(kind: str, key: str, value: str) -> None:
    with _lock:
        conn().execute(
            "INSERT OR REPLACE INTO cache (kind, key, value, created_at) VALUES (?, ?, ?, ?)",
            (kind, key, value, time.time()),
        )
        conn().commit()


# --- rate limiting -----------------------------------------------------------

def count_runs(since: float, ip: Optional[str] = None, kind: str = "paper") -> int:
    q = "SELECT COUNT(*) FROM runs WHERE ts>=? AND COALESCE(kind, 'paper')=?"
    args = [since, kind]
    if ip:
        q += " AND ip=?"
        args.append(ip)
    return conn().execute(q, args).fetchone()[0]


def log_run(ip: str, kind: str = "paper") -> None:
    with _lock:
        conn().execute("INSERT INTO runs (ip, ts, kind) VALUES (?, ?, ?)", (ip, time.time(), kind))
        conn().commit()
