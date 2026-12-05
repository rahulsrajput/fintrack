import sys, json, base64, hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pymupdf
import pytest
from main import Bridge
from storage import JsonStorage
from masking.service import prepare, MaskingError

def sample(path=None, *, pages=1, text=True, annotated=False):
    with pymupdf.open() as doc:
        for _ in range(pages):
            p=doc.new_page()
            if text:
                for x,y,t in [(50,50,'Employee: Example Person'),(50,80,'Basic Salary'),(250,80,'40,000'),(50,110,'Net Pay'),(250,110,'39,000'),(50,140,'Net Pay in Words: Thirty nine thousand rupees only'),(50,170,'Email: sample@example.com'),(250,200,'0')]: p.insert_text((x,y),t)
            if annotated: p.add_text_annot((100,100),'secret')
        doc.set_metadata({'author':'Example Person'})
        data=doc.tobytes()
    if path: path.write_bytes(data)
    return data

@pytest.fixture
def registered(tmp_path):
    folder=tmp_path/'slips';folder.mkdir();path=folder/'one.pdf';raw=sample(path)
    store=JsonStorage(tmp_path/'state');state=store.read();state['fin-payslip-folder']=str(folder);state['fin-sensitive-values']=json.dumps(['Example Person']);store.write(state)
    b=Bridge(store);r=b.sync_payslips();return b,store,path,raw,r['history'][0]['file_hash']

def test_render_and_mapping():
    r=prepare(sample(),['Example Person'])
    assert r['placeholder_count']==3 and set(r['mapping'].values())=={'40,000','39,000','0'}
    assert base64.b64decode(r['pages'][0]).startswith(b'\x89PNG')

def test_multipage():
    r=prepare(sample(pages=2),['Example Person']);assert len(r['pages'])==2 and len(r['mapping'])==6

def test_image_only_blocked():
    with pytest.raises(Exception):prepare(sample(text=False),[])

def test_annotations_blocked():
    with pytest.raises(MaskingError):prepare(sample(annotated=True),[])

def test_real_preview_no_mapping_or_changes(registered):
    b,store,path,raw,key=registered;r=b.prepare_masked_preview(key)
    assert r['ok'],r
    assert 'mapping' not in r and path.read_bytes()==raw
    assert store.import_history()[0]['status']=='pending'
    assert b.approve_masked_preview(r['token'])['ok']
    assert not any(s['rows'] for s in json.loads(store.read()['fin-records-v1'])['earnings'].values())

def test_wrong_token(registered):
    b,_,_,_,key=registered;assert b.prepare_masked_preview(key)['ok'];assert not b.approve_masked_preview('bad')['ok']

def test_config_change(registered):
    b,store,_,_,key=registered;r=b.prepare_masked_preview(key);state=store.read();state['fin-sensitive-values']=json.dumps(['Example Person','Another']);assert b.save_state(state)['ok'];assert not b.approve_masked_preview(r['token'])['ok']

def test_file_change(registered):
    b,_,path,raw,key=registered;r=b.prepare_masked_preview(key);path.write_bytes(raw+b'changed');assert not b.approve_masked_preview(r['token'])['ok'];assert not b.prepare_masked_preview(key)['ok']

def test_discard(registered):
    b,_,_,_,key=registered;r=b.prepare_masked_preview(key);b.discard_masked_preview();assert not b.approve_masked_preview(r['token'])['ok']

def test_unregistered(registered):
    b,_,_,_,_=registered;assert not b.prepare_masked_preview('not registered')['ok']

def test_reopening_does_not_reuse_approval(registered):
    b,store,_,_,key=registered;r=b.prepare_masked_preview(key);assert not Bridge(store).approve_masked_preview(r['token'])['ok']
