# finance-scrape

Log into bank, card and points sites from a browser you control, and load what they show into a [soma](https://github.com/alexjmiller5/soma) estate.

- `login` signs into a site over the Chrome DevTools Protocol. It reads the password from a command you choose, types it into the page and prints only a status line, so the agent driving the browser never sees the password. 2FA codes come from your authenticator, from the Messages database (Full Disk Access needed) or from email (through `gog`).
- `ingest` and `reconcile` write scraped records to soma and prove the scrape is complete against the bank's own balances.
- Source-specific helpers prepare exports from Coinbase, Venmo, Public, Settle Up, Fidelity NetBenefits and others.

Run `finance-scrape --help` for every command.

## Install

```nix
# flake inputs
finance-scrape.url = "github:alexjmiller5/finance-scrape";
# home-manager
imports = [ inputs.finance-scrape.homeManagerModules.default ];
programs.finance-scrape = {
  enable = true;
  settings = { /* config.toml below */ };
};
```

Needs `soma` on PATH, and Google Chrome. The tests also need `soma`, `node` and `bun`. `ben-capture` and `bofa-rewards-capture` also need `bun`.

## Config

`~/.config/finance-scrape/config.toml`, or the path in `$FINANCE_SCRAPE_CONFIG`:

```toml
# Prints one credential field. {item} is the source's item, {field} the field name.
credential_command = ["pass", "show", "{item}/{field}"]
otp_field = "otp"                 # field name that prints the current TOTP code
profiles_dir = "~/.local/state/finance-scrape/sessions"
sms_read_fallback_host = ""       # ssh host whose Messages also gets the used code marked read

[sources.bofa]
item = "banks/bofa"             # anything your credential_command understands
port = 9400                       # fixed CDP port for this source's own Chrome profile
sms_sender = "12345"              # the short code its 2FA texts come from

[sources.hyatt]
item = "travel/hyatt"
last_name = "Example"             # Hyatt's sign-in form asks for it

[sources.public]
item = "brokers/public"
field = "api-secret"              # the one field public-history reads
```

`finance-scrape login --list` shows every source and its port. A source with no setting stops with the exact setting it needs.

## Develop

`just test` runs every check with uv. `uv run --script scripts/test_login.py --browser` also runs the login flows against local, provider-shaped pages in a temporary Chrome profile.
