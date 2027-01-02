"""SQLite (WAL) persistence: pet records, ER clinics, triage cases, audit log."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS pets (
    pin TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    species TEXT NOT NULL,
    breed TEXT NOT NULL,
    sex TEXT NOT NULL,
    weight_lb REAL NOT NULL,
    weight_kg REAL NOT NULL,
    age_label TEXT NOT NULL,
    owner_name TEXT NOT NULL,
    owner_phone TEXT,
    allergies TEXT,
    chronic TEXT,
    clinic TEXT
);
CREATE TABLE IF NOT EXISTS clinics (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    address TEXT NOT NULL,
    phone TEXT NOT NULL,
    distance_mi REAL NOT NULL,
    wait_min INTEGER NOT NULL,
    oxygen INTEGER NOT NULL,
    dialysis INTEGER NOT NULL,
    map_x REAL NOT NULL,
    map_y REAL NOT NULL,
    bay_prefix TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    tier TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS case_revisions (
    case_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    data TEXT NOT NULL,
    diff TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (case_id, revision)
);
CREATE TABLE IF NOT EXISTS tool_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    name TEXT NOT NULL,
    args TEXT NOT NULL,
    result TEXT NOT NULL,
    latency_ms REAL NOT NULL,
    ok INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sms_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    case_id TEXT,
    revision INTEGER,
    to_number TEXT,
    body TEXT NOT NULL,
    status TEXT NOT NULL,
    sid TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS pin_attempts (
    key TEXT PRIMARY KEY,
    failures INTEGER NOT NULL,
    locked_until REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS counters (
    name TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);
"""

SEED_PETS = [
    {
        "pin": "2409", "name": "Biscuit", "species": "dog", "breed": "Golden Retriever", "sex": "male",
        "weight_lb": 39.7, "weight_kg": 18.0, "age_label": "11 months", "owner_name": "Maya Chen",
        "owner_phone": None, "allergies": "Sulfa drugs", "chronic": None, "clinic": "Northgate Family Vet",
    },
    {
        "pin": "6280", "name": "Mochi", "species": "cat", "breed": "Domestic Shorthair", "sex": "female",
        "weight_lb": 9.3, "weight_kg": 4.2, "age_label": "4 years", "owner_name": "Carlos Mendez",
        "owner_phone": None, "allergies": None, "chronic": "Mild asthma", "clinic": "Northgate Family Vet",
    },
]

SEED_CLINICS = [
    {
        "id": "lakeunion", "name": "Lake Union 24/7 Pet ER", "address": "1420 Fairview Ave N",
        "phone": "+1 206 555 0141", "distance_mi": 3.1, "wait_min": 8, "oxygen": 1, "dialysis": 0,
        "map_x": 0.68, "map_y": 0.30, "bay_prefix": "LKU",
    },
    {
        "id": "harborview", "name": "Harborview Animal Urgent Care", "address": "88 Pier Street",
        "phone": "+1 206 555 0177", "distance_mi": 5.4, "wait_min": 15, "oxygen": 1, "dialysis": 0,
        "map_x": 0.22, "map_y": 0.70, "bay_prefix": "HAR",
    },
    {
        "id": "metro", "name": "Metro Veterinary Specialists", "address": "5100 Meridian Ave",
        "phone": "+1 206 555 0199", "distance_mi": 8.2, "wait_min": 22, "oxygen": 1, "dialysis": 1,
        "map_x": 0.86, "map_y": 0.82, "bay_prefix": "MVS",
    },
]

# v2.0 seed rows replaced in v2.1 (Biscuit moved to PIN 2409 at 18 kg; Cascade became Lake Union 24/7 Pet ER).
# Removed on startup so an existing database never shows both demo generations side by side.
RETIRED_SEED_PETS = [("3104", "Biscuit")]
RETIRED_SEED_CLINICS = ["cascade"]

CASE_SEQUENCE_START = 4090  # first case issued is PAW-4091


class Database:
    """Thin, thread-safe wrapper. Connects lazily so importing the app has no side effects."""

    def __init__(self, path: str):
        self.path = path
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.RLock()

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            with self._lock:
                if self._conn is None:
                    if self.path != ":memory:":
                        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
                    conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
                    conn.row_factory = sqlite3.Row
                    conn.execute("PRAGMA journal_mode=WAL")
                    conn.execute("PRAGMA synchronous=NORMAL")
                    conn.execute("PRAGMA foreign_keys=ON")
                    conn.executescript(SCHEMA)
                    self._seed(conn)
                    self._conn = conn
        return self._conn

    def _seed(self, conn: sqlite3.Connection) -> None:
        for pin, name in RETIRED_SEED_PETS:
            conn.execute("DELETE FROM pets WHERE pin = ? AND name = ?", (pin, name))
        # v2.2 re-weighed Mochi (4.31 → 4.2 kg): drop the stale seed row so the insert below restores it.
        conn.execute("DELETE FROM pets WHERE pin = '6280' AND name = 'Mochi' AND weight_kg = 4.31")
        for clinic_id in RETIRED_SEED_CLINICS:
            conn.execute("DELETE FROM clinics WHERE id = ?", (clinic_id,))
        for pet in SEED_PETS:
            conn.execute(
                "INSERT OR IGNORE INTO pets VALUES (:pin,:name,:species,:breed,:sex,:weight_lb,:weight_kg,"
                ":age_label,:owner_name,:owner_phone,:allergies,:chronic,:clinic)",
                pet,
            )
        for c in SEED_CLINICS:
            conn.execute(
                "INSERT OR IGNORE INTO clinics VALUES (:id,:name,:address,:phone,:distance_mi,:wait_min,"
                ":oxygen,:dialysis,:map_x,:map_y,:bay_prefix)",
                c,
            )
        conn.execute("INSERT OR IGNORE INTO counters VALUES ('case_seq', ?)", (CASE_SEQUENCE_START,))

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def journal_mode(self) -> str:
        return self.conn.execute("PRAGMA journal_mode").fetchone()[0]

    def write_healthy(self) -> bool:
        """Probe a write against the real store and roll it back under the connection lock."""
        try:
            with self._lock:
                conn = self.conn
                conn.execute("SAVEPOINT preflight")
                try:
                    conn.execute("INSERT INTO counters VALUES ('preflight', 1) "
                                 "ON CONFLICT(name) DO UPDATE SET value=value+1")
                finally:
                    conn.execute("ROLLBACK TO preflight")
                    conn.execute("RELEASE preflight")
        except (sqlite3.Error, OSError):
            return False
        return True

    # ---- pets -------------------------------------------------------------
    def pet_by_pin(self, pin: str) -> dict | None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM pets WHERE pin = ?", (pin,)).fetchone()
        return dict(row) if row else None

    def owner_names(self) -> list[str]:
        """Every owner on file, so an export can mask one a caller mentions without verifying."""
        with self._lock:
            return [r[0] for r in self.conn.execute("SELECT DISTINCT owner_name FROM pets").fetchall()]

    # ---- PIN lockout ------------------------------------------------------
    def pin_state(self, key: str) -> dict:
        with self._lock:
            row = self.conn.execute("SELECT failures, locked_until FROM pin_attempts WHERE key=?", (key,)).fetchone()
        return {"failures": row[0], "locked_until": row[1]} if row else {"failures": 0, "locked_until": 0.0}

    def set_pin_state(self, key: str, failures: int, locked_until: float) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO pin_attempts(key, failures, locked_until) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET failures=excluded.failures, locked_until=excluded.locked_until",
                (key, failures, locked_until),
            )

    def attempt_pin(self, key: str, pin: str, now: float, limit: int, duration: int) -> tuple[dict | None, int, float]:
        """Serialize the read, check and update across simultaneous calls and SQLite connections."""
        with self._lock, self.conn as conn:
            conn.execute("BEGIN IMMEDIATE")
            state = self.pin_state(key)
            until = state["locked_until"]
            if until > now:
                return None, state["failures"], until
            pet = self.pet_by_pin(pin)
            failures = 0 if pet else (0 if until else state["failures"]) + 1
            until = now + duration if failures >= limit else 0.0
            self.set_pin_state(key, failures, until)
            return pet, failures, until

    # ---- clinics ----------------------------------------------------------
    def clinics(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM clinics ORDER BY distance_mi").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["oxygen"] = bool(d["oxygen"])
            d["dialysis"] = bool(d["dialysis"])
            out.append(d)
        return out

    # ---- cases ------------------------------------------------------------
    def next_case_id(self) -> str:
        with self._lock:
            self.conn.execute("UPDATE counters SET value = value + 1 WHERE name='case_seq'")
            value = self.conn.execute("SELECT value FROM counters WHERE name='case_seq'").fetchone()[0]
        return f"PAW-{value}"

    def save_case(self, case_id: str, session_id: str, revision: int, data: dict, diff: list, reason: str) -> None:
        now = time.time()
        blob = json.dumps(data)
        with self._lock:
            self.conn.execute("BEGIN")
            try:
                self.conn.execute(
                    "INSERT INTO cases(case_id, session_id, revision, tier, data, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?) ON CONFLICT(case_id) DO UPDATE SET revision=excluded.revision, "
                    "tier=excluded.tier, data=excluded.data, updated_at=excluded.updated_at",
                    (case_id, session_id, revision, data["tier"], blob, now, now),
                )
                self.conn.execute(
                    "INSERT INTO case_revisions VALUES (?,?,?,?,?,?)",
                    (case_id, revision, blob, json.dumps(diff), reason, now),
                )
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def get_case(self, case_id: str) -> dict | None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM cases WHERE case_id=?", (case_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["data"] = json.loads(d["data"])
        return d

    def case_revisions(self, case_id: str) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM case_revisions WHERE case_id=? ORDER BY revision", (case_id,)
            ).fetchall()
        return [{**dict(r), "data": json.loads(r["data"]), "diff": json.loads(r["diff"])} for r in rows]

    # ---- audit ------------------------------------------------------------
    def log_tool_call(self, session_id: str, name: str, args: Any, result: Any, latency_ms: float, ok: bool) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO tool_calls(session_id, name, args, result, latency_ms, ok, created_at) VALUES (?,?,?,?,?,?,?)",
                (session_id, name, json.dumps(args, default=str), json.dumps(result, default=str), latency_ms, int(ok), time.time()),
            )
            return int(cur.lastrowid)

    def tool_calls(self, session_id: str) -> list[dict]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM tool_calls WHERE session_id=? ORDER BY id", (session_id,)).fetchall()
        return [dict(r) for r in rows]

    def log_sms(self, session_id: str, case_id: str | None, revision: int | None, to: str | None,
                body: str, status: str, sid: str | None) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO sms_log(session_id, case_id, revision, to_number, body, status, sid, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (session_id, case_id, revision, to, body, status, sid, time.time()),
            )

    def sms_for_session(self, session_id: str) -> list[dict]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM sms_log WHERE session_id=? ORDER BY id", (session_id,)).fetchall()
        return [dict(r) for r in rows]
