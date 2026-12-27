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
misc = dict(event, subType="MISC", description="Cash adjusted")
moved_out = dict(misc, netAmount="-12.00", direction="OUTGOING")
assert record(misc)["name"] == "Cash adjusted" and record(misc)["amount"] == 12
assert record(moved_out)["amount"] == -12
bonus = record(dict(misc, description="Deposit Match Bonus"))
assert bonus["name"] == "Deposit Match Bonus"
fee_text = "Subscription fee SECRETID of $12.00 completed."
fee = dict(moved_out, subType="FEE", description=fee_text)
assert record(fee)["name"] == "Subscription fee" and record(fee)["amount"] == -12
refund = record(dict(misc, description=fee_text))
assert refund["name"] == "Subscription fee refund"
assert "SECRETID" not in str(record(fee)) + str(refund)
moved_in = dict(
    event,
    type="POSITION_ADJUSTMENT",
    subType="MISC",
    symbol="ABC",
    securityType="EQUITY",
    quantity="131.00000",
    netAmount=None,
)
shares = record(moved_in)
assert (shares["qty"], shares["amount"], shares["ticker"]) == (131, 0, "ABC")
assert record(dict(moved_in, quantity="-5", direction="OUTGOING"))["qty"] == -5
assert record(event, "other")["account_id"] == "other"
for bad in [
    dict(misc, description="Something new"),
    dict(misc, direction="OUTGOING"),
    dict(moved_out, description=fee_text),
    dict(fee, netAmount="12", direction="INCOMING"),
    dict(fee, description="Another fee"),
    dict(moved_in, netAmount="1"),
    dict(moved_in, quantity="0"),
    dict(moved_in, quantity="0", direction="OUTGOING"),
    dict(moved_in, direction="OUTGOING"),
    dict(moved_in, symbol=None),
    dict(moved_in, subType="SPLIT"),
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


def collect(accounts, positions, wrong_type=False):
    types = {a["accountId"]: a["accountType"] for a in accounts}

    def fake_read(access, operation, account=None, cursor=None):
        assert access == "example"
        if operation == "accounts":
            return {"accounts": accounts}
        assert types[account] != "HIGH_YIELD"
        broker = types[account] == "BROKERAGE"
        if operation == "history":
            own = trade if broker else dict(event, id=account)
            return {"transactions": [own], "nextToken": None}
        assert operation == "portfolio"
        return {
            "accountId": account,
            "accountType": "OTHER" if wrong_type else types[account],
            "positions": positions if broker else [],
            "cash": "4.20" if broker else "12.00",
        }

    with patch.dict(
        api["collect"].__globals__, token=lambda: "example", read=fake_read
    ):
        return api["collect"]()


broker = {"accountType": "BROKERAGE", "accountId": "chosen"}
other = {"accountType": "HIGH_YIELD", "accountId": "other"}
roth = {"accountType": "ROTH_IRA", "accountId": "roth"}
traditional = {"accountType": "TRADITIONAL_IRA", "accountId": "traditional"}
position = {"instrument": {"symbol": "ABC"}, "quantity": "0.1"}
assert collect([other, broker], [position])["units"] == {"public": {"ABC": 0.1}}
assert collect([broker], [])["units"] == {"public": {"ABC": 0}}
every = collect([other, broker, roth, traditional], [position])
assert every["stated"] == {
    "public": 4.2,
    "public-roth-ira": 12,
    "public-traditional-ira": 12,
}
assert every["units"]["public-roth-ira"] == {}
assert {row["account_id"] for row in every["records"]} == set(every["stated"])
for accounts, positions, wrong_type in [
    ([other], [], False),
    ([roth], [], False),
    ([broker, broker], [], False),
    ([broker, roth, dict(roth, accountId="second")], [], False),
    ([broker, dict(other, accountType="NEW_KIND")], [], False),
    ([broker], [position, position], False),
    ([broker], [], True),
]:
    try:
        collect(accounts, positions, wrong_type)
    except ValueError:
        continue
    raise AssertionError("Ambiguous scope or duplicate position")
