#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Exercise PayPal activity export mapping with synthetic lines only."""

import io
import runpy
from pathlib import Path

parse = runpy.run_path(str(Path(__file__).with_name("paypal-activity")))["parse"]
HEADER = '"Date","Time","TimeZone","Name","Type","Status","Currency","Amount","Fees","Total","Exchange Rate","Receipt ID","Balance","Transaction ID","Item Title"\n'


def line(date, time, name, kind, status, currency, total, balance, tid, title="", fees="0.00", zone="PST"):
    cells = [date, time, zone, name, kind, status, currency, total, fees, total, "", "", balance, tid, title]
    return ",".join(f'"{c}"' for c in cells) + "\n"


def run(*lines, extra=()):
    return parse([io.StringIO("\ufeff" + HEADER + "".join(lines)), *extra], "wallet", "USD")


# A bank-funded purchase: the hold is dropped, payment and funding net to zero.
records, summary = run(
    line("03/09/2022", "10:07:11", "Example Shop", "General Authorization", "Pending", "USD", "-20.00", "0.00", "AUTH1"),
    line("03/10/2022", "02:18:35", "Example Shop", "Express Checkout Payment", "Completed", "USD", "-20.00", "-20.00", "PAY1"),
    line("03/10/2022", "02:18:35", "", "Bank Deposit to PP Account ", "Pending", "USD", "20.00", "0.00", "DEP1"),
    line("03/10/2022", "02:18:35", "Example Shop", "General Authorization", "Completed", "USD", "-20.00", "0.00", "AUTH1"),
)
assert [r["id"] for r in records] == ["PAY1", "DEP1"] and sum(r["amount"] for r in records) == 0
pay, dep = records
assert pay["amount"] == -20 and pay["payee"] == "Example Shop" and pay["status"] == "Posted"
assert pay["bank_category"] == "Express Checkout Payment" and pay["date"] == "2022-03-10"
assert dep["name"] == "Bank Deposit to PP Account" and dep["payee"] is None and dep["status"] == "Posted"
assert dep["raw"]["origin"] == "paypal-activity-csv" and dep["raw"]["line"]["Type"] == "Bank Deposit to PP Account " and dep["raw"]["line"]["Status"] == "Pending"
assert summary == {"records": 2, "authorizations_skipped": 2, "conversions_folded": 0, "ending_balance": 0.0}

# Money received then withdrawn; an evening Pacific time is the next New York day.
records, summary = run(
    line("04/02/2024", "21:46:20", "Example Person", "Mobile Payment", "Completed", "USD", "1.50", "1.50", "IN1", "Thing", zone="PDT"),
    line("04/03/2024", "08:24:59", "", "User Initiated Withdrawal", "Completed", "USD", "-1.50", "0.00", "OUT1", zone="PDT"),
)
assert [(r["date"], r["amount"], r["memo"]) for r in records] == [("2024-04-03", 1.5, "Thing"), ("2024-04-03", -1.5, None)]
late = line("07/01/2024", "20:30:00", "Example Shop", "Website Payment", "Completed", "USD", "-1.00", "0.00", "LATE", zone="PDT")
assert run(late)[0][0]["date"] == "2024-07-01" and run(late.replace("PDT", "PST"))[0][0]["date"] == "2024-07-02"

# A foreign-currency payment is one row carrying the account-currency leg of its conversion.
foreign = (
    line("06/18/2024", "16:51:47", "Example Vendor", "Express Checkout Payment", "Completed", "EUR", "-10.00", "-10.00", "FX1", zone="PDT"),
    line("06/18/2024", "16:51:47", "", "Bank Deposit to PP Account ", "Pending", "USD", "11.21", "11.21", "FXDEP", zone="PDT"),
    line("06/18/2024", "16:51:47", "", "General Currency Conversion", "Completed", "USD", "-11.21", "0.00", "CONVUSD", zone="PDT"),
    line("06/18/2024", "16:51:47", "", "General Currency Conversion", "Completed", "EUR", "10.00", "0.00", "CONVEUR", zone="PDT"),
)
records, summary = run(*foreign)
assert [(r["id"], r["amount"]) for r in records] == [("FX1", -11.21), ("FXDEP", 11.21)]
assert [c["Transaction ID"] for c in records[0]["raw"]["conversion"]] == ["CONVUSD", "CONVEUR"]
assert summary["conversions_folded"] == 2 and summary["ending_balance"] == 0.0

# Overlapping exports repeat lines; the same line twice is one record.
again = io.StringIO("\ufeff" + HEADER + foreign[0] + foreign[1] + foreign[2] + foreign[3])
assert len(run(*foreign, extra=(again,))[0]) == 2

# Fail closed: unknown type, unknown status, wrong sign, unpaired foreign line, changed ID, unknown zone, new header.
for bad in (
    [line("01/01/2024", "01:00:00", "X", "Mystery Type", "Completed", "USD", "-1.00", "0.00", "A")],
    [line("01/01/2024", "01:00:00", "X", "Express Checkout Payment", "Denied", "USD", "-1.00", "0.00", "A")],
    [line("01/01/2024", "01:00:00", "X", "Express Checkout Payment", "Pending", "USD", "-1.00", "0.00", "A")],
    [line("01/01/2024", "01:00:00", "", "Bank Deposit to PP Account ", "Pending", "USD", "-1.00", "0.00", "A")],
    [line("01/01/2024", "01:00:00", "", "User Initiated Withdrawal", "Completed", "USD", "1.00", "0.00", "A")],
    [foreign[0]],
    [foreign[0], foreign[2], foreign[3].replace("10.00", "9.00")],
    [foreign[2]],
    [line("01/01/2024", "01:00:00", "X", "Website Payment", "Completed", "USD", "-1.00", "0.00", "A"),
     line("01/01/2024", "01:00:00", "X", "Website Payment", "Completed", "USD", "-2.00", "0.00", "A")],
    [line("01/01/2024", "01:00:00", "X", "Website Payment", "Completed", "USD", "-1.00", "0.00", "A", zone="XXT")],
    [line("01/01/2024", "01:00:00", "X", "Website Payment", "Completed", "USD", "-1.00", "0.00", "")],
):
    try:
        run(*bad)
    except ValueError:
        continue
    raise AssertionError(bad)
try:
    parse([io.StringIO('"Date","Time","Name"\n')], "wallet", "USD")
    raise AssertionError("accepted a changed header")
except ValueError:
    pass
print("paypal activity: holds dropped, conversions folded, overlap deduplicated, unknown lines rejected")
