#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
# test-requires: soma
"""Synthetic CLI regression: session UUID drift must never duplicate a bank row."""
import json
import os
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

script = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("ingest")
with tempfile.TemporaryDirectory(prefix="usbank-identity-test-") as tmp:
    env = {**os.environ, "SOMA_DATA_DIR": tmp}

    def soma(*args, data=None):
        r = subprocess.run(["soma", *args], env=env, input=json.dumps(data) if data is not None else None,
                           capture_output=True, text=True, timeout=20)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout) if args[0] == "sql" else None

    soma("init")
    soma("table", "create", "accounts", "source:text!", "name:text!")
    soma("insert", "accounts", data=[{"id": "card-a", "source": "us_bank", "name": "Example A"},
                                     {"id": "card-b", "source": "us_bank", "name": "Example B"}])
    soma("table", "create", "txns_us_bank", "account_id:text!", "date:date!", "amount:number!",
         "name:text!", "status:text", "posted_date:date", "raw:json", "scraped_at:datetime")
    old = dict(id="prior-session-uuid", account_id="card-a", date="2030-01-01", amount=-25,
               name="Example Market", posted_date="2030-01-02", status="Posted",
               raw={"transactionUId": "native-event-1", "transactionUniqueId": "prior-session-uuid"})
    soma("insert", "txns_us_bank", data=[old])

    def ingest(rows):
        return subprocess.run([sys.executable, str(script), "--source", "us_bank", "--account", "card-a"],
                              input=json.dumps(rows), env=env, capture_output=True, text=True, timeout=20)

    fresh_session = {**old, "id": "new-session-uuid", "raw": {**old["raw"], "transactionUniqueId": "new-session-uuid"}}
    r = ingest([fresh_session])
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert json.loads(r.stdout)["unchanged"] == 1, ("session UUID drift duplicated a stored transaction", r.stdout)
    assert len(soma("sql", "SELECT id FROM txns_us_bank")) == 1

    new = {**old, "id": "session-new-event", "raw": {"transactionUId": "native-event-2"}}
    assert ingest([new]).returncode == 0
    r = ingest([{**new, "id": "another-session-new-event"}])
    assert r.returncode == 0 and json.loads(r.stdout)["unchanged"] == 1, (r.stdout, r.stderr)
    assert len(soma("sql", "SELECT id FROM txns_us_bank")) == 2

    for bad in [{**fresh_session, "amount": -26}, {**fresh_session, "posted_date": "2030-01-03"},
                {**fresh_session, "raw": {}}, {**fresh_session, "account_id": "card-b"}]:
        r = ingest([{**new, "id": "unwritten", "raw": {"transactionUId": "unwritten-native"}}, bad])
        assert r.returncode != 0, ("unsafe whole batch accepted", bad, r.stdout)
        assert len(soma("sql", "SELECT id FROM txns_us_bank")) == 2

    r = ingest([fresh_session, {**fresh_session, "id": "duplicate-session-copy"}])
    assert r.returncode != 0, "duplicate native identities within batch accepted"
    soma("insert", "txns_us_bank", data=[{**old, "id": "legacy-duplicate"}])
    assert ingest([fresh_session]).returncode != 0, "ambiguous stored identity accepted"
    soma("sql", "UPDATE txns_us_bank SET deleted_at=updated_at WHERE id='legacy-duplicate'")
    assert ingest([fresh_session]).returncode != 0, "retired duplicate identity silently ignored"

# A missing local history must not make identity depend on a session UUID.
module = runpy.run_path(str(script))
resolve = module["resolve_bank_ids"]
with patch.dict(resolve.__globals__, {"query": lambda _: []}):
    first = resolve([old])[0]["id"]
    assert resolve([fresh_session])[0]["id"] == first
    assert resolve([{**old, "account_id": "card-b"}])[0]["id"] != first
print("U.S. Bank session drift, deterministic replay and fail-closed identity checks passed")
