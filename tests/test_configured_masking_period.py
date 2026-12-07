"""Regression coverage for user-configured masking and normalized pay periods."""
import pymupdf
import pytest
from masking import service
from masking.privacy_validator import validate_sanitized_pdf
from ai.pay_period import resolve_period, local_pay_period
from ai.targeted_import import restore_targeted, requires_correction
from test_privacy_toggle import sample_pdf


@pytest.mark.parametrize('hide',[False,True])
def test_only_user_configured_text_is_redacted(monkeypatch,hide):
    captured=[]
    def inspect(doc,mapping,config,count):
        captured.append('\n'.join(p.get_text() for p in doc))
        return validate_sanitized_pdf(doc,mapping,config,count)
    monkeypatch.setattr(service,'validate_sanitized_pdf',inspect)
    r=service.prepare(sample_pdf(),['Jane Example'],mask_numbers=hide,configured_only=True,plain_payroll=True)
    text=captured[0]
    assert 'Jane Example' not in text
    assert 'test@example.com' in text # no automatic email hiding
    assert 'Employee ID' in text and 'Bank account' in text
    if hide:
        assert '40,000' not in text and '123456789123' not in text and '83746' not in text
        assert r['placeholder_count']>0 and r['visible_payroll']=={}
    else:
        assert '40,000' in text and '39,000' in text and '123456789123' in text and '83746' in text and '7391' in text
        assert r['placeholder_count']==0 and r['visible_payroll']==r['mapping']
        assert not any(t in text for t in r['mapping'])


def test_no_masks_preserve_names_patterns_amount_words_and_images(monkeypatch):
    with pymupdf.open() as doc:
        page=doc.new_page();page.insert_text((50,50),'Jane Example ABCDE1234F test@example.com https://example.com');page.insert_text((50,80),'Net Pay in Words: Thirty nine thousand rupees only');page.insert_text((50,110),'39,000');
        # Simple raster logo, deliberately retained in configured-only mode.
        pix=pymupdf.Pixmap(pymupdf.csRGB,pymupdf.IRect(0,0,20,20),False);pix.clear_with(40);page.insert_image(pymupdf.Rect(100,140,120,160),pixmap=pix)
        raw=doc.tobytes()
    def inspect(doc,mapping,config,count):
        text=doc[0].get_text();assert 'Jane Example ABCDE1234F test@example.com https://example.com' in text;assert 'Thirty nine thousand rupees only' in text;assert '39,000' in text;assert doc[0].get_image_info()
        return validate_sanitized_pdf(doc,mapping,config,count)
    monkeypatch.setattr(service,'validate_sanitized_pdf',inspect)
    r=service.prepare(raw,[],mask_numbers=False,configured_only=True,plain_payroll=True)
    assert r['redaction_count']==0 and r['placeholder_count']==0


@pytest.mark.parametrize('m,y,mapping,expected',[
    ('Dec','2025',{},'2025-12'),('Sept.','2026',{},'2026-09'),('December 2025','',{},'2025-12'),('12/2025','',{},'2025-12'),('2025-12-31','',{},'2025-12'),('31/12/2025','',{},'2025-12'),('V001/V002','',{'V001':'12','V002':'2025'},'2025-12'),('Dec V003','',{'V003':'2025'},'2025-12'),('V001','V002',{'V001':'12','V002':'2025'},'2025-12'),('','Dec 2025',{},'2025-12')])
def test_pay_period_formats(m,y,mapping,expected):
    assert resolve_period(m,y,mapping)==(expected,'')


def test_local_period_when_ai_omits_or_returns_conflicting_date():
    with pymupdf.open() as doc:
        p=doc.new_page();p.insert_text((50,50),'Pay slip for the month of December 2025');p.insert_text((50,80),'DOB: 19/03/1990');p.insert_text((50,110),'Net Pay: 39,000');raw=doc.tobytes()
    assert local_pay_period(raw)=='2025-12'
    mapping={'V001':'39,000'}
    extraction={'company':'Example','month':'','year':'','fields':[{'name':'Net Pay','type':'net','placeholder':'V001'}]}
    result=restore_targeted(extraction,mapping,{},[],local_pay_period(raw));assert result['pay_period']=='2025-12' and result['month']=='12' and result['year']=='2025' and not result['warnings'] and not requires_correction(result)
    extraction.update(month='Jan',year='2026');result=restore_targeted(extraction,mapping,{},[],local_pay_period(raw));assert result['pay_period']=='2026-01' and not result['warnings'] and not requires_correction(result)
    assert resolve_period('01/02/2025','',{})[0]==''
    assert resolve_period('','',{})[0]==''
    assert resolve_period('Dec 2025','2026',{})[0]==''


def test_partial_or_numeric_ai_date_does_not_discard_amounts():
    raw={'company':'Example','fields':[{'name':'Net Pay','type':'net','placeholder':'V001'}]}
    mapping={'V001':'39,000'}
    r=restore_targeted(raw,mapping,{},[],'2025-12');assert r['pay_period']=='2025-12' and r['fields'][0]['amount']==39000
    r=restore_targeted({**raw,'month':12,'year':2025},mapping,{},[]);assert r['pay_period']=='2025-12'
    r=restore_targeted({**raw,'month':None,'year':None},mapping,{},[]);assert not r['pay_period'] and r['fields'][0]['amount']==39000 and requires_correction(r)
