"""Independent analysis helpers; no startup, ORM, or production writes."""
from pathlib import Path
from datetime import datetime,timezone
import json,gzip,sys
from functools import lru_cache
import numpy as np
import pandas as pd
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1];PRIOR=OUT.parent/'normalization_2026-11-30'
sys.path.insert(0,str(PRIOR))
from study import features,wilder,clean,PAIRS
RESET='2026-12-05T14:22:56.725282+00:00'


def dt(v):return datetime.fromisoformat(v.replace('Z','+00:00')).astimezone(timezone.utc)
def ms(v):return int(dt(v).timestamp()*1000) if v else None
def iso(t):return datetime.fromtimestamp(float(t)/1000,timezone.utc).isoformat()
def decode(v):return json.loads(v) if isinstance(v,str) else v
def save(name,obj):
    b=json.dumps(clean(obj),ensure_ascii=False,allow_nan=False,default=str,separators=(',',':')).encode()
    (OUT/name).write_bytes(gzip.compress(b) if name.endswith('.gz') else b)
def read(name):
    b=(OUT/name).read_bytes();return json.loads(gzip.decompress(b) if name.endswith('.gz') else b)
def snapshot():return json.loads(sorted(OUT.glob('database_snapshot*.json'))[-1].read_text(encoding='utf-8'))
@lru_cache(maxsize=32)
def candles(symbol,interval):return read(f'candles/{symbol}_{interval}m.json.gz')['candles']
@lru_cache(maxsize=15)
def frame(symbol):
    p=OUT/f'features_{symbol}.pkl.gz'
    if p.exists():return pd.read_pickle(p,compression='gzip')
    f=features(candles(symbol,5));prev=f.close.shift(1)
    up=f.high.diff();down=-f.low.diff();pos=np.where((up>down)&(up>0),up,0.);neg=np.where((down>up)&(down>0),down,0.)
    tr=np.maximum(f.high-f.low,np.maximum(abs(f.high-prev),abs(f.low-prev))).fillna(f.high-f.low)
    atr=wilder(tr,14);plus=100*wilder(pos,14)/atr;minus=100*wilder(neg,14)/atr
    dx=100*abs(plus-minus)/(plus+minus);adx=np.full(len(f),np.nan);valid=np.flatnonzero(np.isfinite(dx))
    if len(valid)>=14:
        at=valid[13];adx[at]=np.mean(dx[valid[:14]])
        for i in range(at+1,len(f)):adx[i]=adx[i-1]+(dx[i]-adx[i-1])/14 if np.isfinite(dx[i]) else adx[i-1]
    f['ADX14']=adx
    for n in [1,3,6,12,48,96]:f[f'return{n}_bps']=np.log(f.close/f.close.shift(n))*10000
    f['regime']=np.where((f.ER48>=.25)&(f.ADX14>=25),np.where(f.return48_bps>0,'strong_up','strong_down'),np.where((f.ER48<=.15)&(f.ADX14<=20),'consolidation','transition'))
    f.to_pickle(p,compression='gzip');return f
def before(f,stamp):return int(np.searchsorted(f.end_ms.to_numpy(),stamp,side='right')-1)
def drawdown(values):
    x=np.r_[0,np.cumsum(np.asarray(values,float))];return float(np.max(np.maximum.accumulate(x)-x))
def metrics(rows):
    x=np.array([r['net_usdt'] for r in rows],float);n=len(x);wins=x[x>0];loss=x[x<0]
    gross=sum(r.get('gross_usdt',r['net_usdt']+r.get('fees_usdt',0)) for r in rows);fees=sum(r.get('fees_usdt',0) for r in rows)
    return {'n':n,'wins':len(wins),'losses':len(loss),'breakeven':int(np.sum(x==0)),'win_rate':float(np.mean(x>0)) if n else None,'gross_usdt':gross,'fees_usdt':fees,'net_usdt':float(x.sum()),'mean_net_usdt':float(x.mean()) if n else None,'median_net_usdt':float(np.median(x)) if n else None,'mean_win_usdt':float(wins.mean()) if len(wins) else None,'mean_loss_usdt':float(loss.mean()) if len(loss) else None,'profit_factor':float(wins.sum()/-loss.sum()) if len(loss) else None,'closed_history_max_dd_usdt':drawdown(x),'mean_net_bps':np.mean([r['net_bps'] for r in rows]) if n and all('net_bps' in r for r in rows) else None,'mean_duration_minutes':np.mean([r['duration_minutes'] for r in rows]) if n and all('duration_minutes' in r for r in rows) else None}
def block_ci(rows,key='net_usdt',repetitions=2000,block=2,seed=625):
    if not rows:return None
    dates=sorted({r['close_day_utc'] for r in rows})
    if len(dates)<3:return None
    days=pd.date_range(dates[0],dates[-1]).strftime('%Y-%m-%d').tolist();sums=np.array([sum(r[key] for r in rows if r['close_day_utc']==d) for d in days]);counts=np.array([sum(r['close_day_utc']==d for r in rows) for d in days]);rng=np.random.default_rng(seed);values=[]
    for _ in range(repetitions):
        ids=np.concatenate([np.arange(i,i+block)%len(days) for i in rng.integers(0,len(days),int(np.ceil(len(days)/block)))])[:len(days)]
        if counts[ids].sum():values.append(sums[ids].sum()/counts[ids].sum())
    return {'mean_per_trade_95':np.quantile(values,[.025,.975]).tolist(),'utc_calendar_days':len(days),'block_days':block,'repetitions':repetitions}
