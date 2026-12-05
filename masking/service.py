"""In-memory sanitized preview; never transmit original PDF or mapping."""
import base64
import hashlib
import re
import pymupdf
from .pdf_reader import check_text_based, extract_spans
from .pii_masker import find_pii_targets, MaskTarget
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

def prepare(raw, values):
    if len(raw)>MAX_BYTES: raise MaskingError('PDF exceeds 25 MB limit.')
    config=config_for(values)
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
        # Search across PDF spans and whitespace using native search, in addition to exact span matching.
        for page in doc:
            for value in values:
                for rect in page.search_for(value):
                    targets.append(MaskTarget(page.number,tuple(rect),'configured',value))
        # Detect standalone number-word phrases even without a nearby label.
        from .pii_masker import _apply_amount_words
        for span in spans:
            text=span['text'].strip()
            if re.search(r'\b(?:rupees?|paise|only)\b',text,re.I):
                _apply_amount_words([dict(span,text='Amount in Words '+span['text'],chars=[])],['Amount in Words'],targets)
        # Deduplicate targets by geometry.
        targets=list({(t.page,tuple(t.bbox)):t for t in targets}.values())
        occurrences,mapping=find_numeric_occurrences(spans,{(t.page,tuple(t.bbox)) for t in targets})
        if not mapping: raise MaskingError('No numeric values found; cannot prepare income extraction.')
        with build_sanitized_pdf(doc,targets,occurrences,config) as clean:
            # Reload clean serialization before validation. Original PDF never leaves memory.
            buf=clean.tobytes(garbage=4,deflate=True,clean=True)
        with pymupdf.open(stream=buf,filetype='pdf') as clean:
            report=validate_sanitized_pdf(clean,mapping,config,len(targets))
            text='\n'.join(p.get_text() for p in clean)
            tokens=re.findall(r'V\d{3,}',text)
            if sorted(tokens)!=sorted(mapping): report.fail('Placeholder inventory mismatch.')
            stripped=re.sub(r'V\d{3,}','',text)
            if any(normalized(v) in normalized(stripped) for v in values if v.strip()): report.fail('Configured sensitive text remains.')
            if re.search(r'\b[A-Z]{4}0[A-Z0-9]{6}\b|https?://|www\.',stripped,re.I): report.fail('Sensitive identifier or URL remains.')
            if not report.passed: raise MaskingError('Privacy validation failed. Review masking configuration or PDF layout; no preview approved.')
            pages=[]; total=0
            for page in clean:
                png=page.get_pixmap(matrix=pymupdf.Matrix(2.5,2.5),alpha=False,annots=False).tobytes('png')
                total+=4*((len(png)+2)//3)
                if total>MAX_PREVIEW_BYTES: raise MaskingError('Masked preview exceeds the AI request size limit. Use a smaller PDF.')
                pages.append(base64.b64encode(png).decode('ascii'))
            return {'pages':pages,'mapping':mapping,'placeholder_count':len(mapping),'redaction_count':len(targets),'warnings':['Check all pages for unconfigured personal text, written amounts and vector logos. Small placeholders may be difficult to read.']}
