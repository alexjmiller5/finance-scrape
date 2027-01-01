"""Runtime config for finance-scrape: everything that differs between users.

TOML at $FINANCE_SCRAPE_CONFIG, else $XDG_CONFIG_HOME/finance-scrape/config.toml.
"""

import os
import subprocess
import tomllib
from pathlib import Path

NAME = "finance-scrape"
# field: the one credential field a single-value source (public) reads
SOURCE_KEYS = {"item": str, "port": int, "sms_sender": str, "field": str, "last_name": str}
TOP = {
    # argv that prints one credential field; {item} and {field} are filled in
    "credential_command": list,
    # field name that makes credential_command print the current TOTP code
    "otp_field": str,
    # Chrome profiles for sessions this tool launches itself
    "profiles_dir": str,
    "chrome": str,
    # host whose Messages database also gets the used 2FA text marked read
    "sms_read_fallback_host": str,
    "sources": dict,
}
DEFAULTS = {
    "credential_command": [],
    "otp_field": "otp",
    "profiles_dir": str(Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / NAME / "sessions"),
    "chrome": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "sms_read_fallback_host": "",
    "sources": {},
}


def path() -> Path:
    chosen = os.environ.get("FINANCE_SCRAPE_CONFIG")
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(chosen or f"{base}/{NAME}/config.toml")


def load() -> dict:
    target = path()
    try:
        data = tomllib.loads(target.read_text())
    except FileNotFoundError:
        if os.environ.get("FINANCE_SCRAPE_CONFIG"):
            raise SystemExit(f"{NAME}: no config at {target}")
        return dict(DEFAULTS)
    except (OSError, ValueError) as error:
        raise SystemExit(f"{NAME}: {target}: {error}")
    for key, value in data.items():
        if key not in TOP:
            raise SystemExit(f"{NAME}: {target}: unknown setting {key!r}; known: {', '.join(TOP)}")
        if not isinstance(value, TOP[key]):
            raise SystemExit(f"{NAME}: {target}: {key} must be a {TOP[key].__name__}")
    for source, values in data.get("sources", {}).items():
        for key, value in values.items():
            if key not in SOURCE_KEYS:
                raise SystemExit(f"{NAME}: {target}: unknown setting sources.{source}.{key}; known: {', '.join(SOURCE_KEYS)}")
            if not isinstance(value, SOURCE_KEYS[key]):
                raise SystemExit(f"{NAME}: {target}: sources.{source}.{key} must be a {SOURCE_KEYS[key].__name__}")
    return {**DEFAULTS, **data}


def source(config: dict, name: str, key: str):
    """A required per-source value; a missing one stops the run and names the setting."""
    value = config["sources"].get(name, {}).get(key)
    if value is None:
        raise SystemExit(f"{NAME}: sources.{name}.{key} is not set; add it to {path()}")
    return value


def credential(config: dict, item: str, field: str, timeout_s: int = 120) -> subprocess.CompletedProcess:
    """Run the configured credential command for one field. The value stays in this process."""
    if not config["credential_command"]:
        raise SystemExit(f"{NAME}: credential_command is not set; add it to {path()}")
    argv = [part.replace("{item}", item).replace("{field}", field) for part in config["credential_command"]]
    return subprocess.run(argv, capture_output=True, text=True, check=False, timeout=timeout_s)
