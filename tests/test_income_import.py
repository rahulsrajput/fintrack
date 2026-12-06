import json
from unittest.mock import patch
import pytest
from test_masking import registered
from ai import providers


def ready(registered):
    b,s,p,raw,key=registered
    v=s.read();v['fin-ai-model']=json.dumps('gemini-test');s.write(v);assert b.set_ai_key('test-key')['ok']
    token=b.prepare_masked_preview(key)['token']; assert b.approve_masked_preview(token)['ok']
    with patch.object(providers,'extract',return_value={'company':'Employer','month':'November','year':'','fields':[{'name':'Basic Salary','placeholder':'V001','type':'earning'},{'name':'Net Pay','placeholder':'V002','type':'net'},{'name':'Count','placeholder':'V003','type':'nonfinancial'}]}):
        assert b.extract_income(token)['ok']
    return b,s,p,key,token

def request(**kw):
    return dict(source='Employer',period='2026-11',fields=[{'name':'Basic','type':'earning','amount':40000},{'name':'Net Pay','type':'net','amount':39000}],confirmed=True,expected_record_id=None,**{}) | kw

def test_commit(registered):
    b,s,p,key,t=ready(registered);r=b.commit_income_import(t,request());assert r['ok'],r
    row=json.loads(s.read()['fin-records-v1'])['earnings']['Employer']['rows'][0];assert row['net']==39000
    assert s.import_history()[0]['status']=='imported';assert b.commit_income_import(t,request())['already_imported']

@pytest.mark.parametrize('changes',[{'confirmed':False},{'period':'bad'},{'fields':[]},{'source':'__proto__'},{'fields':[{'name':'Net','type':'net','amount':float('inf')}]},{'fields':[{'name':'Net','type':'net','amount':1},{'name':'net','type':'earning','amount':2}]}])
def test_invalid(registered,changes):
    b,s,p,key,t=ready(registered);assert not b.commit_income_import(t,request(**changes))['ok'];assert s.import_history()[0]['status']=='pending'

def test_no_extraction(registered):
    b,s,p,raw,key=registered;t=b.prepare_masked_preview(key)['token'];assert not b.commit_income_import(t,request())['ok']

def test_changed(registered):
    b,s,p,key,t=ready(registered);p.write_bytes(b'%PDF-changed');assert not b.commit_income_import(t,request())['ok']

def test_conflict(registered):
    b,s,p,key,t=ready(registered);v=s.read();records=json.loads(v['fin-records-v1']);records['earnings']['Employer']={'id':'s','color':'blue','netKey':'net','columns':[],'labels':{},'rows':[{'period':'2026-11','_record_id':'r','net':12}]};v['fin-records-v1']=json.dumps(records);s.write(v)
    r=b.commit_income_import(t,request());assert r['conflict'] and r['record_id']=='r';assert s.import_history()[0]['status']=='pending'
    r=b.commit_income_import(t,request(expected_record_id=r['revision']));assert r['ok'] and not r['conflict'];assert json.loads(s.read()['fin-records-v1'])['earnings']['Employer']['rows'][0]['net']==39000

def test_recovery(registered):
    b,s,p,key,t=ready(registered)
    with patch.object(s,'_apply',side_effect=OSError('failure')):assert not b.commit_income_import(t,request())['ok']
    r=b.commit_income_import(t,request());assert r['ok'] and r['already_imported'];assert len(json.loads(s.read()['fin-records-v1'])['earnings']['Employer']['rows'])==1

def test_conflict_revision_changes(registered):
    b,s,p,key,t=ready(registered)
    v=s.read();records=json.loads(v['fin-records-v1']);records['earnings']['Employer']={'id':'s','color':'blue','netKey':'net','columns':[],'labels':{},'rows':[{'period':'2026-11','_record_id':'r','net':12}]};v['fin-records-v1']=json.dumps(records);s.write(v)
    first=b.commit_income_import(t,request());assert first['conflict']
    records['earnings']['Employer']['rows'][0]['net']=20;v['fin-records-v1']=json.dumps(records);s.write(v)
    second=b.commit_income_import(t,request(expected_record_id=first['revision']));assert second['conflict'] and second['revision']!=first['revision']
    assert s.import_history()[0]['status']=='pending'

def test_existing_columns_reused(registered):
    b,s,p,key,t=ready(registered)
    v=s.read();records=json.loads(v['fin-records-v1']);records['earnings']['Employer']={'id':'s','color':'blue','netKey':'net','columns':['basic_salary','hra'],'labels':{'basic_salary':'Basic'},'rows':[{'period':'2026-10','_record_id':'r','net':12,'basic_salary':15,'hra':3}]};v['fin-records-v1']=json.dumps(records);s.write(v)
    assert b.commit_income_import(t,request())['ok'];src=json.loads(s.read()['fin-records-v1'])['earnings']['Employer'];assert src['columns']==['basic_salary','hra'];assert src['rows'][1]['basic_salary']==40000 and 'hra' not in src['rows'][1];assert src['rows'][0]['hra']==3
