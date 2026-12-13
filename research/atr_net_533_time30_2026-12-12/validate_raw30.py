"""Independent raw CSV first-exit scan, including the first deadline print."""
import json,gzip,sys
from datetime import datetime,timezone
from decimal import Decimal
import pandas as pd
import numpy as np
from engine30 import OUT,OLD
from acquire_tapes import open_us,DAY_US
ROOT=OUT.parents[1]
def main():
    rows=json.loads((OUT/'inputs.json').read_text());values=json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes()));cases=[]
    for symbol in sorted({r['symbol'] for r in rows}):
        for model,only_time in [('current',False),('optimized',False),('optimized',True)]:
            available=[]
            for r in rows:
                if r['symbol']!=symbol:continue
                v=values[model][str(r['id'])]
                if v['unknown'] or len(v['outcomes'])!=1:continue
                e=v['outcomes'][0]
                if e['source']!='public_print' or (only_time and e['reason']!='TIME30'):continue
                available.append((r,v,e))
            if not available:continue
            r,v,e=available[0]
            cases.append({'id':r['id'],'symbol':symbol,'row':r,'model':model,'TP':v['tp_price'],'SL':v['sl_price'],
                'deadline_us':v['deadline_us'],'expected_reason':e['reason'],'expected_us':e['hi_us'],'expected_price':e['price'],'actual':None})
    cases=list({(c['id'],c['model']):c for c in cases}.values())
    tasks={}
    for i,c in enumerate(cases):
        for ds in range(open_us(c['row'])//DAY_US*DAY_US,c['expected_us']//DAY_US*DAY_US+1,DAY_US):
            name=c['symbol']+datetime.fromtimestamp(ds/1e6,timezone.utc).strftime('%Y-%m-%d')+'.csv.gz';tasks.setdefault(name,[]).append(i)
    for name,ids in sorted(tasks.items()):
        raw=ROOT/'research/market_archive_cache'/name
        for frame in pd.read_csv(raw,usecols=['timestamp','price'],dtype={'timestamp':str,'price':float},chunksize=250000):
            ts=frame.timestamp.to_numpy();t=np.rint(ts.astype(float)*1e6).astype(np.int64);p=frame.price.to_numpy()
            for i in ids:
                c=cases[i]
                if c['actual'] is not None:continue
                r=c['row'];tp=p>=c['TP'] if r['side']=='long' else p<=c['TP'];sl=p<=c['SL'] if r['side']=='long' else p>=c['SL']
                barrier=(t>=open_us(r))&(t<=c['deadline_us'])&(tp|sl)
                timeout=(t>=c['deadline_us'])&(t<=c['expected_us'])
                hit=np.flatnonzero(barrier|timeout)
                if len(hit):
                    k=int(hit[0]);reason=('TP' if tp[k] else 'SL') if barrier[k] else 'TIME30'
                    c['actual']={'us':int(Decimal(ts[k])*1000000),'reason':reason,'price':float(p[k]),'raw_path':str(raw.relative_to(ROOT))}
            if all(cases[i]['actual'] is not None for i in ids) or int(t[-1])>max(cases[i]['expected_us'] for i in ids):break
        print('Raw check',name,flush=True)
    errors=[]
    for c in cases:
        a=c['actual']
        if a is None or a['reason']!=c['expected_reason'] or a['us']!=c['expected_us'] or (c['expected_reason']=='TIME30' and abs(a['price']-c['expected_price'])>1e-10):errors.append(c)
    result={'tested_cases':len(cases),'pairs':len({c['symbol'] for c in cases}),'TIME30_cases':sum(c['expected_reason']=='TIME30' for c in cases),'passed':not errors,'errors':errors,'cases':cases}
    (OUT/'raw_validation.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    assert not errors,'Raw first-exit checks failed'
    print('PASS',len(cases),'TIME30',result['TIME30_cases'],flush=True)
if __name__=='__main__':main()
