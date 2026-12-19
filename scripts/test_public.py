#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Public CLI reads must not persist a token or accept arbitrary commands."""

import contextlib
import io
import json
import runpy
import sys
from pathlib import Path
from unittest.mock import patch

api = runpy.run_path(str(Path(__file__).with_name("public-history")))
with patch("subprocess.run") as run:
    run.return_value.stdout = '{"accounts":[]}'
    run.return_value.returncode = 0
    api["read"]("example", "accounts")
    args = run.call_args.args[0]
    assert "--no-auto-refresh" in args and "example" not in args
    assert run.call_args.kwargs["env"]["PUBLIC_ACCESS_TOKEN"] == "example"
    try:
        api["read"]("example", "order")
        raise AssertionError("unsupported request")
    except KeyError:
        pass
    assert run.call_count == 1

event = {
    "id": "opaque",
    "timestamp": "2026-01-02T01:30:00Z",
    "type": "MONEY_MOVEMENT",
    "subType": "DEPOSIT",
    "direction": "INCOMING",
    "netAmount": "12.00",
    "accountNumber": "sensitive",
    "description": "sensitive",
}
record = api["record"]
r = record(event)
assert r["date"] == "2026-01-01" and r["amount"] == 12
assert "sensitive" not in str(r) and "opaque" not in str(r)
trade = dict(
    event,
    type="TRADE",
    side="BUY",
    symbol="ABC",
    quantity="0.1",
    securityType="EQUITY",
    netAmount="-10.01",
    fees="0.01",
    direction="OUTGOING",
)
assert record(trade)["qty"] == 0.1 and record(trade)["amount"] == -10.01
assert record(dict(trade, side="SELL", netAmount="10"))["qty"] == -0.1
for bad in [
    dict(event, type="OTHER"),
    dict(event, netAmount="-1"),
    dict(event, netAmount="NaN"),
]:
    try:
        record(bad)
        raise AssertionError("unsafe record")
    except ValueError:
        pass
pages = [
    {"transactions": [event], "nextToken": "more"},
    {"transactions": [event, dict(event, id="second")], "nextToken": None},
]
with patch.dict(api["history"].__globals__, read=lambda *args: pages.pop(0)):
    assert len(api["history"]("token", "account")) == 2
with patch.dict(
    api["history"].__globals__,
    read=lambda *args: {"transactions": [], "nextToken": "same"},
):
    try:
        api["history"]("token", "account")
        raise AssertionError("cursor loop")
    except ValueError:
        pass

# A second run must also catch changes under an existing settled identity.

ingest = runpy.run_path(str(Path(__file__).with_name("ingest")))


def replay(change):
    def query(sql):
        if "FROM accounts" in sql:
            return [{"id": "public", "source": "public"}]
        return [dict(r, deleted_at=None, raw=json.dumps(r["raw"]))]

    with (
        patch.dict(ingest["main"].__globals__, query=query),
        patch.object(
            sys,
            "argv",
            ["ingest", "--source", "public", "--account", "public", "--dry-run"],
        ),
        patch.object(sys, "stdin", io.StringIO(json.dumps([{**r, **change}]))),
        contextlib.redirect_stdout(io.StringIO()) as output,
    ):
        try:
            ingest["main"]()
        except SystemExit as e:
            return e.code
        assert json.loads(output.getvalue())["unchanged"] == 1
        return 0


assert replay({}) == 0
assert replay({"amount": 11}) == 1
assert replay({"status": "Pending"}) == 1


def collect(accounts, positions):
    def fake_read(access, operation, account=None, cursor=None):
        assert access == "example"
        if operation == "accounts":
            return {"accounts": accounts}
        assert account == "chosen"
        if operation == "history":
            return {"transactions": [trade], "nextToken": None}
        assert operation == "portfolio"
        return {
            "accountId": account,
            "accountType": "BROKERAGE",
            "positions": positions,
            "cash": "4.20",
        }

    with patch.dict(
        api["collect"].__globals__, token=lambda: "example", read=fake_read
    ):
        return api["collect"]()


broker = {"accountType": "BROKERAGE", "accountId": "chosen"}
other = {"accountType": "HIGH_YIELD", "accountId": "other"}
position = {"instrument": {"symbol": "ABC"}, "quantity": "0.1"}
assert collect([other, broker], [position])["units"] == {"public": {"ABC": 0.1}}
assert collect([broker], [])["units"] == {"public": {"ABC": 0}}
for accounts, positions in [
    ([other], []),
    ([broker, broker], []),
    ([broker], [position, position]),
]:
    try:
        collect(accounts, positions)
        raise AssertionError("Ambiguous scope or duplicate position")
    except ValueError:
        pass
