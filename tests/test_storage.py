import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from storage import JsonStorage, ValidationError, BaseStorage
from storage.json_storage import FILES
from storage.schema_validator import validate, encode
from main import Bridge


def legacy_values():
    return {'fin-records-v1':json.dumps({'earnings':{'Company A':{'color':'blue','rows':[{'period':'2026-10','basic':40000,'net':35000}]}},'expenses':[{'date':'2026-10-01','merchant':'Shop','category':'Food','amount':125.25,'via':'UPI','note':''}]}),
            'fin-budgets':json.dumps([{'month':'2026-10','category':'Food','limit':1000}]),'fin-categories':'["Food","Bills"]',
            'fin-sensitive-values':'["Example Name"]','fin-theme':'dark','fin-recurring-v1':json.dumps([{'id':'r1','name':'Internet','amount':500,'category':'Bills','via':'UPI','day':31,'start':'2026-10-01','end':'','enabled':True}])}

class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = JsonStorage(self.root)
    def tearDown(self): self.tmp.cleanup()
    def seed(self):
        state=validate(legacy_values(),upgrade=True)
        self.store.write(encode(state))
        return state
    def read_state(self): return validate(self.store.read())
    def test_empty(self):
        state=self.read_state()
        self.assertEqual(state['fin-records-v1'],{'earnings':{},'expenses':[]})
        self.assertTrue(all((self.root/p).is_file() for p in FILES))
        self.assertIsInstance(self.store,BaseStorage)
    def test_round_trip(self):
        state=self.seed()
        self.assertEqual(validate(JsonStorage(self.root).read()),state)
    def test_migration_retains_phase1_bytes_and_ids(self):
        original=json.dumps({'version':1,'values':legacy_values()}).encode()
        (self.root/'state.json').write_bytes(original)
        a=self.read_state(); b=validate(JsonStorage(self.root).read())
        self.assertEqual(a,b); self.assertEqual((self.root/'state.json').read_bytes(),original)
        self.assertEqual(a['fin-records-v1']['earnings']['Company A']['rows'][0]['net'],35000)
        self.assertEqual(a['fin-records-v1']['expenses'][0]['amount'],125.25)
        self.assertEqual(a['fin-sensitive-values'],['Example Name'])
    def test_reject_secret(self):
        self.assertFalse(Bridge(self.store).save_state({'api-key':'secret'})['ok'])
        self.assertFalse((self.root/'config/storage_config.json').exists())
    def test_corrupt_legacy_not_overwritten(self):
        p=self.root/'state.json'; p.write_text('broken')
        self.assertFalse(Bridge(self.store).load_state()['ok']); self.assertEqual(p.read_text(),'broken')
    def test_corrupt_domain_not_overwritten(self):
        self.seed(); p=self.root/'data/expenses.json'; p.write_text('broken')
        self.assertFalse(Bridge(self.store).save_state(encode(validate({},upgrade=True)))['ok']); self.assertEqual(p.read_text(),'broken')
    def test_missing_domain_fails_closed(self):
        self.seed(); p=self.root/'data/expenses.json'; p.unlink()
        self.assertFalse(Bridge(self.store).load_state()['ok']); self.assertFalse(p.exists())
    def test_invalid_json(self): self.assertFalse(Bridge(self.store).save_state({'fin-budgets':'not json'})['ok'])
    def test_invalid_amount_and_date(self):
        state=self.seed(); base=copy.deepcopy(state)
        for key,value in [('amount',0),('amount',True),('amount','123'),('date','2026-02-30'),('category','Unknown')]:
            state=copy.deepcopy(base); state['fin-records-v1']['expenses'][0][key]=value
            self.assertFalse(Bridge(self.store).save_state(encode(state))['ok'])
        self.assertEqual(self.read_state(),base)
    def test_duplicate_income_month(self):
        s=self.seed(); rows=s['fin-records-v1']['earnings']['Company A']['rows']; r={**rows[0],'_record_id':'different'}; rows.append(r)
        self.assertIn('month',Bridge(self.store).save_state(encode(s))['error'])
    def test_duplicate_record_id(self):
        s=self.seed(); rows=s['fin-records-v1']['expenses']; rows.append(copy.deepcopy(rows[0]))
        self.assertIn('Duplicate record ID',Bridge(self.store).save_state(encode(s))['error'])
    def test_duplicate_budget(self):
        s=self.seed(); s['fin-budgets'].append({**s['fin-budgets'][0],'id':'other'})
        self.assertFalse(Bridge(self.store).save_state(encode(s))['ok'])
    def test_only_changed_domain_rewritten(self):
        s=self.seed(); before={p:(self.root/p).stat().st_mtime_ns for p in FILES}
        s['fin-records-v1']['expenses'][0]['amount']=500
        self.store.write(encode(s)); after={p:(self.root/p).stat().st_mtime_ns for p in FILES}
        self.assertEqual({p for p in FILES if before[p]!=after[p]},{'data/expenses.json'})
    def test_column_null_and_source_rename(self):
        s=self.seed(); source=s['fin-records-v1']['earnings'].pop('Company A'); source['columns'].append('bonus'); source['rows'][0]['bonus']=None
        s['fin-records-v1']['earnings']['Renamed']=source; self.store.write(encode(s))
        result=self.read_state()['fin-records-v1']['earnings']['Renamed']; self.assertEqual(result,source)
        self.assertEqual(result['id'],source['id']); self.assertIsNone(result['rows'][0]['bonus'])
    def test_recover_interrupted_multifile_commit(self):
        s=self.seed(); s['fin-records-v1']['expenses'][0]['amount']=999; s['fin-theme']='light'
        from storage import json_storage as js
        actual=js.atomic_write
        def fail(path,value):
            if path.name=='settings.json': raise OSError('simulated interruption')
            return actual(path,value)
        with patch('storage.json_storage.atomic_write',side_effect=fail):
            self.assertFalse(Bridge(self.store).save_state(encode(s))['ok'])
        self.assertTrue(self.store.journal.exists())
        self.assertEqual(validate(JsonStorage(self.root).read()),s)
        self.assertFalse(self.store.journal.exists())
    def test_recover_interrupted_migration(self):
        (self.root/'state.json').write_text(json.dumps({'version':1,'values':legacy_values()}))
        from storage import json_storage as js
        actual=js.atomic_write
        def fail(path,value):
            if path.name=='income.json': raise OSError('simulated interruption')
            return actual(path,value)
        with patch('storage.json_storage.atomic_write',side_effect=fail):
            self.assertFalse(Bridge(self.store).load_state()['ok'])
        self.assertTrue(self.store.journal.exists()); self.assertEqual(self.read_state()['fin-records-v1']['expenses'][0]['amount'],125.25)
    def test_restore_previous_snapshot(self):
        first=self.seed(); next_state=copy.deepcopy(first); next_state['fin-theme']='light'; self.store.write(encode(next_state))
        (self.root/'data/expenses.json').write_text('broken')
        self.store.restore_last_good(); self.assertEqual(self.read_state(),first)
        self.assertTrue(list((self.root/'backups').glob('before_restore_*')))
    def test_backup_validation_no_mutation(self):
        s=self.seed(); original=legacy_values(); data=json.loads(original['fin-records-v1']); backup={'version':1,**data,'budgets':json.loads(original['fin-budgets']),'categories':json.loads(original['fin-categories'])}
        result=Bridge(self.store).validate_financial_backup(backup); self.assertTrue(result['ok']); self.assertIn('id',result['backup']['expenses'][0]); self.assertEqual(self.read_state(),s)
        backup['expenses'][0]['amount']=-1; self.assertFalse(Bridge(self.store).validate_financial_backup(backup)['ok'])
    def test_reject_invalid_journal(self):
        self.seed(); self.store.journal.write_text(json.dumps({'schema_version':2,'changes':{'../bad.json':{}}}))
        self.assertFalse(Bridge(self.store).load_state()['ok']); self.assertFalse((self.root.parent/'bad.json').exists())
    def test_reserved_files_preserved(self):
        s=self.seed(); p=self.root/'data/documents.json'; p.write_text(json.dumps({'schema_version':2,'data':[{'document_id':'future'}]})); s['fin-theme']='light'; self.store.write(encode(s)); self.assertEqual(json.loads(p.read_text())['data'],[{'document_id':'future'}])
    def test_repeated_save_is_noop(self):
        s=self.seed(); before={p:(self.root/p).stat().st_mtime_ns for p in FILES}; self.store.write(encode(s)); self.assertEqual(before,{p:(self.root/p).stat().st_mtime_ns for p in FILES})

if __name__=='__main__': unittest.main()
