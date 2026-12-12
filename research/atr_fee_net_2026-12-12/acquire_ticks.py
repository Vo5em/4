"""Public daily trade archives, CRC checked, local immutable cache only."""
from pathlib import Path
from datetime import datetime,timezone
from concurrent.futures import ThreadPoolExecutor,as_completed
import json,hashlib,time
import numpy as np
import pandas as pd
import requests
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1];CACHE=ROOT/'research/market_archive_cache'
def ms(s):return int(datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()*1000)
def acquire(task):
    symbol,day,windows,starts=task;name=symbol+day;meta=OUT/'ticks'/(name+'.json');dest=OUT/'ticks'/(name+'.npz')
    if meta.exists() and dest.exists() and json.loads(meta.read_text()).get('filter_version')==3:return json.loads(meta.read_text())
    url=f'https://public.bybit.com/trading/{symbol}/{name}.csv.gz';raw=CACHE/(name+'.csv.gz')
    if not raw.exists():
        for attempt in range(3):
            try:
                with requests.get(url,stream=True,timeout=(20,90)) as r:
                    if r.status_code==404:return {'symbol':symbol,'day':day,'url':url,'status':404,'available':False}
                    r.raise_for_status();temp=raw.with_suffix('.partial')
                    with temp.open('wb') as f:
                        for b in r.iter_content(2**20):f.write(b)
                temp.replace(raw);break
            except Exception:
                if attempt==2:raise
                time.sleep(2+attempt)
    h=hashlib.sha256()
    with raw.open('rb') as f:
        for b in iter(lambda:f.read(2**20),b''):h.update(b)
    tt=[];pp=[];count=0;last=-1;first=None;final=None
    # Read to EOF validates gzip CRC. Keep timestamp ties as ties, no invented ordering.
    for frame in pd.read_csv(raw,usecols=['timestamp','price'],chunksize=250000):
        t=np.rint(frame.timestamp.to_numpy(dtype=float)*1_000_000).astype(np.int64);p=frame.price.to_numpy(dtype=float)
        if len(t):
            if t[0]<last or np.any(np.diff(t)<0):raise ValueError('Unordered timestamps '+name)
            first=int(t[0]) if first is None else first;final=int(t[-1]);last=final
        count+=len(t);mask=np.zeros(len(t),dtype=bool)
        for lo,hi in windows:mask|=(t>=lo*1000)&(t<=hi*1000)
        t,p=t[mask],p[mask]
        if not len(t):continue
        keep=np.r_[True,np.diff(p)!=0]
        # Price-change compression alone is insufficient if an Entry occurs
        # inside an unchanged-price run. Preserve its first observed print too.
        indices=np.searchsorted(t,np.asarray(starts,dtype=np.int64)*1000,side='left');indices=indices[indices<len(t)];keep[indices]=True
        tt.append(t[keep]);pp.append(p[keep])
    t=np.concatenate(tt) if tt else np.empty(0,dtype=np.int64);p=np.concatenate(pp) if pp else np.empty(0)
    np.savez_compressed(dest,t_us=t,price=p)
    result={'symbol':symbol,'day':day,'url':url,'available':True,'filter_version':3,'raw_path':str(raw),'bytes':raw.stat().st_size,'sha256_raw':h.hexdigest(),'gzip_CRC_EOF':True,'raw_rows':count,'first_us':first,'last_us':final,'kept_rows':len(t),'window_ms':windows,'npz_sha256':hashlib.sha256(dest.read_bytes()).hexdigest()}
    meta.write_text(json.dumps(result,indent=2));return result
def main():
    (OUT/'ticks').mkdir(exist_ok=True);CACHE.mkdir(exist_ok=True);rows=json.loads((OUT/'inputs/trades65.json').read_text(encoding='utf-8'));protocol=json.loads((OUT/'protocol.json').read_text());cutoff=ms(protocol['price_cutoff_utc']);tasks=[]
    for s in sorted({r['symbol'] for r in rows}):
        rr=[r for r in rows if r['symbol']==s];windows=[(min(r['open_ms']-2000,r.get('entry_exchange_ms',r['open_ms'])),min(cutoff,r['open_ms']+48*3600000)) for r in rr];starts=sorted({int(t) for r in rr for t in [r['open_ms'],r.get('entry_exchange_ms',r['open_ms']),r['open_ms']-2000,r['open_ms']+2000]})
        days=sorted({d for lo,hi in windows for d in range(lo//86400000*86400000,hi//86400000*86400000+1,86400000)})
        for d in days:
            day=datetime.fromtimestamp(d/1000,timezone.utc).strftime('%Y-%m-%d');ww=[(max(lo,d),min(hi,d+86400000)) for lo,hi in windows if lo<d+86400000 and hi>=d];tasks.append((s,day,ww,starts))
    result=[]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for f in as_completed([pool.submit(acquire,t) for t in tasks]):
            try:v=f.result()
            except Exception as e:v={'available':False,'error':str(e)}
            result.append(v);print(v.get('symbol'),v.get('day'),v.get('raw_rows',v.get('status',v.get('error'))),v.get('bytes'),flush=True)
            (OUT/'tick_manifest.json').write_text(json.dumps({'series':result,'tasks':len(tasks),'cutoff':protocol['price_cutoff_utc'],'source':'https://public.bybit.com/trading/','compression_note':'Consecutive price changes plus first prints at declared query start times; equal timestamps not assumed ordered.'},indent=2))
if __name__=='__main__':main()
