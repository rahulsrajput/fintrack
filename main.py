import httpx
import os
import sys
import threading
import time
import errno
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
    def __init__(self, store): self._store = store; self._window = None; self._preview = None; self._batch_previews = {}; self._preview_lock = __import__("threading").RLock(); self._credentials=Credentials(); self._update_lock=threading.Lock(); self._update_cancel=threading.Event(); self._update_active=False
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
        return {'bytes':getattr(self,'_update_bytes',0),'total':getattr(self,'_update_total',None),'active':self._update_active,'phase':getattr(self,'_update_phase','idle'),'elapsed':round(time.monotonic()-self._update_started,1) if self._update_active else 0}
    def cancel_update_download(self):
        if not self._update_active or self._update_phase=='backup':return {'ok':False,'error':'No cancellable download is active.'}
        self._update_cancel.set();return {'ok':True}
    def _download_progress(self,size,total):
        self._update_bytes=size;self._update_total=total
    @protect
    def download_update(self, expected_repo, expected_tag):
        if not self._update_lock.acquire(blocking=False):return {'ok':False,'error':'An update download is already running.'}
        self._update_bytes=0;self._update_total=None;self._update_phase='download';self._update_started=time.monotonic();self._update_cancel.clear();self._update_active=True
        try:
            config=updater.get_config(self._store.root)
            with updater.client() as client:
                release=updater.check(config['repo'],client)
                if not release:raise updater.UpdateError('No newer compatible release is available.')
                if config['repo']!=expected_repo or release['tag']!=expected_tag:raise updater.UpdateError('Release or repository changed. Check for updates again before downloading.')
                dest=updater.download(self._store.root,config['repo'],release,client,progress_detail=self._download_progress,cancelled=self._update_cancel.is_set)
            self._update_phase='backup'
            from storage.json_storage import atomic_write, VERSION as STORAGE_VERSION
            from uuid import uuid4
            try:
                with self._store.lock:
                    self._store.read()
                    backup=self._store.root/'backups'/('before_update_'+uuid4().hex+'.json')
                    atomic_write(backup,{'schema_version':STORAGE_VERSION,'files':self._store._files()})
            except EXPECTED_ERRORS:return {'ok':False,'error':'Installer verified, but local backup failed. Do not install until a backup succeeds.'}
            return {'ok':True,'name':dest.name,'version':release['version']}
        except updater.UpdateError as e:return {'ok':False,'error':str(e)}
        except httpx.TimeoutException:return {'ok':False,'error':'Installer download timed out. Retry or use the GitHub release page.'}
        except httpx.RemoteProtocolError:return {'ok':False,'error':'Installer download was interrupted or truncated. Retry.'}
        except httpx.ConnectError:return {'ok':False,'error':'Unable to connect to GitHub. Check internet access and TLS certificates.'}
        except httpx.RequestError:return {'ok':False,'error':'Network connection failed while downloading. Retry or use the GitHub release page.'}
        except PermissionError:return {'ok':False,'error':'Permission denied while saving the installer. Check update folder access.'}
        except OSError as e:return {'ok':False,'error':'Not enough disk space to save the installer.' if e.errno==errno.ENOSPC else 'Unable to write installer. Check storage and permissions.'}
        finally:
            self._update_active=False;self._update_phase='idle';self._update_lock.release()
    @protect
    def open_release_page(self,repo,tag):
        import webbrowser
        if updater.version_key(tag) is None:raise updater.UpdateError('Invalid release tag.')
        repo=updater.valid_repo(repo)
        if not webbrowser.open(f'https://github.com/{repo}/releases/tag/{tag}'):return {'ok':False,'error':'Open the release page URL manually.'}
        return {'ok':True}
    @protect
    def open_updates_folder(self):
        folder=self._store.root/'updates'
        if sys.platform!='win32' or not folder.is_dir():return {'ok':False,'error':'Download an update first on Windows.'}
        os.startfile(str(folder));return {'ok':True}
    @protect
    def export_local_json(self, kind):
        """Export a validated snapshot through the native Save As dialog."""
        filenames = {'masking': 'fintrack-mask-config.json', 'financial': 'fintrack-backup.json'}
        if not isinstance(kind, str) or kind not in filenames:
            return {'ok': False, 'error': 'Unknown export type.'}
        import webview
        from storage.json_storage import atomic_write
        from storage.portfolio import empty_portfolio
        choice = self._window.create_file_dialog(
            webview.SAVE_DIALOG, save_filename=filenames[kind],
            file_types=('JSON files (*.json)',))
        if not choice:
            return {'ok': True, 'cancelled': True}
        # PyWebView versions/platforms may return a path or a one-element sequence.
        if isinstance(choice, (list, tuple)):
            if len(choice) != 1:
                return {'ok': False, 'error': 'Choose one destination file.'}
            choice = choice[0]
        if not isinstance(choice, str) or not choice:
            return {'ok': False, 'error': 'Invalid export destination.'}
        dest = Path(choice).resolve()
        if dest.suffix.lower() != '.json':
            return {'ok': False, 'error': 'Choose a filename ending in .json.'}
        if dest.is_relative_to(self._store.root.resolve()):
            return {'ok': False, 'error': 'Choose a folder outside FinTrack local storage to protect application data.'}
        try:
            state = validate(self._store.read())
            if kind == 'masking':
                data = {'values': state['fin-sensitive-values'],
                        'mask_all_numbers': state.get('fin-import-automation', {}).get('mask_numbers', True)}
            else:
                data = {'version': 2, **state['fin-records-v1'],
                        'budgets': state['fin-budgets'], 'categories': state['fin-categories'],
                        'investments': state.get('fin-investments-v1', empty_portfolio())}
            atomic_write(dest, data)
        except PermissionError:
            return {'ok': False, 'error': 'Permission denied. Choose a writable folder.'}
        except OSError as e:
            return {'ok': False, 'error': 'Not enough disk space to export.' if e.errno == errno.ENOSPC else 'Cannot write export file. Check the destination and retry.'}
        return {'ok': True, 'cancelled': False, 'name': dest.name, 'path': str(dest)}

    @protect
    def load_state(self):
        try: return {'ok':True, 'values':self._store.read()}
        except EXPECTED_ERRORS: return {'ok':False, 'error':'Cannot read local data. Do not delete any files. See README recovery instructions.'}
    @protect
    def save_state(self, values):
        try:
            with self._preview_lock:
                def privacy_state(data):
                    return (data.get('fin-sensitive-values'), __import__('json').loads(data.get('fin-import-automation','{}')).get('mask_numbers'))
                previous=privacy_state(self._store.read()) if self._preview or self._batch_previews else None
                self._store.write(values)
                if previous is not None and previous!=privacy_state(self._store.read()):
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
        allowed={'income','expenses','budgets','history','recurring','settings','credentials','investments','investment_transactions','investment_valuations','investment_rules','investment_targets','masks'}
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
        return {'ok':True,'counts':counts,'history':history,'errors':errors,'selected_hashes':list(dict.fromkeys(f['file_hash'] for f in found))}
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
    def extraction_activity(self):
        """Safe transport counters; no preview lock, file paths, keys or AI text."""
        return {'ok':True, **gemini.response_activity()}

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
                state=self._store.read()
                values=json.loads(state['fin-sensitive-values'])
                privacy=json.loads(state.get('fin-import-automation','{}'))
                result=prepare(raw,values,mask_numbers=privacy.get('mask_numbers',True),automatic_personal='mask_numbers' in privacy)
                token=secrets.token_urlsafe(24)
                self._preview={'token':token,'hash':file_hash,'values':values,'approved':False,**result}
                return {'ok':True,'token':token,'name':row['name'],**{k:v for k,v in result.items() if k!='mapping'}}
            except (MaskingError, UnsupportedDocumentError) as err: return {'ok':False,'error':str(err)}
            except Exception: return {'ok':False,'error':'Cannot prepare PDF. It may be missing, unreadable or unsupported. No AI request made.'}
    def _document(self, token):
        if not isinstance(token, str): return None
        return self._batch_previews.get(token) or (self._preview if self._preview and self._preview['token']==token else None)

    def _verify_preview(self, p):
        import json
        from storage.payslip_sync import fingerprint
        if p['values'] != json.loads(self._store.read()['fin-sensitive-values']):
            raise gemini.AIError('Masking configuration changed. Regenerate preview.')
        row=next((r for r in self._store.import_history() if r['file_hash']==p['hash'] and r['status']!='imported'),None)
        if not row or fingerprint(row['path'])[0]!=p['hash']:
            raise gemini.AIError('PDF changed or was imported. Regenerate preview.')

    @protect
    def approve_masked_preview(self, token):
        with self._preview_lock:
            try:
                p=self._document(token)
                if not p or p.get('running') or p.get('extracted'): raise ValueError()
                self._verify_preview(p)
                p['approved']=True
                p['automatic_approval']=False
                p['approved_scope'],p['approved_model'],p['approved_workflow']=self._approval_context()
                return {'ok':True}
            except (ValueError, OSError, KeyError):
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
            if result['ok']: self._document(token)['automatic_approval']=True
            return result
    @protect
    def discard_masked_preview(self, token=None):
        with self._preview_lock:
            if token is not None:
                p=self._document(token)
                if p and p.get('running'):return {'ok':False,'error':'Request is still running. Wait before retrying.'}
                self._batch_previews.pop(token,None)
                if self._preview is p:self._preview=None
            else:self._preview=None
        return {'ok':True}

    @protect
    def clear_batch_previews(self):
        with self._preview_lock:
            if getattr(self,'_ai_inflight',False):return {'ok':False,'error':'Request is still running.'}
            self._batch_previews.clear();self._preview=None
        return {'ok':True}

    @protect
    def retain_batch_preview(self, token):
        with self._preview_lock:
            p=self._document(token)
            if not p or not p['approved'] or p.get('running') or len(self._batch_previews)>=50 or sum(not q.get('extracted') for q in self._batch_previews.values())>=5 or any(q['hash']==p['hash'] for t,q in self._batch_previews.items() if t!=token):
                return {'ok':False,'error':'Queue limit reached or duplicate preview. Review saved results or remove a document.'}
            self._batch_previews[token]=p
            if self._preview is p:self._preview=None
            return {'ok':True}

    @protect
    def activate_batch_preview(self, token):
        with self._preview_lock:
            p=self._document(token)
            if not p or not p.get('extracted') or p.get('committed'):return {'ok':False,'error':'Batch extraction expired.'}
            self._preview=p  # compatibility only; other tokens remain independently addressable
            return {'ok':True,'extraction':p['extraction'],'review_required':p['review_required']}

    @protect
    def reopen_masked_preview(self, token):
        with self._preview_lock:
            p=self._document(token)
            if not p or p.get('committed') or not p.get('pages'):return {'ok':False,'error':'Preview released. Regenerate to inspect again.'}
            return {'ok':True,'pages':p['pages']}

    def _validate_send(self,p,context):
        import json
        if not p or not p.get('approved') or self._preview_context(p)!=context:
            raise gemini.AIError('Approval expired. Regenerate and approve again.')
        if p.get('automatic_approval') and json.loads(context[2]).get('privacy',True) is not False:
            raise gemini.AIError('Privacy review is enabled. Approve manually.')
        self._verify_preview(p)

    def _record_extraction(self,p,raw,comprehensive=False):
        from ai.review import needs_review
        result=gemini.restore(raw,p['mapping'],comprehensive=comprehensive,coverage=True)
        p.update(extracted=True,extraction=result,review_required=needs_review(result))
        # Keep only unresolved values for explicit local classification; never persist maps.
        c=result['coverage']; unresolved=set(c['missing'])|{x['placeholder'] for x in c['uncertain']}
        p['mapping']={k:v for k,v in p['mapping'].items() if k in unresolved}
        return {'ok':True,'extraction':result,'review_required':p['review_required']}

    @protect
    def resolve_income_coverage(self, token, classifications):
        """Classify unresolved placeholders locally, without sending or exposing originals."""
        import copy
        from ai.review import needs_review
        with self._preview_lock:
            p=self._document(token)
            try:
                if not p or not p.get('extracted') or p.get('committed'):raise gemini.AIError('Extraction expired.')
                remaining=p.get('mapping',{})
                if not isinstance(classifications,list) or not classifications or len(classifications)>len(remaining):raise gemini.AIError('Select unresolved references.')
                result=copy.deepcopy(p['extraction']);c=result['coverage'];seen=set()
                for f in classifications:
                    if not isinstance(f,dict) or set(f)!={'placeholder','name','type'}:raise gemini.AIError('Invalid classification.')
                    ref=f['placeholder'];kind=f['type'];label=f['name']
                    if not isinstance(ref,str) or ref not in remaining or ref in seen or kind not in gemini.CLASSIFICATION_TYPES or kind=='unclassified' or not isinstance(label,str) or not label.strip() or len(label)>100 or any(ord(ch)<32 for ch in label):raise gemini.AIError('Invalid unresolved classification.')
                    seen.add(ref)
                    if kind in gemini.NONFINANCIAL_TYPES:
                        c['excluded'].append({'placeholder':ref,'type':kind})
                    else:
                        # Use the existing restore implementation for numeric/identifier checks.
                        if kind=='net':raise gemini.AIError('A current net pay already exists. Retry extraction to change its identity.')
                        temp={'company':'','month':'','year':'','fields':[f,{'name':'Canonical net','type':'net','placeholder':'LOCAL_NET'}]}
                        restored=gemini.restore(temp,{ref:remaining[ref],'LOCAL_NET':'1'},coverage=True)
                        if restored['coverage']['uncertain'] or len(restored['fields'])!=2:raise gemini.AIError('This reference cannot be restored as a financial value.')
                        field=restored['fields'][0]
                        if any(x['name'].casefold()==field['name'].casefold() for x in result['fields']):raise gemini.AIError('Use distinct field context; duplicate label.')
                        result['fields'].append(field)
                c['missing']=[r for r in c['missing'] if r not in seen];c['uncertain']=[r for r in c['uncertain'] if r['placeholder'] not in seen]
                c['classified']=c['total']-len(c['missing']);c['financial']=len(result['fields'])
                p['mapping']={k:v for k,v in remaining.items() if k not in seen};p['extraction']=result;p['review_required']=needs_review(result)
                return {'ok':True,'extraction':result,'review_required':p['review_required']}
            except (gemini.AIError,TypeError,KeyError) as e:return {'ok':False,'error':str(e) if isinstance(e,gemini.AIError) else 'Invalid classification.'}

    @protect
    def extract_income_batch(self, tokens):
        import secrets
        with self._preview_lock:
            try:
                if not isinstance(tokens,list) or not 1<=len(tokens)<=5 or any(not isinstance(t,str) for t in tokens) or len(set(tokens))!=len(tokens):raise gemini.AIError('Invalid batch selection.')
                if getattr(self,'_ai_inflight',False):raise gemini.AIError('An AI request is already running.')
                provider,key,model,base=self._ai_settings();context=self._approval_context()
                if provider=='custom':raise gemini.AIError('Custom providers use individual requests. Change Workflow settings.')
                if context[:2]!=(providers.scope(provider,base),model):raise gemini.AIError('AI settings changed.')
                docs=[];valid={};results={}
                for t in tokens:
                    p=self._document(t)
                    if p and p.get('extracted') and not p.get('committed'):
                        results[t]={'ok':True,'extraction':p['extraction'],'review_required':p['review_required']};continue
                    try:self._validate_send(p,context)
                    except (ValueError,OSError,KeyError):results[t]={'ok':False,'error':'Approval expired or PDF changed. Regenerate preview.'};continue
                    doc='DOC_'+secrets.token_hex(12);docs.append((doc,p['pages']));valid[doc]=(t,p)
                if not docs:return {'ok':True,'results':results}
                # Split only before sending; never resend a successful document.
                groups=[];group=[]
                for doc in docs:
                    try:providers.validate_batch_documents(group+[doc])
                    except gemini.AIError:
                        if group:groups.append(group);group=[]
                        try:providers.validate_batch_documents([doc])
                        except gemini.AIError as e:results[valid[doc[0]][0]]={'ok':False,'error':str(e)};continue
                    group.append(doc)
                if group:groups.append(group)
                self._ai_inflight=True
                for _,p in valid.values():p['running']=True
            except gemini.AIError as e:return {'ok':False,'error':str(e)}
        try:
            requests=0
            for group in groups:
                with self._preview_lock:
                    if self._approval_context()!=context or any(self._document(valid[d][0]) is not valid[d][1] for d,_ in group):
                        for d,_ in group:results[valid[d][0]]={'ok':False,'error':'Settings changed or queue cancelled.'}
                        continue
                try:
                    requests+=1
                    raw=providers.extract_batch(provider,key,model,group,base)
                except gemini.AIError as e:
                    for d,_ in group:results[valid[d][0]]={'ok':False,'error':str(e)}
                    continue
                with self._preview_lock:
                    for d,_ in group:
                        t,p=valid[d]
                        if self._document(t) is not p or self._approval_context()!=context:results[t]={'ok':False,'error':'Result discarded because settings or queue changed.'};continue
                        try:results[t]=self._record_extraction(p,raw.get(d))
                        except gemini.AIError as e:results[t]={'ok':False,'error':str(e)}
            return {'ok':True,'results':results,'requests':requests}
        finally:
            with self._preview_lock:
                self._ai_inflight=False
                for _,p in valid.values():p['running']=False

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
    def _approval_context(self):
        """Non-secret settings that determine what a preview approval authorizes."""
        import json
        state=self._store.read()
        return (providers.scope(state.get('fin-ai-provider','gemini'),state.get('fin-ai-endpoint','')),
                json.loads(state.get('fin-ai-model','""')),
                state.get('fin-import-automation','{}'))
    @staticmethod
    def _preview_context(preview):
        return (preview.get('approved_scope'),preview.get('approved_model'),preview.get('approved_workflow'))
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
        import json
        with self._preview_lock:
            try:
                p=self._document(token)
                if p and p.get('extracted'):raise gemini.AIError('This document has already been extracted. Review or save the existing result.')
                if getattr(self,'_ai_inflight',False):raise gemini.AIError('An AI request is already running.')
                context=self._approval_context();self._validate_send(p,context)
                provider,key,model,base=self._ai_settings()
                if context[:2]!=(providers.scope(provider,base),model):raise gemini.AIError('AI settings changed.')
                comprehensive=json.loads(context[2]).get('comprehensive',False) is True
                self._ai_inflight=True;p['running']=True
            except (gemini.AIError,OSError,KeyError) as e:return {'ok':False,'error':str(e) if isinstance(e,gemini.AIError) else 'PDF or configuration changed.'}
        try:
            raw=providers.extract(provider,key,model,p['pages'],base,**({'comprehensive':True} if comprehensive else {}))
            with self._preview_lock:
                if self._document(token) is not p or self._approval_context()!=context:raise gemini.AIError('Result discarded because settings or queue changed.')
                return self._record_extraction(p,raw,comprehensive)
        except gemini.AIError as e:return {'ok':False,'error':str(e)}
        finally:
            with self._preview_lock:self._ai_inflight=False;p['running']=False

    @protect
    def confirm_import_destination(self, token, source, period):
        from storage.schema_validator import name, month
        with self._preview_lock:
            try:
                p=self._document(token)
                if not p or p.get('running') or p.get('committed'):raise ValidationError('Document expired or processing.')
                name(source);month(period)
                p['destination']=(source,period)
                return {'ok':True}
            except ValidationError as e:return {'ok':False,'error':str(e)}

    def _validated_request(self,p,known_destination=False, reasons=None):
        def block(message):
            if reasons is not None: reasons.append(message)
            return None
        import json
        from ai.review import needs_review
        from storage.schema_validator import month as valid_month, name as valid_name
        if not p or p.get('committed') or not p.get('extracted'):return block('Extraction is unavailable or already saved.')
        coverage=p['extraction'].get('coverage',{})
        if coverage.get('missing') or coverage.get('uncertain'):return block('Missing or unclassified placeholders must be resolved.')
        if p.get('review_required',True):return block('Full review required: classification or salary totals could not be reconciled.')
        if p.get('approved_workflow') is not None and self._preview_context(p)!=self._approval_context():return block('Workflow or provider settings changed; regenerate the preview.')
        data=p['extraction'];state=self._store.read();prefs=json.loads(state.get('fin-import-automation','{}'))
        months='january february march april may june july august september october november december'.split()
        m=str(data['month']).lower()
        try:
            detected=f"{data['year']}-{(months.index(m)+1 if m in months else int(m)):02d}"
            valid_month(detected);valid_name(data['company'])
        except (ValueError,TypeError):return block('Company or pay period is missing or invalid.')
        destination=p.get('destination')
        if not destination and known_destination is True:
            # Explicit queue consent is limited to an existing exact source and a complete visible period.
            sources=json.loads(state['fin-records-v1'])['earnings']
            source=next((x for x in sources if x.casefold()==data['company'].strip().casefold()),None)
            if source is not None:destination=(source,detected)
        if not destination:return block('Company is not an exact existing income source or the destination is unconfirmed.')
        source,period=destination
        if data['company'].strip().casefold()!=source.casefold() or detected!=period:return block('Confirmed company or period does not match the document.')
        if needs_review(data):return block('Full review required: classification or salary totals could not be reconciled.')
        mode=prefs.get('selection','essential');fields=data['fields']
        if mode=='custom':
            selected=prefs.get('companies',{}).get(source.lower())
            if not selected or not set(selected)<=set(f['type']+':'+f['name'].strip().lower() for f in fields):return block('The company-specific field selection is missing or does not match extracted fields.')
            fields=[f for f in fields if f['type']=='net' or f['type']+':'+f['name'].strip().lower() in selected]
        elif mode=='essential':fields=[f for f in fields if f['type'] in ('earning','deduction','gross','net','deduction_total') or (f['type'] in ('arrears','reimbursement','bonus') and f.get('period') in ('current_month','arrears') and f.get('role')=='component')]
        if len(fields)>150:return block('Too many selected fields; choose at most 150.')
        sources=json.loads(state['fin-records-v1'])['earnings']
        if any(k.casefold()==source.casefold() and any(r['period']==period for r in v['rows']) for k,v in sources.items()):return block('An income record already exists for this company and month.')
        return {'source':source,'period':period,'fields':[{k:f[k] for k in ('name','type','amount')} for f in fields],'confirmed':True,'expected_record_id':None}

    @protect
    def income_save_status(self,token,known_destination=False):
        with self._preview_lock:
            reasons=[];request=self._validated_request(self._document(token),known_destination,reasons)
            return {'ok':True,'eligible':request is not None,'reason':reasons[0] if reasons else ''}

    @protect
    def auto_save_income(self, token, manual_approval=False, known_destination=False):
        import json
        with self._preview_lock:
            prefs=json.loads(self._store.read().get('fin-import-automation','{}'))
            if prefs.get('income',True) is not False and manual_approval is not True:return {'ok':True,'saved':False,'reason':'Manual extraction approval is enabled.'}
            reasons=[];request=self._validated_request(self._document(token),known_destination,reasons)
            if request is None:return {'ok':True,'saved':False,'reason':reasons[0] if reasons else 'Validation requires review.'}
            result=self.commit_income_import(token,request)
            if result.get('conflict'):return {'ok':True,'saved':False,'reason':'An income record already exists for this company and month.'}
            return {**result,'saved':result.get('ok',False)}

    @protect
    def commit_income_import(self, token, request):
        with self._preview_lock:
            p=self._document(token)
            if not p or not p.get('extracted') or p.get('running'):
                return {'ok':False,'validation':True,'error':'Extraction expired. Prepare and extract again.'}
            try:
                coverage=p.get('extraction',{}).get('coverage',{})
                if coverage.get('missing') or coverage.get('uncertain'):raise ValidationError('Classify unresolved references or retry extraction before saving.')
                result=self._store.commit_income_import(p['hash'],request)
                if not result.get('conflict'):
                    p.pop('mapping',None);p.pop('pages',None);p['approved']=False;p['committed']=True
                return {'ok':True,**result}
            except ValidationError as e: return {'ok':False,'validation':True,'error':str(e)}

    @protect
    def validate_financial_backup(self, backup):
        """Validate financial-only backups without mutating persistent data."""
        try:
            need(isinstance(backup,dict) and ((backup.get('version')==1 and set(backup)=={'version','earnings','expenses','budgets','categories'}) or (backup.get('version')==2 and set(backup)=={'version','earnings','expenses','budgets','categories','investments'})),'Invalid financial backup format.')
            values=self._store.read()
            values.update({'fin-records-v1':dumps({'earnings':backup['earnings'],'expenses':backup['expenses']}),
                           'fin-budgets':dumps(backup['budgets']), 'fin-categories':dumps(backup['categories'])})
            if backup['version']==2: values['fin-investments-v1']=dumps(backup['investments'])
            result=validate(values,upgrade=True)
            extra={'investments':result['fin-investments-v1']} if backup['version']==2 else {}
            return {'ok':True,'backup':{'version':backup['version'],**result['fin-records-v1'],'budgets':result['fin-budgets'],'categories':result['fin-categories'],**extra}}
        except ValidationError as err: return {'ok':False,'error':str(err)}
        except EXPECTED_ERRORS: return {'ok':False,'error':'Invalid backup or local storage unavailable.'}


from ai.targeted_import import TargetedImportMixin

class PortfolioBridge(TargetedImportMixin, Bridge):
    pass

# Preserve the existing public Bridge name for tests and desktop integrations.
Bridge = PortfolioBridge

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
    window = webview.create_window('fin.track', str(Path(__file__).parent / 'frontend' / 'portfolio.html'), js_api=bridge, width=1200, height=800, min_size=(720, 540), confirm_close=False)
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
