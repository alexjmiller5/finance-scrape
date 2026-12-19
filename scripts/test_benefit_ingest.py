#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Run with uv run --script test_benefit_ingest.py; synthetic provider records only."""
import runpy
from pathlib import Path
build=runpy.run_path(str(Path(__file__).with_name('benefit-ingest')))['build']
def event(ident,kind,amount,status='Complete'):
 return {'transaction_object_id':ident,'transaction_object_type':'ExampleEvent','transaction_type':kind,
         'transaction_status':{'status':status},'date':'2026-01-01','amount':amount,'currency':'USD',
         'description':'Example merchant','receipt_url':'https://example.test/receipt?token=private',
         'cardLast4':'1122'}
raw=[event('p','APPROVED','-25.00'),event('a','ALLOWANCE','200.00'),event('r','REIMBURSEMENT','-50.00'),
     event('d','AUTHORISATION_DECLINE','-10.00','Declined')]
rows=build('plan-test',raw,'raw/test/capture.json')
assert len(rows)==3 and rows[0]['kind']=='card_purchase' and rows[0]['amount']==-25
assert rows[0]['raw']['cardLast4'] is None and rows[0]['raw']['receipt_url'] is None
assert [r['id'] for r in rows]==[r['id'] for r in build('plan-test',raw,'raw/test/recapture.json')]
for invalid in ([raw[0],raw[0]],[event('zero','APPROVED','0')],[event('sign','APPROVED','25')],[event(None,'APPROVED','-25')]):
 try:build('plan-test',invalid,'raw/test/capture.json')
 except ValueError:pass
 else:raise AssertionError('Invalid economic facts accepted')
print('Benefit source identity, terminal state, sign and privacy checks passed')

import contextlib,io,sys
from unittest.mock import patch
module=runpy.run_path(str(Path(__file__).with_name('benefit-ingest')))
existing=[{**r,'deleted_at':None} for r in rows]
def replay_life(*args,stdin=None):
 if args[0]=='insert':raise AssertionError('Identical replay must not write existing facts or evidence')
 if 'FROM benefit_transactions' in args[1]:return json.dumps(existing)
 if 'FROM provenance' in args[1]:
  import hashlib
  return json.dumps([{'id':'benefit-import:'+hashlib.sha256((r['source_record_ref']+r['id']).encode()).hexdigest()} for r in rows])
 raise AssertionError(args)
import json
with patch.dict(module['main'].__globals__,{'life':replay_life}),patch.object(sys,'argv',['benefit-ingest','--plan','plan-test','--capture-key','raw/test/capture.json','--agent','agent:test']),patch.object(sys,'stdin',io.StringIO(json.dumps(raw))),contextlib.redirect_stdout(io.StringIO()):module['main']()
print('Identical benefit replay leaves both facts and evidence untouched')

assert build('plan-test',[{**raw[0],'timestamp':'2026-01-01T12:00:00.123456-05:00'}],'raw/test/capture.json')[0]['created_at']=='2026-01-01T17:00:00.123Z'
