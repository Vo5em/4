"""Read-only research replay. Never imports startup, ORM or engine.

A reproduces rolling Trendln/phase classification under fresh bar-close prices.
B tests strict rules on Trendln cluster candidates; C uses independent swings;
D uses alternating directional-change swings. No order-book or trade backtest.
"""
from pathlib import Path
import sys,json,gzip,time,hashlib,importlib.util
from datetime import datetime,timezone
from collections import Counter
import numpy as np
import pandas as pd
from findiff import Diff
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1];BASE=OUT.parent/'normalization_2026-11-30'
sys.path.insert(0,str(BASE))
from study import features,clean,PAIRS,MODELS
WINDOW=499;BREAK_K=.5;BREAK_N=2;HORIZON=48;LIFE=2016
D1=Diff(0,1,acc=2);D2=D1**2


def write(name,obj):
    b=json.dumps(clean(obj),ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
    (OUT/name).write_bytes(gzip.compress(b) if name.endswith('.gz') else b)
def read(name):return json.loads((gzip.decompress((OUT/name).read_bytes()) if name.endswith('.gz') else (OUT/name).read_bytes()))
def load(symbol):
    rows=json.loads(gzip.decompress((BASE/'candles'/f'{symbol}_5m.json.gz').read_bytes()))['candles']
    return features(rows)


def extrema(a,side):
    """Vectorized exact METHOD_NUMDIFF mask with cached findiff operators."""
    mom=D1(a);acc=D2(a);ok=mom==0
    down=(mom[:-1]>0)&(mom[1:]<0);up=(mom[:-1]<0)&(mom[1:]>0)
    ok[:-1]|=(down&(a[:-1]>=a[1:]))|(up&(a[:-1]<=a[1:]))
    ok[1:]|=(down&(a[:-1]<a[1:]))|(up&(a[:-1]>a[1:]))
    return np.flatnonzero(ok&((acc>0) if side==1 else (acc<0)))


def clusters(a,side,offset=0):
    ids=extrema(a,side);ordered=sorted([(float(a[i]),int(i)+offset) for i in ids],key=lambda p:p[0]);result=[]
    if not ordered:return result
    values=[ordered[0][0]];pivots=[ordered[0][1]]
    for value,i in ordered[1:]:
        mean=sum(values)/len(values)
        if abs(value-mean)/mean<=.002:values.append(value);pivots.append(i)
        else:result.append((sum(values)/len(values),tuple(sorted(pivots))));values=[value];pivots=[i]
    result.append((sum(values)/len(values),tuple(sorted(pivots))))
    return result


def phase(price,side,high,low,close,tick=0.):
    """Exact structural gate for >=1 phase touch, without diagnostic dicts."""
    sig=np.where(close>=price*1.002,1,np.where(close<=price*.998,-1,0))
    nonzero=np.flatnonzero(sig)
    if len(nonzero)==0:return 'UNCONFIRMED',None,0
    initial=int(sig[0]) or int(sig[nonzero[0]])
    pairs=np.flatnonzero((sig[1:]!=0)&(sig[1:]==sig[:-1]))+1
    opposite=pairs[sig[pairs]!=initial]
    if len(opposite)==0:return 'UNCONFIRMED',None,0
    current=int(sig[pairs[-1]])
    prior_other=pairs[sig[pairs]!=current]
    boundary=int(pairs[pairs>prior_other[-1]][0]) if len(prior_other) else int(opposite[0])
    if current!=side:return 'BROKEN',boundary,int(len(opposite))
    touch=np.any((low[boundary+1:]<=price*1.001)&(high[boundary+1:]>=price*.999))
    if not touch:return 'UNCONFIRMED',boundary,int(len(opposite))
    delta=close[-1]-price
    if abs(delta)<=tick*(1+1e-12) or delta*side<=0:return 'INACTIVE',boundary,int(len(opposite))
    return 'ACTIVE',boundary,int(len(opposite))


def row(symbol,model,pivot,available,price,side,unit,source_pivots=None):
    return {'symbol':symbol,'model':model,'pivot':int(pivot),'available':int(available),'price':float(price),'side':int(side),'unit':float(unit),'source_pivots':list(source_pivots or [pivot])}


def swing_candidates(f,wait=3):
    high=f.high.to_numpy();low=f.low.to_numpy();close=f.close.to_numpy();result=[]
    prior_low=pd.Series(low).shift(1).rolling(3).min().to_numpy();prior_high=pd.Series(high).shift(1).rolling(3).max().to_numpy()
    for side,ids in [(1,np.flatnonzero(low<prior_low)),(-1,np.flatnonzero(high>prior_high))]:
        for p in ids:
            if p<8064 or p+wait>=len(f):continue
            price=low[p] if side==1 else high[p];a=p+wait
            survived=min(low[p+1:a+1])>=price if side==1 else max(high[p+1:a+1])<=price
            reaction=side*(close[a]-price)/price*10000
            result.append({'pivot':int(p),'available':int(a),'price':float(price),'side':side,'survived':bool(survived),'reaction_bps':float(reaction)})
    return sorted(result,key=lambda r:(r['available'],r['side']))


def alternating(f,symbol,k=2.,model='ATR14'):
    """Causal directional change: track running opposite extreme, wait >=3 bars."""
    h=f.high.to_numpy();l=f.low.to_numpy();c=f.close.to_numpy();u=f[model].to_numpy();events=[];found=0;side=1;p=8064
    for j in range(8065,len(f)):
        if (side==1 and l[j]<l[p]) or (side==-1 and h[j]>h[p]):p=j;found+=1
        price=l[p] if side==1 else h[p]
        if j-p>=3 and side*(c[j]-price)/price*10000>=k*u[p-1]:
            events.append(row(symbol,'D',p,j,price,side,u[p-1]));side=-side;p=j;found+=1
    return events,found


def run_pair(symbol):
    started=time.perf_counter();f=load(symbol);h=f.high.to_numpy();l=f.low.to_numpy();c=f.close.to_numpy();u=f.ATR14.to_numpy();n=len(f)
    events=[];found=Counter();snapshot_counts=Counter();seen=set();admitted=set();b_decided=set();broken_keys=set();reactivations=0;reactivation_keys=set();type_collision=0
    # Literal identities: type + all pivot timestamps. A mutable cluster is
    # not falsely presented as a persistent immutable horizontal level.
    native_last={};active_started={};active_durations=[];b_reject=Counter();last_counts={};history_reset_active=0
    for j in range(8064,n):
        begin=j-WINDOW+1;hh=h[begin:j+1];ll=l[begin:j+1];cc=c[begin:j+1];current=set();counts=Counter();active_prices=[]
        for side,arr in [(1,ll),(-1,hh)]:
            groups=clusters(arr,side,begin)
            for price,pivots in groups:
                key=(side,pivots);current.add(key);status,boundary,_=phase(price,side,hh,ll,cc)
                counts[status]+=1;snapshot_counts[status]+=1
                if key not in seen:seen.add(key);found['A']+=1
                if status=='BROKEN':broken_keys.add(key)
                if status=='ACTIVE':
                    active_prices.append((side,price))
                    if key in broken_keys and key not in reactivation_keys:reactivation_keys.add(key);reactivations+=1
                    if key not in active_started:active_started[key]=j
                    if key not in admitted:
                        admitted.add(key);p=max(pivots)
                        event=row(symbol,'A',p,j,price,side,u[j],pivots);event['raw_status_at_availability']=status;event['phase_boundary']=begin+boundary if boundary is not None else None
                        # Did this exact immutable price have a known earlier
                        # directional 20bps break in the observed 7d prefix?
                        start=max(0,begin-2016);prior=c[start:begin];wrong=side*(prior-price)/price*10000 < -20
                        event['earlier_break_outside_window']=bool(np.any(wrong[:-1]&wrong[1:]))
                        history_reset_active+=event['earlier_break_outside_window'];events.append(event)
                elif key in active_started:active_durations.append(j-active_started.pop(key))
                native_last[key]=status
                # B: same cluster price, newest raw source pivot, >=3 closed
                # bars; reaction measured at pivot+3. Never admit if already
                # broken after that confirmation. New cluster ID can still
                # create a new entity: this is an explicit B limitation.
                if key not in b_decided:
                    p=max(pivots)
                    if p+3<=j and p>0:
                        b_decided.add(key);found['B']+=1
                        if (side==1 and np.min(l[p+1:p+4])<l[p]) or (side==-1 and np.max(h[p+1:p+4])>h[p]):b_reject['new_extreme_within_3']+=1;continue
                        strength=side*(c[p+3]-price)/price*10000/u[p-1]
                        if strength<2:b_reject['reaction_below_2ATR']+=1;continue
                        wrong=side*(c[p+4:j+1]-price)/price*10000 < -BREAK_K*u[p-1]
                        if len(wrong)>1 and np.any(wrong[:-1]&wrong[1:]):b_reject['broken_before_admission']+=1;continue
                        if side*(c[j]-price)<=0:b_reject['wrong_price_side']+=1;continue
                        event=row(symbol,'B',p,j,price,side,u[p-1],pivots);event['reaction_VU']=float(strength);events.append(event)
        for key in list(active_started):
            if key not in current:active_durations.append(j-active_started.pop(key))
        last_counts=dict(counts)
        if j%6000==0:print(symbol,'A replay',j,flush=True)
    active_durations += [n-1-start for start in active_started.values()]
    candidates=swing_candidates(f)
    found['C']=len(candidates)
    for r in candidates:
        if r['survived'] and r['reaction_bps']>=2*u[r['pivot']-1]:
            event=row(symbol,'C',r['pivot'],r['available'],r['price'],r['side'],u[r['pivot']-1]);event['reaction_VU']=r['reaction_bps']/u[r['pivot']-1];events.append(event)
    d,d_found=alternating(f,symbol);events+=d;found['D']=d_found
    # Identical outcome evaluation for every model, after availability only.
    for i,event in enumerate(events):event.update(evaluate(event,f,full_life=True))
    write(f'events_{symbol}.json.gz',events)
    write(f'native_{symbol}.json',{'symbol':symbol,'found':dict(found),'confirmed':dict(Counter(e['model'] for e in events)),'A_snapshot_states':dict(snapshot_counts),'A_last_snapshot':last_counts,'A_native_mean_active_episode_bars':np.mean(active_durations) if active_durations else None,'A_reactivated_exact_cluster_ids':reactivations,'A_admissions_with_earlier_20bps_break_outside_rolling_window':history_reset_active,'B_rejections':dict(b_reject),'seconds':time.perf_counter()-started})
    print(symbol,'DONE',len(events),round(time.perf_counter()-started,1),flush=True)
    return symbol,len(events)


def evaluate(e,f,full_life=False):
    j=e['available'];p=e['price'];side=e['side'];unit=float(f.ATR14.iloc[j]);n=len(f);h=f.high.to_numpy();l=f.low.to_numpy();c=f.close.to_numpy()
    end=min(n,j+1+HORIZON);path=c[j+1:end];move=side*(path-p)/p*10000/unit
    wrong=move < -BREAK_K;hit=np.flatnonzero(wrong[1:]&wrong[:-1])+1 if len(wrong)>1 else []
    zone=.1*unit/10000*p;touch=np.flatnonzero((l[j+1:end]<=p+zone)&(h[j+1:end]>=p-zone))
    touch_index=j+1+int(touch[0]) if len(touch) else None
    bounce=None;bounce_strength=None;adverse=None;false_break=False
    if touch_index is not None and touch_index+3<end:
        after=side*(c[touch_index+1:touch_index+4]-p)/p*10000/unit
        bounce_strength=float(max(after));adverse=float(min(after));bounce=bool(bounce_strength>=1)
    beyond=side*(c[j+1:end]-p)<0
    # Excursion through level with a close back on original side within 3
    # subsequent closed candles; not a trading-system fill label.
    wick=(l[j+1:end]<p) if side==1 else (h[j+1:end]>p)
    for z in np.flatnonzero(wick):
        if z+3<len(beyond) and np.any(~beyond[z:z+4]):false_break=True;break
    result={'evaluation_unit':unit,'eval_complete':j+HORIZON<n,'return4h':bool(len(touch)),'touch_index':touch_index,'touch_followup_complete':bounce is not None,'bounce1VU':bounce,'bounce_strength':bounce_strength,'post_touch_adverse':adverse,'break4h':bool(len(hit)),'false_break4h':false_break,'break_index':j+1+int(hit[0]) if len(hit) else None,'ER48':float(f.ER48.iloc[j]),'ATR14_at_admission':float(f.ATR14.iloc[j]),'distance_at_admission_VU':abs(c[j]-p)/p*10000/unit,'date':datetime.fromtimestamp(f.end_ms.iloc[j]/1000,timezone.utc).strftime('%Y-%m-%d')}
    if full_life:
        life_end=n;mm=side*(c[j+1:life_end]-p)/p*10000/e['unit'];wrong=mm < -BREAK_K
        breaks=np.flatnonzero(wrong[1:]&wrong[:-1])+1 if len(wrong)>1 else []
        duration=int(breaks[0])+1 if len(breaks) else life_end-j-1
        result.update({'break_until_end':bool(len(breaks)),'break_within7d':bool(len(breaks) and duration<=LIFE),'native_break_index':j+1+int(breaks[0]) if len(breaks) else None,'life_observed_bars':min(duration,LIFE),'life_observed_bars_full':duration,'life_censored':not bool(len(breaks)) or duration>LIFE,'life_max7d_complete':j+LIFE<n})
    return result


if __name__=='__main__':
    from concurrent.futures import ProcessPoolExecutor,as_completed
    symbols=sys.argv[1:] or PAIRS
    with ProcessPoolExecutor(max_workers=4) as pool:
        for done in as_completed([pool.submit(run_pair,s) for s in symbols]):print('finished',done.result(),flush=True)
