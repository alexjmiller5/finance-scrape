#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Config loading stops on unknown or mistyped settings and needs no file."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import finance_config  # noqa: E402

with tempfile.TemporaryDirectory() as home:
    os.environ.pop("FINANCE_SCRAPE_CONFIG", None)
    os.environ["XDG_CONFIG_HOME"] = home
    assert finance_config.load()["sources"] == {}, "works with no config"
    cases = {
        'nope = 1': "unknown setting 'nope'",
        'chrome = 1': "chrome must be a str",
        '[sources.bofa]\nport = "9400"': "sources.bofa.port must be a int",
        '[sources.bofa]\nbogus = 1': "unknown setting sources.bofa.bogus",
    }
    for text, message in cases.items():
        target = Path(home) / "c.toml"
        target.write_text(text)
        os.environ["FINANCE_SCRAPE_CONFIG"] = str(target)
        try:
            finance_config.load()
        except SystemExit as error:
            assert message in str(error), (text, error)
        else:
            raise AssertionError(f"accepted {text!r}")
    run = subprocess.run([sys.executable, str(HERE / "finance-scrape.py"), "--version"], capture_output=True, text=True)
    assert run.returncode == 0 and run.stdout.startswith("finance-scrape "), run
    run = subprocess.run([sys.executable, str(HERE / "finance-scrape.py"), "nope"], capture_output=True, text=True)
    assert run.returncode == 2 and "unknown command" in run.stderr, run
print("config ok")
