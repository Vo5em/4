"""Independent first-exit scan of original CSV prints for selected pair/models."""
from pathlib import Path
from datetime import datetime,timezone
from decimal import Decimal
import gzip,json
import numpy as np
import pandas as pd
from acquire_tapes import open_us,DAY_US
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]

def main():
    rows=json.loads((OUT/'inputs.json').read_text());result=json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes()))
    cases=[]
    for symbol in sorted({r['symbol'] for r in rows}):
        for model in ('current','optimized'):
            candidates=[r for r in rows if r['symbol']==symbol and result[model][str(r['id'])].get('print_resolved')]
            if not candidates:continue
            r=candidates[0];value=result[model][str(r['id'])];expected=value['outcomes'][0]
            cases.append({'row':r,'model':model,'TP':value['tp_price'],'SL':value['sl_price'],
                'expected_reason':expected['reason'],'expected_us':expected['event']['possible']['lo'],
                'expected_print_price':expected['event']['possible']['print_price'],'actual':None})
    groups={}
    for c in cases:groups.setdefault(c['row']['symbol'],[]).append(c)
    for symbol,group in groups.items():
        days=set()
        for c in group:days.update(range(open_us(c['row'])//DAY_US*DAY_US,c['expected_us']//DAY_US*DAY_US+1,DAY_US))
        for day in sorted(days):
            active=[c for c in group if c['actual'] is None and open_us(c['row'])<day+DAY_US and c['expected_us']>=day]
            if not active:continue
            name=symbol+datetime.fromtimestamp(day/1e6,timezone.utc).strftime('%Y-%m-%d')+'.csv.gz'
            path=ROOT/'research/market_archive_cache'/name
            if not path.exists():raise RuntimeError('Missing source raw file '+name)
            for frame in pd.read_csv(path,usecols=['timestamp','price'],dtype={'timestamp':str,'price':float},chunksize=250000):
                ts=frame.timestamp.to_numpy();t=np.rint(ts.astype(float)*1e6).astype(np.int64);p=frame.price.to_numpy()
                for c in active:
                    if c['actual'] is not None:continue
                    r=c['row'];mask=(t>=open_us(r))&(t<=c['expected_us'])
                    tp=p>=c['TP'] if r['side']=='long' else p<=c['TP']
                    sl=p<=c['SL'] if r['side']=='long' else p>=c['SL']
                    hits=np.flatnonzero(mask&(tp|sl))
                    if len(hits):
                        i=int(hits[0]);exact=int(Decimal(ts[i])*1000000)
                        c['actual']={'at_us':exact,'price':float(p[i]),'reason':'TP' if tp[i] else 'SL','raw_file':path.relative_to(ROOT).as_posix()}
                if all(c['actual'] is not None for c in active) or int(t[-1])>max(c['expected_us'] for c in active):break
        print('Raw validation',symbol,flush=True)
    errors=[]
    for c in cases:
        a=c['actual']
        if a is None or a['reason']!=c['expected_reason'] or a['at_us']!=c['expected_us'] or abs(a['price']-c['expected_print_price'])>1e-10:
            errors.append(c)
    receipt={'tested_cases':len(cases),'pairs':len(groups),'models':['current','optimized'],'passed':not errors,'errors':errors,'cases':cases}
    (OUT/'raw_validation.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
    assert not errors,'Independent raw CSV check failed'
    print('Independent raw CSV validation passed',len(cases))
if __name__=='__main__':main()
