"""Comprehensive extraction uses synthetic monetary fields, never personal PDFs."""
import json,string
from unittest.mock import patch
import httpx,pytest,pymupdf
from ai import gemini,providers
from main import Bridge
from storage import JsonStorage
from masking.service import prepare

FIELDS=[('Basic Salary','earning',40000),('Gross Pay','gross',40000),('PF','deduction',1000),('Net Pay','net',39000)]+[(f'YTD Component {c}','other',100000+i*100) for i,c in enumerate(string.ascii_uppercase)]

def response30():
    return {'company':'Example Employer','month':'November','year':'','fields':[{'name':n,'type':t,'placeholder':f'V{i:03d}'} for i,(n,t,a) in enumerate(FIELDS,1)]}

def sample30(path=None):
    with pymupdf.open() as doc:
        page=doc.new_page(width=650,height=850)
        for i,(name,kind,amount) in enumerate(FIELDS):
            page.insert_text((40,40+i*24),name,fontsize=11)
            page.insert_text((360,40+i*24),f'{amount:,}',fontsize=11)
        raw=doc.tobytes()
    if path: path.write_bytes(raw)
    return raw

@pytest.mark.parametrize('provider',['gemini','openai','anthropic','custom'])
@pytest.mark.parametrize('comprehensive',[False,True])
def test_prompt_by_provider(provider,comprehensive):
    def handle(req):
        body=json.loads(req.content)
        prompt=body['contents'][0]['parts'][0]['text'] if provider=='gemini' else body['messages'][0]['content'][0]['text']
        assert ('all visible supported monetary fields' in prompt) is comprehensive
        assert '40,000' not in str(body)
        text=json.dumps(response30())
        if provider=='gemini': result={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':text}]}}]}
        elif provider=='anthropic': result={'stop_reason':'end_turn','content':[{'type':'text','text':text}]}
        else: result={'choices':[{'finish_reason':'stop','message':{'content':text}}]}
        return httpx.Response(200,json=result)
    with httpx.Client(transport=httpx.MockTransport(handle)) as c:
        assert providers.extract(provider,'fake-key','gemini-test' if provider=='gemini' else 'vision-test',['masked-image'],'https://example.invalid/v1' if provider=='custom' else '',c,comprehensive)==response30()

@pytest.mark.parametrize('select_all',[False,True])
def test_thirty_fields_real_mask_and_commit(tmp_path,select_all):
    folder=tmp_path/'slips';folder.mkdir();path=folder/'synthetic.pdf';raw=sample30(path)
    s=JsonStorage(tmp_path/'state');v=s.read();v.update({'fin-payslip-folder':str(folder),'fin-ai-model':json.dumps('gemini-test'),'fin-import-automation':json.dumps({'privacy':True,'income':False,'comprehensive':True})});s.write(v)
    b=Bridge(s);assert b.set_ai_key('mock-key',False)['ok'];h=b.sync_payslips()['history'][0]['file_hash'];p=b.prepare_masked_preview(h);assert p['ok'],p;assert p['placeholder_count']==30
    assert b.approve_masked_preview(p['token'])['ok']
    with patch.object(providers,'extract',return_value=response30()) as mock:
        result=b.extract_income(p['token']);assert result['ok'],result;assert mock.call_args.kwargs['comprehensive'] is True
    assert result['review_required'] and len(result['extraction']['fields'])==30
    assert [f['amount'] for f in result['extraction']['fields']]==[a for n,t,a in FIELDS]
    selected=[{k:f[k] for k in ('name','type','amount')} for f in result['extraction']['fields'] if select_all or f['type']!='other']
    r=b.commit_income_import(p['token'],dict(source='Example Employer',period='2026-11',fields=selected,confirmed=True,expected_record_id=None));assert r['ok'],r
    reopened=JsonStorage(s.root);source=json.loads(reopened.read()['fin-records-v1'])['earnings']['Example Employer'];assert source['rows'][0]['net']==39000;assert len(source['columns'])==(29 if select_all else 3);assert reopened.import_history()[0]['status']=='imported';assert path.read_bytes()==raw
    assert json.loads(reopened.read()['fin-import-automation'])['comprehensive'] is True

def test_explicit_ytd_label_is_supplementary_even_if_ai_misclassifies():
    result=response30();result['fields'][-1]['type']='net';mapping={f'V{i:03d}':str(a) for i,(n,t,a) in enumerate(FIELDS,1)}
    restored=gemini.restore(result,mapping,comprehensive=True);assert len(restored['fields'])==30 and restored['fields'][-1]['type']=='other'
    with pytest.raises(gemini.AIError):gemini.restore(result,mapping)

def test_obvious_identifier_rejected():
    result=response30();result['fields'][-1]['name']='Employee ID';mapping={f'V{i:03d}':str(a) for i,(n,t,a) in enumerate(FIELDS,1)}
    with pytest.raises(gemini.AIError,match='personal identifier'):gemini.restore(result,mapping,comprehensive=True)
