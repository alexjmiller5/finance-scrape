#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Actual ingest main against synthetic SQLite: stale statuses reject before writes."""
import contextlib
import io
import json
import runpy
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

script = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("ingest")
module = runpy.run_path(str(script))
with sqlite3.connect(":memory:") as db:
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE accounts(id TEXT,source TEXT,deleted_at TEXT);
        INSERT INTO accounts VALUES ('card-a','us_bank',NULL);
        CREATE TABLE txns_us_bank(id TEXT,account_id TEXT,date TEXT,amount REAL,name TEXT,
          posted_date TEXT,status TEXT,raw TEXT,deleted_at TEXT,updated_at TEXT,hub_at TEXT,scraped_at TEXT);
    """)
    original_raw = json.dumps({"transactionUId": "native-old", "transactionUniqueId": "old-session"})
    db.execute("INSERT INTO txns_us_bank VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
               ("historical-id", "card-a", "2030-01-01", -25, "Example Market", "2030-01-02",
                "Posted", original_raw, None, "2030-01-03T00:00:00.000Z", None, None))
    mutations = []

    def local_life(*args, stdin=None):
        if args[0] == "insert":
            mutations.append(args[0])
            for row in json.loads(stdin):
                cols = list(row)
                db.execute(f"INSERT INTO txns_us_bank ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
                           [row[c] for c in cols])
            return ""
        assert args[0] == "sql", args
        if not args[1].lstrip().upper().startswith("SELECT"):
            mutations.append(args[1])
        cursor = db.execute(args[1])
        return json.dumps([dict(r) for r in cursor.fetchall()]) if cursor.description else "[]"

    def invoke(rows):
        mutations.clear()
        with patch.dict(module["main"].__globals__, {"life": local_life}), \
                patch.object(sys, "argv", ["ingest", "--source", "us_bank", "--account", "card-a"]), \
                patch.object(sys, "stdin", io.StringIO(json.dumps(rows))), contextlib.redirect_stdout(io.StringIO()):
            try:
                module["main"]()
            except SystemExit as error:
                return error.code
        return 0

    stale = dict(id="new-session-old-event", account_id="card-a", date="2030-01-01", amount=-25,
                 name="Example Market", posted_date="2030-01-02", status="Pending",
                 raw={"transactionUId": "native-old", "transactionUniqueId": "new-session-old-event"})
    new = {**stale, "id": "valid-new", "status": "Posted", "raw": {"transactionUId": "native-new"}}
    before = list(db.iterdump())
    assert invoke([new, stale]) != 0, "mixed batch silently regressed Posted to Pending"
    assert mutations == [], mutations
    assert list(db.iterdump()) == before, "preflight failure changed exact database image"

    # Genuine settlement changes only status, preserving original raw/posting evidence.
    db.execute("UPDATE txns_us_bank SET status='Pending',posted_date=NULL")
    settled = {**stale, "status": "Posted"}
    assert invoke([settled]) == 0
    row = dict(db.execute("SELECT * FROM txns_us_bank").fetchone())
    assert row["status"] == "Posted" and row["posted_date"] is None and row["raw"] == original_raw
    assert row["id"] == "historical-id" and row["date"] == "2030-01-01" and row["amount"] == -25
    assert len(mutations) == 1 and mutations[0].startswith("UPDATE")

    db.execute("UPDATE txns_us_bank SET status='Pending'")
    assert invoke([{**stale, "status": "Released", "posted_date": None}]) == 0
    assert db.execute("SELECT status FROM txns_us_bank").fetchone()[0] == "Released"
    before = list(db.iterdump())
    assert invoke([new, {**settled, "posted_date": None}]) != 0
    assert mutations == [] and list(db.iterdump()) == before
print("Stale mixed batches reject with zero mutations; settlement/release preserve original evidence")

# This source-specific policy must not change the generic E*Trade path.
with sqlite3.connect(":memory:") as db:
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE accounts(id TEXT,source TEXT,deleted_at TEXT);
        INSERT INTO accounts VALUES ('brokerage','etrade',NULL);
        CREATE TABLE txns_etrade(id TEXT,account_id TEXT,status TEXT,posted_date TEXT,
          raw TEXT,deleted_at TEXT,updated_at TEXT,hub_at TEXT);
        INSERT INTO txns_etrade VALUES ('existing-event','brokerage','Posted','2030-01-02',
          '{"native":"original"}',NULL,'2030-01-03T00:00:00.000Z',NULL);
    """)

    def etrade_life(*args, stdin=None):
        assert args[0] == "sql", "compatibility replay must not insert a new row"
        cursor = db.execute(args[1])
        return json.dumps([dict(r) for r in cursor.fetchall()]) if cursor.description else "[]"

    released = dict(id="existing-event", account_id="brokerage", date="2030-01-01",
                    amount=-25, name="Example activity", status="Released", posted_date="2030-01-02")
    with patch.dict(module["main"].__globals__, {"life": etrade_life}), \
            patch.object(sys, "argv", ["ingest", "--source", "etrade"]), \
            patch.object(sys, "stdin", io.StringIO(json.dumps([released]))), \
            contextlib.redirect_stdout(io.StringIO()):
        try:
            module["main"]()
        except SystemExit as error:
            raise AssertionError("U.S. Bank terminal policy changed existing E*Trade behavior") from error
    row = db.execute("SELECT status,posted_date,raw FROM txns_etrade").fetchone()
    assert tuple(row) == ("Released", "2030-01-02", '{"native":"original"}')
print("Non-U.S. Bank status behavior remains compatible")
