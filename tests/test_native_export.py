"""Native export bridge tests: no real file dialog or network required."""
import errno
import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from main import Bridge
from storage.json_storage import JsonStorage
from storage.portfolio import empty_portfolio
from storage.schema_validator import dumps, validate


@pytest.fixture
def exporting(tmp_path, monkeypatch):
    store = JsonStorage(tmp_path / 'store')
    values = store.read()
    values['fin-sensitive-values'] = dumps(['Private example', 'नमस्ते'])
    values['fin-import-automation'] = dumps({'mask_numbers': False})
    store.write(values)
    bridge = Bridge(store)
    chooser = Mock()
    bridge._window = SimpleNamespace(create_file_dialog=chooser)
    monkeypatch.setitem(sys.modules, 'webview', SimpleNamespace(SAVE_DIALOG=30))
    return bridge, chooser, store


def test_mask_export(exporting, tmp_path):
    bridge, chooser, store = exporting
    dest = tmp_path / 'my masks.json'
    chooser.return_value = str(dest)
    original = store.read()
    r = bridge.export_local_json('masking')
    assert r == {'ok': True, 'cancelled': False, 'name': dest.name, 'path': str(dest)}
    assert json.loads(dest.read_text(encoding='utf-8')) == {'values': ['Private example', 'नमस्ते'], 'mask_all_numbers': False}
    chooser.assert_called_once_with(30, save_filename='fintrack-mask-config.json', file_types=('JSON files (*.json)',))
    assert store.read() == original


def test_financial_export_roundtrip(exporting, tmp_path):
    bridge, chooser, store = exporting
    data = validate(store.read())
    portfolio = empty_portfolio()
    portfolio['transactions'].append(dict(id='a',name='Index fund',category='Mutual fund',date='2026-01-01',type='Contribution',amount=10000))
    values = store.read()
    values['fin-investments-v1'] = dumps(portfolio)
    store.write(values)
    dest = tmp_path / 'backup.json'
    chooser.return_value = (str(dest),)
    original = store.read()
    assert bridge.export_local_json('financial')['ok']
    saved = json.loads(dest.read_text(encoding='utf-8'))
    assert set(saved) == {'version','earnings','expenses','budgets','categories','investments'}
    assert saved['version'] == 2 and saved['investments'] == portfolio
    assert bridge.validate_financial_backup(saved)['backup'] == saved
    assert 'Private example' not in dest.read_text(encoding='utf-8')
    assert store.read() == original


@pytest.mark.parametrize('choice', [None, (), [], ''])
def test_cancel(exporting, choice):
    bridge, chooser, store = exporting
    before = store.read()
    chooser.return_value = choice
    assert bridge.export_local_json('masking') == {'ok': True, 'cancelled': True}
    assert store.read() == before


def test_refuse_live_storage(exporting):
    bridge, chooser, store = exporting
    path = store.root / 'config' / 'mask_config.json'
    before = path.read_bytes()
    chooser.return_value = str(path)
    assert not bridge.export_local_json('masking')['ok']
    assert path.read_bytes() == before


def test_invalid_extension_and_type(exporting, tmp_path):
    bridge, chooser, _ = exporting
    assert not bridge.export_local_json('unknown')['ok']
    chooser.assert_not_called()
    chooser.return_value = str(tmp_path / 'backup.txt')
    assert not bridge.export_local_json('financial')['ok']
    assert not (tmp_path / 'backup.txt').exists()


def test_write_failure(exporting, tmp_path, monkeypatch):
    bridge, chooser, store = exporting
    dest = tmp_path / 'backup.json'
    dest.write_text('existing', encoding='utf-8')
    chooser.return_value = str(dest)
    before = store.read()
    def failed(*args):
        raise OSError(errno.ENOSPC, 'disk full')
    monkeypatch.setattr('storage.json_storage.atomic_write', failed)
    r = bridge.export_local_json('financial')
    assert not r['ok'] and 'disk space' in r['error']
    assert dest.read_text(encoding='utf-8') == 'existing'
    assert store.read() == before
