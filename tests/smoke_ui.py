"""Optional Chromium smoke test of the real UI + Python storage bridge.
Not a native Windows WebView2 test. Requires playwright and a Chromium binary.
Run: python tests/smoke_ui.py (from project directory).
"""
import json
import os
import sys
import tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from main import Bridge
from storage import JsonStorage
from storage.schema_validator import validate
from playwright.sync_api import sync_playwright


with tempfile.TemporaryDirectory() as directory, sync_playwright() as p:
    storage=JsonStorage(directory)
    bridge=Bridge(storage)
    from ai import gemini
    gemini.test_connection=lambda *args: None
    def fake_extract(key,model,pages,comprehensive=False):
        assert key=="mock-key" and pages
        if comprehensive:
            from test_comprehensive import response30
            return response30()
        return {"company":"Example Employer","month":"November","year":"","fields":[{"name":"Basic Salary","placeholder":"V001","type":"earning"},{"name":"Net Pay","placeholder":"V002","type":"net"}]}
    gemini.extract=fake_extract
    browser=p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH') or None,headless=True,args=['--no-sandbox'])
    errors=[]
    html=(Path(__file__).resolve().parents[1]/'frontend'/'index.html').read_text(encoding='utf-8')
    def open_ui():
        page=browser.new_page(viewport={'width':1200,'height':900})
        page.on('pageerror',lambda err:errors.append(str(err)))
        page.expose_function('updateSettingsPython',bridge.update_settings)
        page.expose_function('saveUpdatePython',bridge.save_update_settings)
        page.expose_function('checkUpdatePython',bridge.check_updates)
        page.expose_function('downloadUpdatePython',bridge.download_update)
        page.expose_function('setKeyPython',bridge.set_ai_key)
        page.expose_function('keyStatusPython',bridge.ai_key_status)
        page.expose_function('testAIPython',bridge.test_ai_connection)
        page.expose_function('extractPython',bridge.extract_income)
        page.expose_function('commitIncomePython',bridge.commit_income_import)
        page.expose_function('clearKeyPython',bridge.clear_ai_key)
        page.expose_function('loadFromPython',bridge.load_state)
        page.expose_function('clearDataPython',bridge.clear_selected_data)
        page.expose_function('historyPython',bridge.get_import_history)
        page.expose_function('previewPython',bridge.prepare_masked_preview)
        page.expose_function('approvePython',bridge.approve_masked_preview)
        page.expose_function('autoApprovePython',bridge.approve_automatic_preview)
        page.expose_function('discardPython',bridge.discard_masked_preview)
        page.expose_function('syncPython',bridge.sync_payslips)
        page.expose_function('runRecurringPython',bridge.run_recurring)
        page.expose_function('saveToPython',bridge.save_state)
        page.expose_function('validateBackupPython',bridge.validate_financial_backup)
        page.set_content(html)
        page.evaluate("""() => {window.pywebview={api:{clear_selected_data:(...args)=>window.clearDataPython(...args),update_settings:()=>window.updateSettingsPython(),save_update_settings:(r,a)=>window.saveUpdatePython(r,a),check_updates:()=>window.checkUpdatePython(),download_update:(r,t)=>window.downloadUpdatePython(r,t),set_ai_key:(k,p)=>window.setKeyPython(k,p),ai_key_status:()=>window.keyStatusPython(),test_ai_connection:()=>window.testAIPython(),extract_income:t=>window.extractPython(t),commit_income_import:(t,r)=>window.commitIncomePython(t,r),clear_ai_key:()=>window.clearKeyPython(),load_state:()=>window.loadFromPython(),get_import_history:()=>window.historyPython(),prepare_masked_preview:(v)=>window.previewPython(v),approve_masked_preview:(v)=>window.approvePython(v),approve_automatic_preview:(t,p,b)=>window.autoApprovePython(t,p,b),discard_masked_preview:()=>window.discardPython(),sync_payslips:()=>window.syncPython(),run_recurring:()=>window.runRecurringPython(),save_state:(v)=>window.saveToPython(v),validate_financial_backup:(v)=>window.validateBackupPython(v)}}; window.dispatchEvent(new Event('pywebviewready'));}""")
        return page
    page=open_ui()
    page.wait_for_function("document.querySelector('#disk-status').textContent === 'Local storage ready' && document.querySelector('#earn-body').textContent.includes('No income yet')")
    def saved():
        page.wait_for_function("document.querySelector('#disk-status').textContent === 'Saved locally'",timeout=5000)
    # Add income using the actual form.
    page.locator('#add-income').click()
    page.locator('#dialog input[type=number]').fill('50000')
    page.locator('#dialog [data-submit]').click(); saved()
    state=validate(storage.read()); source=state['fin-records-v1']['earnings']['Salary']; initial_id=source['rows'][0]['_record_id']
    assert source['rows'][0]['net']==50000
    # Add source-specific column and check old data renders blank.
    page.get_by_role('button',name='+ Column',exact=True).click()
    page.locator('#dialog input').fill('Bonus')
    page.locator('#dialog [data-submit]').click(); saved()
    state=validate(storage.read()); assert 'bonus' in state['fin-records-v1']['earnings']['Salary']['columns']
    assert page.locator('#earn-body').inner_text().find('—')>=0
    # Edit income, retain ID; leave optional field blank.
    page.locator('#earn-body tr').hover(); page.locator('#actions').wait_for(state='visible')
    page.locator('#actions').get_by_role('button',name='Edit',exact=True).click()
    page.locator('#dialog input[type=number]').last.fill('51000')
    page.locator('#dialog [data-submit]').click(); saved()
    row=validate(storage.read())['fin-records-v1']['earnings']['Salary']['rows'][0]
    assert row['_record_id']==initial_id and row['net']==51000 and row['bonus'] is None
    # Add expense, edit and preserve ID.
    page.locator('.sidebar [data-sheet=expenses]').click()
    page.locator('#x-amount').fill('250.50'); page.locator('#x-merchant').fill('Zomato')
    page.locator('#expense-form [data-submit]').click(); saved()
    expense=validate(storage.read())['fin-records-v1']['expenses'][0]; assert expense['amount']==250.5
    page.locator('#exp-body tr').hover(); page.locator('#actions').wait_for(state='visible')
    page.locator('#actions').get_by_role('button',name='Edit',exact=True).click()
    page.locator('#dialog input[type=number]').fill('275.50')
    page.locator('#dialog [data-submit]').click(); saved()
    edited=validate(storage.read())['fin-records-v1']['expenses'][0]; assert edited['id']==expense['id'] and edited['amount']==275.5
    # Budget and settings save.
    page.locator('.sidebar [data-sheet=budgets]').click(); page.locator('#add-budget').click()
    page.locator('#dialog input[type=number]').fill('1000'); page.locator('#dialog [data-submit]').click(); saved()
    assert validate(storage.read())['fin-budgets'][0]['limit']==1000
    page.locator('.sidebar [data-sheet=settings]').click()
    mask=page.locator('#mask-value'); mask.evaluate("el=>{el.closest('details').open=true}")
    mask.fill('Example Name'); page.locator('#mask-form [data-submit]').click(); saved()
    assert validate(storage.read())['fin-sensitive-values']==['Example Name']
    # Reload and verify persisted financial data is displayed.
    page.close(); page=open_ui(); page.wait_for_function("document.querySelector('#disk-status').textContent === 'Local storage ready' && document.querySelector('#earn-body').textContent.includes('51,000')")
    page.locator('.sidebar [data-sheet=expenses]').click(); assert '275.5' in page.locator('#exp-body').inner_text()
    page.locator('#exp-body tr').hover(); page.locator('#actions').wait_for(state='visible')
    page.locator('#actions').get_by_role('button',name='Remove',exact=True).click()
    page.locator('#dialog [data-submit]').click(); saved()
    assert validate(storage.read())['fin-records-v1']['expenses']==[]
    # Add a due monthly rule through the actual Settings dialog.
    page.locator('.sidebar [data-sheet=settings]').click()
    page.locator('#recurring-panel').evaluate('el=>el.open=true')
    page.locator('#rec-add').click()
    page.locator('#dialog input[type=text]').first.fill('Test Monthly Rent')
    page.locator('#dialog input[type=number]').fill('1250')
    # Use the real date field; default day 1 and month start guarantee a due payment.
    from datetime import date
    page.locator('#dialog input[id]').evaluate_all("""(els, start)=>{const el=els.find(x=>x.id==='d-5'); el.value=start;}""",date.today().replace(day=1).isoformat())
    page.locator('#dialog [data-submit]').click(); saved()
    page.wait_for_function("document.querySelector('#rec-status').textContent.includes('due payment(s) recorded')",timeout=6000)
    rows=validate(storage.read())['fin-records-v1']['expenses'];assert len(rows)==1 and rows[0]['amount']==1250 and rows[0]['recurring_reference']
    page.locator('.sidebar [data-sheet=expenses]').click();assert 'Test Monthly Rent' in page.locator('#exp-body').inner_text()
    page.close();page=open_ui();page.wait_for_function("document.querySelector('#disk-status').textContent === 'Local storage ready'")
    page.locator('.sidebar [data-sheet=expenses]').click();assert 'Test Monthly Rent' in page.locator('#exp-body').inner_text()
    page.locator('#exp-body tr').hover();page.locator('#actions').wait_for(state='visible')
    page.locator('#actions').get_by_role('button',name='Remove',exact=True).click();page.locator('#dialog [data-submit]').click();saved()
    assert bridge.run_recurring()['added']==0 and validate(storage.read())['fin-records-v1']['expenses']==[]
    folder=Path(directory)/'test-slips'; folder.mkdir(); __import__('test_masking').sample(folder/'Synthetic.pdf')
    page.locator('.sidebar [data-sheet=settings]').click()
    page.locator('#payslip').evaluate('el=>el.open=true')
    page.locator('#folder-path').fill(str(folder));page.locator('#folder-form [data-submit]').click();saved()
    page.locator('#sync').click();page.wait_for_function("document.querySelector('#sync-status').textContent.includes('1 new')")
    assert 'Synthetic.pdf' in page.locator('#sync-list').inner_text()
    page.locator('#sync').click();page.wait_for_function("document.querySelector('#sync-status').textContent.includes('1 already pending')")
    assert len(storage.import_history())==1
    page.locator('#sync-demo').click();page.wait_for_function("document.querySelector('#sync-status').textContent.startsWith('Demo:')")
    assert 'sample' in page.locator('#sync-list').inner_text() and len(storage.import_history())==1
    page.locator('#show-real-history').click();page.wait_for_function("document.querySelector('#sync-list').textContent.includes('Synthetic.pdf')")
    page.get_by_role('button',name='Prepare preview',exact=True).click()
    page.locator('#real-preview img').wait_for(state='visible')
    page.get_by_role('button',name='Approve masked preview',exact=True).click()
    page.wait_for_function("document.querySelector('#real-preview').textContent.includes('approved locally')")
    page.locator('#ai-panel').evaluate('el=>el.open=true')
    page.locator('#ai-key').fill('mock-key')
    page.locator('#ai-model').fill('gemini-test')
    page.locator('#ai-test').click()
    page.wait_for_function("document.querySelector('#ai-status').textContent.includes('model access verified')")
    page.get_by_role('button',name='Extract with AI',exact=True).click()
    page.locator('.real-extraction').wait_for(state='visible')
    assert 'not saved' in page.locator('.real-extraction').inner_text()
    assert '39,000' in page.locator('.real-extraction').inner_text()
    assert page.locator('#real-pay-month-btn').is_visible()
    assert 'session' in page.locator('#ai-key-indicator').inner_text()
    assert page.locator('#ai-key').input_value()==''
    assert storage.import_history()[0]['status']=='pending'
    page.locator('#real-preview').get_by_role('button',name='Regenerate preview',exact=True).click()
    page.locator('#real-preview img').wait_for(state='visible')
    page.locator('#real-preview').get_by_role('button',name='Close',exact=True).click()
    assert page.locator('#real-preview').is_hidden()
    page.get_by_role('button',name='Prepare preview',exact=True).click()
    page.locator('#real-preview img').wait_for(state='visible')
    page.get_by_role('button',name='Approve masked preview',exact=True).click()
    page.get_by_role('button',name='Extract with AI',exact=True).click()
    review=page.locator('.real-extraction');review.wait_for(state='visible')
    review.locator('#real-pay-month').evaluate("el=>{el.value='2026-11';el.dispatchEvent(new Event('change'))}")
    review.get_by_role('button',name='Save confirmed income').click()
    assert 'Confirm company and month' in review.inner_text()
    review.locator('input[type=number]').last.fill('39500')
    review.get_by_role('button',name='Add field').click()
    review.locator('input[placeholder="Field name"]').last.fill('Bonus')
    review.locator('input[type=number]').last.fill('500')
    review.locator('input[type=checkbox]').last.check()
    review.get_by_role('button',name='Save confirmed income').click()
    page.wait_for_function("document.querySelector('#import-feedback').textContent.includes('Income saved locally')")
    assert storage.import_history()[0]['status']=='imported'
    assert 'Imported' in page.locator('#sync-list').inner_text()
    assert '39,500' in page.locator('#earn-body').text_content()
    assert page.locator('.real-extraction').count()==0
    src=json.loads(storage.read()['fin-records-v1'])['earnings']['Example Employer'];assert src['rows'][0]['net']==39500 and 'Bonus' in src['labels'].values()
    # Real sequential queue: opt out of reviews, but incomplete totals force detailed review.
    __import__('test_masking').sample(folder/'Second.pdf')
    __import__('test_masking').sample(folder/'Third.pdf')
    page.locator('#automation-settings').evaluate('el=>el.open=true')
    for switch in ['#privacy-switch','#income-switch']:
        page.locator(switch).click();page.locator('#dialog [data-submit]').click();saved()
    page.locator('#sync').click();page.wait_for_function("document.querySelector('#sync-status').textContent.includes('2 new')")
    page.locator('#process-pending').click();page.locator('#dialog [data-submit]').click()
    page.locator('.real-extraction').wait_for(state='visible')
    assert 'Full review required' in page.locator('.real-extraction').inner_text()
    assert all(r['status']=='pending' for r in storage.import_history()[1:])
    page.get_by_role('button',name='Skip current PDF').click()
    page.wait_for_function("document.querySelector('#upload-queue').textContent.includes('2 of 2') && document.querySelector('#real-preview h3')?.textContent==='Third.pdf' && document.querySelector('.real-extraction')")
    review=page.locator('.real-extraction');review.locator('#real-pay-month').evaluate("el=>{el.value='2026-12';el.dispatchEvent(new Event('change'))}")
    review.locator('input[type=checkbox]').last.check();review.get_by_role('button',name='Save confirmed income').click()
    page.wait_for_function("document.querySelector('#import-feedback').textContent.includes('Queue finished')")
    assert sum(r['status']=='imported' for r in storage.import_history())==2
    assert next(r for r in storage.import_history() if r['name']=='Second.pdf')['status']=='pending'
    page.locator('#process-pending').click();page.locator('#dialog [data-submit]').click()
    page.locator('.real-extraction').wait_for(state='visible')
    page.get_by_role('button',name='Stop queue').click()
    assert page.locator('#upload-queue').is_hidden()
    assert next(r for r in storage.import_history() if r['name']=='Second.pdf')['status']=='pending'
    # Switch providers through the actual custom dropdown and verify isolated preferences/keys.
    page.locator('#ai-panel').evaluate('el=>el.open=true')
    page.locator('#ai-provider-btn').click(); page.locator('.pop').get_by_role('button',name='OpenAI',exact=True).click()
    page.locator('#ai-model').fill('vision-test'); page.locator('#ai-key').fill('openai-test-key')
    page.locator('#ai-form [data-submit]').click()
    page.wait_for_function("document.querySelector('#ai-status').textContent.includes('Key configured')")
    assert storage.read()['fin-ai-provider']=='openai'
    assert bridge._credentials.get('openai')=='openai-test-key' and bridge._credentials.get('gemini')=='mock-key'
    page.locator('#ai-provider-btn').click(); page.locator('.pop').get_by_role('button',name='OpenAI-compatible (custom)',exact=True).click()
    assert page.locator('#ai-endpoint').is_visible()
    page.locator('#ai-endpoint').fill('https://example.invalid/v1');page.locator('#ai-model').fill('vision-test');page.locator('#ai-key').fill('custom-test-key')
    page.locator('#ai-form [data-submit]').click()
    page.wait_for_function("document.querySelector('#ai-status').textContent.includes('Key configured')")
    assert storage.read()['fin-ai-provider']=='custom' and storage.read()['fin-ai-endpoint']=='https://example.invalid/v1'
    assert 'custom-test-key' not in str(storage.read())
    page.close();page=open_ui();page.wait_for_function("document.querySelector('#disk-status').textContent === 'Local storage ready'")
    page.locator('.sidebar [data-sheet=settings]').click();page.locator('#ai-panel').evaluate('el=>el.open=true')
    assert page.locator('#ai-provider').input_value()=='custom' and page.locator('#ai-endpoint').input_value()=='https://example.invalid/v1'
    assert not errors,errors
    page.close()
    storage=JsonStorage(Path(directory)/'fresh-profile');bridge=Bridge(storage)
    folder=Path(directory)/'fresh-payslips';folder.mkdir()
    __import__('test_comprehensive').sample30(folder/'First.pdf')
    values=storage.read();values['fin-payslip-folder']=str(folder);values['fin-ai-provider']='gemini';values['fin-ai-model']=json.dumps('gemini-test');storage.write(values)
    assert not json.loads(storage.read()['fin-records-v1'])['earnings']
    assert bridge.set_ai_key('mock-key',False)['ok']
    page=open_ui();page.wait_for_function("document.querySelector('#disk-status').textContent === 'Local storage ready'")
    page.locator('.sidebar [data-sheet=settings]').click();page.locator('#payslip').evaluate('el=>el.open=true')
    page.locator('#automation-settings').evaluate('el=>el.open=true');page.locator('#comprehensive-switch').click();saved()
    assert json.loads(storage.read()['fin-import-automation'])['comprehensive'] is True
    page.locator('#sync').click();page.wait_for_function("document.querySelector('#sync-status').textContent.includes('1 new')")
    page.get_by_role('button',name='Prepare preview',exact=True).click();page.locator('#real-preview img').wait_for(state='visible')
    page.get_by_role('button',name='Approve masked preview',exact=True).click();page.get_by_role('button',name='Extract with AI',exact=True).click()
    review=page.locator('.real-extraction');review.wait_for(state='visible')
    # Checkbox and label must share one horizontal row in both themes.
    confirm=review.locator('.real-confirm');confirm.scroll_into_view_if_needed()
    for theme in ('dark','light'):
        page.evaluate("theme=>document.documentElement.setAttribute('data-theme',theme)",theme)
        box=confirm.locator('input').bounding_box();text=confirm.locator('span').bounding_box()
        assert box['x']+box['width']<=text['x'] and abs(box['y']-text['y'])<=5,(box,text)
    assert review.locator('.review-selection-row:not(.review-selection-header)').count()==30
    assert '4 of 30 fields selected' in review.inner_text()
    review.get_by_role('button',name='Select all',exact=True).click();assert '30 of 30 fields selected' in review.inner_text()
    review.locator('input[placeholder="Search extracted fields"]').fill('YTD');assert '26 shown' in review.inner_text()
    review.get_by_role('button',name='Clear filtered',exact=True).click();assert '4 of 30 fields selected' in review.inner_text()
    review.get_by_role('button',name='Select filtered',exact=True).click();assert '30 of 30 fields selected' in review.inner_text()
    review.locator('input[placeholder="Search extracted fields"]').fill('')
    review.get_by_role('button',name='Net pay only',exact=True).click();assert '1 of 30 fields selected' in review.inner_text()
    review.get_by_role('button',name='Essentials only',exact=True).click();assert '4 of 30 fields selected' in review.inner_text()
    assert review.get_by_role('checkbox',name='Include Net Pay',exact=True).is_disabled()
    review.locator('#real-field-filter-btn').click();page.locator('.pop').get_by_role('button',name='Supplementary',exact=True).click();assert '26 shown' in review.inner_text()
    review.locator('#real-field-filter-btn').click();page.locator('.pop').get_by_role('button',name='All',exact=True).click()
    review.get_by_role('checkbox',name='Include YTD Component A',exact=True).check();assert '5 of 30 fields selected' in review.inner_text()
    review.locator('input[type=checkbox]').last.check();review.get_by_role('checkbox',name='Include YTD Component A',exact=True).uncheck();assert not review.locator('input[type=checkbox]').last.is_checked()
    review.get_by_role('checkbox',name='Include YTD Component A',exact=True).check()
    if os.environ.get('FINTRACK_REVIEW_SCREENSHOT'):
        review.locator('.review-selection-list').scroll_into_view_if_needed();page.screenshot(path=os.environ['FINTRACK_REVIEW_SCREENSHOT'])
    page.locator('#real-pay-month-btn').click()
    year=int(page.locator('.pop .pop-title').inner_text())
    for _ in range(abs(year-2026)):page.locator('.pop').get_by_role('button',name='Previous' if year>2026 else 'Next',exact=True).click()
    page.locator('.pop').get_by_role('button',name='Nov',exact=True).click()
    review.locator('input[type=checkbox]').last.check();review.get_by_role('button',name='Save confirmed income').click()
    page.wait_for_function("document.querySelector('#import-feedback').textContent.includes('Income saved locally')")
    assert '39,000' in page.locator('#earn-body').text_content()
    assert page.locator('#source-pills .active').inner_text()=='Example Employer'
    src=json.loads(storage.read()['fin-records-v1'])['earnings']['Example Employer'];assert len(src['columns'])==4 and 'YTD Component A' in src['labels'].values() and 'YTD Component B' not in src['labels'].values()
    assert 'Imported' in page.locator('#sync-list').inner_text()
    # Clear Data resets persisted hashes and active previews without restarting.
    second=folder/'Second.pdf';__import__('test_masking').sample(second)
    original=(folder/'First.pdf').read_bytes()
    page.locator('#sync').click();page.wait_for_function("document.querySelector('#sync-status').textContent.includes('1 new')")
    page.get_by_role('button',name='Prepare preview',exact=True).click();page.locator('#real-preview img').wait_for(state='visible')
    page.locator('#clear').evaluate('el=>el.closest("details").open=true');page.locator('#clear').click();assert page.locator('#dialog [data-submit]').is_disabled();page.locator('#clear-income').check();assert 'may still be skipped' in page.locator('.clear-warnings').inner_text();page.locator('#clear-history').check();assert 'may still be skipped' not in page.locator('.clear-warnings').inner_text();page.locator('#clear-confirm').check();page.locator('#dialog [data-submit]').click()
    page.wait_for_function("document.querySelector('#sync-list').textContent.includes('No import history yet.') && document.querySelector('#real-preview').hidden && document.querySelector('#earn-body').textContent.includes('No income yet') && !document.querySelector('.app').inert")
    assert storage.import_history()==[] and (folder/'First.pdf').read_bytes()==original
    assert page.locator('#real-preview').inner_text()=='' and page.locator('#sync-status').inner_text()==''
    assert bridge.ai_key_status()['configured']
    page.locator('#sync').click();page.wait_for_function("document.querySelector('#sync-status').textContent.includes('2 new')")
    assert len(storage.import_history())==2 and all(r['status']=='pending' for r in storage.import_history())
    # Real update UI, real updater backend, mocked public GitHub transport.
    import updater
    from test_updates import transport
    updater.client=transport
    page.locator('#updates-panel').evaluate('el=>el.open=true')
    page.wait_for_function("document.querySelector('#app-version').textContent==='1.0.0-rc.6'")
    page.locator('#update-repo').fill('owner/project');page.locator('#update-save').click()
    page.wait_for_function("document.querySelector('#update-status').textContent.includes('preferences saved')")
    page.locator('#update-check').click();page.wait_for_function("document.querySelector('#update-status').textContent.includes('rc.6 is available')")
    page.locator('#update-download').click();page.wait_for_function("document.querySelector('#update-status').textContent.includes('Verified checksum')")
    assert page.locator('#update-open').is_visible()
    assert len(list((storage.root/'backups').glob('before_update_*.json')))==1
    assert (storage.root/'updates'/'FinTrack-Setup-1.0.0-rc.6-x64.exe').read_bytes()==b'MZtest file'

    assert not errors,errors
    browser.close()
    print('UI smoke test passed: add/edit income, blank column, add/edit/remove expense, budget, masking value, reload and recurring rule generation/deletion.')
