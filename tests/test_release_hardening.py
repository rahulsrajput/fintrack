"""Regression tests for untrusted provider payloads and resource limits."""
import json
import httpx
import pytest
from ai import gemini, providers
from test_masking import registered

class Chunked(httpx.SyncByteStream):
    def __init__(self): self.count=0; self.closed=False
    def __iter__(self):
        for _ in range(100):
            self.count+=1
            yield b'x'*65536
    def close(self): self.closed=True

@pytest.mark.parametrize('provider',['gemini','openai','anthropic','custom'])
def test_oversize_stream_stops_early(provider):
    stream=Chunked()
    with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,stream=stream))) as client:
        with pytest.raises(gemini.AIError,match='size limit'):
            providers.test_connection(provider,'fake-key','gemini-test' if provider=='gemini' else 'model','https://example.invalid/v1',client)
    assert stream.count < 100 and stream.closed

@pytest.mark.parametrize('payload',[None, [], 7, {'supportedGenerationMethods':None}, {'supportedGenerationMethods':'generateContent'}])
def test_bad_gemini_model_metadata(payload):
    with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,content=json.dumps(payload)))) as client:
        with pytest.raises(gemini.AIError): gemini.test_connection('fake-key','gemini-test',client)

@pytest.mark.parametrize('payload',[b'{"id":"model","id":"other"}', b'{"id":"model","value":NaN}', b'['*2000+b']'*2000])
@pytest.mark.parametrize('provider',['gemini','openai'])
def test_reject_ambiguous_response(provider,payload):
    with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,content=payload))) as client:
        with pytest.raises(gemini.AIError): providers.test_connection(provider,'fake-key','gemini-test' if provider=='gemini' else 'model',client=client)

@pytest.mark.parametrize('provider',['gemini','openai','anthropic','custom'])
def test_duplicate_fields_in_inner_json(provider):
    text='{"company":"a","company":"b","month":"November","year":"","fields":[]}'
    result={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':text}]}}]} if provider=='gemini' else {'stop_reason':'end_turn','content':[{'type':'text','text':text}]} if provider=='anthropic' else {'choices':[{'finish_reason':'stop','message':{'content':text}}]}
    with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json=result))) as client:
        with pytest.raises(gemini.AIError): providers.extract(provider,'fake-key','gemini-test' if provider=='gemini' else 'model',['image'],'https://example.invalid/v1',client)

@pytest.mark.parametrize('payload',[{'candidates':[None]}, {'candidates':[{'finishReason':'STOP','content':{'parts':[7]}}]}])
def test_bad_gemini_extraction_shape(payload):
    with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json=payload))) as client:
        with pytest.raises(gemini.AIError): gemini.extract('fake-key','gemini-test',['image'],client)

def test_oversize_scan_rejected_without_hashing(tmp_path, monkeypatch):
    from storage import payslip_sync
    monkeypatch.setattr(payslip_sync,'MAX_PDF_BYTES',32)
    p=tmp_path/'large.pdf';p.write_bytes(b'%PDF-'+b'x'*100)
    found,errors=payslip_sync.discover([p]);assert not found
    assert errors==[{'name':'large.pdf','error':'PDF exceeds 25 MB limit'}]

@pytest.mark.parametrize('limit',['MAX_RENDER_PIXELS','MAX_PREVIEW_BYTES'])
def test_masking_resource_limits(limit,monkeypatch):
    from masking import service
    from test_masking import sample
    monkeypatch.setattr(service,limit,1)
    with pytest.raises(service.MaskingError,match='limit'):
        service.prepare(sample(),['Example Person'])

@pytest.mark.parametrize('provider',['gemini','openai','anthropic','custom'])
def test_complete_pipeline_all_providers(provider,registered,monkeypatch):
    from main import Bridge
    from storage import JsonStorage
    from test_ai import response as base_response
    def response():
        value=base_response();value['fields'].append({'name':'Count','placeholder':'V003','type':'nonfinancial'});return value
    b,s,p,raw,key=registered
    model='gemini-test' if provider=='gemini' else 'vision-model'
    state=s.read();state['fin-ai-provider']=provider;state['fin-ai-model']=json.dumps(model)
    base='https://example.invalid/v1' if provider=='custom' else ''
    if base:state['fin-ai-endpoint']=base
    assert b.save_state(state)['ok'] and b.set_ai_key('fake-key')['ok']
    preview=b.prepare_masked_preview(key);assert preview['ok'] and 'mapping' not in preview
    assert b.approve_masked_preview(preview['token'])['ok']
    calls=[]
    def handle(req):
        calls.append(req.method); body=json.loads(req.content)
        if provider=='gemini':
            sent=[x['inlineData']['data'] for x in body['contents'][0]['parts'][1:]]
            result={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':json.dumps(response())}]}}]}
        elif provider=='anthropic':
            sent=[x['source']['data'] for x in body['messages'][0]['content'][1:]]
            result={'stop_reason':'end_turn','content':[{'type':'text','text':json.dumps(response())}]}
        else:
            sent=[x['image_url']['url'].split(',',1)[1] for x in body['messages'][0]['content'][1:]]
            result={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(response())}}]}
        assert sent==preview['pages'] and b'Example Person' not in req.content
        assert p.name.encode() not in req.content
        return httpx.Response(200,json=result)
    real_client=httpx.Client
    monkeypatch.setattr(httpx,'Client',lambda *args,**kwargs:real_client(transport=httpx.MockTransport(handle),**kwargs))
    extracted=b.extract_income(preview['token']);assert extracted['ok'],extracted
    assert calls==['POST'] and extracted['review_required']
    fields=[{k:f[k] for k in ('name','type','amount')} for f in extracted['extraction']['fields']]
    req={'source':'Example Employer','period':'2026-11','fields':fields,'confirmed':False,'expected_record_id':None}
    assert not b.commit_income_import(preview['token'],req)['ok']
    req['confirmed']=True;assert b.commit_income_import(preview['token'],req)['ok']
    reopened=Bridge(JsonStorage(s.root));r=json.loads(reopened.load_state()['values']['fin-records-v1'])['earnings']['Example Employer']['rows']
    assert len(r)==1 and r[0]['net']==39000 and r[0]['period']=='2026-11'
    assert reopened.sync_payslips()['counts']['skipped']==1
    assert p.read_bytes()==raw and len(calls)==1
