"""Public GET candles only. Frozen snapshot cutoff; no trading API."""
from pathlib import Path
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
import gzip, hashlib, json, time, requests
OUT=Path(__file__).resolve().parent; ROOT=OUT.parents[1]
def ms(t): return int(datetime.fromisoformat(t.replace('Z','+00:00')).timestamp()*1000)
def job(symbol, interval, end):
    dest=OUT/'candles'/f'{symbol}_{interval}m.json.gz'
    if dest.exists(): return json.loads(gzip.decompress(dest.read_bytes()))['manifest']
    step=interval*60000; end=end//step*step
    rows={}; sources=[]
    if interval==5:
        src=ROOT/f'research/atr_geometry_2026-12-07/candles/{symbol}_5m.json.gz'
        old=json.loads(gzip.decompress(src.read_bytes()))['candles']
        rows={r[0]:r for r in old if r[0]+step<=end}
        sources=[{'path':str(src),'sha256':hashlib.sha256(src.read_bytes()).hexdigest()}]
        start=max(rows)+step
    else: start=ms('2026-12-07T20:00:00+00:00')
    cursor=end-1; calls=0
    while cursor>=start:
        for attempt in range(4):
            try:
                r=requests.get('https://api.bybit.com/v5/market/kline',params={'category':'linear','symbol':symbol,'interval':str(interval),'end':cursor,'limit':1000},timeout=30)
                r.raise_for_status(); d=r.json(); assert d['retCode']==0,d
                batch=d['result']['list']; break
            except Exception:
                if attempt==3: raise
                time.sleep(attempt+1)
        calls+=1
        if not batch: raise RuntimeError('Empty history')
        for x in batch:
            t=int(x[0])
            if start<=t and t+step<=end: rows[t]=[t,*map(float,x[1:7])]
        oldest=min(int(x[0]) for x in batch)
        if oldest>=cursor: raise RuntimeError('Pagination stalled')
        cursor=oldest-1
    rr=[rows[k] for k in sorted(rows)]
    gaps=[(a[0],b[0]) for a,b in zip(rr,rr[1:]) if b[0]-a[0]!=step]
    assert not gaps and rr[-1][0]+step==end,(symbol,interval,gaps)
    manifest={'symbol':symbol,'interval_minutes':interval,'rows':len(rr),'start_ms':rr[0][0],'end_ms':end,'gaps':gaps,'api_calls':calls,'source':'https://api.bybit.com/v5/market/kline','cached_sources':sources,'retrieved_at':datetime.now(timezone.utc).isoformat()}
    dest.write_bytes(gzip.compress(json.dumps({'candles':rr,'manifest':manifest},separators=(',',':')).encode()))
    return {**manifest,'sha256':hashlib.sha256(dest.read_bytes()).hexdigest()}
if __name__=='__main__':
    d=json.loads(next(OUT.glob('database_snapshot*')).read_text()); end=ms(d['identity']['snapshot_at'])
    (OUT/'candles').mkdir(exist_ok=True)
    jobs=[(p['symbol'],i,end) for p in d['trading_pairs'] for i in [1,5]]
    result=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for f in as_completed([pool.submit(job,*j) for j in jobs]):
            m=f.result();result.append(m);print(m['symbol'],m['interval_minutes'],m['rows'],flush=True)
    (OUT/'candle_manifest.json').write_text(json.dumps(result,indent=2))
