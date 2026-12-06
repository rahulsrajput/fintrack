import httpx
import os
import sys
from version import VERSION
import updater
from pathlib import Path
from storage.storage_manager import open_storage
from ai.credentials import Credentials
from ai import gemini, providers
from diagnostics import protect, record, UI_CODES
from storage.schema_validator import validate, encode, dumps, ValidationError, need

EXPECTED_ERRORS = (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError)

class Bridge:
    def __init__(self, store): self._store = store; self._window = None; self._preview = None; self._batch_previews = {}; self._preview_lock = __import__("threading").RLock(); self._credentials=Credentials()
    @protect
    def update_settings(self):
        return {'ok':True,'version':VERSION,**updater.get_config(self._store.root)}
    @protect
    def save_update_settings(self, repo, automatic):
        try:return {'ok':True,**updater.set_config(self._store.root,repo,automatic)}
        except updater.UpdateError as e:return {'ok':False,'error':str(e)}
    @protect
    def check_updates(self):
        try:
            config=updater.get_config(self._store.root)
            with updater.client() as client: release=updater.check(config['repo'],client)
            return {'ok':True,'release':release,'version':VERSION}
        except updater.UpdateError as e:return {'ok':False,'error':str(e)}
    def download_progress(self):
        return {'bytes':getattr(self,'_update_bytes',0)}
    @protect
    def download_update(self, expected_repo, expected_tag):
        self._update_bytes=0
        try:
            config=updater.get_config(self._store.root)
            with updater.client() as client:
                release=updater.check(config['repo'],client)
                if not release:raise updater.UpdateError('No newer compatible release is available.')
                if config['repo']!=expected_repo or release['tag']!=expected_tag:raise updater.UpdateError('Release or repository changed. Check for updates again before downloading.')
                dest=updater.download(self._store.root,config['repo'],release,client,progress=lambda n:setattr(self,'_update_bytes',n))
            # Snapshot the complete validated local domain files, never send backup externally.
            from storage.json_storage import atomic_write, VERSION as STORAGE_VERSION
            from uuid import uuid4
            with self._store.lock:
                self._store.read()
                backup=self._store.root/'backups'/('before_update_'+uuid4().hex+'.json')
                atomic_write(backup,{'schema_version':STORAGE_VERSION,'files':self._store._files()})
            return {'ok':True,'name':dest.name,'version':release['version']}
        except updater.UpdateError as e:return {'ok':False,'error':str(e)}
        except httpx.TimeoutException:return {'ok':False,'error':'Installer download timed out. Retry or use the GitHub release page.'}
        except httpx.RequestError:return {'ok':False,'error':'Network connection failed while downloading. Retry or use the GitHub release page.'}
        except OSError:return {'ok':False,'error':'Unable to write installer or backup. Check disk space and permissions.'}
    @protect
    def open_updates_folder(self):
        folder=self._store.root/'updates'
        if sys.platform!='win32' or not folder.is_dir():return {'ok':False,'error':'Download an update first on Windows.'}
        os.startfile(str(folder));return {'ok':True}
    @protect
    def load_state(self):
        try: return {'ok':True, 'values':self._store.read()}
        except EXPECTED_ERRORS: return {'ok':False, 'error':'Cannot read local data. Do not delete any files. See README recovery instructions.'}
    @protect
    def save_state(self, values):
        try:
            with self._preview_lock:
                previous=self._store.read().get('fin-sensitive-values') if self._preview or self._batch_previews else None
                self._store.write(values)
                if previous is not None and previous!=self._store.read().get('fin-sensitive-values'):
                    self._preview=None; self._batch_previews.clear()
            return {'ok':True}
        except ValidationError as err:
            return {'ok':False,'error':str(err)}
        except EXPECTED_ERRORS:
            return {'ok':False,'error':'Cannot commit local data. Check storage and permissions; retry or restart to recover.'}
    @protect
    def run_recurring(self):
        try:
            added, values = self._store.run_recurring()
            return {'ok':True,'added':len(added),'values':values}
        except EXPECTED_ERRORS:
            return {'ok':False,'error':'Recurring check failed. Check local storage and retry.'}
    @protect
    def clear_financial_data(self):
        with self._preview_lock:
            self._preview=None; self._batch_previews.clear()
            values=self._store.clear_financial_data()
            return {'ok':True,'values':values,'history':[]}
    @protect
    def clear_selected_data(self, selections, credential_provider=None, credential_endpoint=None):
        # Validate before performing any non-transactional credential operation.
        allowed={'income','expenses','budgets','history','recurring','settings','credentials'}
        need(isinstance(selections,list) and bool(selections) and all(isinstance(k,str) and k in allowed for k in selections) and len(set(selections))==len(selections),'Select valid data to clear.')
        with self._preview_lock:
            self._preview=None; self._batch_previews.clear()
            # Remove current provider credential first so resetting preferences cannot change its scope.
            # On vault failure, no JSON reset is attempted; retry is safe.
            if 'credentials' in selections:
                try:self._credentials.clear(self._ai_scope() if credential_provider is None else providers.scope(credential_provider,credential_endpoint or ""))
                except gemini.AIError as e:return {'ok':False,'error':str(e)}
            values=self._store.clear_selected_data(selections)
            return {'ok':True,'values':values,'history':self._store.import_history()}
    @protect
    def get_import_history(self):
        try: return {'ok':True,'history':self._store.import_history()}
        except EXPECTED_ERRORS: return {'ok':False,'error':'Cannot read import history. Check local storage.'}
    def report_ui_error(self, code):
        if isinstance(code,str) and code in UI_CODES: record(self._store.root,code)
        return {"ok":True}
    def _register(self, paths):
        from storage.payslip_sync import discover
        found, errors = discover(paths)
        counts, history = self._store.register_documents(found)
        return {'ok':True,'counts':counts,'history':history,'errors':errors}
    @protect
    def sync_payslips(self):
        from storage.payslip_sync import folder_files
        try:
            folder=self._store.read().get('fin-payslip-folder','')
            return self._register(folder_files(folder))
        except ValueError as err: return {'ok':False,'error':str(err)}
        except EXPECTED_ERRORS: return {'ok':False,'error':'Cannot scan folder or save history. Check local permissions and retry.'}
    @protect
    def select_income_pdfs(self):
        try:
            import webview
            paths=self._window.create_file_dialog(webview.OPEN_DIALOG,allow_multiple=True,file_types=('PDF files (*.pdf)',))
            if not paths: return {'ok':True,'cancelled':True}
            return self._register(paths)
        except Exception: return {'ok':False,'error':'Cannot select or register PDF files. Retry.'}
    @protect
    def choose_payslip_folder(self):
        try:
            import webview
            paths=self._window.create_file_dialog(webview.FOLDER_DIALOG)
            return {'ok':True,'folder':paths[0] if paths else None}
        except Exception: return {'ok':False,'error':'Cannot open folder chooser.'}
    @protect
    def prepare_masked_preview(self, file_hash):
        import hashlib, json, secrets
        from masking.service import prepare, MAX_BYTES, MaskingError
        from masking.pdf_reader import UnsupportedDocumentError
        with self._preview_lock:
            self._preview = None
            try:
                row = next(r for r in self._store.import_history() if r['file_hash']==file_hash and r['status']!='imported')
                with Path(row['path']).open('rb') as f: raw=f.read(MAX_BYTES+1)
                if hashlib.sha256(raw).hexdigest()!=file_hash: raise MaskingError('Original PDF changed. Sync again.')
                values=json.loads(self._store.read()['fin-sensitive-values'])
                result=prepare(raw,values)
                token=secrets.token_urlsafe(24)
                self._preview={'token':token,'hash':file_hash,'values':values,'approved':False,**result}
                return {'ok':True,'token':token,'name':row['name'],**{k:v for k,v in result.items() if k!='mapping'}}
            except (MaskingError, UnsupportedDocumentError) as err: return {'ok':False,'error':str(err)}
            except Exception: return {'ok':False,'error':'Cannot prepare PDF. It may be missing, unreadable or unsupported. No AI request made.'}
    @protect
    def approve_masked_preview(self, token):
        import json, hashlib
        from masking.service import MAX_BYTES
        with self._preview_lock:
            try:
                p=self._preview
                if not p or p['token']!=token or p['values']!=json.loads(self._store.read()['fin-sensitive-values']): raise ValueError()
                row=next(r for r in self._store.import_history() if r['file_hash']==p['hash'] and r['status']!='imported')
                with Path(row['path']).open('rb') as f: raw=f.read(MAX_BYTES+1)
                if hashlib.sha256(raw).hexdigest()!=p['hash']: raise ValueError()
                p['approved']=True
                p['automatic_approval']=False
                p['approved_scope']=self._ai_scope()
                return {'ok':True}
            except Exception:
                self._preview=None
                return {'ok':False,'error':'Preview expired or file/configuration changed. Regenerate before approval.'}
    @protect
    def approve_automatic_preview(self, token, provider, base):
        """Explicit queue consent plus persisted opt-out; never bypass masking."""
        import json
        with self._preview_lock:
            state=self._store.read()
            if json.loads(state.get('fin-import-automation','{}')).get('privacy',True) is not False:
                return {'ok':False,'error':'Manual privacy review is enabled.'}
            if providers.scope(provider,base) != self._ai_scope():
                return {'ok':False,'error':'AI destination changed. Start a new review.'}
            result=self.approve_masked_preview(token)
            if result['ok']: self._preview['automatic_approval']=True
            return result
    @protect
    def discard_masked_preview(self):
        with self._preview_lock: self._preview=None
        return {'ok':True}
    @protect
    def clear_batch_previews(self):
        with self._preview_lock:self._batch_previews.clear()
        return {'ok':True}

    @protect
    def retain_batch_preview(self, token):
        with self._preview_lock:
            p=self._preview
            if not p or p['token']!=token or not p['approved'] or len(self._batch_previews)>=5 or any(q['hash']==p['hash'] for q in self._batch_previews.values()):
                return {'ok':False,'error':'Invalid or duplicate batch preview.'}
            self._batch_previews[token]=p;self._preview=None
            return {'ok':True}

    @protect
    def activate_batch_preview(self, token):
        with self._preview_lock:
            p=self._batch_previews.pop(token,None)
            if not p or not p.get('extracted'):return {'ok':False,'error':'Batch extraction expired.'}
            self._preview=p
            return {'ok':True}

    @protect
    def extract_income_batch(self, tokens):
        import json
        from ai.review import needs_review
        with self._preview_lock:
            try:
                if not isinstance(tokens,list) or not 1<=len(tokens)<=5 or any(not isinstance(t,str) for t in tokens) or len(set(tokens))!=len(tokens):raise gemini.AIError('Invalid batch selection.')
                provider,key,model,base=self._ai_settings()
                scope=providers.scope(provider,base)
                prefs=json.loads(self._store.read().get('fin-import-automation','{}'))
                docs=[]; valid={}; results={}
                for i,t in enumerate(tokens):
                    p=self._batch_previews.get(t)
                    if not p or not p['approved'] or p.get('approved_scope')!=scope or (p.get('automatic_approval') and prefs.get('privacy',True) is not False):
                        results[t]={'ok':False,'error':'Approval expired.'};continue
                    automatic=p.get('automatic_approval',False);self._preview=p
                    if not self.approve_masked_preview(t)['ok']:
                        results[t]={'ok':False,'error':'PDF or masking settings changed.'};continue
                    p['automatic_approval']=automatic
                    doc=f'DOC_{i+1:03d}';docs.append((doc,p['pages']));valid[doc]=(t,p)
                self._preview=None
                if docs:
                    raw=providers.extract_batch(provider,key,model,docs,base)
                    for doc,(t,p) in valid.items():
                        try:
                            result=gemini.restore(raw.get(doc),p['mapping'],coverage=True)
                            p['extracted']=True; p['extraction']=result; p['review_required']=bool(result['coverage']['missing'] or result['coverage']['uncertain']) or needs_review(result)
                            results[t]={'ok':True,'extraction':result,'review_required':bool(result['coverage']['missing'] or result['coverage']['uncertain']) or needs_review(result)}
                        except gemini.AIError as e:results[t]={'ok':False,'error':str(e)}
                for t in tokens:
                    if not results[t]['ok']:self._batch_previews.pop(t,None)
                return {'ok':True,'results':results}
            except gemini.AIError as e:return {'ok':False,'error':str(e)}
            finally:self._preview=None

    @protect
    def set_ai_key(self, key, persist=False):
        try:
            if type(persist) is not bool: raise gemini.AIError('Invalid credential preference.')
            self._credentials.set(key,persist,self._ai_scope())
            return {'ok':True}
        except gemini.AIError as e: return {'ok':False,'error':str(e)}
    @protect
    def clear_ai_key(self):
        try: self._credentials.clear(self._ai_scope()); return {'ok':True}
        except gemini.AIError as e: return {'ok':False,'error':str(e)}
    @protect
    def ai_key_status(self):
        try:
            mode=self._credentials.status(self._ai_scope())
            return {'ok':True,'configured':mode!='none','storage':mode}
        except gemini.AIError as e: return {'ok':False,'error':str(e)}
    def _ai_scope(self):
        state=self._store.read()
        return providers.scope(state.get('fin-ai-provider','gemini'),state.get('fin-ai-endpoint',''))
    def _ai_settings(self):
        import json
        state=self._store.read()
        provider=state.get('fin-ai-provider','gemini'); base=state.get('fin-ai-endpoint','')
        model=json.loads(state.get('fin-ai-model','""'))
        key=self._credentials.get(providers.scope(provider,base))
        if not key:raise gemini.AIError('Configure the selected provider API key in Settings.')
        return provider,key,providers.model_id(provider,model),base
    @protect
    def test_ai_connection(self):
        try: providers.test_connection(*self._ai_settings()); return {'ok':True}
        except gemini.AIError as e: return {'ok':False,'error':str(e)}
    @protect
    def extract_income(self, token):
        with self._preview_lock:
            try:
                p=self._preview
                if not p or p['token']!=token or not p['approved']:raise gemini.AIError('Approve the masked preview first.')
                if p.get('approved_scope')!=self._ai_scope():raise gemini.AIError('AI destination changed. Regenerate and approve the preview again.')
                if p.get('automatic_approval') and __import__('json').loads(self._store.read().get('fin-import-automation','{}')).get('privacy',True) is not False:raise gemini.AIError('Privacy review is enabled. Regenerate and approve manually.')
                approved_scope=p['approved_scope']
                automatic=p.get('automatic_approval',False)
                check=self.approve_masked_preview(token)
                if not check['ok']:raise gemini.AIError('Preview changed or expired. Regenerate and approve again.')
                p['automatic_approval']=automatic
                provider,key,model,base=self._ai_settings()
                if providers.scope(provider,base)!=approved_scope:raise gemini.AIError('AI destination changed. Regenerate and approve the preview again.')
                comprehensive=__import__('json').loads(self._store.read().get('fin-import-automation','{}')).get('comprehensive',False) is True
                result=gemini.restore(providers.extract(provider,key,model,p['pages'],base,**({'comprehensive':True} if comprehensive else {})),p['mapping'],comprehensive=comprehensive,coverage=True)
                p['extracted']=True
                from ai.review import needs_review
                p['extraction']=result; p['review_required']=bool(result['coverage']['missing'] or result['coverage']['uncertain']) or needs_review(result)
                return {'ok':True,'extraction':result,'review_required':p['review_required']}
            except gemini.AIError as e:return {'ok':False,'error':str(e)}

    @protect
    def confirm_import_destination(self, token, source, period):
        from storage.schema_validator import name, month
        with self._preview_lock:
            try:
                p=self._preview
                if not p or p['token']!=token or p.get('extracted'):raise ValidationError('Confirm destination before extraction.')
                name(source);month(period)
                p['destination']=(source,period)
                return {'ok':True}
            except ValidationError as e:return {'ok':False,'error':str(e)}

    @protect
    def auto_save_income(self, token):
        import json
        from ai.review import needs_review
        with self._preview_lock:
            p=self._preview
            prefs=json.loads(self._store.read().get('fin-import-automation','{}'))
            if not p or p['token']!=token or not p.get('extracted') or not p.get('destination') or p.get('review_required',True) or prefs.get('income',True) is not False:
                return {'ok':True,'saved':False}
            data=p['extraction']; source,period=p['destination']
            months='january february march april may june july august september october november december'.split()
            m=str(data['month']).lower()
            try: detected=f"{data['year']}-{(months.index(m)+1 if m in months else int(m)):02d}"
            except ValueError:return {'ok':True,'saved':False}
            if data['company'].strip().casefold()!=source.casefold() or detected!=period or needs_review(data):return {'ok':True,'saved':False}
            mode=prefs.get('selection','essential'); fields=data['fields']
            if mode=='custom':
                selected=prefs.get('companies',{}).get(source.lower())
                if not selected or not set(selected)<=set(f['type']+':'+f['name'].strip().lower() for f in fields):return {'ok':True,'saved':False}
                fields=[f for f in fields if f['type']=='net' or f['type']+':'+f['name'].strip().lower() in selected]
            elif mode=='essential':fields=[f for f in fields if f['type'] in ('earning','deduction','gross','net')]
            request={'source':source,'period':period,'fields':[{k:f[k] for k in ('name','type','amount')} for f in fields],'confirmed':True,'expected_record_id':None}
            result=self.commit_income_import(token,request)
            if result.get('conflict'):return {'ok':True,'saved':False}
            return {**result,'saved':result.get('ok',False)}

    @protect
    def commit_income_import(self, token, request):
        with self._preview_lock:
            p=self._preview
            if not p or p['token']!=token or not p.get('extracted'):
                return {'ok':False,'validation':True,'error':'Extraction expired. Prepare and extract again.'}
            try:
                result=self._store.commit_income_import(p['hash'],request)
                if not result.get('conflict'): p.pop('mapping',None); p['approved']=False
                return {'ok':True,**result}
            except ValidationError as e: return {'ok':False,'validation':True,'error':str(e)}

    @protect
    def validate_financial_backup(self, backup):
        """Validate financial-only backups without mutating persistent data."""
        try:
            need(isinstance(backup,dict) and set(backup)=={'version','earnings','expenses','budgets','categories'} and backup['version']==1,'Invalid financial backup format.')
            values=self._store.read()
            values.update({'fin-records-v1':dumps({'earnings':backup['earnings'],'expenses':backup['expenses']}),
                           'fin-budgets':dumps(backup['budgets']), 'fin-categories':dumps(backup['categories'])})
            result=validate(values,upgrade=True)
            return {'ok':True,'backup':{'version':1,**result['fin-records-v1'],'budgets':result['fin-budgets'],'categories':result['fin-categories']}}
        except ValidationError as err: return {'ok':False,'error':str(err)}
        except EXPECTED_ERRORS: return {'ok':False,'error':'Invalid backup or local storage unavailable.'}


def _main():
    if "--version" in sys.argv:
        print(VERSION)
        return
    directory = Path(os.environ.get('LOCALAPPDATA', str(Path.home() / '.local' / 'share'))) / 'FinTrack'
    # Same mutex name as Phase 1 to prevent both versions running together.
    mutex = None
    if sys.platform == 'win32':
        import ctypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateMutexW.restype = ctypes.c_void_p
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        mutex = kernel.CreateMutexW(None, False, 'Local\\FinTrackPhase1')
        if not mutex or ctypes.get_last_error() == 183:
            ctypes.windll.user32.MessageBoxW(None, 'FinTrack is already open or could not acquire its lock.', 'fin.track', 0)
            return
    store = open_storage(directory)
    if '--restore-last-good' in sys.argv:
        try:
            store.restore_last_good()
            message = 'Previous committed snapshot restored. Replaced files preserved in backups/before_restore_* .'
            if sys.platform == 'win32': ctypes.windll.user32.MessageBoxW(None, message, 'fin.track — Recovery', 0x40)
            print(message)
        except EXPECTED_ERRORS:
            record(directory,'RESTORE')
            message = 'Recovery failed. Do not delete existing files; check backups and permissions.'
            if sys.platform == 'win32': ctypes.windll.user32.MessageBoxW(None, message, 'fin.track — Recovery error', 0x10)
            print(message,file=sys.stderr)
            raise SystemExit(1)
        return
    import webview
    bridge = Bridge(store)
    window = webview.create_window('fin.track', str(Path(__file__).parent / 'frontend' / 'index.html'), js_api=bridge, width=1200, height=800, min_size=(720, 540), confirm_close=False)
    bridge._window = window
    webview.start(debug=False, private_mode=True, gui='edgechromium' if sys.platform == 'win32' else None)

def main():
    try:
        _main()
    except Exception:
        directory=Path(os.environ.get('LOCALAPPDATA', str(Path.home()/'.local'/'share')))/'FinTrack'
        record(directory,'STARTUP')
        message='fin.track could not start. Check the installed dependencies, Windows WebView runtime and local data permissions. No automatic reset was performed. See README recovery instructions. Error: STARTUP.'
        if sys.platform=='win32':
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(None,message,'fin.track — Startup error',0x10)
            except Exception: pass
        print(message,file=sys.stderr)
        raise SystemExit(1) from None

if __name__ == '__main__': main()
