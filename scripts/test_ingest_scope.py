#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
# test-requires: soma
import json,os,subprocess,sys,tempfile
from pathlib import Path
script=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).with_name("ingest")
with tempfile.TemporaryDirectory(prefix='ingest-binding-e2e-') as tmp:
 env={**os.environ,'SOMA_DATA_DIR':tmp}
 def life(*args,data=None):
  p=subprocess.run(['soma',*args],env=env,input=None if data is None else json.dumps(data),capture_output=True,text=True)
  assert p.returncode==0,p.stderr
  return json.loads(p.stdout or 'null') if args[0]=='sql' else None
 life('init');life('table','create','accounts','source:text!','name:text!')
 life('insert','accounts',data=[{'id':'account-a','source':'etrade','name':'Synthetic A'},{'id':'account-b','source':'etrade','name':'Synthetic B'}])
 life('table','create','txns_etrade','account_id:ref!','date:date!','amount:number!','name:text!','status:select(Pending|Posted)','posted_date:date','scraped_at:datetime')
 life('property','set','txns_etrade.account_id','--ref-table','accounts','--immutable','1')
 old={'id':'same-source-id','account_id':'account-b','date':'2030-01-01','amount':-25,'name':'Synthetic transfer','status':'Pending'}
 life('insert','txns_etrade',data=[old])
 batch=[{**old,'id':'fresh-a','account_id':'account-a','status':'Posted'},{**old,'account_id':'account-a','status':'Posted'}]
 result=subprocess.run([sys.executable,str(script),'--source','etrade'],env=env,input=json.dumps(batch),capture_output=True,text=True)
 rows=life('sql','SELECT id, account_id, status FROM txns_etrade ORDER BY id')
 assert result.returncode!=0 and rows==[{'id':'same-source-id','account_id':'account-b','status':'Pending'}], {'case':'stored-account-binding-whole-batch','exit':result.returncode,'rows':rows,'stdout':result.stdout,'stderr':result.stderr}
 print('Stored-target account mismatch rejected before any write.')
 scope_batch=[{**old,'id':'new-a','account_id':'account-a','status':'Posted'},{**old,'id':'new-b','status':'Posted'}]
 result=subprocess.run([sys.executable,str(script),'--source','etrade','--account','account-a'],env=env,input=json.dumps(scope_batch),capture_output=True,text=True)
 rows=life('sql','SELECT id, account_id, status FROM txns_etrade ORDER BY id')
 assert result.returncode!=0 and len(rows)==1 and 'selected' in result.stdout, {'case':'frozen-incoming-scope','exit':result.returncode,'rows':rows,'stdout':result.stdout,'stderr':result.stderr}
 print('Outside-selection record rejected before any write.')
 valid={**old,'id':'fresh-good','account_id':'account-a','status':'Posted'}
 result=subprocess.run([sys.executable,str(script),'--source','etrade','--account','account-a'],env=env,input=json.dumps([valid]),capture_output=True,text=True)
 assert result.returncode==0,(result.stdout,result.stderr)
 rerun=subprocess.run([sys.executable,str(script),'--source','etrade','--account','account-a'],env=env,input=json.dumps([valid]),capture_output=True,text=True)
 assert rerun.returncode==0 and json.loads(rerun.stdout)['unchanged']==1
 print('Selected new row and exact replay verified.')
