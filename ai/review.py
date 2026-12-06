"""Conservative gate for optional income review; never confirms destination."""
from decimal import Decimal, InvalidOperation

# These explicitly non-payable values are stored if selected, but never added to income.
SUPPLEMENTARY = {'contribution', 'ytd', 'annual', 'rate'}
PAYABLE = {'earning', 'deduction', 'gross', 'net', 'deduction_total'}
TOLERANCE = Decimal('0.01')


def needs_review(data):
    try:
        fields = data['fields']
        coverage = data.get('coverage')
        if coverage is not None and (coverage['missing'] or coverage['uncertain'] or
                                     coverage['classified'] != coverage['total']):
            return True
        groups = {}
        names = set()
        for field in fields:
            kind = field['type']
            label = ' '.join(field['name'].casefold().split())
            period,role=field.get('period'),field.get('role')
            if period is not None:
                if period=='unknown' or role=='unknown':return True
                if kind in ('arrears','reimbursement','bonus') and period in ('current_month','arrears') and role=='component':kind='earning'
                elif kind=='other' and role=='subtotal':kind='supplementary_subtotal'
                elif kind in ('earning','deduction') and (period not in ('current_month','arrears') or role!='component'):return True
                elif kind in ('gross','net','deduction_total') and (period!='current_month' or role!='total'):return True
            if not label or label in names or kind not in PAYABLE | SUPPLEMENTARY | {'supplementary_subtotal'}:
                # Legacy arrears, reimbursements, bonuses and other lack independent
                # payable-period/aggregate roles. Require review instead of guessing.
                return True
            names.add(label)
            value = Decimal(str(field['amount']))
            if not value.is_finite(): return True
            groups.setdefault(kind, []).append(value)
        gross, net, earn, deduct, totals = (groups.get(k, []) for k in
            ('gross', 'net', 'earning', 'deduction', 'deduction_total'))
        if len(gross) != 1 or len(net) != 1 or not earn or len(totals) > 1:
            return True
        if gross[0] <= 0 or net[0] <= 0 or abs(sum(earn) - gross[0]) > TOLERANCE:
            return True
        # A payslip may display deductions as positive or negative. Mixed signs
        # are ambiguous without explicit sign/adjustment context; require review.
        if any(v < 0 for v in deduct) and any(v > 0 for v in deduct):
            return True
        deduction = abs(sum(deduct))
        if totals:
            if deduct and abs(abs(totals[0]) - deduction) > TOLERANCE:
                return True
            deduction = abs(totals[0])  # aggregate is used once, not added to components
        return abs(gross[0] - deduction - net[0]) > TOLERANCE
    except (KeyError, TypeError, ValueError, AttributeError, InvalidOperation):
        return True
