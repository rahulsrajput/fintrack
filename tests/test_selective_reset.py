from datetime import date
from unittest.mock import patch
import pytest
from test_masking import registered
from test_income_import import ready, request
from storage.schema_validator import validate,encode
from storage.recurring import LEDGER
from ai.gemini import AIError

@pytest.fixture
def populated(registered):
    b,s,p,key,t=ready(registered);assert b.commit_income_import(t,request())['ok']
    state=validate(s.read());state['fin-budgets']=[{'id':'budget','month':'2024-01','category':'Bills','limit':1000}]
    state['fin-recurring-v1']=[{'id':'rent','name':'Rent','amount':100,'category':'Bills','via':'UPI','day':1,'start':'2024-01-01','end':'','enabled':True}]
    state['fin-theme']='dark';s.write(encode(state));s.run_recurring(date(2024,1,1));return b,s,p

@pytest.mark.parametrize('selection', ['income','history','expenses','budgets','recurring','settings','credentials'])
def test_individual_reset(populated,selection):
    b,s,p=populated;before=validate(s.read());original=p.read_bytes();r=b.clear_selected_data([selection]);assert r['ok'],r
    after=validate(s.read());assert after['fin-records-v1']['earnings']==({} if selection=='income' else before['fin-records-v1']['earnings'])
    assert after['fin-records-v1']['expenses']==([] if selection=='expenses' else before['fin-records-v1']['expenses'])
    assert after['fin-budgets']==([] if selection=='budgets' else before['fin-budgets'])
    assert after['fin-recurring-v1']==([] if selection=='recurring' else before['fin-recurring-v1'])
    assert bool(s.import_history())==(selection!='history');assert p.read_bytes()==original
    assert after['fin-categories']==before['fin-categories']
    assert after[LEDGER]==before[LEDGER]
    assert b.ai_key_status()['configured']==(selection!='credentials')
    if selection=='settings':assert after['fin-sensitive-values']==[] and 'fin-theme' not in after and 'fin-payslip-folder' not in after
    else:assert after['fin-sensitive-values']==before['fin-sensitive-values'] and after['fin-theme']=='dark'

def test_history_only_conflicts_on_reimport(populated):
    b,s,p=populated;assert b.clear_selected_data(['history'])['ok'];r=b.sync_payslips();assert r['counts']['new']==1
    assert validate(s.read())['fin-records-v1']['earnings']

def test_invalid_selection_no_mutation(populated):
    b,s,p=populated;before=s.read()
    for selection in [[],['income','bogus'],['income','income'],'income',[{}]]:
        assert not b.clear_selected_data(selection)['ok'];assert s.read()==before and s.import_history() and b.ai_key_status()['configured']

def test_credential_failure_blocks_financial_reset(populated):
    b,s,p=populated;before=s.read()
    with patch.object(b._credentials,'clear',side_effect=AIError('Vault unavailable')):
        assert not b.clear_selected_data(['income','credentials'])['ok']
    assert s.read()==before

def test_scope_retry_after_settings_reset(populated):
    b,s,p=populated;state=s.read();state['fin-ai-provider']='openai';s.write(state)
    assert b.set_ai_key('openai-key')['ok'];assert b._credentials.get('gemini')
    with patch.object(s,'_apply',side_effect=OSError('interrupted')):
        assert not b.clear_selected_data(['settings','credentials'],'openai','')['ok']
    assert b.clear_selected_data(['settings','credentials'],'openai','')['ok']
    assert b._credentials.get('gemini') and not b._credentials.get('openai')

def test_select_all_preserves_original_and_recovers(populated):
    b,s,p=populated;raw=p.read_bytes();sel=['income','history','expenses','budgets','recurring','settings','credentials']
    assert b.clear_selected_data(sel)['ok'];state=validate(s.read());assert state['fin-records-v1']=={'earnings':{},'expenses':[]} and state['fin-budgets']==state['fin-recurring-v1']==[]
    assert not s.import_history() and p.read_bytes()==raw and not b.ai_key_status()['configured']
