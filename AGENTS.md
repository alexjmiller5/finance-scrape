# finance-scrape

Finance collection CLI: logins over CDP, soma ingest and reconcile, and per-source export helpers. One dispatcher (`scripts/finance-scrape.py`) runs the scripts in `scripts/`. Each script is a standalone PEP 723 `uv run --script` file. The Nix package runs them with one Python that has their dependencies.

The per-source playbooks (selectors, what to collect, review rules) live in the owner's finance-review agent skill. This repo ships only the generic tool. Keep a `login` flow and its playbook in step.

## The standard

This repo follows the house CLI standard (template `alexjmiller5/cli`, AGENTS.md):
- Everything user-specific is config (`scripts/finance_config.py`): credential command, per-source secret reference, CDP port, SMS sender, profile dir, fallback host. The owner's values live in nix-config. Never commit an item ID, vault ID, hostname, phone number or personal name. This repo is public.
- Unknown or mistyped settings stop the run and name the setting.
- Tests use `scripts/test_config.toml` (fake values) and never touch a live credential service.

## Verbs

`just test` (every `scripts/test_*.py`), `just check` (tests, flake check, package build), `just run <command> ...`.
