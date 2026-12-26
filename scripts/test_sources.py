#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Check the supported source choices without browser, credentials or data access."""
import contextlib
import io
import re
import sys
from pathlib import Path
from unittest.mock import patch


DATA_SOURCES = {
    "amazon", "apple_cash", "uber", "giftogram", "paypal", "bofa", "bofa_investments", "wells_fargo",
    "us_bank", "everbank", "venmo", "public", "coinbase", "etrade", "fidelity", "bilt", "td", "cash",
}
LOGIN_SOURCES = {
    "amazon", "uber", "uber_wallet", "paypal", "bofa", "wells_fargo", "us_bank", "everbank",
    "venmo", "coinbase", "etrade", "fidelity", "bilt", "jetblue", "american", "delta", "united",
    "singapore", "tap", "amtrak", "hyatt", "hilton", "marriott", "chipotle", "qatar", "amc",
}


for name, expected in [("login", LOGIN_SOURCES), ("ingest", DATA_SOURCES), ("reconcile", DATA_SOURCES)]:
    script = Path(__file__).with_name(name)
    module = {"__name__": "source_choice_test", "__file__": str(script)}
    exec(script.read_text().replace("import websockets\n", ""), module)
    output = io.StringIO()
    with patch.object(sys, "argv", [name, "--help"]), contextlib.redirect_stdout(output):
        try:
            module["main"]()
        except SystemExit as error:
            assert error.code == 0
    choices = set(re.search(r"\{([^}]+)\}", output.getvalue()).group(1).replace("\n", "").split(","))
    assert choices == expected, (name, "extra", choices - expected, "missing", expected - choices)
    args = [name, "unsupported-source"] if name == "login" else [name, "--source", "unsupported-source"]
    with patch.object(sys, "argv", args), contextlib.redirect_stderr(io.StringIO()):
        try:
            module["main"]()
            raise AssertionError(f"{name} accepted an unsupported source")
        except SystemExit as error:
            assert error.code == 2

print("source choices: 26 login sources, 18 data sources; unsupported sources rejected")
