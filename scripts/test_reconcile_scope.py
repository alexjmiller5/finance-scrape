#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""CLI regressions using synthetic SQLite and a disposable Life command seam."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

HELPER = Path(__file__).with_name('reconcile')
with tempfile.TemporaryDirectory(prefix='reconcile-scope-') as folder:
    root = Path(folder)
    db_path = root / 'fixture.sqlite'
    audit = root / 'audit.jsonl'
    with sqlite3.connect(db_path) as db:
        db.executescript('''
          CREATE TABLE accounts(id TEXT,name TEXT,source TEXT,deleted_at TEXT);
          INSERT INTO accounts VALUES ('selected','Selected','fidelity',NULL),('sibling','Sibling','fidelity',NULL),('retired','Retired','fidelity','2030-01-01'),('foreign','Foreign','etrade',NULL);
          CREATE TABLE txns_fidelity(account_id TEXT,amount REAL,qty REAL,ticker TEXT,deleted_at TEXT);
          INSERT INTO txns_fidelity VALUES ('selected',10,2,'FUND',NULL),('sibling',20,3,'FUND',NULL);
        ''')
        db.execute("INSERT INTO accounts VALUES (?,?,?,NULL)", ("quoted'account",'Quoted','fidelity'))
        db.execute("INSERT INTO txns_fidelity VALUES (?,4,NULL,NULL,NULL)", ("quoted'account",))
    command = root / 'soma'
    command.write_text('''#!'''+sys.executable+'''
import json,os,sqlite3,sys
with open(os.environ['RECONCILE_AUDIT'],'a') as log: log.write(json.dumps(sys.argv[1:])+'\\n')
if sys.argv[1]=='sql':
 with sqlite3.connect(os.environ['RECONCILE_DB']) as db:
  db.row_factory=sqlite3.Row
  print(json.dumps([dict(row) for row in db.execute(sys.argv[2])]))
elif sys.argv[1:3]==['insert','scrape_runs']:
 with open(os.environ['RECONCILE_AUDIT'],'a') as log: log.write(json.dumps({'inserted':json.load(sys.stdin)})+'\\n')
 print('[]')
else: raise RuntimeError('Unexpected Life operation')
''')
    command.chmod(0o700)
    env = {**os.environ,'PATH':str(root)+os.pathsep+os.environ['PATH'],'RECONCILE_DB':str(db_path),'RECONCILE_AUDIT':str(audit)}
    def invoke(accounts, stated, units=None, source='fidelity'):
        audit.write_text('')
        args=[sys.executable,str(HELPER),'--source',source,'--stated',json.dumps(stated)]
        for account in accounts: args.extend(['--account',account])
        if units is not None: args.extend(['--stated-units',json.dumps(units)])
        result=subprocess.run(args,env=env,capture_output=True,text=True)
        calls=[json.loads(line) for line in audit.read_text().splitlines()]
        return result,calls
    result,calls=invoke(['selected'],{'selected':10},{'selected':{'FUND':2}})
    assert result.returncode==0,(result.stdout,result.stderr)
    queries=[call[1] for call in calls if isinstance(call,list) and call[0]=='sql']
    for query in queries:
        with sqlite3.connect(db_path) as db:
            rows=db.execute(query).fetchall()
        assert len(rows)==1,('A scoped query included sibling data',query,rows)
    inserted=next(call['inserted'][0] for call in calls if isinstance(call,dict))
    assert json.loads(inserted['stated_balances'])=={'selected':10,'units':{'selected':{'FUND':2}}}
    for selected,stated,units in [(['selected'],{'sibling':20},None),(['selected'],{'selected':10},{'sibling':{'FUND':3}}),(['retired'],{'retired':0},None),(['foreign'],{'foreign':0},None),(['selected',''],{'selected':10},None)]:
        result,calls=invoke(selected,stated,units)
        assert result.returncode!=0
        assert not any(isinstance(call,dict) or isinstance(call,list) and (call[0]=='insert' or 'FROM txns_' in call[1]) for call in calls),calls
    result,calls=invoke(["quoted'account"],{"quoted'account":4})
    assert result.returncode==0,(result.stdout,result.stderr)
    result,calls=invoke([],{'selected':10})
    assert result.returncode==0,'Legacy explicit balance-only use remains supported'
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO accounts VALUES ('wallet','Wallet','coinbase',NULL)")
        db.execute("CREATE TABLE txns_coinbase AS SELECT 'wallet' account_id,0 amount,0.00000001 qty,'BTC' ticker,NULL deleted_at")
    for units, expected in [(None,False), ({},False), ({'BTC':0},False), ({'BTC':1e-8},True)]:
        result,calls=invoke(['wallet'],{'wallet':0},None if units is None else {'wallet':units},'coinbase')
        assert (result.returncode==0)==expected,(result.stdout,result.stderr)
        if units is not None:
            assert any(isinstance(c,dict) and c['inserted'][0]['reconciled']==int(expected) for c in calls)
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO txns_coinbase VALUES ('wallet',0,-0.00000001,'BTC',NULL)")
    result,_=invoke(['wallet'],{'wallet':0},{'wallet':{}},'coinbase')
    assert result.returncode==1, "Require explicit zero even for a sold-out asset"
    result,_=invoke(['wallet'],{'wallet':0},{'wallet':{'BTC':0}},'coinbase')
    assert result.returncode==0
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO accounts VALUES ('broker','Broker','public',NULL)")
        db.execute("CREATE TABLE txns_public AS SELECT 'broker' account_id,10 amount,2 qty,'ABC' ticker,NULL deleted_at")
    for cash,units,ok in [(10,{'ABC':2},True),(10.01,{'ABC':2},False),
                          (10,{'ABC':2.00000001},False),(10,{},False),(10,None,False)]:
        result,_=invoke(['broker'],{'broker':cash},None if units is None else {'broker':units},'public')
        assert (result.returncode==0)==ok,result.stderr
