#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Run: uv run --script test_plan_navs.py. Plan-fund NAV observations from synthetic captures."""
import importlib.machinery
import json
from pathlib import Path

pn = importlib.machinery.SourceFileLoader("plan_navs", str(Path(__file__).with_name("plan-navs"))).load_module()
AGENT = "agent:test"


def capture(responses, key):
    return {"sha": "f" * 64, "key": key, "doc": {"captured_at": "2026-10-10T02:00:00.000Z", "responses": responses}}


def month(date, close, low, high):
    return {"date": date, "closeAmount": close, "lowAmount": low, "highAmount": high}


history = capture([{
    "source_url": "https://example.test/mybenefits/workplacefunds/api/v1/investments/AAAA/fees-distributions?x=1",
    "status": 200,
    "body": json.dumps({
        "pricing": {"subjectAreaData": {"asOfDate": "09/30/2026", "monthEndPriceAmount": "10.50"}},
        "priceHistoryByMonth": {"subjectAreaData": {
            "startMonthYear": "Sep. 2026",
            "oneMonth": month("Sep. 2026", "10.50", "10.00", "11.00"),
            "twoMonth": month("May. 2026", "9.90", "9.00", "10.00")}}})}], "raw/h.json")


def txn(code, day_epoch, price, qty, net, cat="contribution", label="FUND"):
    return {"acctNum": "P1", "quantity": qty, "catDetail": {"txnCatDesc": cat},
            "dateDetail": {"tradedDate": day_epoch}, "amtDetail": {"net": net, "price": price},
            "dcDetails": [{"fundDetail": {"fundCode": code, "longName": label}}]}


SEP30, SEP15, SEP16 = 1790740800, 1789444800, 1789531200  # midnight New York
rows = [
    txn("AAAA", SEP30, 10.5, "2.000", 21.0),
    txn("AAAA", SEP15, 10.2, "1.500", 15.3),
    txn("AAAA", SEP15, 99.0, "0", 0.4, cat="realizedGainLoss"),
    txn("BBBB", SEP15, 5, "-3.000", -15.0, cat="exchangeOut", label="OTHER FUND"),
    txn("BBBB", SEP16, 5.1, "1.000", 5.1),
    txn("BBBB", SEP16, 5.2, "1.000", 5.2),
    txn("CCCC", SEP15, 7, "1.000", 7.0) | {"acctNum": "ANOTHER"},
]
activity = capture([{"source_url": "x", "status": 200, "body": json.dumps({"data": {"transactions": rows}, "errors": []})}], "raw/a.json")
known = {pn.instrument_id("acct", "P1", "AAAA")}

inst, obs, edges, problems, skipped = pn.build("acct", "P1", history, activity, known, AGENT)
assert problems == [], problems
by = {(o["instrument_id"], o["source_date"]): o for o in obs}
a, b = pn.instrument_id("acct", "P1", "AAAA"), pn.instrument_id("acct", "P1", "BBBB")
# Month-end closes land on the month's last trading day (May 29, not Memorial Day weekend), canonical, labelled.
assert by[(a, "2026-09-30")]["exact_amount"] == "10.5" and by[(a, "2026-05-29")]["raw_time_label"] == "May. 2026"
# A month-end transaction equal to the close and a mid-month one both become NAVs; repricing rows never do.
assert by[(a, "2026-09-15")]["exact_amount"] == "10.2" and "99" not in {o["exact_amount"] for o in obs}
assert sum(1 for o in obs if o["source_date"] == "2026-09-30") == 2
# A held fund with no instrument gets one from the capture; another account's rows are ignored.
assert [(i["native_security_id"], i["native_label"]) for i in inst] == [("BBBB", "OTHER FUND")]
assert by[(b, "2026-09-15")]["exact_amount"] == "5" and not any("CCCC" in str(i) for i in inst)
# Two prices on one fund-date are ambiguous: skipped, never guessed.
assert skipped == ["BBBB 2026-09-16: conflicting prices ['5.1', '5.2']"] and (b, "2026-09-16") not in by
# Every observation carries imported_from plus exact_amount and source_date evidence; ids are deterministic.
assert len(edges) == 3 * len(obs) + 1
assert [o["id"] for o in pn.build("acct", "P1", history, activity, known, AGENT)[1]] == [o["id"] for o in obs]

# A price outside its month's published range, or off the month-end close, stops the write.
bad = capture([{"source_url": "x", "status": 200, "body": json.dumps({"data": {"transactions": [
    txn("AAAA", SEP15, 12, "1.000", 12.0), txn("AAAA", SEP30, 10.4, "1.000", 10.4)]}, "errors": []})}], "raw/a.json")
problems = pn.build("acct", "P1", history, bad, known, AGENT)[3]
assert any("outside" in p for p in problems) and any("month-end close" in p for p in problems), problems
# net / units disagreeing with the price on a whole-unit row is a problem; tiny fee rows are exempt.
odd = capture([{"source_url": "x", "status": 200, "body": json.dumps({"data": {"transactions": [
    txn("AAAA", SEP15, 10.2, "2.000", 30.0), txn("AAAA", SEP16, 10.3, "-0.004", -0.81, cat="fees")]}, "errors": []})}], "raw/a.json")
assert [p for p in pn.build("acct", "P1", history, odd, known, AGENT)[3]] == ["AAAA 2026-09-15: net/units 15.0000 disagrees with price 10.2"]

assert pn.last_trading_day(2025, 11) == "2025-11-28" and pn.last_trading_day(2026, 1) == "2026-01-30"
assert pn.last_trading_day(2027, 5) == "2027-05-28"  # Memorial Day is the last weekday
assert pn.instrument_id("acct", "P1", "AAAA") == pn.instrument_id("acct", "P2", "AAAA")
assert all(i["provider_plan_id"] is None for i in inst)
# Account-scoped identity uses no provider account digits.
assert pn.instrument_id("account-test", "plan-test", "00é\U0001F600", provider="provider-test") == \
    "ii_3b9a22fefb9e4a7f73e6576eba693de493006d9779b570c8fa0c4f9966f26e2b"
print("ok")
