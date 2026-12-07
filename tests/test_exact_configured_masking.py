"""Regression: configured values never redact substrings of larger PDF values."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf
import pytest
from masking import service
from masking.pii_masker import configured_targets, whole_value_matches
from masking.pdf_reader import extract_spans
from masking.privacy_validator import validate_sanitized_pdf


@pytest.mark.parametrize('text, matches', [
    ('80', True), ('Code: 80', True), ('80, next', True),
    ('180', False), ('800', False), ('70,080', False), ('70,80', False),
    ('80,000', False), ('80.00', False), ('0.80', False),
    ('A-80', False), ('80/2026', False), ('80%', False),
    ('-80', False), ('+80', False), ('₹80', True),
])
def test_complete_numeric_boundary(text, matches):
    assert bool(list(whole_value_matches(text, '80'))) is matches


def make_pdf():
    with pymupdf.open() as doc:
        page = doc.new_page()
        for i, text in enumerate([
            'Net Pay: 70,080', 'Gross: 75,000', 'Code: 80', 'Employee: 70',
            'Other: 180', 'Number: 80.00', 'Code: A-80', 'Account: 800',
            'Employee: Jane Example', 'Jane Examples', 'Email: jane@example.com',
            'Exact: 12,345', 'Similar: 112,345', 'Similar: 12,345.00',
        ]):
            page.insert_text((50, 40+i*22), text)
        # Adjacent spans in different fonts make up one number.
        page.insert_text((50, 380), '70,', fontsize=12)
        x = 50 + pymupdf.get_text_length('70,', fontsize=12)
        page.insert_text((x, 380), '080', fontname='hebo', fontsize=12)
        # Whole phrases spanning fonts and wrapped lines are still redacted.
        page.insert_text((50, 420), 'First', fontsize=12)
        x = 50 + pymupdf.get_text_length('First ', fontsize=12)
        page.insert_text((x, 420), 'Last', fontname='hebo', fontsize=12)
        page.insert_textbox((50, 450, 300, 510), 'Address line one\nAddress line two', fontsize=12)
        return doc.tobytes()


@pytest.mark.parametrize('hide_numbers', [False, True])
def test_actual_sanitized_pdf(monkeypatch, hide_numbers):
    seen = []
    original = service.validate_sanitized_pdf
    def inspect(doc, *args, **kwargs):
        seen.append(' '.join(p.get_text() for p in doc))
        report = original(doc, *args, **kwargs)
        assert report.passed, report.errors
        return report
    monkeypatch.setattr(service, 'validate_sanitized_pdf', inspect)
    raw = make_pdf()
    result = service.prepare(raw, ['70','80','080','Jane Example','12,345','First Last','Address line one Address line two'],
                             configured_only=True, mask_numbers=hide_numbers)
    text = seen[0]
    assert 'Jane Example\n' not in text and 'Jane Examples' in text
    assert 'First' not in text and 'Address line' not in text
    assert 'jane@example.com' in text
    assert not list(whole_value_matches(text, '70'))
    assert not list(whole_value_matches(text, '80'))
    assert not list(whole_value_matches(text, '12,345'))
    # Redacted values cannot reappear through a numeric placeholder.
    assert not {'70','80','080','12,345'} & set(result['mapping'].values())
    assert '70,080' in result['mapping'].values()
    assert '75,000' in result['mapping'].values()
    if not hide_numbers:
        for amount in ['70,080','75,000','180','80.00','A-80','800','112,345','12,345.00']:
            assert amount in text
        assert text.count('70,080') == 2
        assert result['placeholder_count'] == 0
    assert result['pages'] and result['redaction_count'] > 0


def test_validator_still_blocks_complete_unredacted_value():
    cfg = service.config_for(['80'])
    cfg['masking'].update(configured_only=True, mask_numbers=False)
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((50,50),'Net pay: 70,080')
        assert validate_sanitized_pdf(doc,{},cfg,0).passed
        page.insert_text((50,90),'Code: 80')
        assert not validate_sanitized_pdf(doc,{},cfg,0).passed


def test_full_numeric_value_is_redacted_not_prefix():
    with pymupdf.open() as doc:
        page=doc.new_page()
        page.insert_text((50,50),'Net Pay: 70,080')
        page.insert_text((50,90),'Net Pay: 70,080.50')
        targets=configured_targets(extract_spans(doc), ['70,080'])
        assert [t.text for t in targets] == ['70,080']
