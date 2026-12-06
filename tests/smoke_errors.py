"""Failure-injection UI test with actual Python bridge (not native WebView2)."""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from main import Bridge
from storage import JsonStorage
from playwright.sync_api import sync_playwright

with tempfile.TemporaryDirectory() as directory, sync_playwright() as p:
    store=JsonStorage(directory);store.read();bridge=Bridge(store)
    original=store.write
    failing=True
    def save(value):
        if failing: return {'ok':False,'code':'DATA_SAVE','error':'Test disk write failed. Check permissions and retry.'}
        return bridge.save_state(value)
    clear_failed=True
    def reset(*args):
        if clear_failed:return {'ok':False,'code':'DATA_CLEAR','error':'Test reset failure.'}
        return bridge.clear_selected_data(*args)
    startup_failed=True
    def startup():
        if startup_failed:return {'ok':False,'code':'DATA_READ','error':'Test data unavailable.'}
        return bridge.run_recurring()
    browser=p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH') or None,headless=True,args=['--no-sandbox'])
    page=browser.new_page(viewport={'width':1200,'height':900})
    for name,fn in [('clear_selected_data',reset),('run_recurring',startup),('save_state',save),('get_import_history',bridge.get_import_history),('discard_masked_preview',bridge.discard_masked_preview),('report_ui_error',bridge.report_ui_error)]:page.expose_function('python_'+name,fn)
    html=(Path(__file__).resolve().parents[1]/'frontend/index.html').read_text(encoding='utf-8')
    page.set_content(html)
    page.evaluate("""()=>{window.pywebview={api:Object.fromEntries(['clear_selected_data','run_recurring','save_state','get_import_history','discard_masked_preview','report_ui_error'].map(k=>[k,(...args)=>window['python_'+k](...args)]))};window.dispatchEvent(new Event('pywebviewready'));}""")
    page.locator('#startup-recovery').wait_for(state='visible');assert 'Test data unavailable' in page.locator('#startup-reason').inner_text()
    startup_failed=False;page.locator('#startup-retry').click();page.locator('#startup-recovery').wait_for(state='hidden')
    page.wait_for_function("document.querySelector('#disk-status').textContent === 'Local storage ready'")
    page.locator('#add-income').click();page.locator('#dialog input[type=number]').fill('42000');page.locator('#dialog [data-submit]').click()
    page.locator('#error-save').wait_for(state='visible');assert 'not saved' in page.locator('#error-save').inner_text().lower()
    assert '42000' not in store.read()['fin-records-v1']
    assert page.evaluate("()=>{const e=new Event('beforeunload',{cancelable:true});window.dispatchEvent(e);return e.defaultPrevented}")
    failing=False;page.locator('#error-save').get_by_role('button',name='Retry',exact=True).click()
    page.wait_for_function("document.querySelector('#disk-status').textContent === 'Saved locally'")
    page.locator('#error-save').wait_for(state='detached');assert '42000' in store.read()['fin-records-v1']
    assert not page.evaluate("()=>{const e=new Event('beforeunload',{cancelable:true});window.dispatchEvent(e);return e.defaultPrevented}")
    page.evaluate("()=>window.dispatchEvent(new ErrorEvent('error',{error:new Error('PRIVATE SECRET'),message:'PRIVATE SECRET'}))")
    page.locator('#error-unexpected').wait_for(state='visible');assert 'PRIVATE SECRET' not in page.locator('#error-unexpected').inner_text()
    page.wait_for_timeout(200);assert 'UI_UNEXPECTED' in (Path(directory)/'logs/errors.log').read_text() and 'PRIVATE SECRET' not in (Path(directory)/'logs/errors.log').read_text()
    page.locator('#error-unexpected').get_by_role('button',name='Dismiss',exact=True).click()
    page.locator('.sidebar [data-sheet=settings]').click()
    page.locator('#settings-tabs').get_by_role('button',name='Data & storage',exact=True).click()
    page.locator('#clear').evaluate('el=>el.closest("details").open=true');page.locator('#clear').click();page.locator('#clear-income').check();page.locator('#clear-confirm').check();page.locator('#dialog [data-submit]').click()
    page.locator('#error-clear').wait_for(state='visible');assert page.locator('.app').evaluate('el=>el.inert') and '42000' in store.read()['fin-records-v1']
    clear_failed=False;page.locator('#error-clear').get_by_role('button',name='Retry',exact=True).click()
    page.wait_for_function("!document.querySelector('.app').inert && document.querySelector('#disk-status').textContent==='Saved locally'")
    assert '42000' not in store.read()['fin-records-v1']
    assert not page.evaluate("()=>{const e=new Event('beforeunload',{cancelable:true});window.dispatchEvent(e);return e.defaultPrevented}") and not store.import_history()
    browser.close()
print('Failure UI smoke test passed: startup recovery, save failure, retry, global error and sanitized logging.')
