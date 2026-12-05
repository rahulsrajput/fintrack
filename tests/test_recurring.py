import tempfile
import unittest
from datetime import date
from unittest.mock import patch
from storage import JsonStorage
from storage.schema_validator import validate,encode
from main import Bridge

class RecurringTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.store=JsonStorage(self.tmp.name)
    def state(self): return validate(self.store.read())
    def rule(self,**kwargs):
        s=self.state(); r={'id':'rent','name':'Rent','amount':10000,'category':'Bills','via':'UPI','day':31,'start':'2024-01-01','end':'','enabled':True,**kwargs};s['fin-recurring-v1'].append(r); self.store.write(encode(s));return r
    def run_at(self,day): return self.store.run_recurring(date.fromisoformat(day))[0]
    def edit(self,day,**kwargs):
        s=self.state();s['fin-recurring-v1'][0].update(kwargs)
        with patch('storage.json_storage.date') as clock:
            clock.today.return_value=date.fromisoformat(day);self.store.write(encode(s))
    def test_catchup_leap_and_clamp(self):
        self.rule(); rows=self.run_at('2024-04-30');self.assertEqual([r['date'] for r in rows],['2024-01-31','2024-02-29','2024-03-31','2024-04-30'])
    def test_future_not_generated(self):
        self.rule(start='2026-01-01');self.assertEqual(self.run_at('2025-12-31'),[]);self.assertEqual(self.run_at('2026-01-30'),[])
    def test_start_end_inclusive(self):
        self.rule(start='2024-01-31',end='2024-02-29');self.assertEqual(len(self.run_at('2025-01-01')),2)
    def test_midmonth_start(self):
        self.rule(day=5,start='2024-01-06');self.assertEqual([r['date'] for r in self.run_at('2024-02-05')],['2024-02-05'])
    def test_disabled(self):
        self.rule(enabled=False);self.assertEqual(self.run_at('2024-05-31'),[])
    def test_reopen_and_delete(self):
        self.rule(); self.run_at('2024-02-29');s=self.state();s['fin-records-v1']['expenses'].pop();self.store.write(encode(s));self.store=JsonStorage(self.tmp.name);self.assertEqual(self.run_at('2024-02-29'),[]);self.assertEqual(len(self.state()['fin-records-v1']['expenses']),1)
    def test_edit_future_only(self):
        self.rule(); self.run_at('2024-01-31');self.edit('2024-03-01',amount=12000);rows=self.run_at('2024-03-31');self.assertEqual([(r['date'],r['amount']) for r in rows],[('2024-03-31',12000)]);self.assertEqual(self.state()['fin-records-v1']['expenses'][0]['amount'],10000)
    def test_pause_resume(self):
        self.rule();self.run_at('2024-01-31');self.edit('2024-02-01',enabled=False);self.assertEqual(self.run_at('2024-04-30'),[]);self.edit('2024-05-01',enabled=True);self.assertEqual([r['date'] for r in self.run_at('2024-05-31')],['2024-05-31'])
    def test_two_rules_same_date(self):
        self.rule();self.rule(id='internet');self.assertEqual(len(self.run_at('2024-01-31')),2)
    def test_removed_rule(self):
        self.rule();self.run_at('2024-01-31');s=self.state();s['fin-recurring-v1']=[];self.store.write(encode(s));self.assertEqual(self.run_at('2024-02-29'),[]);self.assertEqual(len(self.state()['fin-records-v1']['expenses']),1)
    def test_stale_snapshot_cannot_erase_ledger(self):
        self.rule();old=self.store.read();self.run_at('2024-01-31');self.store.write(old);self.assertEqual(self.run_at('2024-01-31'),[]);self.assertEqual(len(self.state()['fin-records-v1']['expenses']),1)
    def test_interrupted_generation(self):
        self.rule();from storage import json_storage as js
        actual=js.atomic_write
        def fail(path,value):
            if path.name=='settings.json':raise OSError('interrupted')
            return actual(path,value)
        with patch('storage.json_storage.atomic_write',side_effect=fail):
            with self.assertRaises(OSError):self.run_at('2024-01-31')
        self.store=JsonStorage(self.tmp.name);self.assertEqual(self.run_at('2024-01-31'),[]);self.assertEqual(len(self.state()['fin-records-v1']['expenses']),1)
    def test_bridge(self):
        self.rule(start=date.today().replace(day=1).isoformat(),day=1);r=Bridge(self.store).run_recurring();self.assertTrue(r['ok']);self.assertEqual(r['added'],1);self.assertEqual(Bridge(self.store).run_recurring()['added'],0)
