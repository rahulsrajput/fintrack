import copy
import json
import threading
import time
from pathlib import Path

import httpx
import pytest

from ai import targeted_import as target
from ai.gemini import AIError
from main import Bridge
from masking import service
from masking.privacy_validator import validate_sanitized_pdf
from storage.json_storage import JsonStorage
from storage.payslip_sync import discover
from test_privacy_toggle import sample_pdf


def test_plain_amounts_without_tokens(monkeypatch):
    text=[]
    def inspect(doc,mapping,config,count):
        text.append('\n'.join(p.get_text() for p in doc))
        return validate_sanitized_pdf(doc,mapping,config,count)
    monkeypatch.setattr(service,'validate_sanitized_pdf',inspect)
    r=service.prepare(sample_pdf(),[],mask_numbers=False,automatic_personal=True,plain_payroll=True)
    assert set(r['visible_payroll'].values())=={'40,000','39,000'}
    assert '40,000' in text[0] and '39,000' in text[0]
    assert all(t not in text[0] for t in r['visible_payroll'])
    assert '7391' not in text[0] and '123456789123' not in text[0] and 'Jane Example' not in text[0]
    assert r['placeholder_count']==1
    r=service.prepare(sample_pdf(),[],mask_numbers=True,automatic_personal=True,plain_payroll=True)
    assert r['visible_payroll']=={} and '40,000' not in text[1] and '39,000' not in text[1]


def response(fields):
    return {'company':'Example','month':'November','year':'2026','fields':fields}


def field(name,kind,ref):return {'name':name,'type':kind,'placeholder':ref}


def test_targeted_selection_and_literal_validation():
    mapping={'V001':'40,000','V002':'39,000','V003':'1000','V004':'10000','V005':'2026'}
    raw=response([field('Basic Pay','earning','40000'),field('Basic Pay','earning','40000'),field('PF','deduction','V003'),field('Annual bonus','annual','V004'),field('Net Pay','net','39,000')]);raw['year']='V005'
    r=target.restore_targeted(raw,mapping,{'V001':'40,000','V002':'39,000'},['Basic Pay'])
    assert [(f['name'],f['amount']) for f in r['fields']]==[('Basic Pay',40000),('Net Pay',39000)]
    assert not r['coverage']['missing'] and not r['warnings'] and r['year']=='2026'
    r=target.restore_targeted(response([field('Basic Pay','earning','99999')]),mapping,{'V001':'40,000'},['Basic Pay','PF'])
    assert r['fields']==[{'name':'Basic Pay','type':'earning','amount':99999},{'name':'Net Pay','type':'net','amount':None}]
    assert any('Requested fields' in w for w in r['warnings']) and target.requires_correction(r)


def test_standard_does_not_require_all_placeholders():
    r=target.restore_targeted(response([field('Basic Pay','earning','V001'),field('Net Pay','net','V002'),field('YTD','annual','V003')]),{'V001':'40000','V002':'39000','V003':'100','V004':'2026'}, {}, [])
    assert len(r['fields'])==2 and not r['coverage']['missing']
    assert target.field_names(['earning:basic pay','Net Pay','Basic Pay'])==['basic pay','Net Pay']


class Stream(httpx.SyncByteStream):
    def __init__(self, events): self.events=events
    def __iter__(self):
        for e in self.events:yield ('data: '+json.dumps(e)+'\n\n').encode()


def test_real_gemini_sse_request_and_progress():
    text=json.dumps({'documents':[{'document_id':'DOC_001',**response([field('Net Pay','net','V001')])}]})
    events=[{'candidates':[{'content':{'parts':[{'text':text[:50]}]}}]},{'candidates':[{'content':{'parts':[{'text':text[50:]}]},'finishReason':'STOP'}]}]
    activity=[]
    def reply(req):
        assert 'streamGenerateContent?alt=sse' in str(req.url)
        body=json.loads(req.content);instruction=body['contents'][0]['parts'][0]['text']
        assert '"DOC_001": ["PF"]' in instruction and 'ONLY those exact requested names' in instruction
        return httpx.Response(200,stream=Stream(events))
    with httpx.Client(transport=httpx.MockTransport(reply)) as c:
        r=target.extract_documents('gemini','test-key','gemini-test','',[{'document_id':'DOC_001','pages':['sample'],'fields':['PF']}],lambda *a:activity.append(a),client=c)
    assert r['DOC_001']['fields'][0]['placeholder']=='V001'
    assert activity[0]==('waiting',0,0) and activity[-1][0]=='validating' and activity[-1][2]==2
    assert activity[-1][1]>0


def test_background_job_navigation_safe_storage_and_commit(tmp_path,monkeypatch):
    store=JsonStorage(tmp_path/'state');bridge=Bridge(store);values=store.read();values['fin-import-automation']=json.dumps({'privacy':False,'mask_numbers':False,'batch_size':2,'companies':{'salary':['Basic Pay']}});values['fin-ai-model']=json.dumps('gemini-test');store.write(values);bridge._credentials.set('test-key',False)
    path=tmp_path/'slip.pdf';path.write_bytes(sample_pdf());found,errors=discover([path]);assert not errors;store.register_documents(found);key=found[0]['file_hash']
    started=threading.Event();release=threading.Event()
    def fake(provider,key,model,base,documents,activity):
        assert documents[0]['fields']==['Basic Pay'];activity('receiving',2048,2);started.set();assert release.wait(5)
        return {documents[0]['document_id']:response([field('Basic Pay','earning','40000'),field('Net Pay','net','39000')])}
    monkeypatch.setattr(target,'extract_documents',fake)
    r=bridge.start_payslip_job([{'id':key,'schema':'salary'}]);assert r['ok'],r
    assert started.wait(5)
    try:
        s=bridge.payslip_job_status(r['job_id']);assert s['running'] and s['transport']['bytes']==2048
        assert not bridge.start_payslip_job([{'id':key,'schema':'salary'}])['ok']
        assert not bridge.discard_payslip_job()['ok']
        vals=bridge.load_state()['values'];vals['fin-theme']='dark';assert bridge.save_state(vals)['ok']
    finally:release.set()
    for _ in range(100):
        s=bridge.payslip_job_status(r['job_id'])
        if not s['running']:break
        time.sleep(.02)
    assert not s['running'] and s['results'][0]['ok'],s
    result=s['results'][0];assert result['extraction']['fields'][0]['amount']==40000
    assert result['review_required'] is False
    req={'source':'Example','period':'2026-11','fields':result['extraction']['fields'],'confirmed':True,'expected_record_id':None}
    saved=bridge.commit_targeted_income(result['token'],req);assert saved['ok'],saved
    assert store.read()['fin-theme']=='dark' and store.import_history()[0]['status']=='imported'
    assert not bridge.commit_targeted_income(result['token'],req)['ok']


def test_auto_schema_match_and_fallback():
    raw=sample_pdf()
    prefs={'companies':{'salary':['Basic Pay'],'other':['HRA']},'schema_metadata':{'salary':{'id':'one','name':'Salary','match':'basic   salary'},'other':{'id':'two','name':'Other','match':'Not present'}}}
    assert target.auto_schema_fields(raw,prefs)==['Basic Pay']
    prefs['schema_metadata']['other']['match']='Basic Salary'
    assert target.auto_schema_fields(raw,prefs)==[]
    prefs['schema_metadata']['salary']['match']=''
    assert target.auto_schema_fields(raw,prefs)==['HRA']
    prefs['schema_metadata']['other']['match']='Unmatched'
    assert target.auto_schema_fields(raw,prefs)==[]


def test_schema_metadata_validation(tmp_path):
    from storage.schema_validator import ValidationError
    store=JsonStorage(tmp_path/'data');values=store.read()
    prefs={'companies':{'acme corp':['Basic Pay','Net Pay']},'schema_metadata':{'acme corp':{'id':'acme1','name':'Acme Corp','match':'Acme Corporation'}}}
    values['fin-import-automation']=json.dumps(prefs);store.write(values)
    assert json.loads(store.read()['fin-import-automation'])==prefs
    prefs['schema_metadata']['acme corp']['id']='bad id';values['fin-import-automation']=json.dumps(prefs)
    with pytest.raises(ValidationError):store.write(values)


def test_automatic_save_gate_accepts_partial_schema_and_new_company():
    result={'company':'New employer','month':'December','year':'2025','fields':[{'name':'Basic Pay','type':'earning','amount':40000},{'name':'Net Pay','type':'net','amount':39000}],'coverage':{'missing':[],'uncertain':[]},'warnings':[]}
    assert not target.requires_correction(result)
    assert not target.requires_correction({**result,'warnings':['Requested fields not found: HRA']})
    for change in ({'company':''},{'month':'13'},{'year':'0000'},{'coverage':{'missing':['V002']}},{'fields':[{'name':'Net Pay','type':'net','amount':None}]},{'fields':[{'name':'Basic','type':'earning','amount':40000}]}):
        assert target.requires_correction({**result,**change})
    inconsistent={**result,'fields':result['fields']+[{'name':'Gross','type':'gross','amount':50000},{'name':'Total deductions','type':'deduction_total','amount':2000}]}
    assert not target.requires_correction(inconsistent)
    inconsistent['fields'][-1]['amount']=11000
    assert not target.requires_correction(inconsistent)


def test_real_preimport_preview_reused_and_refreshed(tmp_path,monkeypatch):
    store=JsonStorage(tmp_path/'state');bridge=Bridge(store)
    vals=store.read();vals['fin-ai-model']=json.dumps('gemini-test');vals['fin-import-automation']=json.dumps({'privacy':False,'mask_numbers':False});store.write(vals)
    path=tmp_path/'salary.pdf';path.write_bytes(sample_pdf());found,errors=discover([path]);assert not errors;store.register_documents(found);key=found[0]['file_hash']
    # Preview works without credentials and returns only raster pages, not the restoration map.
    first=bridge.preview_payslip_before_import(key);assert first['ok'] and first['pages'] and 'mapping' not in first and first['placeholder_count']==0
    bridge._credentials.set('test-key',False)
    calls=[];original=target.prepare
    def counted(*a,**kw):calls.append(kw);return original(*a,**kw)
    monkeypatch.setattr(target,'prepare',counted)
    def fake(provider,key,model,base,documents,activity):
        assert documents[0]['pages']==first['pages']
        return {documents[0]['document_id']:response([field('Net Pay','net','39000')])}
    monkeypatch.setattr(target,'extract_documents',fake)
    job=bridge.start_payslip_job([{'id':key,'schema':None}]);assert job['ok'],job
    for _ in range(200):
        status=bridge.payslip_job_status(job['job_id'])
        if not status['running']:break
        time.sleep(.02)
    assert status['results'][0]['ok'] and calls==[]
    assert bridge.discard_payslip_job()['ok']
    # Changing the toggle invalidates the cache and produces different images.
    first=bridge.preview_payslip_before_import(key);calls.clear()
    vals=store.read();prefs=json.loads(vals['fin-import-automation']);prefs['mask_numbers']=True;vals['fin-import-automation']=json.dumps(prefs);store.write(vals)
    def fake_masked(provider,key,model,base,documents,activity):
        assert documents[0]['pages']!=first['pages']
        return {documents[0]['document_id']:response([])}
    monkeypatch.setattr(target,'extract_documents',fake_masked)
    job=bridge.start_payslip_job([{'id':key,'schema':None}]);assert job['ok']
    for _ in range(200):
        status=bridge.payslip_job_status(job['job_id'])
        if not status['running']:break
        time.sleep(.02)
    assert len(calls)==1 and calls[0]['mask_numbers'] is True and status['results'][0]['ok']
    assert status['results'][0]['review_required'] and status['results'][0]['review_reason']


def test_additional_pay_reconciliation_and_custom_schema():
    amounts={'V001':'91667','V002':'5950','V003':'100502','V004':'14785','V005':'41250'}
    raw=response([field('Total Pay','gross','V001'),field('Total Dedn','deduction_total','V002'),field('NET PAY','net','V003'),{**field('Arrear Pay','arrears','V004'),'gross_inclusion':'additional','role':'component','period':'arrears'}, {**field('Basic Salary','earning','V005'),'gross_inclusion':'included'}])
    result=target.restore_targeted(raw,amounts,{},['Basic Salary'])
    assert [f['name'] for f in result['fields']]==['NET PAY','Basic Salary']
    assert {f['name'] for f in result['validation_fields']}=={'Total Pay','Total Dedn','Arrear Pay'}
    calc=target.reconciliation(result)
    assert calc['expected']==100502 and calc['additional']==14785 and calc['difference']==0 and calc['matches']
    assert not target.requires_correction(result)
    standard=target.restore_targeted(raw,amounts,{},[])
    assert 'Arrear Pay' in [f['name'] for f in standard['fields']]
    assert not target.requires_correction(standard)
    # An included or unknown amount cannot be used to force reconciliation.
    raw['fields'][3]['gross_inclusion']='included'
    result=target.restore_targeted(raw,amounts,{},[])
    assert target.reconciliation(result)['expected']==85717 and not target.requires_correction(result)
    raw['fields'][3]['gross_inclusion']='unknown'
    assert not target.requires_correction(target.restore_targeted(raw,amounts,{},[]))
    # A subtotal is never added alongside its components.
    raw['fields'][3].update(gross_inclusion='additional',role='subtotal')
    assert not target.requires_correction(target.restore_targeted(raw,amounts,{},[]))
    # Included adjustment does not create a false mismatch for a normal payslip.
    raw['fields'][3].update(gross_inclusion='included',role='component')
    amounts['V003']='85717'
    assert not target.requires_correction(target.restore_targeted(raw,amounts,{},[]))


def test_extra_pay_never_invented_and_unknown_optional_token_is_a_note():
    amounts={'V001':'91667','V002':'5950','V003':'100502','V004':'14785'}
    raw=response([field('Total Pay','gross','V001'),field('Total Dedn','deduction_total','V002'),field('Net Pay','net','V003'),{**field('Arrear Pay','arrears','V999'),'gross_inclusion':'additional','role':'component'}])
    result=target.restore_targeted(raw,amounts,{},[])
    assert not target.requires_correction(result) and target.reconciliation(result)['expected']==85717
    assert any('Could not restore' in w for w in result['warnings'])
    assert 'gross_inclusion' in target.prompt_for([{'document_id':'DOC_001','fields':['Basic Salary']}])


def test_ai_led_visible_amounts_and_pay_period():
    raw=response([field('Basic Salary','earning','47,903'),field('Telephone Allowance','earning','2,787'),field('Internet Allowance','earning','2,787'),field('Total Pay','gross','106452'),field('Total Dedn','deduction_total','5950'),field('NET PAY','net','100502')])
    # The local text parser may omit amounts, and may find the wrong pay period.
    result=target.restore_targeted(raw,{'V001':'2,787'},{'V001':'2,787'},[], '2026-08',mask_numbers=False)
    assert len(result['fields'])==6 and result['pay_period']=='2026-11'
    assert result['fields'][0]['amount']==47903 and result['fields'][1]['amount']==result['fields'][2]['amount']==2787
    assert not result['warnings'] and not target.requires_correction(result)
    raw['fields'][-1]['placeholder']='100501'
    result=target.restore_targeted(raw,{}, {}, [],mask_numbers=False)
    assert not target.reconciliation(result)['matches'] and not target.requires_correction(result)
    # A visible net pay absent from the text layer must still be retained.
    result=target.restore_targeted(response([field('Net Pay','net',70080)]),{}, {}, [],mask_numbers=False)
    assert result['fields'][0]['amount']==70080 and not target.requires_correction(result)


def test_hidden_values_still_require_valid_local_reference():
    mapping={'V001':'39000'}
    result=target.restore_targeted(response([field('Basic','earning','V001'),field('Net Pay','net','V001')]),mapping,{},[],mask_numbers=True)
    assert len(result['fields'])==2 and not target.requires_correction(result)
    for ref in ('V999','39000'):
        result=target.restore_targeted(response([field('Net Pay','net',ref)]),mapping,{},[],mask_numbers=True)
        assert result['fields'][0]['amount'] is None and target.requires_correction(result)
