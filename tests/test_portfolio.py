import tempfile
import unittest
from pathlib import Path
from storage.json_storage import JsonStorage
from storage.schema_validator import dumps, validate, ValidationError
from storage.portfolio import KEY, empty_portfolio
from main import Bridge


def transaction(id='a', **kw):
    return dict(id=id, name='Index fund', category='Mutual fund', date='2026-01-01', type='Contribution', amount=10000, **kw)


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.store=JsonStorage(self.temp.name)
        self.data=empty_portfolio(); self.data['transactions'].append(transaction())
    def save(self):
        state=self.store.read(); state[KEY]=dumps(self.data); self.store.write(state)
    def test_persistence_and_selective_reset(self):
        self.save(); self.assertEqual(validate(JsonStorage(self.temp.name).read())[KEY],self.data)
        self.store.run_recurring(); self.store.clear_selected_data(['settings','expenses'])
        self.assertEqual(validate(self.store.read())[KEY],self.data)
        self.store.clear_selected_data(['investments']); self.assertEqual(validate(self.store.read())[KEY],empty_portfolio())
    def test_reject_over_redemption(self):
        self.data['transactions'].append(dict(transaction('b'),type='Redemption',amount=11000,costBasis=11000))
        with self.assertRaises(ValidationError): self.save()
        self.assertNotIn(KEY,validate(self.store.read()))
    def test_unknown_cost_allowed(self):
        self.data['transactions'].append(dict(transaction('b'),type='Redemption',amount=1000,costBasis=None)); self.save()
        self.assertEqual(validate(self.store.read())[KEY],self.data)
    def test_duplicate_occurrence(self):
        self.data['transactions'][0]['occurrence']='rule@2026-01'; self.data['confirmed']=['rule@2026-01']; self.save()
        self.data['transactions'].append(dict(self.data['transactions'][0],id='b'))
        with self.assertRaises(ValidationError):self.save()
    def test_backup_compatibility(self):
        self.save(); b=Bridge(self.store); backup=dict(version=1,earnings={},expenses=[],budgets=[],categories=['Food'])
        self.assertTrue(b.validate_financial_backup(backup)['ok']); backup.update(version=2,investments=self.data)
        self.assertEqual(b.validate_financial_backup(backup)['backup']['investments'],self.data)
    def test_valuation_validation(self):
        self.data['valuations']=[dict(id='v',name='Index fund',category='Mutual fund',date='2026-02-01',value=-1)]
        with self.assertRaises(ValidationError):self.save()
    def test_recurring_and_target_validation(self):
        self.data['rules']=[dict(id='r',name='Index fund',category='Mutual fund',amount=1000,day=31,start='2026-01-01',end='',enabled=True)]
        self.data['targets']=[dict(id='t',name='Index fund',category='Mutual fund',amount=50000,date='2027-01-01')]
        self.save(); self.assertEqual(validate(self.store.read())[KEY],self.data)
        self.data['rules'][0]['day']=32
        with self.assertRaises(ValidationError):self.save()

    def test_selective_portfolio_clear_keeps_occurrence_tombstone(self):
        self.data['transactions'][0]['occurrence']='rule@2026-01'
        self.data['confirmed']=['rule@2026-01']
        self.data['valuations']=[dict(id='v',name='Index fund',category='Mutual fund',date='2026-02-01',value=10000)]
        self.save()
        self.store.clear_selected_data(['investment_transactions'])
        p=validate(self.store.read())[KEY]
        self.assertEqual(p['transactions'],[])
        self.assertEqual(p['valuations'],[])
        self.assertEqual(p['confirmed'],['rule@2026-01'])
