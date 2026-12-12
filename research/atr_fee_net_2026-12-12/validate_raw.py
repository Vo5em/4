"""Independent first-hit scan against raw CSV, without record compression."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timezone
import json,gzip
import numpy as np
import pandas as pd
from passage import OUT
def main():
    rows={r['id']:r for r in json.loads((OUT/'inputs/trades65.json').read_text(encoding='utf-8'))};models=json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes()));manifest=json.loads((OUT/'tick_manifest.json').read_text());daily={(m['symbol'],m['day']):m for m in manifest['series'] if m.get('available')};tasks=defaultdict(list);cases={}
    for model in ['CURRENT_PUBLIC_FIRST_PASSAGE','GLOBAL_FULL_FEE4','HYBRID_FULL_FEE4','HYBRID_JOINT_FULL_FEE4']:
        for ident,x in models[model].items():
            if not x['print_fill_resolved']:continue
            r=rows[int(ident)];expected=x['outcomes'][0]['event']['possible'];key=(model,int(ident));cases[key]={'expected_us':expected['lo'],'expected_price':expected['print_price'],'start_us':r['open_ms']*1000,'end_us':expected['lo'],'tp':x['tp_price'],'sl':x['sl_price'],'direction':1 if r['side']=='long' else -1}
            for d in range(r['open_ms']//86400000*86400000,expected['lo']//1000//86400000*86400000+1,86400000):
                day=datetime.fromtimestamp(d/1000,timezone.utc).strftime('%Y-%m-%d');tasks[(r['symbol'],day)].append(key)
    def job(task):
        symbol,day=task;m=daily[task];found={}
        for chunk in pd.read_csv(m['raw_path'],usecols=['timestamp','price'],chunksize=250000):
            tt=np.rint(chunk.timestamp.to_numpy(dtype=float)*1e6).astype(np.int64);pp=chunk.price.to_numpy(dtype=float)
            for key in tasks[task]:
                if key in found:continue
                c=cases[key];i=np.searchsorted(tt,c['start_us'],'left');j=np.searchsorted(tt,c['end_us'],'right')
                if j<=i:continue
                t=tt[i:j];p=pp[i:j];hit=((p-c['tp'])*c['direction']>=-1e-12)|((p-c['sl'])*c['direction']<=1e-12);ids=np.flatnonzero(hit)
                if len(ids):k=int(ids[0]);found[key]=(int(t[k]),float(p[k]))
        return found
    found={}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for future in as_completed([pool.submit(job,t) for t in tasks]):
            for key,value in future.result().items():
                if key not in found or value[0]<found[key][0]:found[key]=value
    errors=[]
    for key,c in cases.items():
        v=found.get(key)
        if v is None or v[0]!=c['expected_us'] or abs(v[1]-c['expected_price'])>1e-10:errors.append({'model':key[0],'id':key[1],'expected':c,'found':v})
    result={'tested_trade_model_pairs':len(cases),'raw_daily_files':len(tasks),'errors':errors,'passed':not errors,'method':'Independent raw CSV scan of every public print up to first passage, no record-high/low acceleration.'};(OUT/'raw_validation.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
    if errors:raise SystemExit(1)
if __name__=='__main__':main()
