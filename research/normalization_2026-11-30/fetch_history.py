"""Public Bybit research history, all 15 pairs; no authenticated endpoints."""
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timezone,timedelta
import gzip,hashlib,json,time
from pathlib import Path
import requests

OUT=Path(__file__).resolve().parent
PAIRS='1000PEPEUSDT ADAUSDT APTUSDT ARBUSDT AVAXUSDT BTCUSDT DOGEUSDT DOTUSDT LINKUSDT LTCUSDT NEARUSDT OPUSDT SOLUSDT SUIUSDT XRPUSDT'.split()
API='https://api.bybit.com/v5/market/kline'


def parse(v):return datetime.fromisoformat(v.replace('Z','+00:00')).astimezone(timezone.utc)


def fetch(symbol,interval,start,end):
    folder=OUT/'candles';folder.mkdir(exist_ok=True)
    path=folder/f'{symbol}_{interval}m.json.gz'
    if path.exists():
        saved=json.loads(gzip.decompress(path.read_bytes()))
        if saved['start_ms']<=start and saved['end_ms']>=end:return saved['manifest']
    session=requests.Session();cursor=end;rows={};calls=0
    while cursor>=start:
        for attempt in range(4):
            try:
                response=session.get(API,params={'category':'linear','symbol':symbol,'interval':str(interval),'end':cursor,'limit':1000},timeout=30)
                response.raise_for_status();data=response.json()
                if data.get('retCode')!=0:raise RuntimeError(str(data.get('retCode')))
                batch=data['result']['list'];break
            except Exception:
                if attempt==3:raise
                time.sleep(1+attempt)
        calls+=1
        if not batch:break
        for x in batch:
            stamp=int(x[0])
            if start<=stamp and stamp+interval*60000<=end:
                rows[stamp]=[stamp,*map(float,x[1:7])]
        oldest=min(int(x[0]) for x in batch)
        if oldest<=start:break
        if oldest>=cursor:raise RuntimeError('Pagination stalled')
        cursor=oldest-1
    ordered=[rows[t] for t in sorted(rows)]
    gaps=[(a[0],b[0]) for a,b in zip(ordered,ordered[1:]) if b[0]-a[0]!=interval*60000]
    manifest={'symbol':symbol,'interval_minutes':interval,'rows':len(ordered),'requests':calls,'gaps':gaps,
              'first_ms':ordered[0][0] if ordered else None,'last_ms':ordered[-1][0] if ordered else None,
              'retrieved_at_utc':datetime.now(timezone.utc).isoformat(),'source':API}
    path.write_bytes(gzip.compress(json.dumps({'start_ms':start,'end_ms':end,'manifest':manifest,'candles':ordered},separators=(',',':')).encode()))
    manifest['sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
    return manifest


def main():
    snapshot=json.loads(sorted(OUT.glob('database_snapshot_*.json'))[-1].read_text(encoding='utf-8'))
    end=int(parse(snapshot['identity']['snapshot_at']).timestamp()*1000)//300000*300000
    start=end-120*86400000
    trade_starts=[int(parse(r['created_at']).timestamp()*1000) for r in snapshot['virtual_trades']]
    minute_start=min(trade_starts)-3600000
    jobs=[(s,5,start,end) for s in PAIRS]+[(s,1,minute_start,end) for s in sorted({r['symbol'] for r in snapshot['virtual_trades']})]
    results=[]
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures={pool.submit(fetch,*j):j for j in jobs}
        for future in as_completed(futures):
            job=futures[future]
            try:result=future.result();print(job[0],job[1],result['rows'],'gaps',len(result['gaps']),flush=True)
            except Exception as exc:result={'symbol':job[0],'interval_minutes':job[1],'error':type(exc).__name__};print(result,flush=True)
            results.append(result)
    (OUT/'candle_manifest.json').write_text(json.dumps({'start_ms':start,'end_ms':end,'holdout_start_ms':end-30*86400000,'series':results},ensure_ascii=False,indent=2),encoding='utf-8')
    if any('error' in x for x in results):raise SystemExit(1)


if __name__=='__main__':main()
