"""Conservative gate for optional income review; never confirms destination."""
from decimal import Decimal

def needs_review(data):
    fields=data['fields']
    def amounts(kind): return [Decimal(str(f['amount'])) for f in fields if f['type']==kind]
    gross,net,earn,deduct=map(amounts,('gross','net','earning','deduction'))
    if len(gross)!=1 or len(net)!=1 or not earn or any(f['type'] not in ('earning','deduction','gross','net') for f in fields): return True
    if gross[0]<=0 or net[0]<=0 or any(v<0 for v in earn): return True
    if abs(sum(earn)-gross[0])>Decimal('0.01'): return True
    return abs(gross[0]-sum(map(abs,deduct))-net[0])>Decimal('0.01')
