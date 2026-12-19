#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
# test-requires: soma
"""Run with uv run --script test_benefit_spending.py; validates installed view with synthetic SQLite data."""
import json
import os
import sqlite3
import subprocess
from pathlib import Path
sql=json.loads(subprocess.check_output(['soma','sql',"SELECT sql FROM sqlite_master WHERE type='view' AND name='spending'"]))[0]['sql']
db=sqlite3.connect(':memory:')
columns={
 'txns':'source,source_id,account_id,date,amount,category,name,payee,memo,note,"group",internal,excluded,synthetic',
 'shares':'source,source_id,id,deleted_at,date,amount,category,note,"group",counterparty',
 'redemption_valuations':'id,event_id,deleted_at,category,currency,reward_value,units_consumed,supersedes_id',
 'reward_events':'id,deleted_at,kind,state,event_date,posted_date,component_id,supersedes_id',
 'reward_components':'id,unit,program_id','reward_programs':'id,label','categories':'id,name,kind,deleted_at',
 'overlay':'source,source_id,deleted_at,category,internal,excluded,note',
 'benefit_plans':'id,deleted_at,currency,name,income_category_id',
 'benefit_transactions':'id,plan_id,date,amount,kind,status,currency,deleted_at,name'
}
for table in ('txns','shares','overlay'):
 columns[table]+= ',merchant_id,platform_id,fulfillment'
for table,cols in columns.items():db.execute('CREATE TABLE '+table+' ('+cols+')')
db.execute("INSERT INTO categories VALUES ('g','Groceries','spending',NULL),('i','Employer benefit','income',NULL)")
db.execute("INSERT INTO benefit_plans VALUES ('plan',NULL,'USD','Example benefit','i')")
for ident,amount,kind,status in [('p',-25,'card_purchase','settled'),('r',5,'card_refund','settled'),('a',200,'allowance','settled'),('b',-50,'reimbursement','settled'),('d',-10,'card_purchase','declined')]:
 db.execute('INSERT INTO benefit_transactions VALUES (?,?,?,?,?,?,?,?,?)',(ident,'plan','2026-01-01',amount,kind,status,'USD',None,'Example activity'))
for ident in ['p','r']:db.execute('INSERT INTO overlay VALUES (?,?,?,?,?,?,?,?,?,?)',('benefits',ident,None,'Groceries',0,0,None,'seller','platform','pickup'))
def verify(view):
 db.execute(view)
 rows=db.execute("SELECT amount,category_kind,account_id FROM spending WHERE source='benefits'").fetchall()
 assert sorted(rows)==sorted([(-25,'spending',None),(25,'income',None),(5,'spending',None),(-5,'income',None)]),rows
 assert db.execute("SELECT merchant_id,platform_id,fulfillment FROM spending WHERE kind='benefit'").fetchall()==[('seller','platform','pickup')]*2
 assert db.execute("SELECT merchant_id,platform_id,fulfillment FROM spending WHERE kind='benefit_income'").fetchall()==[(None,None,None)]*2
 for flag in ['internal','excluded']:
  db.execute('UPDATE overlay SET '+flag+'=1')
  assert db.execute("SELECT count(*) FROM spending WHERE source='benefits'").fetchone()[0]==0
  db.execute('UPDATE overlay SET '+flag+'=0')
 db.execute('DROP VIEW spending')
# The live soma view, when its SQL is at hand (SOMA_TXNS_VIEW_SQL), must agree with this script.
if os.environ.get('SOMA_TXNS_VIEW_SQL'):
 canonical = Path(os.environ['SOMA_TXNS_VIEW_SQL']).read_text()
 verify('CREATE VIEW spending AS' + canonical.split('CREATE VIEW spending AS', 1)[1])
verify(sql)
try:verify(sql.replace("b.status='settled'","1=1"))
except AssertionError:db.execute('DROP VIEW spending')
else:raise AssertionError('Declined-state mutation survived')
try:verify(sql.replace("p.name AS funded_by, NULL AS merchant_id","p.name AS funded_by, o.merchant_id AS merchant_id"))
except AssertionError:db.execute('DROP VIEW spending')
else:raise AssertionError('Merchant on income mutation survived')
print('Canonical and installed spending projections and declined-state and merchant mutation checks passed')
