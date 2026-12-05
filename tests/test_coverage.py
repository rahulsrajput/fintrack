"""Classify the full numeric inventory without treating identifiers as income."""
import json
import pytest
from ai import gemini
from ai.review import needs_review
import updater


def inventory():
    labels = [('Basic Salary','earning'),('Basic Salary — Arrears','arrears'),('Basic Salary — YTD','ytd'),('HRA','earning'),('Travel reimbursement','reimbursement'),('Employer PF','contribution'),('Performance bonus','bonus'),('Projected Tax','annual'),('Monthly Rate','rate'),('Gross Pay','gross'),('PF EE','deduction'),('Total Dedn','deduction'),('Net Pay','net'),('Employee ID','identifier'),('Pay date','date'),('Working days','nonfinancial'),('Unknown','unclassified')]
    labels += [(f'Other component {i}','other') for i in range(18,71)]
    fields = [{'name':name,'type':kind,'placeholder':f'V{i:03d}'} for i,(name,kind) in enumerate(labels,1)]
    mapping = {f'V{i:03d}':str(i*100) for i in range(1,71)}
    mapping['V014']='987654321234'
    return {'company':'Example Employer','month':'November','year':'','fields':fields}, mapping


def test_all_seventy_accounted_for():
    payload,mapping=inventory();r=gemini.restore(payload,mapping,coverage=True)
    c=r['coverage']; assert c['total']==c['classified']==70
    assert c['financial']==66 and len(c['excluded'])==3 and len(c['uncertain'])==1 and not c['missing']
    assert [f['type'] for f in r['fields'][:13]]==['earning','arrears','ytd','earning','reimbursement','contribution','bonus','annual','rate','gross','deduction','deduction_total','net']
    assert '987654321234' not in json.dumps(r)
    assert needs_review(r)


def test_missing_tail_is_visible():
    payload,mapping=inventory();payload['fields']=payload['fields'][:64]
    r=gemini.restore(payload,mapping,coverage=True)
    assert r['coverage']['classified']==64 and r['coverage']['missing']==[f'V{i:03d}' for i in range(65,71)]


@pytest.mark.parametrize('change',['duplicate','unknown'])
def test_bad_placeholder_still_rejected(change):
    payload,mapping=inventory();payload['fields'][-1]['placeholder']='V001' if change=='duplicate' else 'V999'
    with pytest.raises(gemini.AIError):gemini.restore(payload,mapping,coverage=True)


def test_nonmonetary_value_not_restored():
    payload,mapping=inventory();mapping['V018']='25/11/2026'
    r=gemini.restore(payload,mapping,coverage=True)
    assert {'placeholder':'V018','type':'unclassified'} in r['coverage']['uncertain']
    assert '25/11/2026' not in json.dumps(r)


def test_identifier_label_overrides_financial_type():
    payload,mapping=inventory();payload['fields'][13]['type']='other'
    r=gemini.restore(payload,mapping,coverage=True)
    assert {'placeholder':'V014','type':'identifier'} in r['coverage']['excluded']


def test_same_labels_different_columns_retained():
    payload,mapping=inventory();payload['fields'][1]['name']='Basic Salary'
    r=gemini.restore(payload,mapping,coverage=True)
    assert r['fields'][1]['name']=='Basic Salary [V002]'


def test_full_github_url_normalization(tmp_path):
    assert updater.set_config(tmp_path,'https://github.com/rahulsrajput/fintrack.git',True)['repo']=='rahulsrajput/fintrack'
    assert updater.get_config(tmp_path)['repo']=='rahulsrajput/fintrack'
