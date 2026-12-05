import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from main import Bridge
from storage import JsonStorage
from diagnostics import record
import pytest

@pytest.fixture
def bridge(tmp_path):
    s=JsonStorage(tmp_path);s.read();return Bridge(s)

def test_unexpected_read_error_is_sanitized(bridge,monkeypatch):
    def fail(): raise RuntimeError('SECRET: private salary and API key')
    monkeypatch.setattr(bridge._store,'read',fail)
    result=bridge.load_state();assert not result['ok'] and result['code']=='DATA_READ'
    log=(bridge._store.root/'logs/errors.log').read_text();assert 'DATA_READ' in log and 'SECRET' not in log and 'SECRET' not in str(result)

def test_write_failure_retry(bridge,monkeypatch):
    values=bridge._store.read();values['fin-theme']='dark';original=bridge._store.write
    def fail(_): raise OSError('private path and token')
    monkeypatch.setattr(bridge._store,'write',fail)
    r=bridge.save_state(values);assert not r['ok'] and r['retryable'] and r['code']=='DATA_SAVE'
    assert 'private' not in str(r)
    monkeypatch.setattr(bridge._store,'write',original)
    assert bridge.save_state(values)['ok'] and bridge._store.read()['fin-theme']=='dark'

def test_corrupt_data_not_reset(bridge):
    p=bridge._store.root/'data/expenses.json';p.write_text('broken!')
    r=bridge.run_recurring();assert not r['ok'] and r['code']=='RECURRING'
    assert p.read_text()=='broken!'

def test_invalid_backup(bridge):
    before=bridge._store.read();r=bridge.validate_financial_backup({'version':9})
    assert not r['ok'] and r['code']=='BACKUP' and bridge._store.read()==before

def test_missing_preview(bridge):
    r=bridge.approve_masked_preview('secret-token');assert not r['ok'] and r['code']=='APPROVAL'
    assert 'secret-token' not in (bridge._store.root/'logs/errors.log').read_text()

def test_per_file_reasons(bridge,tmp_path):
    folder=tmp_path/'pdfs';folder.mkdir();(folder/'example.pdf').write_text('invalid')
    values=bridge._store.read();values['fin-payslip-folder']=str(folder);bridge._store.write(values)
    r=bridge.sync_payslips();assert r['ok'] and r['errors'][0]['error']=='Missing PDF header'
    assert 'example.pdf' not in (bridge._store.root/'logs/errors.log').read_text()

def test_ui_log_allowlist(bridge):
    bridge.report_ui_error('PRIVATE PAN 123');bridge.report_ui_error('UI_UNEXPECTED')
    log=(bridge._store.root/'logs/errors.log').read_text();assert 'UI_UNEXPECTED' in log and 'PRIVATE' not in log

def test_logging_failure_does_not_break_bridge(bridge):
    (bridge._store.root/'logs').write_text('not a directory')
    r=bridge.approve_masked_preview('x');assert r['code']=='APPROVAL' and not r['ok']

def test_folder_error(bridge):
    r=bridge.sync_payslips();assert not r['ok'] and r['code']=='SYNC' and 'folder' in r['error'].lower()
