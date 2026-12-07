"""Provider adapters; no document uploads except approved, sanitized PNGs."""
import json,re
from urllib.parse import urlsplit
from hashlib import sha256
import httpx
from . import gemini
from .gemini import AIError, PROMPT

PROVIDERS={'gemini','openai','anthropic','custom'}
OPENAI='https://api.openai.com/v1'
CLAUDE='https://api.anthropic.com/v1'

def endpoint(value):
    try:
        if not isinstance(value,str) or len(value)>500 or not re.fullmatch(r'https://[A-Za-z0-9.:-]+(?:/[A-Za-z0-9._~/-]*)?',value):raise ValueError()
        u=urlsplit(value)
        if not u.hostname or u.username or u.password or u.query or u.fragment or any(p in ('.','..') for p in u.path.split('/')):raise ValueError()
        _=u.port
        return value.rstrip('/')
    except ValueError:raise AIError('Enter a trusted HTTPS API base URL without credentials, query or fragment.') from None

def scope(provider,base=''):
    if provider not in PROVIDERS:raise AIError('Select a supported AI provider.')
    return 'custom-'+sha256(endpoint(base).encode()).hexdigest() if provider=='custom' else provider

def model_id(provider,model):
    if provider=='gemini':return gemini.model_id(model)
    if provider not in PROVIDERS or not isinstance(model,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,149}',model) or '..' in model:raise AIError('Enter a valid model ID.')
    return model

def request(provider,key,url,body=None,client=None):
    if not isinstance(key,str) or not key or len(key)>512 or any(ord(c)<33 or ord(c)>126 for c in key):raise AIError('Enter a valid API key.')
    headers={'x-api-key':key,'anthropic-version':'2023-06-01'} if provider=='anthropic' else {'Authorization':'Bearer '+key}
    activity=gemini.begin_response_activity() if body is not None else None
    try:
        with httpx.Client(timeout=httpx.Timeout(180,connect=15),follow_redirects=False,trust_env=False) if client is None else gemini._borrow(client) as c:
            with c.stream('POST' if body is not None else 'GET',url,headers=headers,**({'json':body} if body is not None else {})) as r:
                if r.status_code!=200:
                    raise AIError({400:'Provider rejected the request. Check model capabilities and input limits.',401:'Invalid API key. Update credentials.',403:'Access denied. Check permissions and billing.',404:'Model or endpoint not found.',413:'Masked document exceeds provider size limit.',429:'Provider quota or rate limit reached. Check usage before retrying.'}.get(r.status_code,'Provider unavailable. Retry later.' if r.status_code>=500 else 'Provider request failed. Check settings.'))
                return gemini.read_response(r, activity)
    except httpx.ConnectTimeout: raise AIError('AI connection timed out. Check internet access.') from None
    except httpx.ReadTimeout: raise AIError('AI response timed out after waiting for data. The provider may still have processed the request. Check usage before retrying.') from None
    except httpx.TimeoutException:raise AIError('AI request timed out. Retry when ready.') from None
    except httpx.HTTPError:raise AIError('Cannot reach AI provider. Check internet access and endpoint.') from None
    except (json.JSONDecodeError,UnicodeError):raise AIError('Provider returned an invalid response.') from None

def test_connection(provider,key,model,base='',client=None):
    model=model_id(provider,model)
    if provider=='gemini':return gemini.test_connection(key,model,**({'client':client} if client else {}))
    from urllib.parse import quote
    host=CLAUDE if provider=='anthropic' else OPENAI if provider=='openai' else endpoint(base)
    result=request(provider,key,host+'/models/'+quote(model,safe=''),client=client)
    if not isinstance(result,dict) or result.get('id')!=model:raise AIError('Model access could not be verified.')

# Portable JSON instruction; strict validation is performed locally by restore().
INSTRUCTION=gemini.COVERAGE_PROMPT+'\nJSON object shape: {"company":"", "month":"", "year":"", "fields":[{"name":"Basic Salary","placeholder":"V001","type":"earning","period":"current_month","role":"component","context":"Current"}]}. Use the classification types specified above.'

def extract(provider,key,model,pages,base='',client=None,comprehensive=False):
    model=model_id(provider,model)
    if not pages or sum(map(len,pages))>18_000_000:raise AIError('Masked preview exceeds the inline AI request size limit.')
    if provider=='gemini':return gemini.extract(key,model,pages,**({'client':client} if client else {}),**({'comprehensive':True} if comprehensive else {}))
    instruction=INSTRUCTION
    if provider=='anthropic':
        if any(len(p)>6_600_000 for p in pages):raise AIError('A masked page exceeds the Claude image size limit.')
        body={'model':model,'max_tokens':16384,'messages':[{'role':'user','content':[{'type':'text','text':instruction}]+[{'type':'image','source':{'type':'base64','media_type':'image/png','data':p}} for p in pages]}]}
        result=request(provider,key,CLAUDE+'/messages',body,client)
    else:
        host=OPENAI if provider=='openai' else endpoint(base)
        body={'model':model,'messages':[{'role':'user','content':[{'type':'text','text':instruction}]+[{'type':'image_url','image_url':{'url':'data:image/png;base64,'+p}} for p in pages]}],'response_format':{'type':'json_object'}}
        if provider=='openai':body['store']=False
        result=request(provider,key,host+'/chat/completions',body,client)
    try:
        if provider=='anthropic':
            if result['stop_reason']!='end_turn':raise ValueError()
            text=''.join(p['text'] for p in result['content'] if p['type']=='text')
        else:
            choice=result['choices'][0]
            if choice['finish_reason']!='stop' or choice['message'].get('refusal'):raise ValueError()
            text=choice['message']['content']
        return gemini.strict_json(text)
    except (KeyError,IndexError,TypeError,ValueError,AttributeError,RecursionError):raise AIError('Provider returned incomplete or malformed extraction. Retry or choose a compatible vision model.') from None


MAX_BATCH_PAGES = 30
MAX_BATCH_BYTES = 18_000_000


def validate_batch_documents(documents):
    """Validate boundaries and budgets before any provider receives images."""
    if not isinstance(documents, (list, tuple)) or not 1 <= len(documents) <= 5:
        raise AIError('Invalid batch selection. Select one to five documents.')
    ids = set()
    page_count = byte_count = 0
    for item in documents:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise AIError('Invalid batch document.')
        doc, pages = item
        if not isinstance(doc, str) or not re.fullmatch(r'DOC_[A-Za-z0-9_-]{1,64}', doc) or doc in ids:
            raise AIError('Invalid or duplicate batch document ID.')
        ids.add(doc)
        if not isinstance(pages, (list, tuple)) or not pages:
            raise AIError('Batch document has no masked pages.')
        for page in pages:
            if not isinstance(page, str) or not page or not page.isascii():
                raise AIError('Invalid masked batch page.')
            page_count += 1
            byte_count += len(page)
            if page_count > MAX_BATCH_PAGES or byte_count > MAX_BATCH_BYTES:
                raise AIError('Batch exceeds page or inline request limits. Retry with fewer documents.')


def extract_batch(provider,key,model,documents,base='',client=None):
    """One request, explicitly delimited documents; never combine value maps."""
    model=model_id(provider,model)
    validate_batch_documents(documents)
    # The single-document prompt contains a conflicting top-level JSON contract.
    coverage = gemini.COVERAGE_PROMPT.replace('Return only JSON with company, month, year and fields containing name, placeholder, type.', '')
    instruction = coverage + (' Return only one JSON object with a documents array. '
        'Each element must have exactly document_id, company, month, year and fields; '
        'each field has exactly name, placeholder, type, period, role and context. '
        'Return exactly one element for every BEGIN DOCUMENT ID, even if unreadable. '
        'Never use an ID from another group. Classify placeholders independently for each group. '
        'The same placeholder may occur in different groups but never twice within a group.')
    parts=[('text',instruction)]
    for doc,pages in documents:
        parts.append(('text','BEGIN DOCUMENT '+doc))
        parts.extend(('image',p) for p in pages)
        parts.append(('text','END DOCUMENT '+doc))
    if provider=='gemini':
        import copy
        schema=copy.deepcopy(gemini.SCHEMA);schema['properties']['document_id']={'type':'STRING'};schema['required'].append('document_id')
        body={'contents':[{'role':'user','parts':[{'text':v} if k=='text' else {'inlineData':{'mimeType':'image/png','data':v}} for k,v in parts]}],'generationConfig':{'responseMimeType':'application/json','responseSchema':{'type':'OBJECT','properties':{'documents':{'type':'ARRAY','items':schema}},'required':['documents']},'temperature':0}}
        result=gemini.request(key,model,body,client)
    elif provider=='anthropic':
        if any(k=='image' and len(v)>6_600_000 for k,v in parts):raise AIError('A masked page exceeds the Claude image size limit.')
        body={'model':model,'max_tokens':16384,'messages':[{'role':'user','content':[{'type':'text','text':v} if k=='text' else {'type':'image','source':{'type':'base64','media_type':'image/png','data':v}} for k,v in parts]}]}
        result=request(provider,key,CLAUDE+'/messages',body,client)
    else:
        body={'model':model,'messages':[{'role':'user','content':[{'type':'text','text':v} if k=='text' else {'type':'image_url','image_url':{'url':'data:image/png;base64,'+v}} for k,v in parts]}],'response_format':{'type':'json_object'}}
        if provider=='openai':body['store']=False
        result=request(provider,key,(OPENAI if provider=='openai' else endpoint(base))+'/chat/completions',body,client)
    try:
        if provider=='gemini':
            c=result['candidates'][0]
            if c.get('finishReason')!='STOP':raise ValueError()
            text=''.join(p['text'] for p in c['content']['parts'] if 'text' in p and not p.get('thought'))
        elif provider=='anthropic':
            if result['stop_reason']!='end_turn':raise ValueError()
            text=''.join(p['text'] for p in result['content'] if p['type']=='text')
        else:
            c=result['choices'][0]
            if c['finish_reason']!='stop' or c['message'].get('refusal'):raise ValueError()
            text=c['message']['content']
        return split_batch(gemini.strict_json(text),[d for d,_ in documents])
    except (KeyError,IndexError,TypeError,ValueError,AttributeError,RecursionError):raise AIError('Invalid batch response. Retry documents individually.') from None


def split_batch(result,ids):
    if not isinstance(result,dict) or set(result)!={'documents'} or not isinstance(result['documents'],list):raise AIError('Invalid batch structure.')
    if not isinstance(ids, (list, tuple)) or not 1 <= len(ids) <= 5 or any(not isinstance(d, str) for d in ids) or len(set(ids)) != len(ids):
        raise AIError('Invalid expected batch document IDs.')
    if len(result['documents']) > 2 * len(ids):
        raise AIError('Too many batch document results.')
    out={}; duplicates=set()
    for row in result['documents']:
        if not isinstance(row,dict) or not isinstance(row.get('document_id'),str) or row['document_id'] not in ids:raise AIError('Unknown batch document ID.')
        doc=row['document_id']
        if doc in out:duplicates.add(doc)
        out[doc]={k:v for k,v in row.items() if k!='document_id'}
    for doc in duplicates:out.pop(doc,None)
    return out
