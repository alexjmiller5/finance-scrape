"""finance-scrape: log into banks, card and points sites, and load what they show into soma."""

import os
import shutil
import sys
from pathlib import Path

NAME = "finance-scrape"
VERSION = "0.1.0"
HERE = Path(__file__).resolve().parent
COMMANDS = {
    "login": "log into a source over CDP and leave the session open",
    "ingest": "validate and write scraped records to soma",
    "reconcile": "prove a scrape is complete against stated balances",
    "settleup": "turn a Settle Up export into shares and settlements",
    "coinbase": "turn Coinbase CSV exports into ingest records",
    "paypal-activity": "turn PayPal activity exports into ingest records",
    "venmo-statements": "prepare Venmo statement CSVs for ingest",
    "public-history": "read Public activity and portfolio through its API",
    "plan-navs": "load workplace plan fund prices from retained captures",
    "statement-earnings": "record a card statement's printed rewards earnings",
    "bofa-rewards-capture": "read Bank of America purchase rewards from a signed-in tab",
    "bofa-rewards": "import Bank of America purchase rewards from a capture",
    "benefit-ingest": "import benefit activity from a retained capture",
    "cash-deposits": "check ATM deposits against their cash legs",
    "ben-capture": "read benefit activity from a signed-in tab",
}

HELP = f"""usage: {NAME} <command> [options]   ({NAME} <command> --help for its options)

commands:
""" + "\n".join(f"  {name:<20}{text}" for name, text in COMMANDS.items()) + f"""

examples:
  CDP_TARGET=<tab> {NAME} login bofa --port 9222
  {NAME} ingest --source bofa --account <id> --dry-run < records.json

config: ~/.config/{NAME}/config.toml, or $FINANCE_SCRAPE_CONFIG
exit codes: 0 done, 1 failed or not fully done, 2 wrong usage"""


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(HELP)
        return 0
    if argv[0] == "--version":
        print(f"{NAME} {VERSION}")
        return 0
    command = argv[0]
    if command not in COMMANDS:
        print(f"{NAME}: unknown command {command!r}; see `{NAME} --help`", file=sys.stderr)
        return 2
    if command in ("ben-capture", "bofa-rewards-capture"):
        bun = shutil.which("bun")
        if not bun:
            print(f"{NAME}: {command} needs bun on PATH", file=sys.stderr)
            return 1
        os.execv(bun, [bun, str(HERE / f"{command}.mjs"), *argv[1:]])
    os.execv(sys.executable, [sys.executable, str(HERE / command), *argv[1:]])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
