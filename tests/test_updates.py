import hashlib
import json
import httpx
import pytest
from main import Bridge
from storage import JsonStorage
import updater
from ai.credentials import Credentials
from ai import gemini, providers

def release(tag, **kw):
    v=tag.removeprefix('v')
    return {'tag_name':tag,'draft':False,'prerelease':'-rc.' in v,'body':'Fixes','assets':[{'name':f'FinTrack-Setup-{v}-x64.exe'},{'name':'SHA256SUMS.txt'}],**kw}

def test_version_order_and_channel():
    assert updater.version_key('1.0.0-rc.11')>updater.version_key('1.0.0-rc.2')
    assert updater.version_key('1.0.0')>updater.version_key('1.0.0-rc.99')
    assert updater.select_release([release('v1.0.0-rc.1'),release('v1.0.0-rc.3'),release('v1.0.0')],'a/b')['version']=='1.0.0'
    assert updater.select_release([release('v1.0.0-rc.3')],'a/b','1.0.0') is None

def test_incomplete_draft_and_downgrade():
    assert updater.select_release([release('v1.0.0-rc.2'),release('v1.0.0-rc.3',draft=True),release('v2.0.0',assets=[])],'a/b') is None

@pytest.mark.parametrize('repo',['https://evil.example/a/b','a/..','a/b?x','a/b/c','a/b\\x',''])
def test_invalid_repo(repo):
    with pytest.raises(updater.UpdateError):updater.valid_repo(repo)

def test_config_and_status(tmp_path):
    b=Bridge(JsonStorage(tmp_path)); assert b.update_settings()['repo']==''
    assert b.save_update_settings('owner/project',True)['ok']
    assert b.update_settings()['automatic'] is True
    assert b.update_settings()['version']=='1.0.0-rc.10'
    assert not b.save_update_settings('owner/../evil',True)['ok']
    assert b.update_settings()['repo']=='owner/project'

def transport(bad=False,redirect=False):
    exe=b'MZtest file';digest=hashlib.sha256(exe).hexdigest();name='FinTrack-Setup-1.0.0-rc.11-x64.exe'
    def response(req):
        assert 'Authorization' not in req.headers
        if req.url.host=='api.github.com':return httpx.Response(200,json=[release('v1.0.0-rc.11')])
        if req.url.path.endswith('SHA256SUMS.txt'):return httpx.Response(200,text=f'{digest}  {name}\n')
        if redirect:return httpx.Response(302,headers={'location':'https://example.invalid/evil.exe'})
        return httpx.Response(200,content=exe+b'bad' if bad else exe)
    return httpx.Client(transport=httpx.MockTransport(response),follow_redirects=False)

def test_download_and_backup(tmp_path,monkeypatch):
    b=Bridge(JsonStorage(tmp_path));b.save_update_settings('owner/project',False)
    monkeypatch.setattr(updater,'client',transport)
    assert b.check_updates()['release']['version']=='1.0.0-rc.11'
    assert not b.download_update('owner/project','v1.0.0-rc.12')['ok']
    result=b.download_update('owner/project','v1.0.0-rc.11');assert result['ok'],result
    assert (tmp_path/'updates'/result['name']).read_bytes()==b'MZtest file'
    assert len(list((tmp_path/'backups').glob('before_update_*.json')))==1

@pytest.mark.parametrize('bad,redirect',[(True,False),(False,True)])
def test_invalid_download(tmp_path,bad,redirect):
    with transport(bad,redirect) as c:
        r=updater.check('owner/project',c)
        with pytest.raises(updater.UpdateError):updater.download(tmp_path,'owner/project',r,c)
    assert not list((tmp_path/'updates').glob('*'))

def test_credential_status_no_value(tmp_path):
    b=Bridge(JsonStorage(tmp_path));assert b.ai_key_status()['storage']=='none'
    assert b.set_ai_key('mock-key',False)['ok'];r=b.ai_key_status()
    assert r['storage']=='session' and 'mock-key' not in str(r)
    assert b.clear_ai_key()['ok'];assert b.ai_key_status()['storage']=='none'

@pytest.mark.parametrize('error,expected',[(httpx.ConnectTimeout,'connection timed out'),(httpx.ReadTimeout,'response timed out')])
def test_distinct_ai_timeouts(error,expected):
    def fail(req):raise error('SECRET',request=req)
    with httpx.Client(transport=httpx.MockTransport(fail)) as c:
        with pytest.raises(gemini.AIError,match=expected) as e:gemini.request('mock-key','gemini-test',client=c)
        assert 'SECRET' not in str(e.value)
