import json
from unittest.mock import patch
import pytest
from test_masking import registered
from ai import providers
from ai.review import needs_review


def opt_out(store, privacy=False, income=False):
    v=store.read();v['fin-import-automation']=json.dumps({'privacy':privacy,'income':income});store.write(v)


def test_default_blocks_auto(registered):
    b,s,p,raw,key=registered;t=b.prepare_masked_preview(key)['token']
    assert not b.approve_automatic_preview(t,'gemini','')['ok']
    assert not b.extract_income(t)['ok']


def test_auto_approval_requires_matching_destination(registered):
    b,s,p,raw,key=registered;opt_out(s);t=b.prepare_masked_preview(key)['token']
    assert not b.approve_automatic_preview(t,'openai','')['ok']
    assert b.approve_automatic_preview(t,'gemini','')['ok']


def test_reenable_privacy_blocks_transmission(registered):
    b,s,p,raw,key=registered;opt_out(s);t=b.prepare_masked_preview(key)['token']
    assert b.approve_automatic_preview(t,'gemini','')['ok'];opt_out(s,privacy=True)
    with patch.object(providers,'extract') as ai:
        assert not b.extract_income(t)['ok'];ai.assert_not_called()


def test_changed_file_blocks_auto(registered):
    b,s,p,raw,key=registered;opt_out(s);t=b.prepare_masked_preview(key)['token'];p.write_bytes(b'%PDF-new')
    assert not b.approve_automatic_preview(t,'gemini','')['ok']


def test_auto_still_requires_destination_confirmation(registered):
    b,s,p,raw,key=registered;opt_out(s);v=s.read();v['fin-ai-model']=json.dumps('gemini-test');s.write(v);t=b.prepare_masked_preview(key)['token'];assert b.approve_automatic_preview(t,'gemini','')['ok'];assert b.set_ai_key('mock-key')['ok']
    with patch.object(providers,'extract',return_value={'company':'Employer','month':'November','year':'','fields':[{'name':'Net Pay','placeholder':'V002','type':'net'}]}):
        r=b.extract_income(t);assert r['ok'] and r['review_required']
    assert not b.commit_income_import(t,{'confirmed':False})['ok'];assert s.import_history()[0]['status']=='pending'

@pytest.mark.parametrize('fields,expected',[
    ([('earning',40000),('gross',40000),('deduction',1000),('net',39000)],False),
    ([('earning',40000),('net',39000)],True),
    ([('earning',40000),('gross',40000),('deduction',500),('net',39000)],True),
    ([('earning',40000),('gross',40000),('deduction',-1000),('net',39000)],False),
    ([('earning',40000),('gross',40000),('deduction',1000),('net',39000),('other',1)],True),
    ([('earning',-40000),('gross',-40000),('net',-40000)],True),
])
def test_reconciliation(fields,expected):
    assert needs_review({'fields':[{'name':str(i),'type':t,'amount':v} for i,(t,v) in enumerate(fields)]}) is expected

def test_failed_auto_request_does_not_drop_approval_mode(registered):
    from ai.gemini import AIError
    b,s,p,raw,key=registered;opt_out(s);v=s.read();v['fin-ai-model']=json.dumps('gemini-test');s.write(v);t=b.prepare_masked_preview(key)['token'];assert b.approve_automatic_preview(t,'gemini','')['ok'];assert b.set_ai_key('mock-key')['ok']
    with patch.object(providers,'extract',side_effect=AIError('Retry')) as ai:
        assert not b.extract_income(t)['ok'];assert ai.call_count==1
    opt_out(s,privacy=True)
    with patch.object(providers,'extract') as ai:
        assert not b.extract_income(t)['ok'];ai.assert_not_called()
    assert b.approve_masked_preview(t)['ok']
