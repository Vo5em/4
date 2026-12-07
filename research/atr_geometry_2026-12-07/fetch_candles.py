"""Append public closed 5m candles to frozen local cache; no exchange orders."""
from pathlib import Path
from datetime import datetime,timezone
from concurrent.futures import ThreadPoolExecutor,as_completed
import json,gzip,hashlib,time,requests
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
PAIRS='1000PEPEUSDT ADAUSDT APTUSDT ARBUSDT AVAXUSDT BTCUSDT DOGEUSDT DOTUSDT LINKUSDT LTCUSDT NEARUSDT OPUSDT SOLUSDT SUIUSDT XRPUSDT'.split()
def get(endpoint,params):
    for i in range(4):
        try:
            r=requests.get('https://api.bybit.com/v5/market/'+endpoint,params=params,timeout=25);r.raise_for_status();d=r.json()
            if d.get('retCode')!=0:raise ValueError(d.get('retMsg'))
            return d['result']['list']
        except Exception:
            if i==3:raise
            time.sleep(i+1)
def main():
    snap=json.loads((OUT/'current_snapshot.json').read_text());end=int(datetime.fromisoformat(snap['identity']['snapshot_at']).timestamp()*1000)//300000*300000
    (OUT/'candles').mkdir(exist_ok=True)
    def job(s):
        p=OUT/'candles'/f'{s}_5m.json.gz'
        if p.exists():
            d=json.loads(gzip.decompress(p.read_bytes()));return {**d['manifest'],'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
        src=ROOT/f'research/signal_quality_2026-12-06/candles/{s}_5m.json.gz'
        rows={r[0]:r for r in json.loads(gzip.decompress(src.read_bytes()))['candles'] if r[0]+300000<=end}
        start=max(rows)+300000;cursor=end-1;calls=0
        while cursor>=start:
            batch=get('kline',{'category':'linear','symbol':s,'interval':'5','limit':1000,'end':cursor});calls+=1
            if not batch:break
            for x in batch:
                t=int(x[0])
                if start<=t and t+300000<=end:rows[t]=[t,*map(float,x[1:7])]
            oldest=min(int(x[0]) for x in batch)
            if oldest>=cursor:raise ValueError('pagination stalled')
            cursor=oldest-1
        rr=[rows[k] for k in sorted(rows)];assert rr[-1][0]+300000==end;assert all(b[0]-a[0]==300000 for a,b in zip(rr,rr[1:]))
        inst=get('instruments-info',{'category':'linear','symbol':s})[0]
        manifest={'symbol':s,'rows':len(rr),'start_ms':rr[0][0],'last_end_ms':end,'gaps':0,'calls':calls,'source':'https://api.bybit.com/v5/market/kline','base_path':str(src.relative_to(ROOT)),'base_sha256':hashlib.sha256(src.read_bytes()).hexdigest(),'retrieved_at_utc':datetime.now(timezone.utc).isoformat(),'current_tick_size':inst['priceFilter']['tickSize'],'min_notional':inst['lotSizeFilter'].get('minNotionalValue'),'qty_step':inst['lotSizeFilter'].get('qtyStep')}
        p.write_bytes(gzip.compress(json.dumps({'candles':rr,'manifest':manifest},separators=(',',':')).encode()));return {**manifest,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    out=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for future in as_completed([pool.submit(job,s) for s in PAIRS]):
            m=future.result();out.append(m);print(m['symbol'],m['rows'],'gaps',m['gaps'],flush=True)
    (OUT/'candle_manifest.json').write_text(json.dumps({'end_ms':end,'series':out},indent=2),encoding='utf-8')
if __name__=='__main__':main()
