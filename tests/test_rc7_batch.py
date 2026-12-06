import json
import pytest
from ai import providers, gemini
from main import Bridge
from storage import JsonStorage
from unittest.mock import patch


def test_batch_ids_and_missing():
    assert providers.split_batch({'documents':[{'document_id':'DOC_002','fields':[]}]},['DOC_001','DOC_002'])=={'DOC_002':{'fields':[]}}
    assert providers.split_batch({'documents':[{'document_id':'DOC_001'},{'document_id':'DOC_001'}]},['DOC_001'])=={}
    with pytest.raises(gemini.AIError):providers.split_batch({'documents':[{'document_id':'wrong'}]},['DOC_001'])


def test_one_gemini_request_and_isolated_placeholders():
    rows=[{'document_id':d,'company':'Employer','month':'November','year':'','fields':[{'name':'Net Pay','type':'net','placeholder':'V001'}]} for d in ('DOC_001','DOC_002')]
    response={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':json.dumps({'documents':rows})}]}}]}
    with patch.object(gemini,'request',return_value=response) as call:
        r=providers.extract_batch('gemini','key','gemini-test',[('DOC_001',['aaa']),('DOC_002',['bbb'])]);assert call.call_count==1
        assert gemini.restore(r['DOC_001'],{'V001':'100'},coverage=True)['fields'][0]['amount']==100
        assert gemini.restore(r['DOC_002'],{'V001':'200'},coverage=True)['fields'][0]['amount']==200


def test_auto_save_custom_and_confirmation(tmp_path):
    s=JsonStorage(tmp_path);b=Bridge(s);v=s.read();v['fin-import-automation']=json.dumps({'income':False,'selection':'custom','batch_size':3,'companies':{'employer':['earning:basic','net:net']}});s.write(v)
    data={'company':'Employer','year':'2026','month':'November','fields':[{'name':n,'type':t,'amount':a} for n,t,a in [('Basic','earning',100),('Gross','gross',100),('Tax','deduction',10),('Net','net',90)]]}
    b._preview={'token':'t','extracted':True,'review_required':False,'extraction':data}
    assert not b.auto_save_income('t')['saved']
    b._preview['destination']=('Employer','2026-10');assert not b.auto_save_income('t')['saved']
    b._preview['destination']=('Employer','2026-11')
    with patch.object(b,'commit_income_import',return_value={'ok':True,'conflict':True}) as commit:
        assert not b.auto_save_income('t')['saved'];assert commit.call_args.args[1]['expected_record_id'] is None
        assert [f['name'] for f in commit.call_args.args[1]['fields']]==['Basic','Net']
    with patch.object(b,'commit_income_import',return_value={'ok':True,'conflict':False}):assert b.auto_save_income('t')['saved']
