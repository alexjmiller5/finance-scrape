#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Run: uv run --script test_cash_deposits.py. ATM deposits pair with one same-amount cash leg."""
import importlib.machinery
from pathlib import Path

mod = importlib.machinery.SourceFileLoader("cash_deposits", str(Path(__file__).with_name("cash-deposits"))).load_module()


def dep(day, amount, reviewed=None):
    return {"source": "bank", "source_id": day, "date": day, "amount": amount, "name": "ATM DEPOSIT", "reviewed_at": reviewed}


def leg(day, amount):
    return {"id": day, "date": day, "amount": amount}


assert mod.unmatched([dep("2032-09-30", 160.0)], [leg("2032-09-29", -160.0)]) == [], "next-day posting pairs"
assert mod.unmatched([dep("2032-03-08", 35.0)], [leg("2032-03-08", -35.0)]) == [], "same-day leg pairs"
assert len(mod.unmatched([dep("2032-09-30", 160.0)], [leg("2032-09-29", -155.0)])) == 1, "amounts must match"
assert len(mod.unmatched([dep("2032-09-30", 160.0)], [leg("2032-10-01", -160.0)])) == 1, "a later leg is not the source"
assert len(mod.unmatched([dep("2032-09-30", 160.0)], [leg("2032-09-21", -160.0)])) == 1, "a stale leg is not the source"
assert len(mod.unmatched([dep("2032-09-30", 20.0), dep("2032-10-01", 20.0)], [leg("2032-09-30", -20.0)])) == 1, "a leg pairs once"
assert mod.unmatched([dep("2031-04-14", 120.0, reviewed="2032-10-28T00:00:00.000Z")], []) == [], "an owner-reviewed deposit stays as filed"
print("cash-deposits: pairing window, amounts, single use and reviewed rows checked")
