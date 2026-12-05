"""Reuse frozen public history and append only missing candles; public funding."""
from concurrent.futures import ThreadPoolExecutor,as_completed
from pathlib import Path
from datetime import datetime,timezone
import gzip,hashlib,json,time,requests
from core import *
API='https://api.bybit.com/v5/market/'


def request(endpoint,params):
    for attempt in range(4):
        try:
            r=requests.get(API+endpoint,params=params,timeout=30);r.raise_for_status();d=r.json()
            if d.get('retCode')!=0:raise ValueError(str(d.get('retCode')))
            return d['result'].get('list',[])
        except Exception:
            if attempt==3:raise
            time.sleep(attempt+1)


def fetch(symbol,interval,start,end):
    step=interval*60000;path=OUT/'candles'/f'{symbol}_{interval}m.json.gz'
    if path.exists():return read(str(path.relative_to(OUT)))['manifest']
    old=PRIOR/'candles'/path.name;rows={};sources=[]
    if old.exists():
        data=json.loads(gzip.decompress(old.read_bytes()))
        rows={r[0]:r for r in data['candles'] if start<=r[0] and r[0]+step<=end};sources.append({'file':str(old),'sha256':hashlib.sha256(old.read_bytes()).hexdigest()})
    ranges=[]
    if rows:
        if min(rows)>start:ranges.append((start,min(rows)))
        if max(rows)+step<end:ranges.append((max(rows)+step,end))
    else:ranges.append((start,end))
    calls=0
    for a,b in ranges:
        cursor=b-1
        while cursor>=a:
            batch=request('kline',{'category':'linear','symbol':symbol,'interval':str(interval),'end':cursor,'limit':1000});calls+=1
            if not batch:break
            for x in batch:
                t=int(x[0])
                if a<=t and t+step<=b:rows[t]=[t,*map(float,x[1:7])]
            oldest=min(int(x[0]) for x in batch)
            if oldest<=a:break
            if oldest>=cursor:raise ValueError('pagination stalled')
            cursor=oldest-1
    ordered=[rows[t] for t in sorted(rows)];gaps=[(a[0],b[0]) for a,b in zip(ordered,ordered[1:]) if b[0]-a[0]!=step]
    assert not gaps,(symbol,interval,gaps)
    manifest={'symbol':symbol,'interval':interval,'start_ms':start,'end_ms':end,'rows':len(ordered),'gaps':gaps,'api_requests':calls,'cached_sources':sources,'retrieved_at':datetime.now(timezone.utc).isoformat(),'source':API+'kline'}
    save(str(path.relative_to(OUT)),{'candles':ordered,'manifest':manifest});manifest['sha256']=hashlib.sha256(path.read_bytes()).hexdigest();return manifest


def funding(symbol,start,end):
    file=OUT/f'funding_{symbol}.json'
    if file.exists():return read(file.name)
    data=request('funding/history',{'category':'linear','symbol':symbol,'startTime':start,'endTime':end,'limit':200})
    if len(data)==200:raise ValueError('Funding pagination needed; do not silently truncate')
    result={'symbol':symbol,'source':API+'funding/history','start_ms':start,'end_ms':end,'rows':data,'retrieved_at':datetime.now(timezone.utc).isoformat()};save(file.name,result);return result


def main():
    snap=snapshot();end=ms(snap['identity']['snapshot_at']);base=json.loads((PRIOR/'candle_manifest.json').read_text());start5=base['start_ms'];start1=(min(ms(r['created_at']) for r in snap['virtual_trades'])//60000-60)*60000
    (OUT/'candles').mkdir(exist_ok=True);jobs=[(s,5,start5,end//300000*300000) for s in PAIRS]+[(s,1,start1,end//60000*60000) for s in PAIRS]
    result=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for future in as_completed([pool.submit(fetch,*job) for job in jobs]):
            m=future.result();result.append(m);print(m['symbol'],m['interval'],m['rows'],'gaps',len(m['gaps']),flush=True)
        for future in as_completed([pool.submit(funding,s,ms(RESET),end) for s in PAIRS]):print('funding',future.result()['symbol'],flush=True)
    save('candle_manifest.json',{'snapshot_ms':end,'series':result})


if __name__=='__main__':main()
