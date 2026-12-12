"""Append public closed-minute candles to fixed analysis cutoff."""
from pathlib import Path
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor,as_completed
import json,gzip,hashlib,requests,time
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
def main():
    (OUT/'candles').mkdir(exist_ok=True);p=json.loads((OUT/'protocol.json').read_text());end=int(datetime.fromisoformat(p['price_cutoff_utc']).timestamp()*1000);sources=list((ROOT/'research/atr_profitability_2026-12-12/candles').glob('*_1m.json.gz'))
    def job(src):
        dest=OUT/'candles'/src.name
        if dest.exists():return src.name
        d=json.loads(gzip.decompress(src.read_bytes()));rows={r[0]:r for r in d['candles']};start=max(rows)+60000;s=src.name.split('_')[0];cursor=end-1
        while cursor>=start:
            for attempt in range(3):
                try:
                    q=requests.get('https://api.bybit.com/v5/market/kline',params={'category':'linear','symbol':s,'interval':'1','end':cursor,'limit':1000},timeout=30);q.raise_for_status();x=q.json();assert x['retCode']==0;batch=x['result']['list'];break
                except Exception:
                    if attempt==2:raise
                    time.sleep(attempt+1)
            for x in batch:
                t=int(x[0])
                if start<=t and t+60000<=end:rows[t]=[t,*map(float,x[1:7])]
            oldest=min(int(x[0]) for x in batch)
            if oldest>=cursor:raise ValueError('Pagination stalled')
            cursor=oldest-1
        rr=[rows[k] for k in sorted(rows) if k+60000<=end];assert rr[-1][0]+60000==end;assert all(b[0]-a[0]==60000 for a,b in zip(rr,rr[1:]))
        dest.write_bytes(gzip.compress(json.dumps({'candles':rr,'source':'https://api.bybit.com/v5/market/kline','base_sha256':hashlib.sha256(src.read_bytes()).hexdigest(),'cutoff':p['price_cutoff_utc']},separators=(',',':')).encode()));return src.name
    with ThreadPoolExecutor(max_workers=4) as pool:
        for f in as_completed([pool.submit(job,s) for s in sources]):print(f.result(),flush=True)
if __name__=='__main__':main()
