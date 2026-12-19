#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Run: uv run --script test_statement_earnings.py. Statement text -> one period earning event."""
import importlib.machinery
from datetime import date
from pathlib import Path

se = importlib.machinery.SourceFileLoader(
    "statement_earnings", str(Path(__file__).with_name("statement-earnings"))).load_module()


def raises(fn, text):
    try:
        fn()
    except ValueError as e:
        assert text in str(e), e
        return
    raise AssertionError(f"expected ValueError: {text}")


# canonical decimals: source lexemes normalize, never round
assert [se.canonical(v) for v in (".33", "0.00", "2,345.60", "$62.13", "25,000.00")] == \
    ["0.33", "0", "2345.6", "62.13", "25000"]

# Bank of America cash rewards: period year implied by the close (December -> January),
# earned lines summed, redeemed/available lines ignored, side text between rows tolerated.
BOFA = """=== page 1 ===
Visa Signature
December 23 - January 22, 2031
Purchases and Adjustments $1,045.26
Statement Closing Date 01/22/2031
=== page 4 ===
Your Reward Summary
12.48 Base Cash Back Earned
.27 Category Bonus Earned
Make the most of your
9.31 Relationship Bonus Earned
rewards program today!
150.09 Other Bonus Earned
25.01 Cash Back Redeemed
11.57 Total Cash Back Available
"""
r = se.parse(BOFA)
assert r["period_start"] == date(2030, 12, 23) and r["period_end_exclusive"] == date(2031, 1, 23)
assert r["closing"] == date(2031, 1, 22) and r["page"] == 4
assert r["units"] == "172.15", r["units"]
assert [(p["kind"], p["units"]) for p in r["parts"]] == \
    [("base", "12.48"), ("bonus", "0.27"), ("bonus", "9.31"), ("bonus", "150.09")]
assert "Redeemed" not in r["cue"] and "Make the most" not in r["cue"]

# Bank of America travel points: uppercase labels, a printed zero is an observed zero.
TRAVEL = """=== page 1 ===
May 19 - June 18, 2030
=== page 4 ===
Your Reward Summary
0.00 BASE EARNED THIS MONTH
18,500.00 REDEEMED
2,345.67 TOTAL AVAILABLE
"""
assert se.parse(TRAVEL)["units"] == "0"
# Current travel statement labels retain the printed relationship bonus separately.
TRAVEL_CURRENT = TRAVEL.replace("0.00 BASE EARNED THIS MONTH", "6.25 Base Earned This Month\n4.75 BofA Rewards Bonus")
current = se.parse(TRAVEL_CURRENT)
assert current.get("units") == "11", current
assert [(p["kind"], p["units"], p["native_label"]) for p in current["parts"]] == [
    ("base", "6.25", "Base Earned This Month"), ("bonus", "4.75", "BofA Rewards Bonus")]
assert "REDEEMED" not in current["cue"] and "TOTAL AVAILABLE" not in current["cue"]
NOEARN = TRAVEL.replace("0.00 BASE EARNED THIS MONTH\n", "")
assert se.parse(NOEARN) == {"reason": "Reward summary prints no earned lines for the period"}
raises(lambda: se.parse(BOFA.replace("01/22/2031", "01/21/2031")), "disagrees")
raises(lambda: se.parse("=== page 1 ===\nnothing here\n"), "no period line")

# U.S. Bank cash: printed total checked against its parts and the front-page figure.
USB = """=== page 1 ===
Open Date:12/18/2030 Closing Date:01/20/2031 Account Ending in: #### 0000
U.S. Bank Example Visa® Cardmember Service 1-800-000-0000
Earned This Statement $0.80
=== page 3 ===
Reward Dollars Earned Statement to Date
Login at example
Cash Rewards $0.62 $0.62 or call 1-800-000-0000
Bonus-Rstrnts, TV/Stream, Utils $0.18 $0.18
Redemption Options:
Total Earned $0.80 $0.80 Rewards Card
"""
u = se.parse(USB)
assert (u["period_start"], u["period_end_exclusive"], u["units"], u["page"]) == \
    (date(2030, 12, 18), date(2031, 1, 21), "0.8", 3)
assert [(p["kind"], p["units"]) for p in u["parts"]] == [("base", "0.62"), ("bonus", "0.18")]
assert u["product_label"] == "U.S. Bank Example Visa®"
raises(lambda: se.parse(USB.replace("$0.18 $0.18", "$0.28 $0.28")), "do not add up")
raises(lambda: se.parse(USB.replace("Earned This Statement $0.80", "Earned This Statement $0.90")), "disagrees")
POINTS = USB.replace("Reward Dollars Earned Statement to Date", "Points Earned Statement Year to Date") \
    .replace("Cash Rewards $0.62 $0.62 or call 1-800-000-0000\nBonus-Rstrnts, TV/Stream, Utils $0.18 $0.18",
             "Earned Points for Mobile Wallet Spend 865 865").replace("$0.80 $0.80", "865 865") \
    .replace("Earned This Statement $0.80", "Earned This Statement 865")
assert [(p["kind"], p["units"]) for p in se.parse(POINTS)["parts"]] == [("other", "865")]

# Wells Fargo prints a balance, never period earnings.
WF = "=== page 1 ===\nStatement Period to 07/14/2030\nWells Fargo Rewards Summary\nRewards balance as of: 06/30/2030 17\n"
assert "reason" in se.parse(WF)

# Rows: deterministic ids, period bounds, closing date as the source date, evidence edge cue.
event, edge = se.rows_for(r, component_id="rc_x", key="raw/finance/x/abc-statement.pdf",
                          observed_at="2031-02-01T00:00:00.000Z", asserted_by="agent:test")
again, _ = se.rows_for(r, component_id="rc_x", key="raw/finance/x/abc-statement.pdf",
                       observed_at="2031-03-01T00:00:00.000Z", asserted_by="agent:test")
assert event["id"] == again["id"] and event["id"].startswith("re_")
assert (event["kind"], event["state"], event["event_date"], event["units_delta"]) == \
    ("earn", "posted", "2031-01-22", "172.15")
assert (event["period_start"], event["period_end_exclusive"]) == ("2030-12-23", "2031-01-23")
assert event["event_key"] == "document_record:statement-earned:2030-12-23:2031-01-23"
d = event["details"]
assert d["schema_version"] == 1 and d["identity_method"] == "document_record" and d["receipt"] is None
assert set(d) == {"schema_version", "native_id", "identity_method", "source_timezone", "product_label",
                  "product_effective_date", "base_bonus", "reverses_event_id", "receipt",
                  "native_identity", "native_unit_delta", "timestamp_precision"}
assert (edge["to_ref"], edge["rel"], edge["field"], edge["from_kind"]) == \
    (event["id"], "evidence_of", "units_delta", "takeout")
assert edge["detail"]["cue"].startswith("page 4: 12.48 Base Cash Back Earned")
negative = dict(r, units="-1.5")
assert se.rows_for(negative, component_id="c", key="k", observed_at="x", asserted_by="a")[0]["kind"] == "adjust"
print("ok")
