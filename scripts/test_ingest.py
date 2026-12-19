#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Run with uv run --script scripts/test_ingest.py; no database writes."""
import copy
import contextlib
import io
import json
import sqlite3
import sys
from unittest.mock import patch
import runpy
from pathlib import Path

validate = runpy.run_path(str(Path(__file__).with_name("ingest")))["validate"]
row = {
    "id": "external-payment", "account_id": "wallet", "date": "2026-01-01",
    "amount": 0, "name": "Payment", "status": "Posted",
    "raw": {
        "transaction_id": "external-payment", "kind": "sent",
        "status_display": "Completed", "wallet_amount": 0, "payment_amount": 25,
        "funding": [{"source": "Apple Cash", "amount": 0},
                    {"source": "Visa Card", "amount": 25}],
    },
}
assert not validate([row], "apple_cash", {"wallet": "apple_cash"})
for change in (
    {"raw": {}},
    {"raw": {**row["raw"], "payment_amount": 26}},
    {"raw": {**row["raw"], "status_display": "Pending"}},
    {"raw": {**row["raw"], "funding": [{"source": "Apple Cash", "amount": 25}]}},
    {"raw": {**row["raw"], "wallet_amount": False}},
    {"amount": float("nan")},
    {"amount": float("inf")},
):
    assert validate([{**copy.deepcopy(row), **change}], "apple_cash", {"wallet": "apple_cash"}), change
assert validate([row], "bofa", {"wallet": "bofa"})
assert validate([None], "apple_cash", {"wallet": "apple_cash"})
assert not validate([{**row, "amount": -25, "raw": {}}], "apple_cash", {"wallet": "apple_cash"})
print("ingest funding and invalid-money checks passed")

# Exercise the ingest entry point against SQLite. A settled observation may
# update status, but its new posting date must not overwrite original evidence.

module = runpy.run_path(str(Path(__file__).with_name("ingest")))
with sqlite3.connect(":memory:") as db:
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE accounts(id TEXT, source TEXT, deleted_at TEXT);
        INSERT INTO accounts VALUES ('brokerage', 'etrade', NULL);
        CREATE TABLE txns_etrade(id TEXT, account_id TEXT, status TEXT, posted_date TEXT,
            deleted_at TEXT, updated_at TEXT, hub_at TEXT);
        INSERT INTO txns_etrade VALUES ('transfer', 'brokerage', 'Pending', NULL, NULL,
            '2030-01-01T00:00:00.000Z', NULL);
        CREATE TRIGGER preserve_evidence BEFORE UPDATE OF posted_date ON txns_etrade
        BEGIN SELECT RAISE(ABORT, 'posted_date is immutable'); END;
    """)

    def local_life(*args, stdin=None):
        assert args[0] == "sql"
        cursor = db.execute(args[1])
        return json.dumps([dict(r) for r in cursor.fetchall()]) if cursor.description else "[]"

    settled = {"id": "transfer", "account_id": "brokerage", "date": "2026-01-01",
               "posted_date": "2026-01-02", "status": "Posted", "amount": -25,
               "name": "Transfer"}
    with patch.dict(module["main"].__globals__, {"life": local_life}), \
            patch.object(sys, "argv", ["ingest", "--source", "etrade"]), \
            patch.object(sys, "stdin", io.StringIO(json.dumps([settled]))), \
            contextlib.redirect_stdout(io.StringIO()):
        module["main"]()
    stored = db.execute("SELECT id, status, posted_date FROM txns_etrade").fetchall()
    assert len(stored) == 1
    assert dict(stored[0]) == {"id": "transfer", "status": "Posted", "posted_date": None}
print("ingest settlement preserves immutable evidence")

# A concurrent source change must not be overwritten by an observed settlement.
# These checks use the same actual SQL entry point as the earlier SQLite test.
for concurrent_change in (
    "updated_at = '2030-01-01T00:00:01.000Z'",
    "deleted_at = '2030-01-01T00:00:01.000Z'",
):
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE accounts(id TEXT, source TEXT, deleted_at TEXT);
            INSERT INTO accounts VALUES ('brokerage', 'etrade', NULL);
            CREATE TABLE txns_etrade(id TEXT, account_id TEXT, status TEXT,
                posted_date TEXT, deleted_at TEXT, updated_at TEXT, hub_at TEXT);
            INSERT INTO txns_etrade VALUES ('transfer', 'brokerage', 'Pending', NULL,
                NULL, '2030-01-01T00:00:00.000Z', NULL);
        """)

        def racing_life(*args, stdin=None):
            assert args[0] == "sql"
            if args[1].startswith("UPDATE txns_etrade"):
                db.execute("UPDATE txns_etrade SET " + concurrent_change)
            cursor = db.execute(args[1])
            return json.dumps([dict(r) for r in cursor.fetchall()]) if cursor.description else "[]"

        with patch.dict(module["main"].__globals__, {"life": racing_life}), \
                patch.object(sys, "argv", ["ingest", "--source", "etrade"]), \
                patch.object(sys, "stdin", io.StringIO(json.dumps([settled]))), \
                contextlib.redirect_stdout(io.StringIO()):
            try:
                module["main"]()
            except SystemExit as exc:
                assert "conditional settlement conflict" in str(exc)
            else:
                raise AssertionError("A concurrent revision/tombstone must refuse settlement")
        assert db.execute("SELECT status FROM txns_etrade").fetchone()[0] == "Pending"
print("ingest settlement races preserve newer revisions and tombstones")

sanitize = module["sanitize_account_digits"]
private = {"accountNumber": "0011223344", "nested": [{"cardLast4": "1122", "amount": 25}],
           "description": "Visa ****1122", "transaction_id": "txn-1122", "date": "2026-01-01"}
assert sanitize(private) == {"accountNumber": None, "nested": [{"cardLast4": None, "amount": 25}],
                             "description": "Visa ****[redacted]", "transaction_id": "txn-1122", "date": "2026-01-01"}
assert private["accountNumber"] == "0011223344"

inserted = []
def fresh_life(*args, stdin=None):
    if args[0] == "insert":
        inserted.extend(json.loads(stdin))
        return "{}"
    return json.dumps([{"id": "brokerage", "source": "etrade"}]) if "FROM accounts" in args[1] else "[]"
new_row = {"id": "synthetic-source-id", "account_id": "brokerage", "date": "2026-01-01",
           "amount": -25, "name": "Purchase ****1122", "raw": private}
with patch.dict(module["main"].__globals__, {"life": fresh_life}), \
        patch.object(sys, "argv", ["ingest", "--source", "etrade"]), \
        patch.object(sys, "stdin", io.StringIO(json.dumps([new_row]))), \
        contextlib.redirect_stdout(io.StringIO()):
    module["main"]()
assert inserted[0]["amount"] == -25 and inserted[0]["id"] == "synthetic-source-id"
assert inserted[0]["name"] == "Purchase ****[redacted]"
assert json.loads(inserted[0]["raw"]) == sanitize(private)
print("ingest redacts account digits before insertion while preserving financial facts")
