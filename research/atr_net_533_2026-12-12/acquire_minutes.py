"""Reuse verified OHLC caches, fetch only missing closed1m ranges via public GET."""
from pathlib import Path
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor,as_completed
import gzip,hashlib,json,time
import requests
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
def ms(s):return int(datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()*1000)
def job(symbol,start,end):
    dest=OUT/'candles'/(symbol+'_1m.json.gz');meta=dest.with_suffix('.meta.json')
    if dest.exists() and meta.exists():return json.loads(meta.read_text())
    data={};sources=[];conflicts=0
    for folder in ['audit7d_2026-12-03','signal_quality_2026-12-06','atr_live_audit_2026-12-09','atr_profitability_2026-12-12','atr_fee_net_2026-12-12']:
        p=ROOT/'research'/folder/'candles'/(symbol+'_1m.json.gz')
        if not p.exists():continue
        v=json.loads(gzip.decompress(p.read_bytes()));rows=v['candles'] if isinstance(v,dict) else v
        sources.append({'path':p.relative_to(ROOT).as_posix(),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
        for r in rows:
            t=int(r[0])
            if start<=t and t+60000<=end:
                if t in data and data[t]!=r:conflicts+=1
                data[t]=r
    missing=[t for t in range(start,end,60000) if t not in data];batches=0
    while missing:
        hi=missing[-1]+59999
        for attempt in range(4):
            try:
                response=requests.get('https://api.bybit.com/v5/market/kline',params={'category':'linear','symbol':symbol,'interval':'1','end':hi,'limit':1000},timeout=30)
                response.raise_for_status();body=response.json()
                if body.get('retCode')!=0:raise ValueError(str(body.get('retMsg')))
                rows=body['result']['list'];break
            except Exception:
                if attempt==3:raise
                time.sleep(1+attempt)
        before=len(missing)
        for row in rows:
            t=int(row[0])
            if start<=t and t+60000<=end:data[t]=[t,*map(float,row[1:7])]
        missing=[t for t in missing if t not in data];batches+=1
        if len(missing)==before:raise ValueError('No progress filling minute gaps '+symbol)
    rows=[data[t] for t in range(start,end,60000)]
    assert all(r[1]>0 and r[3]>0 and r[2]>=max(r[1],r[3],r[4]) and r[3]<=min(r[1],r[2],r[4]) for r in rows)
    dest.write_bytes(gzip.compress(json.dumps({'candles':rows},separators=(',',':')).encode()))
    result={'symbol':symbol,'start_ms':start,'end_ms':end,'rows':len(rows),'missing':0,'API_batches':batches,'existing_cache_sources':sources,'overlap_conflicts':conflicts,'sha256':hashlib.sha256(dest.read_bytes()).hexdigest(),'source':'https://api.bybit.com/v5/market/kline'}
    meta.write_text(json.dumps(result,indent=2));return result
def main():
    (OUT/'candles').mkdir(exist_ok=True);rows=json.loads((OUT/'inputs.json').read_text());cut=ms(json.loads((OUT/'protocol.json').read_text())['price_cutoff_utc'])
    tasks=[]
    for s in sorted({r['symbol'] for r in rows}):
        rr=[r for r in rows if r['symbol']==s];start=min(r['open_ms'] for r in rr)//60000*60000;end=min(cut,max(r['open_ms']+48*3600000 for r in rr))//60000*60000
        tasks.append((s,start,end))
    result=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for f in as_completed([pool.submit(job,*t) for t in tasks]):
            r=f.result();result.append(r);print(r['symbol'],r['rows'],'API',r['API_batches'],flush=True)
            (OUT/'minute_manifest.json').write_text(json.dumps(result,indent=2))
if __name__=='__main__':main()
