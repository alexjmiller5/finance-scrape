#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Exercise Coinbase export mapping without using account data."""

import io
import json
import runpy
from pathlib import Path

parse = runpy.run_path(str(Path(__file__).with_name("coinbase")))["parse"]
header = """Transactions
User,private-id
ID,Timestamp,Transaction Type,Asset,Quantity Transacted,Price Currency,Price at Transaction,Subtotal,Total (inclusive of fees and/or spread),Fees and/or Spread,Notes,Sender Address,Recipient Address
"""


def check(event):
    return parse(
        io.StringIO(
            header + "example,2025-01-02 01:00:00 UTC," + event + ",private,private\n"
        ),
        "wallet",
    )


rows = check("Buy,BTC,0.00000001,USD,$100,$4,$5,$1,Bought using bank account private")
assert len(rows) == 2 and sum(r["amount"] for r in rows) == 0
assert (
    rows[0]["qty"] == 1e-8
    and rows[0]["amount"] == -5
    and rows[1]["id"] == "example:funding"
)
assert rows[0]["date"] == "2025-01-01" and "private" not in json.dumps(rows)
assert check("Withdrawal,USD,-5,USD,$1,$5,$5,$0,private")[0]["amount"] == -5
assert check("Send,BTC,-0.001,USD,$1,-$2,-$2,$0,private")[0]["amount"] == 0
assert check("Receive,BTC,0.001,USD,$1,$2,$2,$0,private")[0]["qty"] == 0.001
assert check("Sell,ETH,-1,USD,$4,$4,$3,$1,private")[0]["amount"] == 3
for event in (
    "Convert,BTC,1,USD,$1,$1,$1,$0,",
    "Buy,BTC,1,USD,$1,$1,$1,$0,unknown",
    "Send,BTC,1,USD,$1,$1,$1,$0,",
):
    try:
        check(event)
    except ValueError:
        continue
    raise AssertionError(event)
