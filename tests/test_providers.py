import json,httpx,pytest
from ai import providers,gemini
from ai.credentials import Credentials
from test_ai import response
from test_masking import registered

@pytest.mark.parametrize('provider,base,host,path',[('openai','','api.openai.com','/v1/chat/completions'),('anthropic','','api.anthropic.com','/v1/messages'),('custom','https://example.invalid/v1','example.invalid','/v1/chat/completions')])
def test_payload(provider,base,host,path):
    def handler(req):
        assert req.url.host==host and req.url.path==path
        data=json.loads(req.content); assert data['model']=='vision-model'
        if provider=='anthropic':
            assert req.headers['x-api-key']=='fake-key' and req.headers['anthropic-version']=='2023-06-01'
            assert data['messages'][0]['content'][1]['source']['data']=='masked-image'
            return httpx.Response(200,json={'stop_reason':'end_turn','content':[{'type':'text','text':json.dumps(response())}]})
        assert req.headers['authorization']=='Bearer fake-key'
        assert data['messages'][0]['content'][1]['image_url']['url']=='data:image/png;base64,masked-image'
        assert data['response_format']=={'type':'json_object'}
        assert '40000' not in req.content.decode()
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(response())}}]})
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        assert providers.extract(provider,'fake-key','vision-model',['masked-image'],base,c)==response()

@pytest.mark.parametrize('provider,base',[('openai',''),('anthropic',''),('custom','https://example.invalid/v1')])
def test_connection(provider,base):
    def handler(req):
        assert req.method=='GET' and req.url.path.endswith('/models/vision-model') and not req.content
        return httpx.Response(200,json={'id':'vision-model'})
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:providers.test_connection(provider,'fake-key','vision-model',base,c)

@pytest.mark.parametrize('status',[400,401,403,404,413,429,500,302])
def test_errors(status):
    with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(status,text='SECRET'))) as c:
        with pytest.raises(gemini.AIError) as e:providers.extract('openai','fake-key','model',['image'],client=c)
        assert 'SECRET' not in str(e.value)

@pytest.mark.parametrize('url',['http://example.com','https://user:pass@example.com','https://example.com/v1?key=secret','https://example.com/#abc','https://example.com/../v1','https://example.com:99999'])
def test_bad_endpoint(url):
    with pytest.raises(gemini.AIError):providers.endpoint(url)

def test_key_isolation():
    c=Credentials(); a=providers.scope('custom','https://a.example/v1');b=providers.scope('custom','https://b.example/v1')
    c.set('gemini-key',False);c.set('a-key',False,a);c.set('openai-key',False,'openai')
    assert c.get(a)=='a-key' and c.get(b) is None and c.get('anthropic') is None
    c.clear('openai');assert c.get()=='gemini-key' and c.get(a)=='a-key'

@pytest.mark.parametrize('provider',['openai','anthropic','custom'])
def test_bridge(registered,monkeypatch,provider):
    b,store,path,raw,key=registered
    state=store.read();state['fin-ai-provider']=provider;state['fin-ai-model']=json.dumps('vision-model')
    if provider=='custom':state['fin-ai-endpoint']='https://example.invalid/v1'
    assert b.save_state(state)['ok'];assert b.set_ai_key('fake-key',False)['ok']
    r=b.prepare_masked_preview(key);assert r['ok'];calls=[]
    def fake(p,k,m,pages,base):
        calls.append(p);assert p==provider and k=='fake-key' and pages==r['pages'];return response()
    monkeypatch.setattr(providers,'extract',fake)
    assert not b.extract_income(r['token'])['ok'] and not calls
    assert b.approve_masked_preview(r['token'])['ok'];x=b.extract_income(r['token']);assert x['ok'],x
    assert x['extraction']['fields'][1]['amount']==39000
    assert store.import_history()[0]['status']=='pending'
    assert 'fake-key' not in str(store.read())
    state=store.read();state['fin-ai-provider']='gemini';state['fin-ai-model']=json.dumps('gemini-test');assert b.save_state(state)['ok'];assert b.set_ai_key('other-key',False)['ok']
    assert not b.extract_income(r['token'])['ok'] and calls==[provider]

@pytest.mark.parametrize('provider,payload',[('openai',{'choices':[{'finish_reason':'length','message':{'content':'{}'}}]}),('anthropic',{'stop_reason':'max_tokens','content':[]}),('openai',{'choices':[{'finish_reason':'stop','message':{'content':'not json'}}]})])
def test_malformed(provider,payload):
    with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json=payload))) as c:
        with pytest.raises(gemini.AIError):providers.extract(provider,'fake-key','model',['image'],client=c)
