"""Monthly expected payments; no network, no payment initiation."""
from calendar import monthrange
from datetime import date
import uuid

LEDGER = 'fin-recurring-ledger-v1'

def new_ledger():
    return {'completed': [], 'effective_from': {}}

def schedule_changes(old, new, as_of):
    """Changes to an existing schedule take effect today, never rewrite history."""
    ledger = new[LEDGER]
    before = {r['id']: r for r in old['fin-recurring-v1']}
    for r in new['fin-recurring-v1']:
        prior = before.get(r['id'])
        if prior is not None and prior != r:
            ledger['effective_from'][r['id']] = as_of.isoformat()

def generate(state, as_of=None):
    as_of = as_of or date.today()
    ledger = state.setdefault(LEDGER, new_ledger())
    expenses = state['fin-records-v1']['expenses']
    completed = set(ledger['completed'])
    # Also respect previously imported/generated references in financial backups.
    completed.update(e['recurring_reference'] for e in expenses if 'recurring_reference' in e)
    added = []
    for r in state['fin-recurring-v1']:
        if not r['enabled']: continue
        start = date.fromisoformat(r['start'])
        if r['id'] in ledger['effective_from']:
            start = max(start, date.fromisoformat(ledger['effective_from'][r['id']]))
        end = min(as_of, date.fromisoformat(r['end'])) if r['end'] else as_of
        if start > end: continue
        for m in range(start.year*12+start.month-1, end.year*12+end.month):
            y, mo = divmod(m, 12); mo += 1
            due = date(y, mo, min(r['day'], monthrange(y, mo)[1]))
            if not start <= due <= end: continue
            reference = f"{r['id']}:{y:04d}-{mo:02d}"
            if reference in completed: continue
            expense = {'id':str(uuid.uuid4()), 'date':due.isoformat(), 'merchant':r['name'],
                       'category':r['category'], 'amount':r['amount'], 'via':r['via'],
                       'note':'Recurring · expected payment', 'recurring_reference':reference}
            expenses.append(expense); added.append(expense); completed.add(reference)
    ledger['completed'] = sorted(completed)
    return added
