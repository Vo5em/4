"""Common outcomes, past matched controls, coarse sensitivity and walk-forward."""
import sys,time
from concurrent.futures import ProcessPoolExecutor,as_completed
from collections import Counter
import numpy as np
import pandas as pd
from experiment import *


def split(j):return 'train_28_60' if j<17280 else ('wf_60_90' if j<25920 else 'wf_90_120')
def retests(e,f):
    j=e['available'];end=min(len(f),j+2017,(e.get('native_break_index')+1) if e.get('native_break_index') is not None else len(f));p=e['price'];unit=float(f.ATR14.iloc[j]);zone=p*.1*unit/10000;reset=p*.5*unit/10000
    h=f.high.to_numpy();l=f.low.to_numpy();c=f.close.to_numpy();ids=np.flatnonzero((l[j+1:end]<=p+zone)&(h[j+1:end]>=p-zone))+j+1
    count=0;last=None
    for x in ids:
        if last is None:count+=1;last=x
        elif x-last>=3:
            gap=np.arange(last+1,x)
            off=(l[gap]>p+zone)|(h[gap]<p-zone)
            separated=(gap-last>=3)&off&(np.abs(c[gap]-p)>=reset)
            if np.any(separated):count+=1;last=x
    return count


def control(e,f,rng):
    j=e['available'];lower=max(8064,j-2016,17280 if j>=17280 and j<25920 else (25920 if j>=25920 else 8064));upper=j-48
    if upper<=lower:return None
    ids=np.arange(lower,upper+1,3)
    er=f.ER48.to_numpy();atr=f.ATR14.to_numpy();direc=f.direction48.to_numpy();close=f.close.to_numpy()
    score=abs(er[ids]-er[j])*4+abs(np.log(atr[ids]/atr[j]))+1.*(direc[ids]!=direc[j])
    top=ids[np.argpartition(score,min(9,len(ids)-1))[:min(10,len(ids))]];a=int(rng.choice(top))
    # Match known distance from price, side, instrument, time fold and scale.
    delta=(e['price']/close[j]-1)*10000/atr[j]
    price=close[a]*(1+delta*atr[a]/10000)
    unit=e['unit']/atr[j]*atr[a]
    ctrl=row(e['symbol'],e['model'],a,a,price,e['side'],unit);ctrl.update(evaluate(ctrl,f))
    ctrl['match_ER_abs_error']=float(abs(er[a]-er[j]));ctrl['match_atr_ratio']=float(atr[a]/atr[j]);ctrl['treated_available']=j
    return ctrl


def variation_rows(f,symbol):
    out=[];scales=['bps','ATR14','ATR42','MedTR48','STD48']
    for wait in [1,3,5]:
        raw=swing_candidates(f,wait)
        for scale in scales:
            # Numerical thresholds are not assumed equivalent between units.
            ks=[30,60,90] if scale=='bps' else ([2.25,3,3.75] if scale=='STD48' else [1.5,2,2.5])
            for k in ks:
                chosen=[]
                for r in raw:
                    p=r['pivot'];u=float(f[scale].iloc[p-1])
                    if not r['survived'] or r['reaction_bps']<k*u:continue
                    e=row(symbol,'C',p,r['available'],r['price'],r['side'],u);e.update(evaluate(e,f));e['split']=split(e['available']);chosen.append(e)
                for fold in ['train_28_60','wf_60_90','wf_90_120']:
                    out.append({'symbol':symbol,'wait':wait,'scale':scale,'k':k,'split':fold,**metrics([e for e in chosen if e['split']==fold])})
    return out


def metrics(rows):
    g=[r for r in rows if r['eval_complete']];touch=[r for r in g if r['touch_followup_complete']]
    def mean(key,rr=g):return float(np.mean([r[key] for r in rr])) if rr else None
    life=[r for r in rows if r.get('life_max7d_complete')]
    states=[r for r in rows if 'break_until_end' in r]
    return {'n':len(g),'return4h':mean('return4h'),'break4h':mean('break4h'),'false_break4h':mean('false_break4h'),'touch_followup_n':len(touch),'bounce1VU_given_return':mean('bounce1VU',touch),'bounce_strength_mean':mean('bounce_strength',touch),'return_and_bounce_per_admission':sum(bool(r.get('bounce1VU')) for r in g)/len(g) if g else None,'life7d_complete_n':len(life),'RMST7d_hours':mean('life_observed_bars',life)*5/60 if life else None,'break7d':mean('break_within7d',life),'mean_confirmation_delay_bars':np.mean([r['available']-r['pivot'] for r in rows]) if rows else None,'one_initial_pivot_share':np.mean([len(r['source_pivots'])==1 for r in rows]) if rows else None,'single_interaction_7d_share':np.mean([r.get('independent_retests_7d',0)==0 for r in life]) if life else None,'multiple_interactions_7d_share':np.mean([r.get('independent_retests_7d',0)>=1 for r in life]) if life else None,'highER_share':np.mean([r['ER48']>=.25 for r in g]) if g else None,'incoming_countertrend_highER_share':np.mean([r['incoming_ER48']>=.25 and r['incoming_direction']*r['side']<0 for r in rows if 'incoming_ER48' in r]) if any('incoming_ER48' in r for r in rows) else None,'formation_reaction_mean_ATR14':np.mean([r['formation_reaction_ATR14'] for r in rows if r.get('formation_reaction_ATR14') is not None]) if any(r.get('formation_reaction_ATR14') is not None for r in rows) else None,'admissions_source_younger_than3_share':np.mean([r['available']-r['pivot']<3 for r in rows]) if rows else None,'permanent_reference_broken_by_end':sum(bool(r['break_until_end']) for r in states) if states else None,'permanent_reference_active_at_end':sum(not r['break_until_end'] for r in states) if states else None}


def pair(symbol):
    f=load(symbol);rng=np.random.default_rng(PAIRS.index(symbol)+517);events=read(f'events_{symbol}.json.gz');matched=[]
    for e in events:
        e.update(evaluate(e,f,full_life=True));e['split']=split(e['available']);e['independent_retests_7d']=retests(e,f)
        ctrl=control(e,f,rng)
        if ctrl is not None:matched.append({'treated':e,'control':ctrl})
    write(f'events_{symbol}.json.gz',events);write(f'controls_{symbol}.json.gz',matched)
    summary=[]
    for model in ['A','B','C','D']:
        for fold in ['train_28_60','wf_60_90','wf_90_120','all']:
            rr=[r for r in events if r['model']==model and (fold=='all' or r['split']==fold)]
            summary.append({'symbol':symbol,'model':model,'split':fold,**metrics(rr)})
    variations=variation_rows(f,symbol)
    # Break classification sensitivity on the SAME C cohort, without changing
    # detection or using the future to choose its levels.
    break_grid=[];c=f.close.to_numpy()
    for kb in [.25,.5,1.]:
        for count in [2,3]:
            per_fold={z:[] for z in ['train_28_60','wf_60_90','wf_90_120']}
            for e in events:
                if e['model']!='C' or not e['eval_complete']:continue
                j=e['available'];move=e['side']*(c[j+1:j+49]-e['price'])/e['price']*10000/e['unit'];wrong=move < -kb
                ids=np.flatnonzero(np.convolve(wrong.astype(int),np.ones(count,dtype=int),'valid')==count)+count-1
                if not len(ids):per_fold[e['split']].append((False,None,None));continue
                at=int(ids[0]);future=move[at+1:at+13]
                reclaim=bool(np.any(future>=0)) if len(future)==12 else None
                per_fold[e['split']].append((True,reclaim,at+1))
            for fold,rr in per_fold.items():
                seen=[r for r in rr if r[1] is not None]
                break_grid.append({'symbol':symbol,'k_break':kb,'closes':count,'split':fold,'levels':len(rr),'trigger_rate':np.mean([r[0] for r in rr]) if rr else None,'full_next_hour_triggers':len(seen),'reclaim_next_hour_given_trigger':np.mean([r[1] for r in seen]) if seen else None,'mean_confirmation_delay_bars_from_level':np.mean([r[2] for r in seen]) if seen else None})
    write(f'comparison_{symbol}.json',{'summary':summary,'sensitivity':variations,'break_grid':break_grid})
    print('compare DONE',symbol,len(events),flush=True);return symbol


def aggregate():
    summaries=[];variations=[];breaks=[];control_summary=[];bootstrap=[]
    for symbol in PAIRS:
        d=read(f'comparison_{symbol}.json');summaries+=d['summary'];variations+=d['sensitivity'];breaks+=d['break_grid']
    rng=np.random.default_rng(2118)
    for model in ['A','B','C','D']:
        pairs=[];daily=[]
        for symbol in PAIRS:
            rr=[r for r in read(f'controls_{symbol}.json.gz') if r['treated']['model']==model and r['treated']['split']!='train_28_60' and r['treated']['eval_complete']]
            if not rr:continue
            tr=metrics([r['treated'] for r in rr]);co=metrics([r['control'] for r in rr]);pairs.append({'symbol':symbol,'model':model,'n':len(rr),'treated':tr,'control':co,'match_ER_abs_error_mean':np.mean([r['control']['match_ER_abs_error'] for r in rr]),'match_ATR_ratio_median':np.median([r['control']['match_atr_ratio'] for r in rr]),'unique_control_times':len({r['control']['available'] for r in rr})})
            for r in rr:
                a=r['treated'];b=r['control'];daily.append({'symbol':symbol,'date':a['date'],'treated':bool(a.get('bounce1VU')),'control':bool(b.get('bounce1VU')),'t_touch':a['touch_followup_complete'],'c_touch':b['touch_followup_complete'],'t_break':a['break4h'],'c_break':b['break4h']})
        control_summary+=pairs
        df=pd.DataFrame(daily);dates=pd.date_range(df.date.min(),df.date.max()).strftime('%Y-%m-%d').tolist()
        matrices={}
        for symbol,g in df.groupby('symbol'):
            z=g.groupby('date')[['treated','control','t_touch','c_touch','t_break','c_break']].sum().reindex(dates,fill_value=0)
            z['n']=g.groupby('date').size().reindex(dates,fill_value=0);matrices[symbol]=z.to_numpy()
        diffs=[];condiffs=[];breakdiff=[]
        for _ in range(400):
            idx=np.concatenate([np.arange(a,a+7)%len(dates) for a in rng.integers(0,len(dates),int(np.ceil(len(dates)/7)))])[:len(dates)]
            per=[];conditional=[];bd=[]
            for arr in matrices.values():
                z=arr[idx].sum(axis=0)
                if z[6]:per.append((z[0]-z[1])/z[6]);bd.append((z[4]-z[5])/z[6])
                if z[2] and z[3]:conditional.append(z[0]/z[2]-z[1]/z[3])
            diffs.append(np.mean(per));condiffs.append(np.mean(conditional));breakdiff.append(np.mean(bd))
        bootstrap.append({'model':model,'equal_pair_unconditional_bounce_difference':np.mean([p['treated']['return_and_bounce_per_admission']-p['control']['return_and_bounce_per_admission'] for p in pairs]),'moving7d_bootstrap95':np.quantile(diffs,[.025,.975]),'conditional_difference_bootstrap95':np.quantile(condiffs,[.025,.975]),'break_difference_bootstrap95':np.quantile(breakdiff,[.025,.975]),'blocks':'Circular moving blocks of 7 UTC days, shared across all instruments, equal pair weights; donor reuse and cross-block dependencies remain limitations'})
    write('comparison.json',{'by_pair_and_fold':summaries,'sensitivity':variations,'break_grid':breaks,'matched_controls':control_summary,'control_bootstrap':bootstrap})
    print('AGGREGATED')


if __name__=='__main__':
    if '--aggregate' in sys.argv:aggregate()
    else:
        symbols=sys.argv[1:] or PAIRS
        with ProcessPoolExecutor(max_workers=4) as pool:
            for r in as_completed([pool.submit(pair,s) for s in symbols]):print(r.result(),flush=True)
        if len(symbols)==15:aggregate()
