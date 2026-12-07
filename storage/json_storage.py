import copy
"""Versioned, modular local JSON storage with recoverable multi-file writes."""
import os
import tempfile
import threading
from datetime import date
from .recurring import LEDGER, new_ledger, generate, schedule_changes
from .portfolio import KEY as PORTFOLIO, empty_portfolio
from pathlib import Path
from .base_storage import BaseStorage
from .schema_validator import validate, encode, parse_json, dumps, need, ValidationError

VERSION = 2
FILES = (
    'data/income_sources.json','data/income.json','data/expenses.json',
    'data/categories.json','data/budgets.json','data/recurring_expenses.json',
    'data/sync_history.json','data/documents.json',
    'config/settings.json','config/mask_config.json','config/storage_config.json',
)
SIMPLE = {'data/expenses.json':'expenses','data/categories.json':'fin-categories',
          'data/budgets.json':'fin-budgets','data/recurring_expenses.json':'fin-recurring-v1',
          'config/mask_config.json':'fin-sensitive-values'}
MARKER = 'config/storage_config.json'


def sync_directory(path):
    if os.name == 'nt': return
    fd = os.open(path,os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)


def atomic_write(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent,prefix='.fintrack-',suffix='.tmp')
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            f.write(dumps(value)); f.write('\n'); f.flush(); os.fsync(f.fileno())
        os.replace(name,path)
        sync_directory(path.parent)
    finally:
        if os.path.exists(name): os.unlink(name)


def read_json(path):
    return parse_json(path.read_text(encoding='utf-8'))


def wrap(data): return {'schema_version':VERSION,'data':data}


def unwrap(doc):
    need(isinstance(doc,dict) and set(doc)=={'schema_version','data'} and doc['schema_version']==VERSION,'Invalid data file schema.')
    return doc['data']


def split(state, old=None):
    records = state['fin-records-v1']
    sources, rows = {}, []
    for name, source in records['earnings'].items():
        sources[name] = {k:v for k,v in source.items() if k!='rows'}
        rows.extend({'source_id':source['id'],'record':r} for r in source['rows'])
    result = {
        'data/income_sources.json':wrap(sources), 'data/income.json':wrap(rows),
        'data/expenses.json':wrap(records['expenses']),
        'data/sync_history.json':(old or {}).get('data/sync_history.json',wrap([])),
        'data/documents.json':(old or {}).get('data/documents.json',wrap([])),
        MARKER:wrap({'provider':'json'}),
        'config/settings.json':wrap({k:v for k,v in state.items() if k not in {'fin-records-v1','fin-budgets','fin-categories','fin-recurring-v1','fin-sensitive-values'}}),
        'config/mask_config.json':wrap({'sensitive_values':state['fin-sensitive-values'],'mask_all_numbers':True,'mask_images_and_logos':True,'remove_pdf_metadata':True,'mask_amount_in_words':True}),
    }
    for path,key in SIMPLE.items():
        if path not in result: result[path]=wrap(state[key])
    return result


def join(files):
    need(set(files)==set(FILES),'Incomplete storage files.')
    typed = {path:unwrap(doc) for path,doc in files.items()}
    need(typed[MARKER]=={'provider':'json'},'Invalid storage provider.')
    sources = typed['data/income_sources.json']
    need(isinstance(sources,dict),'Invalid income sources.')
    earnings = {}
    for name,source in sources.items():
        need(isinstance(source,dict) and 'rows' not in source,'Invalid source metadata.')
        earnings[name]={**source,'rows':[]}
    by_id = {s.get('id'):s for s in earnings.values()}
    need(isinstance(typed['data/income.json'],list),'Invalid income file.')
    for entry in typed['data/income.json']:
        need(isinstance(entry,dict) and set(entry)=={'source_id','record'} and entry['source_id'] in by_id,'Unknown income source reference.')
        by_id[entry['source_id']]['rows'].append(entry['record'])
    settings = typed['config/settings.json']
    need(isinstance(settings,dict) and not set(settings)&{'fin-records-v1','fin-categories','fin-budgets','fin-recurring-v1','fin-sensitive-values'},'Invalid settings file.')
    mask = typed['config/mask_config.json']
    need(isinstance(mask,dict) and set(mask)=={'sensitive_values','mask_all_numbers','mask_images_and_logos','remove_pdf_metadata','mask_amount_in_words'} and all(mask[k] is True for k in mask if k!='sensitive_values'),'Invalid masking configuration.')
    # Reserved for later sync/document integration; never discard them on financial writes.
    for path in ('data/sync_history.json','data/documents.json'):
        need(isinstance(typed[path],list),'Invalid reserved data file.')
    values={**settings,'fin-records-v1':{'earnings':earnings,'expenses':typed['data/expenses.json']},'fin-sensitive-values':mask['sensitive_values']}
    for path,key in SIMPLE.items():
        if key not in ('expenses','fin-sensitive-values'): values[key]=typed[path]
    return validate(encode(values))


class JsonStorage(BaseStorage):
    def __init__(self, directory):
        self.root=Path(directory)
        self.root.mkdir(parents=True,exist_ok=True)
        self.lock=threading.RLock()
        self.journal=self.root/'.pending-transaction.json'
        self.backup=self.root/'backups'/'last_good.json'
        self.legacy=self.root/'state.json'

    def _files(self): return {p:read_json(self.root/p) for p in FILES}

    def _apply(self, changes):
        for path,doc in changes.items():
            if path!=MARKER: atomic_write(self.root/path,doc)
        if MARKER in changes: atomic_write(self.root/MARKER,changes[MARKER])

    def _recover(self):
        if not self.journal.exists(): return
        txn=read_json(self.journal)
        need(isinstance(txn,dict) and set(txn)=={'schema_version','changes'} and txn['schema_version']==VERSION,'Invalid recovery journal.')
        changes=txn['changes']
        need(isinstance(changes,dict) and bool(changes) and set(changes)<=set(FILES),'Invalid recovery paths.')
        candidate={p:changes[p] if p in changes else read_json(self.root/p) for p in FILES}
        join(candidate)
        self._apply(changes)
        self.journal.unlink(); sync_directory(self.root)

    def _commit(self, target, old=None):
        join(target)
        changes={p:doc for p,doc in target.items() if old is None or doc!=old[p]}
        if not changes: return
        if old is not None:
            # Full rolling snapshot for recovery; domain files are only rewritten when changed.
            atomic_write(self.backup,{'schema_version':VERSION,'files':old})
        atomic_write(self.journal,{'schema_version':VERSION,'changes':changes})
        self._apply(changes)
        self.journal.unlink(); sync_directory(self.root)

    def _initialize(self):
        self._recover()
        if (self.root/MARKER).exists(): return
        need(not any((self.root/p).exists() for p in FILES),'Incomplete storage. Restore from backup before proceeding.')
        values={}
        if self.legacy.exists():
            old=read_json(self.legacy)
            need(isinstance(old,dict) and old.get('version')==1 and 'values' in old,'Invalid Phase 1 data.')
            values=old['values']
        state=validate(values,upgrade=True)
        # Legacy file remains untouched, including after migration.
        self._commit(split(state))

    def read(self):
        with self.lock:
            self._initialize()
            return encode(join(self._files()))

    def write(self, values):
        state=validate(values)
        with self.lock:
            self._initialize()
            old=self._files(); previous=join(old)
            # Ledger is backend-owned: stale UI snapshots cannot erase tombstones.
            # If a recovery replay generated payments after the UI's last snapshot,
            # preserve those unseen rows. Known generated rows can still be deleted.
            seen=set(state.get(LEDGER,new_ledger())['completed'])
            received={e.get('recurring_reference') for e in state['fin-records-v1']['expenses']}
            for e in previous['fin-records-v1']['expenses']:
                ref=e.get('recurring_reference')
                if ref and ref not in seen and ref not in received:
                    state['fin-records-v1']['expenses'].append(e)
            prior_rules = {r['id']:r for r in previous['fin-recurring-v1']}
            edited = any(r['id'] in prior_rules and r != prior_rules[r['id']] for r in state['fin-recurring-v1'])
            if LEDGER in previous or edited or any('recurring_reference' in e for e in previous['fin-records-v1']['expenses']):
                state[LEDGER]=previous.get(LEDGER,new_ledger())
                schedule_changes(previous,state,date.today())
                state[LEDGER]['completed']=sorted(set(state[LEDGER]['completed']) | {e['recurring_reference'] for e in previous['fin-records-v1']['expenses'] if 'recurring_reference' in e})
            else:
                state.pop(LEDGER,None)
            self._commit(split(state,old),old)

    def run_recurring(self, as_of=None):
        with self.lock:
            self._initialize()
            old=self._files(); state=join(old)
            added=generate(state,as_of)
            # Avoid rewriting unrelated settings for an empty fresh install.
            if not state[LEDGER]['completed'] and not state[LEDGER]['effective_from'] and LEDGER not in join(old):
                state.pop(LEDGER)
            self._commit(split(state,old),old)
            return added, encode(state)

    def clear_financial_data(self):
        return self.clear_selected_data(['income','expenses','budgets','history','investments'])

    def clear_selected_data(self, selections):
        allowed={'income','expenses','budgets','history','recurring','settings','credentials','investments','investment_transactions','investment_valuations','investment_rules','investment_targets','masks'}
        need(isinstance(selections,list) and bool(selections) and all(isinstance(k,str) and k in allowed for k in selections) and len(set(selections))==len(selections),'Select valid data to clear.')
        with self.lock:
            self._initialize()
            old=self._files(); state=join(old)
            records=state['fin-records-v1']
            if 'income' in selections: records['earnings']={}
            if 'expenses' in selections:
                refs={e['recurring_reference'] for e in records['expenses'] if 'recurring_reference' in e}
                if refs:
                    ledger=state.setdefault(LEDGER,new_ledger())
                    ledger['completed']=sorted(set(ledger['completed']) | refs)
                records['expenses']=[]
            if 'investments' in selections:
                state[PORTFOLIO]=empty_portfolio()
            else:
                investment_parts={'investment_transactions':'transactions','investment_valuations':'valuations','investment_rules':'rules','investment_targets':'targets'}
                if any(key in selections for key in investment_parts):
                    portfolio=state.setdefault(PORTFOLIO,empty_portfolio())
                    for key,part in investment_parts.items():
                        if key in selections: portfolio[part]=[]
                    # A valuation cannot survive removing its ledger; retain confirmed occurrence IDs.
                    if 'investment_transactions' in selections: portfolio['valuations']=[]
            if 'masks' in selections: state['fin-sensitive-values']=[]
            if 'budgets' in selections: state['fin-budgets']=[]
            if 'recurring' in selections: state['fin-recurring-v1']=[]
            if 'settings' in selections:
                state['fin-sensitive-values']=[]
                for key in ('fin-payslip-folder','fin-ai-provider','fin-ai-endpoint','fin-ai-model','fin-import-automation','fin-theme','fin-page-sizes-v1'):
                    state.pop(key,None)
            target=split(state,old)
            if 'history' in selections:
                target['data/sync_history.json']=wrap([])
                target['data/documents.json']=wrap([])
            self._commit(target,old)
            return encode(state)

    def import_history(self):
        with self.lock:
            self._initialize()
            files=self._files(); join(files)
            return unwrap(files['data/sync_history.json'])

    def register_documents(self, found):
        from .payslip_sync import merge
        with self.lock:
            self._initialize()
            old=self._files(); join(old)
            import copy
            history=copy.deepcopy(unwrap(old['data/sync_history.json']))
            counts=merge(history,found)
            target={**old,'data/sync_history.json':wrap(history)}
            self._commit(target,old)
            return counts, history

    def commit_income_import(self, file_hash, request):
        from .income_import import apply_income
        from .payslip_sync import stamp, fingerprint
        with self.lock:
            self._initialize()
            old=self._files(); state=join(old)
            history=copy.deepcopy(unwrap(old['data/sync_history.json']))
            entry=next((r for r in history if r['file_hash']==file_hash),None)
            need(entry is not None,'Document not registered. Sync again.')
            if entry['status']=='imported':
                return {'already_imported':True,'values':encode(state),'history':history}
            try: unchanged=fingerprint(entry['path'])[0]==file_hash
            except (OSError,ValueError): unchanged=False
            need(unchanged,'Original PDF changed or is unavailable. Sync and extract again.')
            result=apply_income(state,request)
            if result['conflict']: return result
            entry.update(status='imported',imported_at=stamp(),source_id=result['source_id'],period=result['period'],record_id=result['record_id'])
            target=split(state,old); target['data/sync_history.json']=wrap(history)
            self._commit(target,old)
            return {**result,'values':encode(state),'history':history}

    def restore_last_good(self):
        """Explicit offline recovery; preserve current bytes before replacing them."""
        with self.lock:
            backup=read_json(self.backup)
            need(isinstance(backup,dict) and set(backup)=={'schema_version','files'} and backup['schema_version']==VERSION,'Invalid recovery backup.')
            files=backup['files']; join(files)
            import shutil, uuid
            quarantine=self.root/'backups'/('before_restore_'+uuid.uuid4().hex)
            for path in (*FILES,'.pending-transaction.json'):
                src=self.root/path
                if src.is_file():
                    dest=quarantine/path; dest.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src,dest)
            # Complete replacement is recoverable even if existing domain files are corrupt.
            self._commit(files)
