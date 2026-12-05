"""Opt-in synthetic scale check; reports environment-dependent elapsed time."""
import sys,time,tempfile,json
from pathlib import Path
from datetime import date,timedelta
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from storage import JsonStorage

with tempfile.TemporaryDirectory() as directory:
    store=JsonStorage(directory);values=store.read();records=json.loads(values['fin-records-v1'])
    records['expenses']=[{'id':f'exp-{i}','date':(date(2020,1,1)+timedelta(days=i//5)).isoformat(),'merchant':'Synthetic shop','category':'Food','amount':100.25,'via':'UPI','note':''} for i in range(10000)]
    values['fin-records-v1']=json.dumps(records)
    start=time.perf_counter();store.write(values);write=time.perf_counter()-start
    start=time.perf_counter();restored=json.loads(JsonStorage(directory).read()['fin-records-v1']);read=time.perf_counter()-start
    assert len(restored['expenses'])==10000 and sum(e['amount'] for e in restored['expenses'])==1002500
    restored['expenses'][0]['amount']=200.25;values['fin-records-v1']=json.dumps(restored)
    start=time.perf_counter();store.write(values);update=time.perf_counter()-start
    assert json.loads(store.read()['fin-records-v1'])['expenses'][0]['amount']==200.25
    print(f'10,000 synthetic expenses: initial write {write:.3f}s, reopen/read {read:.3f}s, update {update:.3f}s; count and totals verified.')
