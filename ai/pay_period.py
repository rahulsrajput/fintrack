"""Normalize salary periods without defaulting an unknown period to today's month."""
import datetime
import re

MONTHS={word:i for i,name in enumerate('january february march april may june july august september october november december'.split(),1) for word in (name,name[:3])}
MONTHS['sept']=9
MONTH_PATTERN='|'.join(sorted(MONTHS,key=len,reverse=True))
YEAR=r'[0-9]{4}'


def _period(y,m):
    try:
        y,m=int(y),int(m)
        return f'{y:04d}-{m:02d}' if 1<=y<=9999 and 1<=m<=12 else ''
    except (ValueError,TypeError):return ''


def _combined(value):
    value=value.casefold().strip(' ,.')
    # An explicit pay-period range is usable only when both ends agree.
    range_parts=re.split(r'\s+(?:to|through|–|—|-)\s+',value)
    if len(range_parts)==2:
        a,b=map(_combined,range_parts)
        return a if a and a==b else ''
    # A named month with a four-digit year (e.g. Dec-2025 or 31 Dec 2025).
    match=re.fullmatch(r'(?:(?:\d{1,2})(?:st|nd|rd|th)?[\s./-]+)?('+MONTH_PATTERN+r')[\s,./-]+('+YEAR+r')',value)
    if match:return _period(match[2],MONTHS[match[1]])
    match=re.fullmatch(r'('+YEAR+r')[\s./-]+('+MONTH_PATTERN+r')',value)
    if match:return _period(match[1],MONTHS[match[2]])
    match=re.fullmatch(r'('+YEAR+r')[\s./-]+(\d{1,2})(?:[./-](\d{1,2}))?',value)
    if match:
        if match[3]:
            try:datetime.date(int(match[1]),int(match[2]),int(match[3]))
            except ValueError:return ''
        return _period(match[1],match[2])
    match=re.fullmatch(r'(\d{1,2})[\s./-]+('+YEAR+r')',value)
    if match:return _period(match[2],match[1])
    match=re.fullmatch(r'(\d{1,2})[./-](\d{1,2})[./-]('+YEAR+r')',value)
    if match:
        a,b,y=map(int,match.groups())
        # Reject ambiguous day/month ordering, except equal day/month.
        if a<=12 and b<=12 and a!=b:return ''
        d,m=(b,a) if b>12 else (a,b)
        try:datetime.date(y,m,d)
        except ValueError:return ''
        return _period(y,m)
    return ''


def resolve_period(raw_month,raw_year,mapping,local_period=None):
    def restore(value):
        return re.sub(r'(?<![A-Za-z0-9])V\d{3,}(?![A-Za-z0-9])',lambda m:mapping.get(m[0].upper(),m[0]),value,flags=re.I).strip()
    m,y=restore(raw_month),restore(raw_year)
    mi=MONTHS.get(m.casefold().rstrip('.'))
    if mi is None and re.fullmatch(r'\d{1,2}',m):mi=int(m)
    separate=_period(y,mi) if re.fullmatch(YEAR,y) and mi is not None else ''
    candidates={p for p in (separate,_combined(m),_combined(y),_combined(m+' '+y)) if p}
    if re.fullmatch(YEAR,y) and any(p[:4]!=y for p in candidates):
        return local_period or '', 'AI returned conflicting pay years. Verify the pay period.'
    if len(candidates)>1:return local_period or '', 'AI returned conflicting pay periods. Verify the pay period.'
    ai=next(iter(candidates),'')
    if local_period and ai and local_period!=ai:return local_period,'AI pay period differs from the explicitly labelled PDF period. Verify the pay period.'
    period=ai or local_period or ''
    return period, '' if period else 'Pay period could not be determined. Select the salary month before saving.'


def local_pay_period(raw):
    """Use only unambiguous explicitly labelled periods from original local text."""
    import pymupdf
    candidates=set()
    with pymupdf.open(stream=raw,filetype='pdf') as doc:
        for page in doc:
            # sort=True groups adjacent label/value blocks in reading order.
            lines=page.get_text('text',sort=True).splitlines()
            for i,line in enumerate(lines):
                match=re.match(r'^\s*(?:pay\s*(?:month|period)|salary\s*(?:month|period)|payroll\s*(?:month|period)|wage\s*month|(?:pay\s*slip|salary\s*slip)\s*(?:for(?:\s+the\s+month\s+of)?|month)|salary\s+for(?:\s+the\s+month\s+of)?|month\s*(?:of salary|of pay))\s*[:=\-]?\s*(.*?)\s*$',line,re.I)
                if not match:continue
                value=match[1] or (lines[i+1].strip() if i+1<len(lines) else '')
                period=_combined(value)
                if period:candidates.add(period)
    return next(iter(candidates)) if len(candidates)==1 else None
