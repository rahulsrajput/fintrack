"""Automatic save and exception diagnostics against real local storage/masking."""
import json
from unittest.mock import patch
import pymupdf
import pytest
from ai import providers
from main import Bridge
from storage import JsonStorage


def synthetic_payroll(path):
    with pymupdf.open() as doc:
        page=doc.new_page(width=650,height=500)
        for i,(label,value) in enumerate([('Basic Salary','40,000'),('Gross Pay','40,000'),('PF','1,000'),('Net Pay','39,000'),('Pay year','2026')]):
            page.insert_text((35,50+i*32),label,fontsize=11)
            page.insert_text((320,50+i*32),value,fontsize=11)
        path.write_bytes(doc.tobytes())


def prepared(tmp_path, privacy=False, income=False, exception=None):
    folder=tmp_path/'pdfs';folder.mkdir();synthetic_payroll(folder/'synthetic.pdf')
    store=JsonStorage(tmp_path/'state');state=store.read()
    records=json.loads(state['fin-records-v1'])
    if exception!='company':
        records['earnings']['Employer']={'id':'source','color':'blue','netKey':'net','columns':[],'labels':{},'rows':[{'period':'2026-11' if exception=='conflict' else '2026-10','_record_id':'old','net':39000}]}
    prefs={'privacy':privacy,'income':income,'selection':'custom' if exception=='custom' else 'essential'}
    state.update({'fin-records-v1':json.dumps(records),'fin-import-automation':json.dumps(prefs),'fin-payslip-folder':str(folder),'fin-ai-model':json.dumps('gemini-test')});store.write(state)
    bridge=Bridge(store);assert bridge.set_ai_key('synthetic-key')['ok'];row=bridge.sync_payslips()['history'][0]
    preview=bridge.prepare_masked_preview(row['file_hash']);assert preview['ok'],preview;t=preview['token']
    assert preview['placeholder_count']==5
    approval=bridge.approve_masked_preview(t) if privacy else bridge.approve_automatic_preview(t,'gemini','');assert approval['ok']
    fields=[{'name':n,'type':k,'placeholder':f'V{i:03d}'} for i,(n,k) in enumerate([('Basic Salary','earning'),('Gross Pay','gross'),('PF','deduction'),('Net Pay','net'),('Pay year','date')],1)]
    if exception=='coverage':fields.pop()
    if exception=='reconcile':fields[2]['type']='nonfinancial'
    raw={'company':'Employer','month':'November','year':'' if exception=='period' else 'V005','fields':fields}
    with patch.object(providers,'extract',return_value=raw):
        result=bridge.extract_income(t);assert result['ok'],result
    return bridge,store,t


@pytest.mark.parametrize('privacy,income',[(False,False),(True,False),(False,True),(True,True)])
def test_approval_combinations(tmp_path,privacy,income):
    b,s,t=prepared(tmp_path,privacy,income)
    status=b.income_save_status(t,True);assert status['eligible'],status
    result=b.auto_save_income(t,False,True)
    if income:
        assert not result['saved'] and 'Manual' in result['reason']
        assert s.import_history()[0]['status']=='pending'
        result=b.auto_save_income(t,True,True)
    assert result['saved'],result
    assert s.import_history()[0]['status']=='imported'
    assert json.loads(s.read()['fin-records-v1'])['earnings']['Employer']['rows'][-1]['net']==39000
    assert not b.auto_save_income(t,False,True)['saved']


@pytest.mark.parametrize('exception,reason',[('company','existing income source'),('period','pay period'),('conflict','already exists'),('custom','field selection'),('coverage','placeholders'),('reconcile','reconciled')])
def test_exceptions_report_why(tmp_path,exception,reason):
    b,s,t=prepared(tmp_path,exception=exception)
    status=b.income_save_status(t,True);assert not status['eligible'] and reason in status['reason'],status
    result=b.auto_save_income(t,False,True);assert not result['saved'] and reason in result['reason'],result
    assert s.import_history()[0]['status']=='pending'
