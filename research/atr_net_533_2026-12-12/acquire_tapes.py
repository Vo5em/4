"""Read public daily trade archives, retain lossless barrier-first-passage records.

No strategy changes. Full raw files stay in the gitignored archive cache.
Within each trade window only successive high/low records are needed for any
static TP/SL first passage. Timestamp ties stay unresolved across barriers.
"""
from pathlib import Path
from datetime import datetime,timezone
from concurrent.futures import ThreadPoolExecutor,as_completed
import gzip,hashlib,json,time
import numpy as np
import pandas as pd
import requests
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1];CACHE=ROOT/'research/market_archive_cache'
DAY_US=86400000000

def open_us(r):
    d=datetime.fromisoformat(r['opened_at'].replace('Z','+00:00'))
    d=d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)
    delta=d-datetime(1970,1,1,tzinfo=timezone.utc)
    return delta.days*DAY_US+delta.seconds*1000000+delta.microseconds

def job(symbol,day,rows,cut):
    name=symbol+day;dest=OUT/'tapes'/(name+'.json.gz');meta=OUT/'tapes'/(name+'.json')
    if dest.exists() and meta.exists():return json.loads(meta.read_text())
    url=f'https://public.bybit.com/trading/{symbol}/{name}.csv.gz';raw=CACHE/(name+'.csv.gz')
    if not raw.exists():
        for attempt in range(3):
            try:
                response=requests.get(url,stream=True,timeout=(15,120))
                if response.status_code==404:return {'symbol':symbol,'day':day,'url':url,'available':False,'status':404}
                response.raise_for_status();partial=raw.with_suffix('.partial')
                with partial.open('wb') as f:
                    for block in response.iter_content(2**20):f.write(block)
                partial.replace(raw);break
            except Exception:
                if attempt==2:raise
                time.sleep(2+attempt)
    day_start=int(datetime.fromisoformat(day+'T00:00:00+00:00').timestamp()*1000000)
    windows=[]
    for r in rows:
        a=open_us(r);b=min(a+48*3600000000,cut)
        lo=max(a,day_start);hi=min(b,day_start+DAY_US)
        if lo<hi:windows.append((r,lo,hi))
    results={str(r['id']):{'lo_us':lo,'hi_us':hi,'up':[],'down':[]} for r,lo,hi in windows}
    best={str(r['id']):[-float('inf'),-float('inf')] for r,_,_ in windows}
    count=0;last=-1;first=None;final=None
    for frame in pd.read_csv(raw,usecols=['timestamp','price'],chunksize=250000):
        t=np.rint(frame.timestamp.to_numpy(dtype=float)*1000000).astype(np.int64);p=frame.price.to_numpy(dtype=float)
        if not len(t):continue
        if t[0]<last or np.any(np.diff(t)<0) or not np.all(np.isfinite(p)&(p>0)):raise ValueError('Bad public trade sequence '+name)
        first=int(t[0]) if first is None else first;final=int(t[-1]);last=final;count+=len(t)
        # Common chunk records are reusable for all windows spanning the chunk.
        high=np.maximum.accumulate(p);low=np.minimum.accumulate(p)
        high_idx=np.flatnonzero(np.r_[True,np.diff(high)>0]);low_idx=np.flatnonzero(np.r_[True,np.diff(low)<0])
        for r,lo,hi in windows:
            if t[-1]<lo or t[0]>=hi:continue
            i=int(np.searchsorted(t,lo,'left'));j=int(np.searchsorted(t,hi,'left'))
            if i>=j:continue
            if i==0 and j==len(t):ih,il=high_idx,low_idx
            else:
                a=p[i:j];hh=np.maximum.accumulate(a);ll=np.minimum.accumulate(a)
                ih=i+np.flatnonzero(np.r_[True,np.diff(hh)>0]);il=i+np.flatnonzero(np.r_[True,np.diff(ll)<0])
            direction=1 if r['side']=='long' else -1;ident=str(r['id']);out=results[ident]
            for kind,idx,sign,pos in [('up',ih if direction==1 else il,direction,0),('down',il if direction==1 else ih,-direction,1)]:
                distance=(p[idx]-r['fill'])*sign;keep=distance>best[ident][pos]
                if np.any(keep):
                    selected=idx[keep];values=distance[keep]
                    out[kind].extend([[float(v),int(t[k]),float(p[k])] for v,k in zip(values,selected)])
                    best[ident][pos]=float(values[-1])
    h=hashlib.sha256()
    with raw.open('rb') as f:
        for b in iter(lambda:f.read(2**20),b''):h.update(b)
    dest.write_bytes(gzip.compress(json.dumps(results,separators=(',',':')).encode()))
    receipt={'symbol':symbol,'day':day,'url':url,'available':True,'raw_path':raw.relative_to(ROOT).as_posix(),
        'raw_bytes':raw.stat().st_size,'raw_sha256':h.hexdigest(),'gzip_CRC_EOF':True,'raw_rows':count,
        'first_us':first,'last_us':final,'trade_windows':len(results),'record_events':sum(len(v['up'])+len(v['down']) for v in results.values()),
        'records_sha256':hashlib.sha256(dest.read_bytes()).hexdigest()}
    meta.write_text(json.dumps(receipt,indent=2));return receipt

def main():
    (OUT/'tapes').mkdir(exist_ok=True);CACHE.mkdir(exist_ok=True)
    rows=json.loads((OUT/'inputs.json').read_text());cut=int(datetime.fromisoformat(json.loads((OUT/'protocol.json').read_text())['price_cutoff_utc']).timestamp()*1000000)
    tasks=[]
    for symbol in sorted({r['symbol'] for r in rows}):
        rr=[r for r in rows if r['symbol']==symbol];days=set()
        for r in rr:
            lo=open_us(r);hi=min(cut,lo+48*3600000000)
            days.update(range(lo//DAY_US*DAY_US,(hi-1)//DAY_US*DAY_US+1,DAY_US))
        for day in sorted(days):tasks.append((symbol,datetime.fromtimestamp(day/1000000,timezone.utc).strftime('%Y-%m-%d'),rr,cut))
    done=[];print('Daily tasks',len(tasks),flush=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures={pool.submit(job,*task):task[:2] for task in tasks}
        for f in as_completed(futures):
            try:r=f.result()
            except Exception as e:r={'symbol':futures[f][0],'day':futures[f][1],'available':False,'error':str(e)}
            done.append(r);print(len(done),'/',len(tasks),r['symbol'],r['day'],r.get('raw_rows',r.get('status',r.get('error'))),flush=True)
            (OUT/'tape_manifest.json').write_text(json.dumps({'series':done,'tasks':len(tasks),'complete':len(done)==len(tasks)},indent=2))
if __name__=='__main__':main()
