"""Validation of local investment records, independent of income and expenses."""
from collections import defaultdict
from decimal import Decimal

KEY = 'fin-investments-v1'
CATEGORIES = {'Mutual fund', 'Stocks / ETF', 'FD / RD', 'Gold', 'PPF / EPF', 'NPS', 'Bonds', 'Other'}


def validate_portfolio(data):
    # Lazy import avoids a cycle with the application's state validator.
    from .schema_validator import need, object_keys, text, date, amount, record_id
    object_keys(data, {'transactions', 'valuations', 'rules', 'targets', 'confirmed'})
    for key in data:
        need(isinstance(data[key], list), 'Invalid investment list.')
    ids = set()
    def named(row):
        record_id(row, 'id', ids, False)
        text(row['name'], 'investment name', limit=300)
        need(row['name'].strip() == row['name'], 'Invalid investment name.')
        need(row['category'] in CATEGORIES, 'Invalid investment category.')
    def holding(row):
        return row['category'], row['name'].lower()
    occurrences = set()
    for row in data['transactions']:
        object_keys(row, {'id','name','category','date','type','amount'}, {'costBasis','occurrence'})
        named(row); date(row['date']); amount(row['amount'], positive=True)
        need(row['type'] in {'Contribution','Redemption'}, 'Invalid investment transaction type.')
        if row['type'] == 'Contribution':
            need('costBasis' not in row, 'Contributions have no redeemed cost basis.')
        else:
            need('occurrence' not in row, 'Only contributions can confirm a schedule.')
            amount(row.get('costBasis'), nullable=True)
            need(row.get('costBasis') is None or row['costBasis'] >= 0, 'Invalid redeemed cost basis.')
        if 'occurrence' in row:
            text(row['occurrence'], 'scheduled occurrence', limit=256)
            need(row['occurrence'] not in occurrences, 'Duplicate scheduled payment.')
            occurrences.add(row['occurrence'])
    balances = defaultdict(Decimal)
    for row in sorted(data['transactions'], key=lambda r: (r['date'], r['type'] != 'Contribution', r['id'])):
        key = holding(row)
        if row['type'] == 'Contribution':
            if balances[key] is not None: balances[key] += Decimal(str(row['amount']))
        elif row.get('costBasis') is None:
            balances[key] = None
        elif balances[key] is not None:
            balances[key] -= Decimal(str(row['costBasis']))
            need(balances[key] >= 0, 'Redemption cost basis exceeds invested capital.')
    valuation_keys = set()
    for row in data['valuations']:
        object_keys(row, {'id','name','category','date','value'}, {'signature'}); named(row); date(row['date']); amount(row['value'])
        if 'signature' in row: text(row['signature'], 'valuation signature', limit=2_000_000)
        need(row['value'] >= 0, 'Valuation cannot be negative.')
        k = (holding(row), row['date']); need(k not in valuation_keys, 'Duplicate daily valuation.'); valuation_keys.add(k)
    for row in data['targets']:
        object_keys(row, {'id','name','category','date','amount'}); named(row); date(row['date']); amount(row['amount'], positive=True)
    for row in data['rules']:
        object_keys(row, {'id','name','category','amount','day','start','end','enabled'}); named(row); amount(row['amount'], positive=True)
        need(type(row['day']) is int and 1 <= row['day'] <= 31, 'Invalid investment schedule day.')
        date(row['start'])
        if row['end'] != '':
            date(row['end']); need(row['end'] >= row['start'], 'Investment schedule end precedes start.')
        need(type(row['enabled']) is bool, 'Invalid investment schedule state.')
    confirmed = set()
    for key in data['confirmed']:
        text(key, 'scheduled occurrence', limit=256); need(key not in confirmed, 'Duplicate confirmation.'); confirmed.add(key)
    need(occurrences <= confirmed, 'Missing scheduled payment confirmation.')
    return data


def empty_portfolio():
    return dict(transactions=[], valuations=[], rules=[], targets=[], confirmed=[])
