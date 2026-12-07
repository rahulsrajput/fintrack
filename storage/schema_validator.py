"""Validate the UI bridge payload. Never log payloads or credentials."""
import datetime as dt
import json
import math
import re
import uuid
from .recurring import LEDGER, new_ledger
from .portfolio import KEY as PORTFOLIO, validate_portfolio

KEYS = frozenset({'fin-records-v1','fin-budgets','fin-categories','fin-sensitive-values','fin-payslip-folder','fin-ai-provider','fin-ai-endpoint','fin-ai-model','fin-import-automation','fin-recurring-v1','fin-theme','fin-page-sizes-v1',LEDGER,PORTFOLIO})
RAW = {'fin-payslip-folder','fin-ai-provider','fin-ai-endpoint','fin-theme'}
RESERVED = {'__proto__','constructor','prototype','period','_record_id','__new_source__'}
DEFAULT_CATEGORIES = ['Food','Transport','Bills','Shopping','Health','Misc']
MAX_BYTES = 25_000_000

class ValidationError(ValueError):
    pass


def need(condition, message):
    if not condition:
        raise ValidationError(message)


def parse_json(text):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            need(key not in result, 'Duplicate JSON key.')
            result[key] = value
        return result
    return json.loads(text, object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValidationError('Non-finite number.')))


def dumps(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def text(value, name, *, empty=False, limit=10000):
    need(isinstance(value, str) and len(value) <= limit and (empty or bool(value.strip())), f'Invalid {name}.')
    return value


def name(value):
    text(value, 'name', limit=300)
    need(value.strip() == value and value not in RESERVED and value not in {'All','Auto'}, 'Reserved or invalid name.')
    return value


def amount(value, *, positive=False, nullable=False):
    if nullable and value is None:
        return
    need(type(value) in (int,float) and abs(value) <= 10**15 and math.isfinite(value), 'Invalid monetary amount.')
    need(not positive or value > 0, 'Amount must be positive.')


def month(value):
    need(isinstance(value, str) and re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', value) is not None and value[:4] != '0000', 'Invalid month.')


def date(value):
    need(isinstance(value, str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value) is not None, 'Invalid date.')
    try:
        dt.date.fromisoformat(value)
    except ValueError:
        raise ValidationError('Invalid calendar date.') from None


def unique_strings(values, label):
    need(isinstance(values, list), f'Invalid {label}.')
    for value in values: name(value)
    need(len({v.casefold() for v in values}) == len(values), f'Duplicate {label}.')


def object_keys(obj, required, optional=()):
    need(isinstance(obj, dict) and set(required) <= obj.keys() and obj.keys() <= set(required) | set(optional), 'Invalid record structure.')


def record_id(record, key, ids, upgrade):
    if key not in record and upgrade:
        record[key] = str(uuid.uuid4())
    value = text(record.get(key), 'record ID', limit=128)
    need(value not in ids, 'Duplicate record ID.')
    ids.add(value)


def decode(values):
    need(isinstance(values, dict), 'Invalid application state.')
    need(all(k in KEYS and isinstance(v, str) for k,v in values.items()), 'Unknown storage key or invalid value.')
    need(len(dumps(values).encode('utf-8')) <= MAX_BYTES, 'Storage limit exceeded.')
    return {k: v if k in RAW else parse_json(v) for k,v in values.items()}


def encode(state):
    return {k:v if k in RAW else dumps(v) for k,v in state.items()}


def validate(values, *, upgrade=False):
    """Return canonical typed state. Upgrade only fills missing legacy metadata."""
    s = decode(values)
    if PORTFOLIO in s: validate_portfolio(s[PORTFOLIO])
    records = s.setdefault('fin-records-v1', {'earnings':{}, 'expenses':[]})
    object_keys(records, {'earnings','expenses'})
    earnings, expenses = records['earnings'], records['expenses']
    need(isinstance(earnings, dict) and isinstance(expenses, list), 'Invalid financial records.')
    unique_strings(list(earnings), 'income sources')
    ids = set()
    for source in earnings.values():
        object_keys(source, {'rows'}, {'id','color','netKey','columns','labels'})
        need(isinstance(source['rows'], list), 'Invalid income rows.')
        record_id(source,'id',ids,upgrade)
        if upgrade:
            source.setdefault('color','blue')
            source.setdefault('netKey','net_gain' if any(isinstance(r,dict) and 'net_gain' in r for r in source['rows']) else 'net')
            source.setdefault('labels',{})
            source.setdefault('columns',list(dict.fromkeys(k for r in source['rows'] if isinstance(r,dict) for k in r if k not in {'period','_record_id',source['netKey']})))
        net = name(source.get('netKey'))
        cols = source.get('columns')
        unique_strings(cols, 'income columns')
        need(net not in cols and net.casefold() not in {c.casefold() for c in cols}, 'Net column duplicated.')
        need(isinstance(source.get('labels'), dict), 'Invalid income labels.')
        for k,v in source['labels'].items():
            need(k in [*cols,net], 'Unknown column label.')
            text(v,'column label',limit=300)
        text(source.get('color'),'source color',limit=40)
        months = set()
        for row in source['rows']:
            object_keys(row, {'period',net} if upgrade else {'period',net,'_record_id'}, set(cols)|{'_record_id'})
            record_id(row,'_record_id',ids,upgrade)
            month(row['period'])
            need(row['period'] not in months,'Income source already has a record for this month.')
            months.add(row['period'])
            amount(row[net])
            for k in cols:
                if k in row: amount(row[k],nullable=True)
    budgets = s.setdefault('fin-budgets',[])
    categories = s.setdefault('fin-categories', DEFAULT_CATEGORIES.copy())
    recurring = s.setdefault('fin-recurring-v1',[])
    for arr in (expenses,budgets,recurring): need(isinstance(arr,list),'Invalid financial list.')
    unique_strings(categories,'categories')
    if upgrade:
        # Legacy category edits could omit a category referenced by a rule.
        for row in [*expenses,*budgets,*recurring]:
            if isinstance(row,dict) and isinstance(row.get('category'),str) and row['category'] not in categories:
                categories.append(row['category'])
        unique_strings(categories,'categories')
    need(bool(categories),'At least one category is required.')
    for row in expenses:
        object_keys(row, {'date','merchant','category','amount','via','note'}, {'id','recurring_reference'})
        record_id(row,'id',ids,upgrade)
        date(row['date']); amount(row['amount'],positive=True)
        text(row['merchant'],'merchant'); text(row['via'],'payment method'); text(row['note'],'note',empty=True)
        need(row['category'] in categories,'Unknown expense category.')
        if 'recurring_reference' in row: text(row['recurring_reference'],'recurring reference')
    budget_keys = set()
    for row in budgets:
        object_keys(row, {'month','category','limit'}, {'id'})
        record_id(row,'id',ids,upgrade)
        month(row['month']); amount(row['limit'],positive=True)
        need(row['category'] in categories,'Unknown budget category.')
        key = (row['month'],row['category'])
        need(key not in budget_keys,'Duplicate monthly category budget.'); budget_keys.add(key)
    for row in recurring:
        object_keys(row, {'name','amount','category','via','day','start','end','enabled'}, {'id'})
        record_id(row,'id',ids,upgrade)
        text(row['name'],'recurring name'); text(row['via'],'payment method'); amount(row['amount'],positive=True)
        need(row['category'] in categories,'Unknown recurring category.')
        need(type(row['day']) is int and 1 <= row['day'] <= 31,'Invalid recurring day.')
        date(row['start'])
        if row['end'] not in ('',None):
            date(row['end']); need(row['end'] >= row['start'],'Recurring end date precedes start date.')
        need(type(row['enabled']) is bool,'Invalid recurring flag.')
    if LEDGER in s:
        ledger = s[LEDGER]
        object_keys(ledger, {'completed','effective_from'})
        need(isinstance(ledger['completed'],list) and isinstance(ledger['effective_from'],dict),'Invalid recurring ledger.')
        for ref in ledger['completed']: text(ref,'recurring reference',limit=256)
        need(len(set(ledger['completed']))==len(ledger['completed']),'Duplicate recurring ledger reference.')
        for key, value in ledger['effective_from'].items():
            text(key,'rule ID',limit=128); date(value)
    masks = s.setdefault('fin-sensitive-values',[])
    need(isinstance(masks,list),'Invalid masking values.')
    for value in masks: text(value,'masking value')
    need(len({v.casefold() for v in masks})==len(masks),'Duplicate masking value.')
    for key in ('fin-payslip-folder','fin-ai-model'):
        if key in s: text(s[key], 'setting', empty=True)
    if 'fin-ai-provider' in s: need(s['fin-ai-provider'] in {'gemini','openai','anthropic','custom'},'Invalid AI provider.')
    if 'fin-ai-endpoint' in s:
        from ai.providers import endpoint, AIError
        try:
            if s['fin-ai-endpoint']:endpoint(s['fin-ai-endpoint'])
        except AIError as e:raise ValidationError(str(e)) from None
    if 'fin-theme' in s: need(s['fin-theme'] in {'light','dark'},'Invalid theme.')
    for key, allowed in [('fin-import-automation',{'privacy','income','comprehensive','batch_size','selection','companies','mask_numbers','schema_metadata'}),('fin-page-sizes-v1',{'earn','exp','history','inv'})]:
        if key in s:
            obj = s[key]; object_keys(obj,set(),allowed)
            if key=='fin-import-automation':
                need(all(type(v) is bool for k,v in obj.items() if k in ('privacy','income','comprehensive','mask_numbers')),'Invalid review preference.')
                need(type(obj.get('batch_size',1)) is int and obj.get('batch_size',1) in (1,2,3,5),'Invalid batch size.')
                need(obj.get('selection','essential') in ('essential','all','custom'),'Invalid field selection.')
                companies=obj.get('companies',{})
                need(isinstance(companies,dict) and len(companies)<=200,'Invalid company preferences.')
                for company,fields in companies.items():
                    need(isinstance(company,str) and 0<len(company)<=200 and isinstance(fields,list) and len(fields)<=150 and all(isinstance(f,str) and 0<len(f)<=250 for f in fields) and len(set(fields))==len(fields),'Invalid company fields.')
                metadata=obj.get('schema_metadata',{})
                need(isinstance(metadata,dict) and set(metadata)<=set(companies),'Invalid schema metadata.')
                ids=set()
                for key,entry in metadata.items():
                    object_keys(entry,{'id','name','match'},set())
                    need(isinstance(entry['id'],str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}',entry['id']) is not None and entry['id'] not in ids,'Invalid schema ID.')
                    ids.add(entry['id'])
                    need(all(isinstance(entry[k],str) and len(entry[k])<=200 and not any(ord(c)<32 for c in entry[k]) for k in ('name','match')) and entry['name'].strip().lower()==key,'Invalid schema name or match text.')
            else: need(all(type(v) is int and v in (5,10,20,50) for v in obj.values()),'Invalid page size.')
    return s
