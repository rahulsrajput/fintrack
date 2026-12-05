import json, httpx, pytest
from ai import gemini
from test_masking import registered

def response():
    return {'company':'Example Employer','month':'November','year':'','fields':[{'name':'Basic Salary','placeholder':'V001','type':'earning'},{'name':'Net Pay','placeholder':'V002','type':'net'}]}

def test_payload():
    def handle(req):
        assert req.url.host=='generativelanguage.googleapis.com'
        assert req.headers['x-goog-api-key']=='fake-key'
        data=json.loads(req.content)
        assert data['contents'][0]['parts'][1:]==[{'inlineData':{'mimeType':'image/png','data':'masked-image'}}]
        assert '40000' not in req.content.decode()
        return httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':json.dumps(response())}]}}]})
    with httpx.Client(transport=httpx.MockTransport(handle)) as c: assert gemini.extract('fake-key','gemini-test',['masked-image'],c)==response()

@pytest.mark.parametrize('status',[400,401,403,404,429,500,302])
def test_status(status):
    with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(status,text='SECRET'))) as c:
        with pytest.raises(gemini.AIError) as e:gemini.request('fake-key','gemini-test',client=c)
        assert 'SECRET' not in str(e.value)

def test_timeout():
    def fail(r):raise httpx.ReadTimeout('secret',request=r)
    with httpx.Client(transport=httpx.MockTransport(fail)) as c:
        with pytest.raises(gemini.AIError,match='timed out'):gemini.request('fake-key','gemini-test',client=c)

def test_model_path():
    with pytest.raises(gemini.AIError):gemini.model_id('gemini-../../other')

def test_restore():
    r=gemini.restore(response(),{'V001':'40,000','V002':'39,000'})
    assert [f['amount'] for f in r['fields']]==[40000,39000]

@pytest.mark.parametrize('change',['unknown','duplicate','no_net','literal'])
def test_invalid(change):
    r=response()
    if change=='unknown':r['fields'][1]['placeholder']='V999'
    if change=='duplicate':r['fields'][1]['placeholder']='V001'
    if change=='no_net':r['fields'][1]['type']='earning'
    if change=='literal':r['fields'][1]['placeholder']='39000'
    with pytest.raises(gemini.AIError):gemini.restore(r,{'V001':'40000','V002':'39000'})

def test_bridge(registered,monkeypatch):
    b,store,path,raw,key=registered
    state=store.read();state['fin-ai-provider']='gemini';state['fin-ai-model']=json.dumps('gemini-test');assert b.save_state(state)['ok']
    assert b.set_ai_key('fake-key',False)['ok']; assert b.ai_key_status()['configured']
    r=b.prepare_masked_preview(key); assert r['ok']; calls=[]
    def fake(k,m,pages):
        calls.append(1);assert pages==r['pages'];return response()
    monkeypatch.setattr(gemini,'extract',fake)
    assert not b.extract_income(r['token'])['ok'];assert not calls
    assert b.approve_masked_preview(r['token'])['ok'];x=b.extract_income(r['token']);assert x['ok'],x
    assert len(calls)==1 and 'mapping' not in x
    assert not any(s['rows'] for s in json.loads(store.read()['fin-records-v1'])['earnings'].values())
    assert store.import_history()[0]['status']=='pending'
    assert 'fake-key' not in str(store.read())
    path.write_bytes(raw+b'changed');assert not b.extract_income(r['token'])['ok'];assert len(calls)==1
    assert b.clear_ai_key()['ok'];assert not b.ai_key_status()['configured']
