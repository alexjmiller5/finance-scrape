#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Run: uv run --script test_reconcile.py. Cash and units are independent gates."""
import contextlib
import importlib.machinery
import io
from pathlib import Path
from unittest.mock import patch

mod = importlib.machinery.SourceFileLoader("reconcile", str(Path(__file__).with_name("reconcile"))).load_module()


def check(cash, units, stored=True):
    def query(sql):
        if "FROM accounts" in sql:
            return [{"id": "closed", "name": "Closed IRA"}, {"id": "active", "name": "Active plan"}]
        if "SUM(qty)" in sql:
            return [{"account_id": "closed", "ticker": "FUND", "units": 0}] if stored else []
        return ([{"account_id": "closed", "balance": 0}] if stored else []) + [{"account_id": "active", "balance": 100}]
    args = ["reconcile", "--source", "fidelity", "--stated", cash,
            "--stated-units", units, "--dry-run"]
    with patch.object(mod, "query", query), patch("sys.argv", args), contextlib.redirect_stdout(io.StringIO()):
        try:
            mod.main()
            return 0
        except SystemExit as e:
            return e.code


assert check('{"closed": 1}', '{"closed": {"FUND": 0}}') == 1, "matching units must not hide cash drift"
assert check('{"closed": 0}', '{"closed": {"FUND": 0}}') == 0, "a scoped backfill must not claim/check the untouched plan"
assert check('{"closed": 0}', '{"closed": {"FUND": 0}}', stored=False) == 1, "no history is not a verified zero balance"
assert check('{"closed": 0}', '{"closed": {"FUND": 1}}') == 1, "cash match must not hide units drift"
assert check('{}', '{}') != 0, "an empty scope cannot verify any accounts"
assert check('{"closed": NaN}', '{}') != 0, "non-finite balances cannot pass"
assert check('{"closed": true}', '{}') != 0, "booleans are not balances"
assert check('{}', '{"closed": {"FUND": Infinity}}') != 0, "positions must be finite"
print("reconcile: cash, units, account scope, and missing history checked")
