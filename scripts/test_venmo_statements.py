#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Synthetic statement preparation regressions; no live data writes."""
import csv
import importlib.machinery
import io
import unittest
from pathlib import Path

v = importlib.machinery.SourceFileLoader(
    "venmo_statements", str(Path(__file__).with_name("venmo-statements"))).load_module()

HEADER = ["ID", "Datetime", "Type", "Status", "Amount (total)", "Funding Source", "Destination",
          "Beginning Balance", "Ending Balance", "From", "To", "Note", "Amount (tip)", "Amount (fee)"]


def statement(identifier="opaque-pay-id", amount="+ $30.00", kind="Payment"):
    f = io.StringIO()
    writer = csv.writer(f)
    writer.writerow(["Statement export"])
    writer.writerow(HEADER)
    writer.writerow(["", "", "", "", "", "", "", "$0.00", ""])
    writer.writerow([identifier, "2030-01-02T03:00:00", kind, "Complete", amount,
                     "Example Bank *1234", "Venmo balance", "", "", "<person-1>", "<person-2>", "Example"])
    writer.writerow(["", "", "", "", "", "", "", "", "$0.00"])
    return f.getvalue()


class StatementTest(unittest.TestCase):
    def test_opaque_id_and_explicit_balances_survive(self):
        result = v.parse(statement("ABC123XYZ"), "2030-01")
        self.assertEqual(len(result["lines"]), 1)
        row = result["lines"][0]
        self.assertEqual(row["id"], "ABC123XYZ")
        self.assertEqual(row["funding_source"], "Example Bank")
        self.assertEqual(row["raw"]["Funding Source"], "Example Bank")
        self.assertEqual(row["datetime"], "2030-01-02T03:00:00.000Z")
        self.assertIsNone(row["amount_fee"])
        self.assertEqual((result["beginning_balance"], result["ending_balance"]), (0, 0))

    def test_native_payment_id_not_story_id(self):
        lines = v.parse(statement(), "2030-01")["lines"]
        story = dict(id="story-id", paymentId="opaque-pay-id", date="2030-01-02T03:00:00",
                     amount="+ $30.00", type="payment")
        self.assertEqual(v.match(lines, [story])[0]["txn_id"], "story-id")
        self.assertIsNone(v.match(lines, [{**story, "paymentId": "different-native-id"}])[0]["txn_id"])
        for bad in [{**story, "amount": "+ $31.00"}, {**story, "date": "2030-01-03T03:00:00"}]:
            with self.assertRaises(ValueError):
                v.match(lines, [bad])

    def test_unsigned_transfer_is_outflow_and_ambiguity_is_held(self):
        lines = v.parse(statement(amount="- $30.00", kind="Standard Transfer"), "2030-01")["lines"]
        story = dict(id="story-1", date="2030-01-02T03:00:00", amount="$30.00", type="transfer")
        self.assertEqual(v.match(lines, [story])[0]["txn_id"], "story-1")
        self.assertIsNone(v.match(lines, [story, {**story, "id": "story-2"}])[0]["txn_id"])
        self.assertIsNone(v.match(lines, [{**story, "date": "2030-01-03T03:00:00"}])[0]["txn_id"])

    def test_missing_amount_and_duplicate_ids_fail_closed(self):
        for text in [statement(amount=""), statement().replace("opaque-pay-id", "", 1)]:
            with self.assertRaises(ValueError):
                v.parse(text, "2030-01")
        rows = v.parse(statement(), "2030-01")["lines"]
        with self.assertRaises(ValueError):
            v.match(rows + rows, [])


if __name__ == "__main__":
    unittest.main()
