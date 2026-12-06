"""Bridge-level tests with synthetic state and mocked providers, no real PDF or API key."""
import json
from threading import RLock
from unittest.mock import Mock

import pytest

from ai import providers
from main import Bridge


@pytest.fixture
def bridge():
    b = object.__new__(Bridge)
    state = {'fin-ai-provider': 'gemini', 'fin-ai-model': json.dumps('gemini-test'),
             'fin-import-automation': json.dumps({'privacy': True, 'income': False})}
    b._store = Mock()
    b._store.read.side_effect = lambda: dict(state)
    b._preview_lock = RLock()
    b._batch_previews = {}
    b._preview = None
    b._credentials = Mock()
    b._credentials.get.return_value = 'synthetic-key'
    b._verify_preview = Mock()
    return b, state


def preview(b, token='t'):
    scope, model, workflow = b._approval_context()
    return {'token': token, 'approved': True, 'approved_scope': scope, 'approved_model': model,
            'approved_workflow': workflow, 'pages': ['synthetic-image'], 'mapping': {'V001': '100'}}


@pytest.mark.parametrize('setting,value', [('fin-ai-model', json.dumps('gemini-other')), ('fin-import-automation', json.dumps({'privacy': False, 'income': False})), ('fin-ai-provider', 'openai')])
def test_stale_single_approval_never_sends(bridge, monkeypatch, setting, value):
    b, state = bridge
    b._preview = preview(b)
    state[setting] = value
    call = Mock()
    monkeypatch.setattr(providers, 'extract', call)
    assert not b.extract_income('t')['ok']
    b._verify_preview.assert_not_called()
    call.assert_not_called()


def test_stale_batch_approval_never_sends(bridge, monkeypatch):
    b, state = bridge
    b._batch_previews['t'] = preview(b)
    state['fin-ai-model'] = json.dumps('gemini-other')
    call = Mock()
    monkeypatch.setattr(providers, 'extract_batch', call)
    result = b.extract_income_batch(['t'])
    assert result['ok'] and not result['results']['t']['ok']
    call.assert_not_called()


def test_successful_batch_is_not_resent(bridge, monkeypatch):
    b, _ = bridge
    b._batch_previews['t'] = preview(b)
    ids = []
    def extract(provider, key, model, docs, base):
        ids.extend(doc for doc, _ in docs)
        return {doc: {'company': 'Example', 'month': 'November', 'year': '',
                      'fields': [{'name': 'Net Pay', 'type': 'net', 'placeholder': 'V001'}]} for doc, _ in docs}
    call = Mock(side_effect=extract)
    monkeypatch.setattr(providers, 'extract_batch', call)
    first = b.extract_income_batch(['t'])
    assert first['results']['t']['ok']
    assert b.extract_income_batch(['t'])['results'] == first['results']
    call.assert_called_once()
    b._batch_previews['u'] = preview(b, 'u')
    assert b.extract_income_batch(['t', 'u'])['results']['u']['ok']
    assert len(ids) == len(set(ids)) == 2
    assert call.call_count == 2


def test_successful_single_is_not_resent(bridge, monkeypatch):
    b, _ = bridge
    b._preview = {**preview(b), 'extracted': True}
    call = Mock()
    monkeypatch.setattr(providers, 'extract', call)
    assert not b.extract_income('t')['ok']
    call.assert_not_called()
