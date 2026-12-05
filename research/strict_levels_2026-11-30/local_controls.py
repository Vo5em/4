"""Strictly causal same-time placebo prices at 0.75/1.25 of known distance.

Unlike retrospective past-donor matching, every placebo price is computable
at the very same close as the treated admission, without future covariates.
"""
from concurrent.futures import ProcessPoolExecutor
from experiment import *
from compare import metrics


def pair(symbol):
    f=load(symbol);events=read(f'events_{symbol}.json.gz');results=[]
    for e in events:
        if e['available']<17280 or not e['eval_complete']:continue
        j=e['available'];close=float(f.close.iloc[j]);cs=[]
        for factor in [.75,1.25]:
            price=close+(e['price']-close)*factor
            if price<=0:continue
            ctrl=row(symbol,e['model'],j,j,price,e['side'],e['unit']);ctrl.update(evaluate(ctrl,f));ctrl['factor']=factor;cs.append(ctrl)
        if len(cs)!=2:continue
        results.append({'symbol':symbol,'model':e['model'],'date':e['date'],'available':j,'treated_success':bool(e.get('bounce1VU')),'treated_touch':e['touch_followup_complete'],'control_success':np.mean([bool(c.get('bounce1VU')) for c in cs]),'control_touch':np.mean([c['touch_followup_complete'] for c in cs]),'treated_break':e['break4h'],'control_break':np.mean([c['break4h'] for c in cs]),'displacement_VU':e['distance_at_admission_VU']*.25})
    write(f'local_controls_{symbol}.json.gz',results);return symbol


def aggregate():
    allrows=[r for s in PAIRS for r in read(f'local_controls_{s}.json.gz')];rng=np.random.default_rng(1125);summary=[];by_pair=[]
    for model in 'ABCD':
        rr=[r for r in allrows if r['model']==model];df=pd.DataFrame(rr);dates=pd.date_range(df.date.min(),df.date.max()).strftime('%Y-%m-%d').tolist();arrays=[]
        for symbol,g in df.groupby('symbol'):
            by_pair.append({'symbol':symbol,'model':model,'n':len(g),'treated_unconditional':g.treated_success.mean(),'control_unconditional':g.control_success.mean(),'treated_conditional':g.treated_success.sum()/g.treated_touch.sum() if g.treated_touch.sum() else None,'control_conditional':g.control_success.sum()/g.control_touch.sum() if g.control_touch.sum() else None,'mean_displacement_VU':g.displacement_VU.mean(),'controls_within_point1VU_share':(g.displacement_VU<=.1).mean()})
            mat=g.groupby('date')[['treated_success','control_success','treated_touch','control_touch','treated_break','control_break']].sum().reindex(dates,fill_value=0);mat['n']=g.groupby('date').size().reindex(dates,fill_value=0);arrays.append(mat.to_numpy())
        diffs=[];conditional=[]
        for _ in range(500):
            ids=np.concatenate([np.arange(a,a+7)%len(dates) for a in rng.integers(0,len(dates),int(np.ceil(len(dates)/7)))])[:len(dates)];rates=[];crates=[]
            for arr in arrays:
                z=arr[ids].sum(axis=0)
                if z[6]:rates.append((z[0]-z[1])/z[6])
                if z[2] and z[3]:crates.append(z[0]/z[2]-z[1]/z[3])
            diffs.append(np.mean(rates));conditional.append(np.mean(crates))
        pp=[r for r in by_pair if r['model']==model]
        summary.append({'model':model,'equal_pair_difference':np.mean([r['treated_unconditional']-r['control_unconditional'] for r in pp]),'bootstrap7d95':np.quantile(diffs,[.025,.975]),'conditional_difference':np.mean([r['treated_conditional']-r['control_conditional'] for r in pp]),'conditional_bootstrap7d95':np.quantile(conditional,[.025,.975])})
    write('local_controls.json',{'construction':'At the same admission close, keep side and perturb known price distance to 0.75d and 1.25d; average two controls. No future donor information. Comparisons are specificity tests, not simulated strategy entries.','summary':summary,'by_pair':by_pair})
    print('LOCAL CONTROLS',json.dumps(clean(summary)),flush=True)


if __name__=='__main__':
    with ProcessPoolExecutor(max_workers=4) as pool:
        for r in pool.map(pair,PAIRS):print('local',r,flush=True)
    aggregate()
