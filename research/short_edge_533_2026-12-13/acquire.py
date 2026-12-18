"""Read verified local archives only; extend all trade paths beyond old48h."""
from common import *
from concurrent.futures import ThreadPoolExecutor,as_completed
import pandas as pd
import numpy as np
def job(meta,rows,cut):
    dest=OUT/'tapes'/(meta['symbol']+meta['day']+'.json.gz');receipt=dest.with_suffix('')
    if dest.exists() and receipt.exists():return read(receipt)
    raw=ROOT/meta['raw_path'];assert sha(raw)==meta['raw_sha256'],str(raw)
    ds=int(datetime.fromisoformat(meta['day']+'T00:00:00+00:00').timestamp()*1e6)
    windows=[(r,max(open_us(r),ds),min(cut,ds+DAY_US)) for r in rows if open_us(r)<min(cut,ds+DAY_US)]
    windows=[(r,lo,hi) for r,lo,hi in windows if lo<hi]
    values={str(r['id']):{'lo_us':lo,'hi_us':hi,'up':[],'down':[]} for r,lo,hi in windows};best={str(r['id']):[-float('inf'),-float('inf')] for r,lo,hi in windows}
    count=0;last=-1
    for frame in pd.read_csv(raw,usecols=['timestamp','price'],chunksize=250000):
        t=np.rint(frame.timestamp.to_numpy(dtype=float)*1e6).astype(np.int64);p=frame.price.to_numpy(dtype=float)
        assert t[0]>=last and np.all(np.diff(t)>=0) and np.all(np.isfinite(p)&(p>0));last=int(t[-1]);count+=len(t)
        hh=np.maximum.accumulate(p);ll=np.minimum.accumulate(p);ih=np.flatnonzero(np.r_[True,np.diff(hh)>0]);il=np.flatnonzero(np.r_[True,np.diff(ll)<0])
        for r,lo,hi in windows:
            if t[-1]<lo or t[0]>=hi:continue
            a=int(np.searchsorted(t,lo));b=int(np.searchsorted(t,hi))
            if a>=b:continue
            if a==0 and b==len(t):h,l=ih,il
            else:
                pp=p[a:b];h=a+np.flatnonzero(np.r_[True,np.diff(np.maximum.accumulate(pp))>0]);l=a+np.flatnonzero(np.r_[True,np.diff(np.minimum.accumulate(pp))<0])
            ident=str(r['id']);direction=1 if r['side']=='long' else -1
            for kind,idx,sign,pos in [('up',h if direction==1 else l,direction,0),('down',l if direction==1 else h,-direction,1)]:
                distance=(p[idx]-r['fill'])*sign;mask=distance>best[ident][pos]
                if np.any(mask):
                    ii=idx[mask];vv=distance[mask];values[ident][kind].extend([[float(v),int(t[k]),float(p[k])] for v,k in zip(vv,ii)]);best[ident][pos]=float(vv[-1])
    assert count==meta['raw_rows'];dest.write_bytes(gzip.compress(json.dumps(values,separators=(',',':')).encode()))
    result={**meta,'extended_trade_windows':len(values),'extended_records_sha256':sha(dest),'full_CRC_checked':True}
    receipt.write_text(json.dumps(result,indent=2),encoding='utf-8');return result
def main():
    rows=load('inputs.json');coverage=load('coverage.json');old=read(OLD/'tape_manifest.json');tasks=[m for m in old['series'] if m.get('available')];done=[]
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures={pool.submit(job,m,[r for r in rows if r['symbol']==m['symbol']],coverage[m['symbol']]['cut_us']):m for m in tasks}
        for f in as_completed(futures):
            r=f.result();done.append(r);save('tape_manifest.json',{'complete':len(done)==len(tasks),'series':done,'downloads':0});print(len(done),'/',len(tasks),r['symbol'],r['day'],flush=True)
if __name__=='__main__':main()
