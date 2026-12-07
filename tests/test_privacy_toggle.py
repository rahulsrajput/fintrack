"""Real PDF sanitization, preference persistence and fail-closed behavior."""
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pymupdf
import pytest
from main import Bridge
from masking import service
from masking.privacy_validator import validate_sanitized_pdf
from storage.json_storage import JsonStorage
from storage.payslip_sync import discover
from ai.credentials import Credentials
from ai.gemini import AIError


def sample_pdf():
    with pymupdf.open() as doc:
        p=doc.new_page()
        for x,y,t in [(50,50,'Employee: Jane Example'),(50,80,'Employee ID'),(250,80,'83746'),(50,110,'Basic Salary'),(250,110,'40,000'),(50,140,'Net Pay'),(250,140,'39,000'),(50,170,'Unknown amount'),(250,170,'7391'),(50,200,'Bank account'),(250,200,'123456789123'),(50,230,'Email: test@example.com')]:
            p.insert_text((x,y),t)
        return doc.tobytes()

@pytest.mark.parametrize('mask_numbers',[True,False])
def test_real_pdf_modes(monkeypatch,mask_numbers):
    observed={}
    def inspect(doc,mapping,config,count):
        observed['text']='\n'.join(p.get_text() for p in doc)
        return validate_sanitized_pdf(doc,mapping,config,count)
    monkeypatch.setattr(service,'validate_sanitized_pdf',inspect)
    result=service.prepare(sample_pdf(),[],mask_numbers=mask_numbers,automatic_personal=True)
    t=observed['text']
    assert 'Jane Example' not in t and 'test@example.com' not in t
    assert '123456789123' not in t and '83746' not in t and '7391' not in t
    assert ('40,000' in t)==(not mask_numbers)
    assert ('39,000' in t)==(not mask_numbers)
    assert result['visible_payroll_count']==(0 if mask_numbers else 2)
    assert set(result['mapping'].values())=={'40,000','39,000','7391'}


def test_numeric_preference_invalidates_preview(tmp_path):
    path=tmp_path/'salary.pdf';path.write_bytes(sample_pdf());store=JsonStorage(tmp_path/'state')
    values=store.read();values['fin-import-automation']=json.dumps({'privacy':False,'mask_numbers':True});store.write(values)
    found,errors=discover([path]);assert not errors
    store.register_documents(found);bridge=Bridge(store)
    p=bridge.prepare_masked_preview(found[0]['file_hash']);assert p['ok'],p
    assert p['visible_payroll_count']==0
    values=store.read();values['fin-import-automation']=json.dumps({'privacy':False,'mask_numbers':False});assert bridge.save_state(values)['ok']
    assert not bridge.approve_masked_preview(p['token'])['ok']
    p=bridge.prepare_masked_preview(found[0]['file_hash']);assert p['ok'],p
    assert p['visible_payroll_count']==2 and 'mapping' not in p
    assert bridge.approve_automatic_preview(p['token'],'gemini','')['ok']


def test_vault_failure_does_not_prevent_session_key(monkeypatch):
    import ai.credentials as credentials
    monkeypatch.setattr(credentials.sys,'platform','win32')
    c=Credentials()
    def unavailable():raise AIError('Vault unavailable')
    monkeypatch.setattr(c,'_vault',unavailable)
    with pytest.raises(AIError):c.status()
    with pytest.raises(AIError):c.set('test-key',True)
    c.set('test-key',False)
    assert c.status()=='session' and c.get()=='test-key'
