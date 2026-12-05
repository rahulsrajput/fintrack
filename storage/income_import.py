"""Validate a user-confirmed extraction against the current financial state."""
from uuid import uuid4
import hashlib, json
from .schema_validator import need, name, month, amount


def apply_income(state, request):
    need(isinstance(request,dict) and set(request)=={'source','period','fields','confirmed','expected_record_id'},'Invalid import request.')
    need(request['confirmed'] is True,'Confirm company and month before saving.')
    source_name=request['source']; name(source_name); period=request['period']; month(period)
    fields=request['fields']; need(isinstance(fields,list) and 1<=len(fields)<=150,'Add at least one financial field.')
    seen=set(); net=[]
    for f in fields:
        need(isinstance(f,dict) and set(f)=={'name','type','amount'},'Invalid financial field.')
        name(f['name']); need(f['name'].casefold() not in seen,'Duplicate field name.'); seen.add(f['name'].casefold())
        amount(f['amount']); need(f['type'] in ('earning','deduction','gross','net','other','arrears','reimbursement','bonus','contribution','ytd','annual','rate','deduction_total'),'Invalid field type.')
        if f['type']=='net': net.append(f)
    need(len(net)==1,'Exactly one net pay field is required.')
    earnings=state['fin-records-v1']['earnings']
    existing=next((k for k in earnings if k.casefold()==source_name.casefold()),None)
    if existing is not None: source_name=existing
    source=earnings.setdefault(source_name,{'id':str(uuid4()),'color':'blue','netKey':'net','columns':[],'labels':{},'rows':[]})
    old=next((r for r in source['rows'] if r['period']==period),None)
    expected=request['expected_record_id']
    revision=hashlib.sha256(json.dumps([source['id'],old],sort_keys=True).encode()).hexdigest() if old else None
    if old and expected!=revision:
        return {'conflict':True,'record_id':old['_record_id'],'revision':revision,'source':source_name,'period':period,'net':old[source['netKey']]}
    need(old is not None or expected is None,'Existing record changed. Review again.')
    row={'period':period,'_record_id':old['_record_id'] if old else str(uuid4()),source['netKey']:net[0]['amount']}
    # Map existing visible labels case-insensitively; use stable generated keys for new columns.
    def label(k):
        return source['labels'].get(k,k.replace('_',' ').title())
    for f in fields:
        if f['type']=='net': continue
        target=f['name'].casefold()
        need(target not in {source['netKey'].casefold(),label(source['netKey']).casefold()},'Non-net field conflicts with net pay.')
        matches=[k for k in source['columns'] if target in {k.casefold(),label(k).casefold()}]
        need(len(matches)<=1,'Ambiguous existing column. Rename the field.')
        key=matches[0] if matches else 'import_'+uuid4().hex
        need(key not in row,'Multiple fields match the same column.')
        if not matches: source['columns'].append(key); source['labels'][key]=f['name']
        row[key]=f['amount']
    if old: source['rows'][source['rows'].index(old)]=row
    else: source['rows'].append(row)
    return {'conflict':False,'source':source_name,'source_id':source['id'],'period':period,'record_id':row['_record_id']}
