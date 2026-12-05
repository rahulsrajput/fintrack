from datetime import date
from unittest.mock import patch
from test_masking import registered
from test_income_import import ready, request
from storage.schema_validator import validate, encode
from storage.json_storage import JsonStorage, wrap, unwrap
from storage.recurring import LEDGER


def test_clear_import_and_reimport(registered):
    b,s,p,key,t=ready(registered)
    assert b.commit_income_import(t,request())['ok']
    before=s.read();raw=p.read_bytes()
    r=b.clear_financial_data();assert r['ok'],r
    assert r['history']==[] and s.import_history()==[]
    assert validate(s.read())['fin-records-v1']=={'earnings':{},'expenses':[]}
    assert all(s.read()[k]==v for k,v in before.items() if k not in ('fin-records-v1','fin-budgets'))
    assert b.ai_key_status()['configured'] and p.read_bytes()==raw
    assert not b.commit_income_import(t,request())['ok']
    assert b.sync_payslips()['counts']['new']==1
    b,s,p,key,t=ready(registered)
    assert b.commit_income_import(t,request())['ok']
    assert len(validate(s.read())['fin-records-v1']['earnings']['Employer']['rows'])==1


def test_clear_pending_and_document_metadata(registered):
    b,s,p,raw,key=registered
    with s.lock:
        old=s._files();s._commit({**old,'data/documents.json':wrap([{'test':'metadata'}])},old)
    preview=b.prepare_masked_preview(key);assert preview['ok']
    assert b.clear_financial_data()['ok']
    assert not b.approve_masked_preview(preview['token'])['ok']
    reopened=JsonStorage(s.root)
    assert reopened.import_history()==[] and unwrap(reopened._files()['data/documents.json'])==[]
    assert p.read_bytes()==raw


def test_clear_preserves_recurring_rules_and_tombstones(registered):
    b,s,*_=registered
    state=validate(s.read());rule={'id':'rent','name':'Rent','amount':100,'category':'Bills','via':'UPI','day':1,'start':'2024-01-01','end':'','enabled':True}
    state['fin-recurring-v1']=[rule];state['fin-budgets']=[{'id':'b','category':'Bills','month':'2024-01','limit':1000}]
    s.write(encode(state));s.run_recurring(date(2024,1,1))
    assert b.clear_financial_data()['ok']
    state=validate(s.read());assert state['fin-recurring-v1']==[rule] and state['fin-budgets']==[]
    assert state['fin-records-v1']['expenses']==[] and state[LEDGER]['completed']==['rent:2024-01']
    assert s.run_recurring(date(2024,1,1))[0]==[]
    assert len(s.run_recurring(date(2024,2,1))[0])==1


def test_clear_interrupted_transaction(registered):
    b,s,p,key,t=ready(registered);assert b.commit_income_import(t,request())['ok']
    with patch.object(s,'_apply',side_effect=OSError('interrupted')):
        r=b.clear_financial_data();assert not r['ok'] and r['code']=='DATA_CLEAR'
    assert b.clear_financial_data()['ok']
    assert not s.import_history() and not validate(s.read())['fin-records-v1']['earnings']
