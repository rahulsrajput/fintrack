"""Transport progress exposes counts, never keys or response text."""
import httpx
import pytest
from ai import gemini, providers
from main import Bridge
from storage.json_storage import JsonStorage

class Chunks(httpx.SyncByteStream):
    def __init__(self): self.observed=[]
    def __iter__(self):
        self.observed.append(gemini.response_activity())
        yield b'{"secret":"'+b'x'*2037
        self.observed.append(gemini.response_activity())
        yield b'y"}'

@pytest.mark.parametrize('provider',['gemini','openai'])
def test_response_progress(provider,tmp_path):
    stream=Chunks();bridge=Bridge(JsonStorage(tmp_path));before=bridge.extraction_activity()['sequence']
    with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200,stream=stream))) as c:
        if provider=='gemini':result=gemini.request('private-key','gemini-test',{},c)
        else:result=providers.request('openai','private-key','https://api.openai.com/v1/chat/completions',{},c)
    assert result['secret'].endswith('y')
    assert stream.observed[0]['phase']=='receiving'
    assert stream.observed[1]['bytes']>=1024
    end=bridge.extraction_activity();assert end['sequence']==before+1 and end['phase']=='validating' and end['bytes']==2051
    assert set(end)=={'ok','sequence','phase','bytes'}
    assert 'private-key' not in str(end) and 'secret' not in str(end)


def test_model_lookup_does_not_replace_extraction_activity():
    sequence=gemini.begin_response_activity()
    with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200,json={'id':'test'}))) as c:
        gemini.request('private-key','gemini-test',client=c)
    assert gemini.response_activity()=={'sequence':sequence,'phase':'waiting','bytes':0}
