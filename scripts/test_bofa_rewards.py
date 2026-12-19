#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Read-only BofA reward extraction and conservative transaction linkage."""
import hashlib
import importlib.machinery
import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

br = importlib.machinery.SourceFileLoader(
    "bofa_rewards", str(Path(__file__).with_name("bofa-rewards"))).load_module()


def row(amount="$10.00", rewards="26.25 15.00 11.25", state="Pending"):
    return f'''<tr class="trancDetail"><td>Open sub transactions</td>
    <td>01/02/2030</td><td>01/03/2030</td>
    <td><div class="transaction-desc">EXAMPLE MARKET</div> BASE: EXAMPLE MARKET</td>
    <td>BONUS</td><td>{state}</td><td>{amount}</td><td>{rewards}</td></tr>'''


class RewardsTest(unittest.TestCase):
    def test_pending_parts_and_credit_reversal(self):
        rows = br.parse(row() + row("$1.00 CR", "(1.50)"))
        self.assertEqual(rows[0]["state"], "pending")
        self.assertEqual(rows[0]["units_delta"], "26.25")
        self.assertEqual(rows[0]["parts"], ["15", "11.25"])
        self.assertEqual(rows[1]["units_delta"], "-1.5")
        self.assertEqual(rows[1]["purchase_amount"], "1")
        self.assertEqual(rows[1]["kind"], "reversal")

    def test_unknown_is_not_zero(self):
        rows = br.parse(row(rewards=""))
        self.assertIsNone(rows[0]["units_delta"])

    def test_malformed_parts_and_unknown_status_fail_closed(self):
        for text in [row(rewards="26 15 11.25"), row(state="Unavailable"), row(rewards="N/A"),
                     row().removesuffix("</tr>")]:
            with self.assertRaises(ValueError):
                br.parse(text)

    def test_exact_identity_link_is_unique_in_both_directions(self):
        reward = br.parse(row())[0]
        txn = dict(id="txn-1", account_id="card-1", date="2030-01-02",
                   posted_date="2030-01-03", amount=-10, payee="EXAMPLE MARKET")
        self.assertEqual(br.link([reward], [txn], "card-1")[0]["source_id"], "txn-1")
        for txns in [[txn, dict(txn, id="txn-2")], [dict(txn, account_id="card-2")],
                     [dict(txn, date="2030-01-01")]]:
            self.assertIsNone(br.link([reward], txns, "card-1")[0]["source_id"])
        self.assertTrue(all(r["source_id"] is None for r in br.link([reward, reward], [txn], "card-1")))

    def test_empty_table_is_missing_coverage(self):
        self.assertEqual(br.parse("<table></table>"), [])

    def test_zero_is_canonical_and_posted_is_explicit(self):
        self.assertEqual(br.number("(0.00)"), "0")
        self.assertEqual(br.parse(row(state="Earned"))[0]["state"], "posted")

    def test_visible_rows_count_accessible_duplicates_once(self):
        html = """<tr><td class="transaction-history-table__description">EXAMPLE MARKET</td>
          <td>01/02/2030</td><td>01/03/2030</td><td>Earned</td>
          <td><span class="ada-hidden">$10.00</span><span aria-hidden="true">$10.00</span></td>
          <td><span class="ada-hidden">26.25</span><span aria-hidden="true">26.25</span></td>
          <td><button>Expand</button></td></tr>"""
        reward, = br.parse(html)
        self.assertEqual((reward["state"], reward["units_delta"], reward["purchase_amount"]),
                         ("posted", "26.25", "-10"))

    def test_statement_comparison_excludes_pending_and_unlinked(self):
        earned = dict(br.parse(row(state="Earned"))[0], source_id="one")
        pending = dict(br.parse(row())[0], source_id="two")
        unlinked = dict(earned, source_id=None)
        window = dict(id="statement", period_start="2030-01-01",
                      period_end_exclusive="2030-02-01", units_delta="30")
        comparison, = br.compare_statements([earned, pending, unlinked], [window])
        self.assertEqual(comparison["linked_posted_units"], "26.25")
        self.assertEqual(comparison["unexplained_units"], "3.75")
        self.assertEqual(comparison["held_rows"], 2)
        self.assertFalse(comparison["reconciled"])
        comparison, = br.compare_statements([earned], [dict(window, units_delta="26.25")])
        self.assertTrue(comparison["reconciled"])
        self.assertEqual(br.compare_statements([], [dict(window, units_delta="0")])[0]["linked_posted_units"], None)


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
          CREATE TABLE accounts (id, source, deleted_at);
          CREATE TABLE reward_programs (id, account_id, deleted_at);
          CREATE TABLE reward_components (id, program_id, unit, role, deleted_at);
          CREATE TABLE txns_bofa (id, account_id, date, posted_date, amount, payee, name, status, deleted_at);
          CREATE TABLE reward_events (id PRIMARY KEY, component_id, event_key, kind, state, event_date,
            posted_date, units_delta TEXT, observed_at, period_start, period_end_exclusive, details,
            supersedes_id, deleted_at, UNIQUE(component_id,event_key));
          CREATE TABLE provenance (id PRIMARY KEY, to_kind, to_ref, rel, asserted_by, field, detail,
            from_kind, from_ref, deleted_at);
          INSERT INTO accounts VALUES ('card','bofa',NULL);
          INSERT INTO reward_programs VALUES ('program','card',NULL);
          INSERT INTO reward_components VALUES ('component','program','points','redeemable',NULL);
          INSERT INTO reward_events (id,component_id,event_key,kind,state,units_delta,
            period_start,period_end_exclusive) VALUES
            ('statement','component','period','earn','posted','24.75','2030-01-01','2030-02-01'),
            ('old','component','legacy','earn','pending','52.5',NULL,NULL);
          INSERT INTO provenance (id,to_kind,to_ref,rel,from_kind,from_ref)
            VALUES ('old-link','reward_events','old','evidence_of','txn','bofa:legacy');
        """)
        for key, amount in [("unique", -10), ("duplicate-a", -20), ("duplicate-b", -20),
                            ("legacy", -30), ("credit", 1), ("pending", -40), ("missing", -50)]:
            self.db.execute("INSERT INTO txns_bofa VALUES (?, 'card','2030-01-02','2030-01-03',"
                            "?,'EXAMPLE MARKET',NULL,'Posted',NULL)", (key, amount))
        self.raw = (row(state="Earned") + row("$20", state="Earned") + row("$30", "52.50", "Earned")
                    + row("$1 CR", "(1.50)", "Earned") + row("$40", "60")
                    + row("$50", "")).encode()
        self.key = "raw/finance/synthetic/bofa/" + hashlib.sha256(self.raw).hexdigest()[:16] + "-table.html"
        self.writes = []
        self.fail_link = False

    def soma(self, verb, arg, payload=None):
        if verb == "files":
            return [{"key": self.key, "uploaded": "2030-01-04T00:00:00Z", "size": len(self.raw)}]
        if verb == "sql":
            return [dict(r) for r in self.db.execute(arg)]
        self.writes.append(arg)
        if self.fail_link and arg == "provenance" and payload[0]["from_kind"] == "txn":
            raise ValueError("fixture interruption")
        for record in payload:
            if arg == "reward_events":
                edge = self.db.execute("SELECT 1 FROM provenance WHERE to_ref=? AND from_kind='takeout'",
                                       (record["id"],)).fetchone()
                self.assertIsNotNone(edge)
            values = [json.dumps(v) if isinstance(v, dict) else v for v in record.values()]
            placeholders = ",".join("?" for _ in values)
            self.db.execute(f"INSERT INTO {arg} ({','.join(record)}) VALUES ({placeholders})", values)

    def run_capture(self, apply=False):
        with patch.object(br, "soma", self.soma):
            return br.import_capture(self.raw, br.parse(self.raw.decode()), "card", "points",
                                     self.key, "agent:fixture", apply)

    def test_preview_apply_and_safe_retry(self):
        first = self.run_capture()
        self.assertEqual((first["new"], first["held"], first["conflicts"]), (3, 2, 1))
        self.assertEqual(self.writes, [])
        self.fail_link = True
        with self.assertRaisesRegex(ValueError, "fixture interruption"):
            self.run_capture(apply=True)
        self.assertEqual(self.writes, ["provenance", "reward_events", "provenance"])
        self.fail_link = False
        self.writes.clear()
        second = self.run_capture(apply=True)
        self.assertEqual((second["new"], second["existing"], second["conflicts"]), (0, 4, 1))
        self.assertEqual(self.writes, ["provenance"])
        captured = self.db.execute("SELECT state,kind,units_delta,period_start FROM reward_events "
                                   "WHERE event_key LIKE 'fingerprint:%' ORDER BY units_delta").fetchall()
        self.assertEqual([tuple(r) for r in captured], [
            ("posted", "reversal", "-1.5", None), ("posted", "earn", "26.25", None),
            ("pending", "earn", "60", None)])
        self.assertEqual(self.db.execute("SELECT state FROM reward_events WHERE id='old'").fetchone()[0],
                         "pending")
        self.assertEqual(self.db.execute("SELECT count(*) FROM provenance").fetchone()[0], 7)
        self.writes.clear()
        self.run_capture(apply=True)
        self.assertEqual(self.writes, [])

    def test_retained_key_and_native_unit_checked_before_write(self):
        with patch.object(br, "soma", self.soma):
            for unit, key in [("USD", self.key), ("points", self.key + "/invalid")]:
                with self.assertRaises(ValueError):
                    br.import_capture(self.raw, br.parse(self.raw.decode()), "card", unit,
                                      key, "agent:fixture", True)
        self.assertEqual(self.writes, [])


if __name__ == "__main__":
    unittest.main()
