test:
    for t in scripts/test_*.py; do uv run --quiet --script "$t" || exit 1; done

check: test
    nix flake check
    nix build --no-link

run *args:
    python3 -B scripts/finance-scrape.py {{args}}
