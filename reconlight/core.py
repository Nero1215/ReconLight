from __future__ import annotations

import csv
import hashlib
import io
import re
import sqlite3
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

MAX_BYTES = 2_000_000
MAX_ROWS = 10_000
HEADERS = ["reference", "date", "amount", "currency"]


class InputError(ValueError):
    pass


def read_csv(path: Path) -> tuple[list[dict], str]:
    # Bound allocation even when a file grows after stat().
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise InputError("CSV exceeds 2 MB")
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if reader.fieldnames != HEADERS:
            raise InputError("Expected exact headers: " + ",".join(HEADERS))
        records = []
        for row in reader:
            number = reader.line_num
            if len(records) >= MAX_ROWS:
                raise InputError("CSV exceeds 10000 rows")
            if None in row or any(value is None for value in row.values()):
                raise InputError(f"Line {number}: wrong field count")
            reference, day, amount, currency = (row[key].strip() for key in HEADERS)
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", reference):
                raise InputError(f"Line {number}: invalid reference")
            try:
                if date.fromisoformat(day).isoformat() != day:
                    raise ValueError()
            except ValueError as exc:
                raise InputError(f"Line {number}: expected YYYY-MM-DD") from exc
            if not re.fullmatch(r"(?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,2})?", amount):
                raise InputError(f"Line {number}: invalid nonnegative amount")
            if currency != "CAD":
                raise InputError(f"Line {number}: only CAD is supported")
            records.append(dict(reference=reference, date=day,
                                cents=int(Decimal(amount) * 100), currency=currency, line=number))
        return records, hashlib.sha256(raw).hexdigest()
    except (UnicodeError, csv.Error) as exc:
        raise InputError("Malformed UTF-8 CSV") from exc


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
 id INTEGER PRIMARY KEY, source_hash TEXT NOT NULL, settlement_hash TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
 UNIQUE(source_hash, settlement_hash));
CREATE TABLE IF NOT EXISTS entries (
 run_id INTEGER NOT NULL REFERENCES runs(id), side TEXT NOT NULL CHECK(side IN ('source','settlement')),
 line INTEGER NOT NULL, reference TEXT NOT NULL, day TEXT NOT NULL,
 cents INTEGER NOT NULL CHECK(cents >= 0), currency TEXT NOT NULL CHECK(currency = 'CAD'),
 PRIMARY KEY(run_id,side,line));
CREATE INDEX IF NOT EXISTS entries_reference ON entries(run_id,reference);
"""


def connect(database: Path) -> sqlite3.Connection:
    database.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version not in (0, 1):
        connection.close()
        raise InputError("Unsupported database schema version")
    if version == 0:
        connection.executescript("BEGIN IMMEDIATE;" + SCHEMA + "PRAGMA user_version=1;COMMIT;")
    return connection


def reconcile(database: Path, source: Path, settlement: Path) -> tuple[dict, bool]:
    left, left_hash = read_csv(source)
    right, right_hash = read_csv(settlement)
    # Validate both files before opening a transaction: no partially imported run.
    db = connect(database)
    try:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT id FROM runs WHERE source_hash=? AND settlement_hash=?",
                              (left_hash, right_hash)).fetchone()
        created = existing is None
        if created:
            run_id = db.execute("INSERT INTO runs(source_hash,settlement_hash) VALUES (?,?)",
                                (left_hash, right_hash)).lastrowid
            for side, rows in (("source", left), ("settlement", right)):
                db.executemany("INSERT INTO entries VALUES (?,?,?,?,?,?,?)",
                               [(run_id, side, row["line"], row["reference"], row["date"],
                                 row["cents"], row["currency"]) for row in rows])
        else:
            run_id = existing["id"]
        db.commit()
        return report(db, run_id), created
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def report(db: sqlite3.Connection, run_id: int) -> dict:
    run = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    if run is None:
        raise InputError("Run not found")
    rows = [dict(row) for row in db.execute(
        "SELECT side,line,reference,day,cents,currency FROM entries WHERE run_id=? ORDER BY reference,side,line",
        (run_id,))]
    groups: dict[str, dict[str, list]] = {}
    for row in rows:
        groups.setdefault(row["reference"], {"source": [], "settlement": []})[row["side"]].append(row)
    results = []
    for reference, sides in groups.items():
        a, b = sides["source"], sides["settlement"]
        # Ambiguous keys must not be silently summed or paired.
        if len(a) > 1 or len(b) > 1:
            status = "duplicate"
        elif not b:
            status = "missing_settlement"
        elif not a:
            status = "unexpected_settlement"
        elif a[0]["cents"] != b[0]["cents"]:
            status = "amount_mismatch"
        elif a[0]["day"] != b[0]["day"]:
            status = "date_mismatch"
        else:
            status = "matched"
        results.append(dict(reference=reference, status=status, **sides))
    counts = Counter(row["status"] for row in results)
    totals = {side: sum(row["cents"] for row in rows if row["side"] == side)
              for side in ("source", "settlement")}
    return dict(run=dict(run), counts=dict(counts), totals=totals,
                difference_cents=totals["settlement"]-totals["source"], results=results)
