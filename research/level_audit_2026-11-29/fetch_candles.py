"""Public Bybit klines, cached separately; no trading/authenticated endpoints."""
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timezone
import gzip,hashlib,json,time
from pathlib import Path
import requests

OUT=Path(__file__).resolve().parent
API='https://api.bybit.com/v5/market/kline'


def dt(v):
    return datetime.fromisoformat(v.replace('Z','+00:00')).astimezone(timezone.utc)


def bounds(rows,interval,snapshot):
    stamps=[]
    for r in rows:
        for k in ('created_at','opened_at','closed_at','historical_level_detected_at'):
            if r.get(k):stamps.append(int(dt(r[k]).timestamp()*1000))
        m=json.loads(r['strategy_metadata']) if isinstance(r['strategy_metadata'],str) else r['strategy_metadata']
        if m and m.get('scenario',{}).get('created_at'):
            stamps.append(int(dt(m['scenario']['created_at']).timestamp()*1000))
    margin=505*300000 if interval==5 else 3600000
    return min(stamps)-margin,min(max(stamps)+3600000,snapshot)


def fetch(symbol,interval,start,end):
    folder=OUT/'candles';folder.mkdir(exist_ok=True)
    path=folder/f'{symbol}_{interval}m.json.gz'
    if path.exists():
        old=json.loads(gzip.decompress(path.read_bytes()))
        if old['requested_start_ms']<=start and old['requested_end_ms']>=end:return old['manifest']
    rows={};cursor=end;calls=0
    session=requests.Session()
    while cursor>=start:
        error=None
        for attempt in range(3):
            try:
                response=session.get(API,params={'category':'linear','symbol':symbol,'interval':str(interval),'limit':1000,'end':cursor},timeout=25)
                response.raise_for_status();payload=response.json()
                if payload.get('retCode')!=0:raise RuntimeError(str(payload.get('retCode')))
                raw=payload['result']['list'];break
            except Exception as exc:
                error=exc
                if attempt==2:raise
                time.sleep(1)
        calls+=1
        if not raw:break
        for r in raw:
            ms=int(r[0])
            if start<=ms and ms+interval*60000<=end:
                rows[ms]={'ms':ms,**dict(zip(('open','high','low','close','volume','turnover'),map(float,r[1:7])))}
        oldest=min(int(r[0]) for r in raw)
        if oldest<=start:break
        if oldest>=cursor:raise ValueError('No pagination progress')
        cursor=oldest-1
    values=[rows[k] for k in sorted(rows)]
    gaps=[(a['ms'],b['ms']) for a,b in zip(values,values[1:]) if b['ms']-a['ms']!=interval*60000]
    manifest={'symbol':symbol,'interval_minutes':interval,'rows':len(values),'requests':calls,'gaps':gaps,
              'first_ms':values[0]['ms'] if values else None,'last_ms':values[-1]['ms'] if values else None,
              'source':API,'retrieved_at_utc':datetime.now(timezone.utc).isoformat()}
    path.write_bytes(gzip.compress(json.dumps({'requested_start_ms':start,'requested_end_ms':end,'manifest':manifest,'candles':values}).encode()))
    manifest['sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
    return manifest


def main():
    p=sorted(OUT.glob('database_snapshot_*.json'))[-1];data=json.loads(p.read_text(encoding='utf-8'))
    rows=data['virtual_trades'];snapshot=int(dt(data['identity']['snapshot_at']).timestamp()*1000)
    groups={s:[r for r in rows if r['symbol']==s] for s in sorted({r['symbol'] for r in rows})}
    jobs=[(s,i,*bounds(r,i,snapshot)) for s,r in groups.items() for i in (1,5)]
    result=[]
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures={pool.submit(fetch,*j):j for j in jobs}
        for f in as_completed(futures):
            j=futures[f]
            try:record=f.result();print(j[0],j[1],record['rows'],flush=True)
            except Exception as exc:record={'symbol':j[0],'interval_minutes':j[1],'error':type(exc).__name__};print(record,flush=True)
            result.append(record)
    (OUT/'candle_manifest.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    if any('error' in r for r in result):raise SystemExit(1)


if __name__=='__main__':main()
