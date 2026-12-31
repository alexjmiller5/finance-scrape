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

import test_support
from unittest.mock import patch

br = test_support.load("bofa_rewards", "bofa-rewards")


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
        self.assertEqual(rows[0]["parts"], [{"kind": "base", "units": "15"}, {"kind": "bonus", "units": "11.25"}])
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

    def test_statement_text_decides_when_the_bank_payee_is_rewritten_or_shared(self):
        reward = dict(br.parse(row())[0], merchant="ACME*2 RIDES-SPRINGFIELD,ST")
        txn = dict(id="txn-1", account_id="card-1", date="2030-01-02", posted_date="2030-01-03",
                   amount=-10, payee="Bike Company", name="ACME*2 RIDES SPRINGFIELD ST")
        self.assertEqual(br.link([reward], [txn], "card-1")[0]["source_id"], "txn-1")
        # A shared city is a weak match: the closest statement text wins, a tie stays unlinked.
        other = dict(txn, id="txn-2", payee="Tea Shop", name="TEA SHOP SPRINGFIELD ST")
        tea = dict(reward, merchant="TEA SHOP-SPRINGFIELD,ST")
        self.assertEqual([r["source_id"] for r in br.link([tea, reward], [txn, other], "card-1")],
                         ["txn-2", "txn-1"])
        vague = dict(reward, merchant="SPRINGFIELD")
        self.assertIsNone(br.link([vague], [txn, other], "card-1")[0]["source_id"])

    def test_identical_twins_link_only_when_every_pairing_is_equal(self):
        reward = br.parse(row())[0]
        txn = dict(id="txn-1", account_id="card-1", date="2030-01-02",
                   posted_date="2030-01-03", amount=-10, payee="EXAMPLE MARKET")
        pair = [txn, dict(txn, id="txn-2")]
        self.assertEqual({r["source_id"] for r in br.link([reward, dict(reward)], pair, "card-1")},
                         {"txn-1", "txn-2"})
        other = dict(reward, units_delta="9")
        for rewards in ([reward, other], [reward, reward, other], [reward] * 3):
            self.assertTrue(all(r["source_id"] is None for r in br.link(rewards, pair, "card-1")))

    def test_activity_json(self):
        def item(**over):
            return {"transactionType": "Earned", "date": "01/02/2030", "postedDate": "01/03/2030",
                    "description": "EXAMPLE MARKET-TOWN,ST", "trsnAmt": "$10.00", "amount": "$0.27",
                    "rewardSplit": [{"type": "base", "amount": "$0.15", "description": "REWARDS BASE: X"},
                                    {"type": "bonus", "amount": "$0.12", "description": "RELATIONSHIP BONUS: Y"}],
                    **over}

        def parse(*items):
            return br.parse(json.dumps({"captures": [{"period": "p", "body": {"redeemActivity": items}},
                                                     {"period": "q", "body": {"errorInfo": []}}]}))
        earned, refund, unknown = parse(
            item(), item(trsnAmt="$(4.00)", amount="$(0.06)", rewardSplit=[]), item(amount="", rewardSplit=[]),
            item(transactionType="Redeemed", trsnAmt=""))
        self.assertEqual((earned["purchase_amount"], earned["units_delta"], earned["state"]), ("-10", "0.27", "posted"))
        self.assertEqual([p["units"] for p in earned["parts"]], ["0.15", "0.12"])
        self.assertEqual((refund["purchase_amount"], refund["units_delta"], refund["kind"]), ("4", "-0.06", "reversal"))
        self.assertIsNone(unknown["units_delta"])
        award, = parse(item(trsnAmt="", rewardSplit=[]))
        self.assertEqual(br.link([award], [], "card-1")[0]["source_id"], None)
        for bad in (item(amount="$0.30"), item(transactionType="Odd")):
            with self.assertRaises(ValueError):
                parse(bad)
        with self.assertRaises(ValueError):
            br.parse('{"captures": [{"period": "p", "body": {}}]}')

    def test_redemption_row_without_action_cell_is_skipped(self):
        cells = ["Cash Rewards", "01/02/2030", "01/02/2030", "Redeemed", "", "$(9.00)"]
        self.assertEqual(br.parse('<tr><td class="transaction-history-table__description">'
                                  + "</td><td>".join(cells) + "</td></tr>"), [])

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
            supersedes_id, deleted_at);
          CREATE TABLE reward_estimates (source, source_id, component_id, part, superseded_by_id, deleted_at);
          CREATE UNIQUE INDEX one_root ON reward_events (component_id, event_key) WHERE supersedes_id IS NULL;
          CREATE TABLE provenance (id PRIMARY KEY, to_kind, to_ref, rel, asserted_by, field, detail,
            from_kind, from_ref, deleted_at);
          INSERT INTO accounts VALUES ('card','bofa',NULL);
          INSERT INTO reward_programs VALUES ('program','card',NULL);
          INSERT INTO reward_components VALUES ('component','program','points','redeemable',NULL);
          INSERT INTO reward_events (id,component_id,event_key,kind,state,units_delta,
            period_start,period_end_exclusive) VALUES
            ('statement','component','period','earn','posted','24.75','2030-01-01','2030-02-01'),
            ('old','component','legacy','earn','posted','51',NULL,NULL);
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
        self.assertEqual(self.db.execute("SELECT units_delta FROM reward_events WHERE id='old'").fetchone()[0],
                         "51")
        self.assertEqual(self.db.execute("SELECT count(*) FROM provenance").fetchone()[0], 7)
        self.writes.clear()
        self.run_capture(apply=True)
        self.assertEqual(self.writes, [])

    def test_linked_reward_supersedes_only_its_own_total_estimate(self):
        self.db.executemany("INSERT INTO reward_estimates VALUES ('bofa',?,?,?,NULL,NULL)",
                            [("unique", "component", "total"), ("unique", "component", "bonus"),
                             ("unique", "other", "total"), ("missing", "component", "total")])
        query = "SELECT source_id,component_id,part FROM reward_estimates WHERE superseded_by_id IS NOT NULL"
        self.run_capture()
        self.assertEqual(self.db.execute(query).fetchall(), [])
        self.run_capture(apply=True)
        self.assertEqual([tuple(r) for r in self.db.execute(query)], [("unique", "component", "total")])

    def test_pending_reward_advances_once_when_the_issuer_posts_it(self):
        self.db.execute("INSERT INTO reward_events (id,component_id,event_key,kind,state,units_delta) "
                        "VALUES ('wait','component','waiting','earn','pending','26.25')")
        self.db.execute("INSERT INTO provenance (id,to_kind,to_ref,rel,from_kind,from_ref) "
                        "VALUES ('wait-link','reward_events','wait','evidence_of','txn','bofa:unique')")
        first = self.run_capture(apply=True)
        self.assertEqual((first["new"], first["advanced"], first["conflicts"]), (3, 1, 1))
        head = self.db.execute("SELECT * FROM reward_events WHERE supersedes_id='wait'").fetchone()
        self.assertEqual((head["event_key"], head["state"], head["units_delta"]), ("waiting", "posted", "26.25"))
        again = self.run_capture(apply=True)
        self.assertEqual((again["new"], again["advanced"], again["conflicts"]), (0, 0, 1))

    def test_retained_key_and_native_unit_checked_before_write(self):
        with patch.object(br, "soma", self.soma):
            for unit, key in [("USD", self.key), ("points", self.key + "/invalid")]:
                with self.assertRaises(ValueError):
                    br.import_capture(self.raw, br.parse(self.raw.decode()), "card", unit,
                                      key, "agent:fixture", True)
        self.assertEqual(self.writes, [])


if __name__ == "__main__":
    unittest.main()
