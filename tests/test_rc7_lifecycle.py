"""Real local PDF/JSON lifecycle with synthetic provider responses; no live API keys."""
import json
import hashlib
import threading
from unittest.mock import Mock
import httpx
import pytest
from ai import gemini, providers
from ai.review import needs_review
from main import Bridge
from storage import JsonStorage
from test_masking import sample
from test_income_import import request
from test_updates import release
import updater


def response():
    return {'company':'Employer','month':'November','year':'','fields':[
        {'name':'Basic','placeholder':'V001','type':'earning'},
        {'name':'Net Pay','placeholder':'V002','type':'net'},
        {'name':'Count','placeholder':'V003','type':'nonfinancial'}]}


def setup(tmp_path, count=2):
    folder=tmp_path/'slips';folder.mkdir();paths=[]
    for i in range(count):
        path=folder/f'{i}.pdf';sample(path);paths.append(path)
    store=JsonStorage(tmp_path/'state');state=store.read()
    state.update({'fin-payslip-folder':str(folder),'fin-sensitive-values':json.dumps(['Example Person']),'fin-ai-model':json.dumps('gemini-test')});store.write(state)
    b=Bridge(store);assert b.set_ai_key('synthetic-key')['ok'];assert b.sync_payslips()['ok']
    hashes=[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
    assert len(set(hashes))==count
    return b,store,hashes


def retain(b,hash):
    p=b.prepare_masked_preview(hash);assert p['ok'],p;t=p['token']
    assert b.approve_masked_preview(t)['ok'];assert b.retain_batch_preview(t)['ok'];return t


def test_partial_success_retry_and_independent_commit(tmp_path,monkeypatch):
    b,s,hashes=setup(tmp_path);a,c=[retain(b,h) for h in hashes]
    # Provider omits the second document. The first is still independently saveable.
    call=Mock(side_effect=lambda provider,key,model,docs,base:{docs[0][0]:response()})
    monkeypatch.setattr(providers,'extract_batch',call)
    result=b.extract_income_batch([a,c]);assert result['results'][a]['ok'] and not result['results'][c]['ok']
    assert b.reopen_masked_preview(a)['ok']
    assert b.commit_income_import(a,request())['ok']
    assert b.commit_income_import(a,request())['already_imported']
    assert not b.reopen_masked_preview(a)['ok']
    # Retry only the failed file; its own approval and mapping are retained.
    assert b.extract_income_batch([c])['results'][c]['ok']
    assert call.call_count==2 and len(call.call_args.args[3])==1
    assert b.commit_income_import(c,request(period='2026-12'))['ok']
    assert all(r['status']=='imported' for r in s.import_history())
    assert len(json.loads(s.read()['fin-records-v1'])['earnings']['Employer']['rows'])==2


def test_review_and_save_during_other_request(tmp_path,monkeypatch):
    b,s,hashes=setup(tmp_path);a,c=[retain(b,h) for h in hashes]
    monkeypatch.setattr(providers,'extract_batch',lambda p,k,m,docs,base:{docs[0][0]:response()})
    assert b.extract_income_batch([a])['results'][a]['ok']
    entered=threading.Event();release_request=threading.Event();result={}
    def delayed(p,k,m,docs,base):
        entered.set();assert release_request.wait(5);return {docs[0][0]:response()}
    monkeypatch.setattr(providers,'extract_batch',delayed)
    thread=threading.Thread(target=lambda:result.update(b.extract_income_batch([c])));thread.start()
    try:
        assert entered.wait(5)
        assert not b.extract_income_batch([c])['ok']
        assert not b.discard_masked_preview(c)['ok']
        assert b.activate_batch_preview(a)['ok']
        assert b.commit_income_import(a,request())['ok']
    finally:release_request.set();thread.join(5)
    assert result['results'][c]['ok']


def test_missing_requires_local_classification(tmp_path,monkeypatch):
    b,s,hashes=setup(tmp_path,1);a=retain(b,hashes[0]);raw=response();raw['fields'].pop()
    monkeypatch.setattr(providers,'extract_batch',lambda p,k,m,docs,base:{docs[0][0]:raw})
    assert b.extract_income_batch([a])['results'][a]['extraction']['coverage']['missing']==['V003']
    assert not b.commit_income_import(a,request())['ok']
    assert b.resolve_income_coverage(a,[{'placeholder':'V003','name':'Days','type':'nonfinancial'}])['ok']
    assert b.commit_income_import(a,request())['ok']


def rich_response():
    rows=[('Base','earning','current_month','component','Current','80'),('Bonus','bonus','current_month','component','Current','20'),('Base','earning','ytd','component','YTD','900'),('Gross','gross','current_month','total','Current','100'),('Tax','deduction','current_month','component','Current','10'),('Net','net','current_month','total','Current','90'),('Gross copy','other','current_month','subtotal','Display','100')]
    fields=[];mapping={}
    for i,(name,kind,period,role,context,amount) in enumerate(rows,1):
        key=f'V{i:03}';mapping[key]=amount;fields.append(dict(name=name,type=kind,period=period,role=role,context=context,placeholder=key))
    return {'company':'Employer','month':'November','year':'','fields':fields},mapping


def test_rich_period_roles_nonadditive():
    raw,mapping=rich_response();data=gemini.restore(raw,mapping,coverage=True)
    assert data['fields'][2]['type']=='ytd' and data['fields'][2]['name']=='Base — YTD'
    assert not needs_review(data)
    raw['fields'].append({**raw['fields'][0],'placeholder':'V008'});mapping['V008']='80'
    with pytest.raises(gemini.AIError,match='Duplicate'):gemini.restore(raw,mapping,coverage=True)


@pytest.mark.parametrize('mode',['redirect','truncated','cancel','checksum','magic','encoding','oversized'])
def test_update_integrity_and_cleanup(tmp_path,mode):
    name='FinTrack-Setup-1.0.0-rc.11-x64.exe';exe=b'MZsynthetic';payload=b'XXsynthetic' if mode=='magic' else exe
    digest=hashlib.sha256(payload).hexdigest();progress=[];cancel=[False]
    def handle(req):
        if req.url.path.endswith('SHA256SUMS.txt'):return httpx.Response(200,text=f'{digest}  {name}\n')
        if req.url.host=='github.com' and mode=='redirect':return httpx.Response(302,headers={'location':'https://release-assets.githubusercontent.com/synthetic'})
        if mode=='encoding':return httpx.Response(200,content=payload,headers={'content-encoding':'gzip'})
        if mode=='oversized':return httpx.Response(200,content=payload,headers={'content-length':str(updater.MAX_INSTALLER+1)})
        if mode=='truncated':return httpx.Response(200,content=payload,headers={'content-length':'999'})
        return httpx.Response(200,content=payload+b'bad' if mode=='checksum' else payload)
    def tick(n,total):
        progress.append((n,total))
        if mode=='cancel' and n:cancel[0]=True
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        # Fixed synthetic release pair, independent of the installed app version.
        selected=updater.select_release([release('v1.0.0-rc.11')],'a/b',current='1.0.0-rc.9')
        assert selected is not None
        if mode=='redirect':
            dest=updater.download(tmp_path,'a/b',selected,client,progress_detail=tick);assert dest.read_bytes()==exe;assert progress[-1]==(len(exe),len(exe))
        elif mode=='encoding':
            with pytest.raises((updater.UpdateError,httpx.DecodingError)):updater.download(tmp_path,'a/b',selected,client,progress_detail=tick)
        else:
            with pytest.raises(updater.UpdateError):updater.download(tmp_path,'a/b',selected,client,progress_detail=tick,cancelled=lambda:cancel[0])
        assert not list((tmp_path/'updates').glob('*.tmp'))
        if mode!='redirect':assert not list((tmp_path/'updates').glob('*.exe'))
