"""In-memory sanitized preview; never transmit original PDF or mapping."""
import base64
import hashlib
import re
import pymupdf
from .pdf_reader import check_text_based, extract_spans
from .pii_masker import find_pii_targets, whole_value_matches
from .numeric_masker import find_numeric_occurrences
from .pdf_sanitizer import build_sanitized_pdf
from .privacy_validator import validate_sanitized_pdf

from storage.payslip_sync import MAX_PDF_BYTES

MAX_BYTES=MAX_PDF_BYTES
MAX_PREVIEW_BYTES=18_000_000  # Base64 characters, matching provider request limit.
MAX_RENDER_PIXELS=80_000_000
MAX_PAGES=15

class MaskingError(ValueError): pass

def config_for(values):
    return {'sensitive_text':{'custom':values},'masking':{'mask_images_and_logos':True,'remove_pdf_metadata':True,'automatic_field_value_masking':False,'mask_amount_in_words':True},'regex_patterns':{'email':True,'pan':True,'ifsc':True,'urls':True},'field_aliases':{'net_pay_in_words':['Net Pay in Words','Amount in Words','Salary in Words','Net Salary in Words']}}

def normalized(s): return ' '.join(s.casefold().split())

# Conservative exact row labels: ambiguous numeric cells stay tokenized in both modes.
_PAYROLL_LABEL = re.compile(r"(?:basic(?: pay| salary)?|hra|house rent allowance|(?:special|travel|transport|medical|conveyance|other) allowance|(?:performance |annual )?bonus|incentive|gross(?: pay| salary| earnings)?|total earnings|net(?: pay| salary)?|take home pay|total deductions|deductions|professional tax|income tax|tds|(?:employee )?provident fund|pf|epf|esi|esic|reimbursement|arrears)", re.I)
_PRIVATE_LABELS = ['employee name','employee','staff name','employee id','employee code','staff id','personnel number','bank account','bank account number','account no','account number','aadhaar','uan','pan','ifsc','pf number','esi number','mobile','phone','email','address','date of birth','dob']

def _visible_payroll(spans, occurrences, targets, values):
    visible = {}
    for occ in occurrences:
        # Only a single, complete numeric span in an unambiguous payroll row.
        if len(occ.span_contributions)!=1 or not re.fullmatch(r'[+\-]?(?:\d{1,8}|\d{1,3}(?:,\d{2,3}){1,3})(?:\.\d{1,2})?',occ.original):continue
        if len(re.sub(r'\D','',occ.original))>10 or len(re.sub(r'\D','',occ.original.split('.')[0]))>8:continue
        x0,y0,x1,y1=occ.span_contributions[0]['bbox']; cy=(y0+y1)/2
        row=[s for s in spans if s['page']==occ.page and abs((s['bbox'][1]+s['bbox'][3])/2-cy)<=4]
        if any(t.page==occ.page and t.bbox[1]<y1 and t.bbox[3]>y0 for t in targets):continue
        # Require the numeric span to consist entirely of the amount, with a known label directly to its left.
        numeric=[s for s in row if s['bbox'][0]<=x0+1 and s['bbox'][2]>=x1-1 and s['text'].strip()==occ.original]
        if len(numeric)!=1:continue
        left=[s for s in row if s['bbox'][2]<=x0+0.1 and s['text'].strip()]
        if not left:continue
        label=max(left,key=lambda s:s['bbox'][2])['text'].strip().rstrip(':').strip()
        if not _PAYROLL_LABEL.fullmatch(label):continue
        if any(next(whole_value_matches(occ.original, v), None) for v in values):continue
        visible[occ.placeholder]=occ.original
    return visible

def prepare(raw, values, *, mask_numbers=True, automatic_personal=False, plain_payroll=False, configured_only=False):
    if len(raw)>MAX_BYTES: raise MaskingError('PDF exceeds 25 MB limit.')
    if type(mask_numbers) is not bool:raise MaskingError('Invalid number masking preference.')
    config=config_for(values)
    if configured_only:
        plain_payroll=True
        config['masking'].update(configured_only=True, mask_numbers=mask_numbers, mask_images_and_logos=False, mask_amount_in_words=False)
        config['regex_patterns']={}
        config['field_aliases']={}
    elif automatic_personal:
        config['masking']['automatic_field_value_masking']=True
        config['regex_patterns'].update(phone=True, aadhaar=True, bank_account=True, alphanumeric_ids=True)
        config['field_aliases']['private_values']=_PRIVATE_LABELS
    with pymupdf.open(stream=raw,filetype='pdf') as doc:
        if doc.is_encrypted or not 0<len(doc)<=MAX_PAGES: raise MaskingError('Encrypted PDFs or documents over 15 pages are unsupported.')
        if doc.is_repaired: raise MaskingError("PDF required structural repair; export a clean PDF before retrying.")
        check_text_based(doc)
        pixels=0
        for page in doc:
            if not 0 < page.rect.width <= 2500 or not 0 < page.rect.height <= 2500:
                raise MaskingError("PDF page dimensions exceed supported limits.")
            pixels += int((page.rect.width*2.5+1)*(page.rect.height*2.5+1))
            if pixels>MAX_RENDER_PIXELS: raise MaskingError("PDF exceeds total preview rendering limit.")
            if page.rotation or page.rect.width*page.rect.height>2000000 or list(page.widgets() or []) or list(page.annots() or []):
                raise MaskingError('Rotated, oversized, annotated or form PDFs are unsupported in this version.')
            if any(c=='\ufffd' for c in page.get_text()): raise MaskingError('PDF contains unreadable text.')
        spans=extract_spans(doc)
        targets=find_pii_targets(spans,config)
        if automatic_personal and not configured_only:
            # Inline labels (e.g. Employee: Jane Doe), not only split PDF spans.
            from .pii_masker import _target_range
            for span in spans:
                match=re.match(r'^\s*(?:'+ '|'.join(re.escape(v) for v in sorted(_PRIVATE_LABELS,key=len,reverse=True))+r')\s*[:=]\s*(\S.*)$',span['text'],re.I)
                if match:_target_range(span,match.start(1),match.end(1),'private_field',targets)
        # Detect standalone number-word phrases even without a nearby label.
        from .pii_masker import _apply_amount_words
        for span in spans:
            text=span['text'].strip()
            if not configured_only and re.search(r'\b(?:rupees?|paise|only)\b',text,re.I):
                _apply_amount_words([dict(span,text='Amount in Words '+span['text'],chars=[])],['Amount in Words'],targets)
        # Deduplicate targets by geometry.
        targets=list({(t.page,tuple(t.bbox)):t for t in targets}.values())
        occurrences,mapping=find_numeric_occurrences(spans,{(t.page,tuple(t.bbox)) for t in targets})
        if not mapping and not configured_only: raise MaskingError('No numeric values found; cannot prepare income extraction.')
        visible={} if mask_numbers or configured_only else _visible_payroll(spans,occurrences,targets,values)
        config['masking']['visible_payroll']=visible
        config['masking']['plain_payroll']=plain_payroll
        with build_sanitized_pdf(doc,targets,[] if configured_only and not mask_numbers else occurrences,config) as clean:
            # Reload clean serialization before validation. Original PDF never leaves memory.
            buf=clean.tobytes(garbage=4,deflate=True,clean=True)
        with pymupdf.open(stream=buf,filetype='pdf') as clean:
            if configured_only and not mask_numbers:
                # No rewriting: build the internal numeric inventory from what is
                # actually visible after configured redactions. Never send this map.
                _,mapping=find_numeric_occurrences(extract_spans(clean),set())
                visible=dict(mapping)
                config['masking']['visible_payroll']=visible
            report=validate_sanitized_pdf(clean,mapping,config,len(targets))
            text='\n'.join(p.get_text() for p in clean)
            tokens=re.findall(r'V\d{3,}',text)
            if not configured_only or mask_numbers:
                if sorted(tokens)!=sorted(set(mapping)-set(visible) if plain_payroll else mapping): report.fail('Placeholder inventory mismatch.')
            stripped=text if configured_only and not mask_numbers else re.sub(r'V\d{3,}','',text)
            if not configured_only and re.search(r'\b[A-Z]{4}0[A-Z0-9]{6}\b|https?://|www\.',stripped,re.I): report.fail('Sensitive identifier or URL remains.')
            if not report.passed: raise MaskingError('Privacy validation failed. Review masking configuration or PDF layout; no preview approved.')
            pages=[]; total=0
            for page in clean:
                png=page.get_pixmap(matrix=pymupdf.Matrix(2.5,2.5),alpha=False,annots=False).tobytes('png')
                total+=4*((len(png)+2)//3)
                if total>MAX_PREVIEW_BYTES: raise MaskingError('Masked preview exceeds the AI request size limit. Use a smaller PDF.')
                pages.append(base64.b64encode(png).decode('ascii'))
            return {'pages':pages,'mapping':mapping,'placeholder_count':len(mapping)-len(visible) if plain_payroll else len(mapping),**({'visible_payroll':visible} if plain_payroll else {}),'visible_payroll_count':len(visible),'redaction_count':len(targets),'warnings':(['Only configured text and optional numeric text are hidden. Other content, including images and text in images, may be sent to AI.'] if configured_only else ['Configure any additional personal text before processing. Unknown layouts may retain unconfigured text. Small placeholders may be difficult to read.'])}
