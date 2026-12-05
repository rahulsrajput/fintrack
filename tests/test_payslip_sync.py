import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from main import Bridge
from storage import JsonStorage
from storage.json_storage import read_json, atomic_write, wrap
from storage.schema_validator import validate
from storage.payslip_sync import fingerprint
import pytest

@pytest.fixture
def setup(tmp_path):
    root=tmp_path/'data'; folder=tmp_path/'slips'; folder.mkdir()
    store=JsonStorage(root); values=store.read(); values['fin-payslip-folder']=str(folder); store.write(values)
    return store,folder,Bridge(store)

def pdf(folder,name,content=b'one'):
    p=folder/name; p.write_bytes(b'%PDF-1.4\n'+content+b'\n%%EOF');return p

def test_new_and_repeat(setup):
    store,folder,b=setup; pdf(folder,'one.pdf'); r=b.sync_payslips()
    assert r['ok'] and r['counts']['new']==1 and r['history'][0]['status']=='pending'
    assert b.sync_payslips()['counts']['pending']==1
    assert len(store.import_history())==1
    assert not any(s['rows'] for s in validate(store.read())['fin-records-v1']['earnings'].values())

def test_renamed_and_duplicate(setup):
    store,folder,b=setup; a=pdf(folder,'one.pdf'); b.sync_payslips(); a.rename(folder/'renamed.PDF'); pdf(folder,'copy.pdf')
    r=b.sync_payslips(); assert r['counts']['duplicate']==1 and r['counts']['pending']==1 and len(r['history'])==1

def test_modified(setup):
    store,folder,b=setup; a=pdf(folder,'one.pdf'); old=b.sync_payslips()['history'][0]['file_hash']; pdf(folder,'one.pdf',b'two')
    r=b.sync_payslips(); assert r['counts']['modified']==1 and r['history'][-1]['previous_hash']==old and len(r['history'])==2

def test_imported_skip(setup):
    store,folder,b=setup; a=pdf(folder,'one.pdf'); history=b.sync_payslips()['history']; history[0]['status']='imported'
    atomic_write(store.root/'data/sync_history.json',wrap(history)); a.rename(folder/'renamed.pdf')
    r=b.sync_payslips(); assert r['counts']['skipped']==1 and len(r['history'])==1

def test_persistence_and_financial_save(setup):
    store,folder,b=setup; pdf(folder,'one.pdf'); b.sync_payslips(); values=store.read(); values['fin-theme']='dark'; store.write(values)
    reopened=Bridge(JsonStorage(store.root)); assert len(reopened.get_import_history()['history'])==1

def test_invalid_pdf_and_nonpdf(setup):
    store,folder,b=setup; pdf(folder,'valid.PDF'); (folder/'bad.pdf').write_text('not PDF'); (folder/'other.txt').write_text('ignored'); (folder/'sub').mkdir(); pdf(folder/'sub','nested.pdf')
    r=b.sync_payslips(); assert r['ok'] and len(r['errors'])==1 and r['counts']['new']==1

def test_missing_folder(setup):
    store,folder,b=setup; folder.rmdir(); assert not b.sync_payslips()['ok']

def test_no_folder(tmp_path):
    b=Bridge(JsonStorage(tmp_path)); assert not b.sync_payslips()['ok']

def test_manual_registration_same_hash(setup):
    store,folder,b=setup; p=pdf(folder,'manual.pdf'); assert b._register([p])['counts']['new']==1; assert b.sync_payslips()['counts']['pending']==1

def test_empty(setup):
    store,folder,b=setup; r=b.sync_payslips(); assert r['ok'] and not r['history'] and sum(r['counts'].values())==0

def test_original_unchanged(setup):
    store,folder,b=setup; p=pdf(folder,'one.pdf'); original=p.read_bytes(); b.sync_payslips(); assert p.read_bytes()==original
