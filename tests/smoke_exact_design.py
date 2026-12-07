"""Chromium smoke test for the actual Portfolio-Aligned frontend and local storage.
Run: python tests/smoke_exact_design.py (CHROMIUM_PATH may select installed Chromium).
The import bridge is mocked for the AI-only test: no private PDF or API request is sent.
"""
import json, os, sys, tempfile, datetime
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from main import Bridge
from storage.json_storage import JsonStorage
from storage.schema_validator import validate, dumps
from playwright.sync_api import sync_playwright

with tempfile.TemporaryDirectory() as folder, sync_playwright() as p:
    store=JsonStorage(folder); bridge=Bridge(store)
    browser=p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH') or None,headless=True,args=['--no-sandbox'])
    errors=[];page=browser.new_page(viewport={'width':1200,'height':900},reduced_motion='reduce');page.on('pageerror',lambda e:errors.append(str(e)));page.set_default_timeout(8000)
    def open_ui():
        page.goto('about:blank');root=Path(__file__).resolve().parents[1]/'frontend'; html=(root/'portfolio.html').read_text(encoding='utf-8').replace('<script src="desktop.js"></script>','<script>'+(root/'desktop.js').read_text(encoding='utf-8')+'</script>'); page.set_content(html);page.evaluate('methods=>{window.pywebview={api:Object.fromEntries(methods.map(k=>[k,(...a)=>window["python_"+k](...a)]))};window.dispatchEvent(new Event("pywebviewready"));}',methods);page.wait_for_function("document.querySelector('#disk-status').textContent.includes('Saved locally') || document.querySelector('#disk-status').textContent.includes('Unable')"); assert 'Saved locally' in page.locator('#disk-status').inner_text(),(page.locator('#main').inner_text(),errors)
    methods=['run_recurring','load_state','save_state','get_import_history','ai_key_status','update_settings','report_ui_error','clear_selected_data','validate_financial_backup']
    for k in methods:page.expose_function('python_'+k,getattr(bridge,k))
    # Real local preparation, background job, status polling and persistence;
    # deterministic mock at the provider transport boundary only.
    from test_masking import sample
    from storage.payslip_sync import discover
    from ai import targeted_import as target
    import time
    pdf_dir=Path(folder)/'slips';pdf_dir.mkdir();pdf=pdf_dir/'First.pdf';sample(pdf)
    pdf2=pdf_dir/'Second.pdf';sample(pdf2,pages=2)
    requests=[]
    vals=store.read();vals['fin-ai-model']=json.dumps('gemini-test');store.write(vals)
    bridge._credentials.set('test-key',False)
    def select_files():
        found,errors=discover([pdf,pdf2]);counts,history=store.register_documents(found)
        return dict(ok=True,counts=counts,history=history,errors=errors,selected_hashes=[f['file_hash'] for f in found])
    def extract(provider,key,model,base,documents,activity):
        requests.append([d['fields'] for d in documents]);d=datetime.date.today();activity('receiving',2048,2);time.sleep(3)
        return {x['document_id']:{'company':f'Example {i+1}','year':'2025' if i==0 else '', 'month':'Dec' if i==0 else '01/2026','fields':[{'name':'Basic Salary','type':'earning','placeholder':'40,000'},{'name':'Net Pay','type':'net','placeholder':'39,000'}]} for i,x in enumerate(documents)}
    target.extract_documents=extract
    page.expose_function('python_select_income_pdfs',select_files);methods.append('select_income_pdfs')
    for k in ['start_payslip_job','payslip_job_status','discard_payslip_job','targeted_preview','preview_payslip_before_import','commit_targeted_income']:
        page.expose_function('python_'+k,getattr(bridge,k));methods.append(k)
    open_ui()
    print('Startup OK',flush=True)
    def saved():page.wait_for_function("!document.querySelector('#modal').open && document.querySelector('#disk-status').textContent.includes('Saved locally')")
    page.get_by_role('button',name='Create source',exact=True).click();page.locator('#sn').fill('Salary');page.locator('#sf').fill('Basic Pay, Net Pay');page.locator('#sa').fill('Net Pay');page.get_by_role('button',name='Save',exact=True).click();saved()
    page.get_by_role('button',name='Add income',exact=True).first.click();page.locator('#iv0').fill('40000');page.locator('#iv1').fill('55000');page.get_by_role('button',name='Save income',exact=True).click();saved()
    assert next(iter(validate(store.read())['fin-records-v1']['earnings'].values()))['rows'][0]['period']==datetime.date.today().isoformat()[:7]
    print('Income OK',flush=True)
    page.locator('#nav').get_by_role('button',name='Expenses',exact=True).click();page.locator('#ea').fill('500');page.locator('#em').fill('Groceries');page.get_by_role('button',name='Add expense',exact=True).click();saved()
    assert validate(store.read())['fin-records-v1']['expenses'][0]['amount']==500
    print('Expense OK',flush=True)
    page.locator('#nav').get_by_role('button',name='Investments',exact=True).click();page.get_by_role('button',name='Add investment',exact=True).first.click();page.locator('#iname').fill('Index fund');page.locator('#iamount').fill('10000');page.get_by_role('button',name='Save investment',exact=True).click();saved()
    assert validate(store.read())['fin-investments-v1']['transactions'][0]['amount']==10000
    page.get_by_role('tab',name='Overview').click();page.get_by_role('button',name='Update value',exact=True).click();page.locator('#val-amount').fill('11000');page.get_by_role('button',name='Save valuation',exact=True).click();saved()
    print('Investment OK',flush=True)
    page.locator('#nav').get_by_role('button',name='Summary',exact=True).click();assert '55,000' in page.locator('#main').inner_text();assert '10,000' in page.locator('#main').inner_text();assert '44,500' in page.locator('#main').inner_text(),page.locator('#main').inner_text()
    page.locator('#theme').click();saved();assert store.read()['fin-theme']=='dark'
    open_ui();assert page.locator('html').evaluate('e=>e.classList.contains("dark")');assert '55,000' in page.locator('#main').inner_text()
    page.locator('#nav').get_by_role('button',name='Payslip history',exact=True).click();assert 'No matching documents' in page.locator('#main').inner_text()
    page.locator('#nav').get_by_role('button',name='Settings',exact=True).click();page.get_by_role('button',name='Masking values',exact=True).click();page.locator('#mask').fill('Private Example');page.get_by_role('button',name='Add value',exact=True).click();saved();assert validate(store.read())['fin-sensitive-values']==['Private Example']
    page.locator('#mask').fill('Long configured value ' * 8);page.get_by_role('button',name='Add value',exact=True).click();saved()
    page.get_by_role('button',name='Reveal',exact=True).click()
    for width in (1200,900,720):
        page.set_viewport_size({'width':width,'height':900})
        assert page.locator('.mask-actions').last.evaluate("e=>{const [a,b]=[...e.children].map(x=>x.getBoundingClientRect());return Math.abs(a.top-b.top)<1 && b.right<=e.closest('.listrow').getBoundingClientRect().right}")
    page.set_viewport_size({'width':1200,'height':900})
    page.get_by_role('button',name='Hide',exact=True).click()
    page.get_by_role('switch',name='maskNumbers',exact=True).click();saved()
    assert json.loads(store.read()['fin-import-automation'])['mask_numbers'] is False
    # Both privacy modes and calendar month/year selection.
    page.get_by_role('button',name='View example',exact=True).click()
    assert page.locator('#modal').evaluate("e=>Math.abs(e.getBoundingClientRect().height-520)<2")
    assert page.locator('#modal .modalfoot').evaluate("e=>Math.abs(e.getBoundingClientRect().bottom-e.closest('dialog').getBoundingClientRect().bottom)<3")
    assert 'V003 72,000' not in page.locator('#modal').inner_text()
    assert '72,000' in page.locator('#modal').inner_text()
    page.get_by_role('button',name='Done',exact=True).click();saved()
    page.get_by_role('button',name='Slip schemas',exact=True).click()
    page.get_by_role('button',name='New schema',exact=True).click();page.locator('#nn').fill('Custom salary');page.locator('#nm').fill('Company Match XYZ');page.locator('#nf').fill('Basic Salary, Net Pay');page.locator('#modal').get_by_role('button',name='Create schema',exact=True).click();saved()
    assert json.loads(store.read()['fin-import-automation'])['companies']['custom salary']==['Basic Salary','Net Pay']
    assert page.get_by_role('button',name='Custom salary · 2',exact=True).is_visible()
    assert page.locator('#scm').input_value()=='Company Match XYZ'
    page.locator('#scf').fill('HRA, PF');page.get_by_role('button',name='Add',exact=True).click();saved()
    assert page.locator('.chips .chip').count()==4
    page.get_by_role('button',name='Remove HRA',exact=True).click();saved()
    page.get_by_role('button',name='Remove PF',exact=True).click();saved()
    page.locator('#scm').fill('Unique Company Name');page.get_by_role('button',name='Save schema',exact=True).click();saved()
    assert json.loads(store.read()['fin-import-automation'])['schema_metadata']['custom salary']['match']=='Unique Company Name'
    open_ui();page.locator('#nav').get_by_role('button',name='Settings',exact=True).click();page.get_by_role('button',name='Slip schemas',exact=True).click()
    assert page.locator('#scn').input_value()=='Custom salary' and page.locator('#scm').input_value()=='Unique Company Name'
    assert page.locator('.chips .chip').count()==2

    page.locator('#nav').get_by_role('button',name='Earnings',exact=True).click();page.locator('#from').click();page.get_by_label('Calendar year',exact=True).select_option('2024');page.locator('#cal').get_by_role('button',name='Previous year',exact=True).click();assert page.locator('#cal').is_visible() and page.get_by_label('Calendar year',exact=True).input_value()=='2023';page.locator('#cal').get_by_role('button',name='Next year',exact=True).click();assert page.get_by_label('Calendar year',exact=True).input_value()=='2024';page.locator('#cal').get_by_role('button',name='Jan',exact=True).click();assert page.locator('#from').inner_text()=='Jan 2024'
    page.locator('#nav').get_by_role('button',name='Expenses',exact=True).click();page.locator('#ed').click();page.get_by_label('Calendar year',exact=True).select_option('2025');page.get_by_label('Calendar month',exact=True).select_option('2');page.locator('#cal').get_by_role('button',name='Previous month',exact=True).click();assert page.get_by_label('Calendar month',exact=True).input_value()=='1';page.locator('#cal').get_by_role('button',name='Next month',exact=True).click();assert page.get_by_label('Calendar month',exact=True).input_value()=='2';page.locator('#cal').get_by_role('button',name='15',exact=True).click();assert '15 Mar 2025' in page.locator('#ed').inner_text()
    page.locator('#nav').get_by_role('button',name='Settings',exact=True).click();page.get_by_role('button',name='Data & backup',exact=True).click();page.get_by_role('button',name='Choose data to clear',exact=True).click();assert page.locator('#modal button[type=submit]').is_disabled();page.locator('input[name=clear][value=expenses]').check();assert page.locator('#modal button[type=submit]').is_disabled();page.locator('#clearconfirm').check();assert page.locator('#modal button[type=submit]').is_enabled();page.get_by_role('button',name='Cancel',exact=True).click()
    # Two PDFs with one custom and one standard schema. Navigate away during live extraction.
    page.get_by_role('button',name='Import preferences',exact=True).click()
    page.locator('#batch-size').evaluate("e=>{e.value='2';e.dispatchEvent(new Event('change'))}");saved()
    page.locator('#nav').get_by_role('button',name='Import',exact=True).click();page.locator('#drop').click();page.wait_for_function("document.querySelector('#main').textContent.includes('First.pdf') && document.querySelector('#main').textContent.includes('Second.pdf')")
    page.locator('select[aria-label="Slip schema"]').first.evaluate("e=>{e.value=[...e.options][2].value;e.dispatchEvent(new Event('change'))}")
    page.get_by_role('button',name='Preview',exact=True).first.click()
    page.locator('#preview-content img').first.wait_for(state='visible')
    assert not requests and page.locator('#preview-content img').count()==1
    page.locator('#preview-file').evaluate("e=>{e.value=e.options[1].value;e.dispatchEvent(new Event('change'))}")
    page.wait_for_function("document.querySelectorAll('#preview-content img').length===2")
    assert not requests
    page.get_by_role('button',name='Done',exact=True).click();saved()
    page.get_by_role('button',name='Process 2 PDFs',exact=True).click()
    page.wait_for_function("document.querySelector('#process-transport')?.textContent.includes('2.0 KiB received')")
    assert '0 of 2 processed' in page.locator('#process-count').inner_text()
    assert page.locator('#process-docs').get_by_text('Extracting',exact=True).count()==2
    page.locator('#nav').get_by_role('button',name='Expenses',exact=True).click()
    assert page.locator('#main').get_by_role('heading',name='Expenses',exact=True).is_visible()
    page.locator('#ea').fill('75');page.locator('#em').fill('Tea');page.get_by_role('button',name='Add expense',exact=True).click();saved()
    page.locator('#nav').get_by_role('button',name='Import',exact=True).click()
    page.wait_for_function("document.querySelector('#main').textContent.includes('2 payslips extracted')")
    assert any(x['merchant']=='Tea' for x in validate(store.read())['fin-records-v1']['expenses'])
    print('Navigation and live extraction activity OK',flush=True)
    assert not page.locator('#modal').is_visible()
    assert json.loads(store.read()['fin-import-automation'])['privacy'] is False
    assert len(requests)==1 and requests[0]==[["Basic Salary","Net Pay"],[]],requests
    assert page.get_by_role('button',name='Save all (2)',exact=True).is_enabled()
    page.get_by_role('button',name='Edit',exact=True).first.click()
    assert page.locator('#rconfirm').count()==0
    assert page.locator('#rm').inner_text()=='Dec 2025'
    page.locator('#rm').click();page.locator('#cal').get_by_role('button',name='Previous year',exact=True).click();assert page.get_by_label('Calendar year',exact=True).input_value()=='2024';page.locator('#cal').get_by_role('button',name='Next year',exact=True).click();page.locator('#cal').get_by_role('button',name='Dec',exact=True).click();assert page.locator('#rm').inner_text()=='Dec 2025'
    page.get_by_role('button',name='Save changes',exact=True).click();saved()
    assert page.get_by_role('button',name='Save all (2)',exact=True).is_enabled()
    page.get_by_role('button',name='Save all (2)',exact=True).click();page.wait_for_function("document.querySelector('#main').textContent.includes('Save all (0)') && [...document.querySelectorAll('#main .badge')].filter(e=>e.textContent==='Saved').length===2")
    assert all(row['status']=='imported' for row in store.import_history())
    imported=validate(store.read())['fin-records-v1']['earnings'];assert set(imported)=={'Salary','Example 1','Example 2'};assert imported['Example 1']['rows'][0]['period']=='2025-12' and imported['Example 2']['rows'][0]['period']=='2026-01'
    print('Multi-PDF import (real masking and persistence, mocked AI response) OK',flush=True)
    # A custom-schema result and a standard result for new companies auto-save.
    def sample_arrears(path,pages):
        import pymupdf
        with pymupdf.open() as doc:
            for _ in range(pages):
                pg=doc.new_page()
                for j,(label,value) in enumerate([('Basic Salary','41,250'),('Total Pay','91,667'),('Total Dedn','5,950'),('Arrear Pay','14,785'),('Net Pay','1,00,502')]):
                    pg.insert_text((50,70+j*30),label);pg.insert_text((250,70+j*30),value)
            path.write_bytes(doc.tobytes())
    pdf=pdf_dir/'Auto.pdf';sample_arrears(pdf,3)
    pdf2=pdf_dir/'Auto2.pdf';sample_arrears(pdf2,4)
    def auto_extract(provider,key,model,base,documents,activity):
        return {x['document_id']:{'company':f'Automatic {i+1}','year':'2025','month':'11','fields':[{'name':'Basic Salary','type':'earning','placeholder':'47,903','gross_inclusion':'included'},{'name':'Total Pay','type':'gross','placeholder':'91,667'},{'name':'Total Dedn','type':'deduction_total','placeholder':'5,950'},{'name':'Arrear Pay','type':'arrears','placeholder':'14,785','gross_inclusion':'additional','role':'component'},{'name':'Net Pay','type':'net','placeholder':'1,00,502' if i==0 else '1,00,501'}]} for i,x in enumerate(documents)}
    target.extract_documents=auto_extract
    page.get_by_role('button',name='Back to upload',exact=True).click();saved()
    page.locator('#nav').get_by_role('button',name='Settings',exact=True).click();page.get_by_role('button',name='Import preferences',exact=True).click()
    page.get_by_role('switch',name='autoSave',exact=True).click();saved()
    page.get_by_role('button',name='Slip schemas',exact=True).click();page.locator('#scf').fill('Optional Allowance');page.get_by_role('button',name='Add',exact=True).click();saved()
    page.locator('#nav').get_by_role('button',name='Import',exact=True).click();page.locator('#drop').click()
    page.wait_for_function("document.querySelector('#main').textContent.includes('Auto.pdf') && document.querySelector('#main').textContent.includes('Auto2.pdf')")
    page.locator('select[aria-label="Slip schema"]').first.evaluate("e=>{e.value=[...e.options][2].value;e.dispatchEvent(new Event('change'))}")
    page.get_by_role('button',name='Process 2 PDFs',exact=True).click()
    page.wait_for_function("document.querySelector('#main').textContent.includes('Save all (0)') && [...document.querySelectorAll('#main .badge')].filter(e=>e.textContent==='Saved').length===2")
    assert not page.locator('#modal').is_visible()
    assert {'Automatic 1','Automatic 2'}<=set(validate(store.read())['fin-records-v1']['earnings'])
    assert page.get_by_text('Net pay reconciled',exact=True).count()==1
    assert page.get_by_text('Pay calculation differs',exact=True).count()==1
    page.get_by_text('Net pay reconciled',exact=True).first.click()
    assert page.get_by_text('Arrear Pay',exact=True).first.is_visible()
    assert page.get_by_text('₹1,00,502',exact=True).first.is_visible()
    print('Auto-save with actual arrear values, standard and custom schema OK',flush=True)
    # Two different PDFs target the already-imported periods. Neither may overwrite automatically.
    pdf=pdf_dir/'Duplicate.pdf';sample_arrears(pdf,5)
    pdf2=pdf_dir/'Duplicate2.pdf';sample_arrears(pdf2,6)
    page.get_by_role('button',name='Back to upload',exact=True).click();saved()
    page.locator('#drop').click();page.wait_for_function("document.querySelector('#main').textContent.includes('Duplicate.pdf') && document.querySelector('#main').textContent.includes('Duplicate2.pdf')")
    page.get_by_role('button',name='Process 2 PDFs',exact=True).click()
    page.wait_for_function("document.querySelectorAll('#main button').length && [...document.querySelectorAll('#main .badge')].filter(e=>e.textContent==='Duplicate').length===2")
    assert not page.locator('#modal').is_visible()
    assert page.get_by_role('button',name='Save all (0)',exact=True).is_disabled()
    assert len([r for r in store.import_history() if r['status']=='imported'])==4
    page.get_by_role('button',name='Replace',exact=True).first.click();assert page.locator('#replace-confirm').is_visible();page.get_by_role('button',name='Cancel',exact=True).click()
    print('Duplicate replacement still requires explicit confirmation',flush=True)
    assert not errors,errors
    print('Persistence, Summary, theme, history, masking OK',flush=True)
    browser.close()
