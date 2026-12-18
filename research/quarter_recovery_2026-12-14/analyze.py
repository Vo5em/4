"""Local retrospective diagnostics and finite-pool quarter objectives. No bot imports."""
from pathlib import Path
import sys,json,gzip,hashlib,csv
import numpy as np
import pandas as pd
from scipy.optimize import milp,Bounds,LinearConstraint
from scipy.sparse import lil_matrix
ROOT=Path(__file__).resolve().parents[2]
PRIOR=ROOT/'research/kd_150_533_2026-12-14'
sys.path.insert(0,str(PRIOR))
import adapter as a
import importlib.util
_spec=importlib.util.spec_from_file_location('kd_quarter_source_fit',PRIOR/'optimize.py')
_module=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_module)
Fit=_module.Fit
OUT=Path(__file__).resolve().parent
def save(name,v):
    raw=json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False).encode()
    (OUT/name).write_bytes(gzip.compress(raw) if name.endswith('.gz') else raw)
def csvout(name,records):pd.DataFrame(records).to_csv(OUT/name,index=False,encoding='utf-8-sig')
def read(name):return a.read(PRIOR/name)
def unpack(name):return {int(k):v for k,v in json.loads(gzip.decompress((PRIOR/name).read_bytes())).items()}
def summary(rr,v):
    pn=np.array([v[r['id']]['lower'] for r in rr]);w=pn[pn>0];l=pn[pn<0]
    fees=[];gross=[];hold=[];ratios=[];atr=[];reward=[];risk=[]
    for r in rr:
        z=v[r['id']];e=min(z['outcomes'],key=lambda x:x['net']);f=r['notional']*(1+e['price']/r['fill'])*.00036
        fees.append(f);gross.append(e['net']+f);hold.append((z['latest_us']-a.open_us(r))/6e7)
        tp=abs(z['tp_price']/r['fill']-1)*10000;sl=abs(z['sl_price']/r['fill']-1)*10000
        ratios.append(tp/sl);atr.append(r['atr_price']/r['fill']*10000);reward.append(tp);risk.append(sl)
    W=float(w.mean()) if len(w) else None;L=float(-l.mean()) if len(l) else None
    c=np.r_[0,np.cumsum(pn)]
    return {'N':len(rr),'Net':float(pn.sum()) if len(rr) else None,'wins':len(w),'losses':len(l),'WR':len(w)/len(rr) if rr else None,'KD':a.kd(len(w),len(l),len(rr)),
            'mean':float(pn.mean()) if rr else None,'avg_win':W,'avg_loss':L,'breakeven_WR':L/(W+L) if W is not None and L is not None else None,
            'gross':sum(gross) if rr else None,'fees':sum(fees) if rr else None,'DD_Entry':float(np.max(np.maximum.accumulate(c)-c)) if rr else None,
            'median_ATR_bps':float(np.median(atr)) if rr else None,'median_TP_bps':float(np.median(reward)) if rr else None,'median_SL_bps':float(np.median(risk)) if rr else None,
            'median_actual_TP_SL':float(np.median(ratios)) if rr else None,'median_hold_min':float(np.median(hold)) if rr else None,'late45':sum(t>45 for t in hold),
            'Net_without_top3':float(pn.sum()-sum(sorted(w,reverse=True)[:3])) if rr else None,
            'Net_extra1bp_side':float(pn.sum()-sum(fees)/3.6) if rr else None}
def solve(candidates,symbols,counts,kind):
    n=len(candidates);q=np.array([r['quarter_net'] for r in candidates]).T
    extra=kind in ('balanced','late2_balanced');m=n+int(extra)
    mat=lil_matrix((len(symbols),m))
    for i,r in enumerate(candidates):mat[symbols.index(r['symbol']),i]=1
    cons=[LinearConstraint(mat.tocsr(),np.ones(len(symbols)),np.ones(len(symbols)))]
    c=np.zeros(m);lo=np.zeros(m);hi=np.ones(m);integ=np.ones(m)
    if extra:
        lo[-1]=-1e5;hi[-1]=1e5;integ[-1]=0;c[-1]=-1
        qs=range(4) if kind=='balanced' else [2,3]
        z=lil_matrix((len(qs),m))
        for j,k in enumerate(qs):z[j,:n]=q[k]/counts[k];z[j,-1]=-1
        cons.append(LinearConstraint(z.tocsr(),np.zeros(len(qs)),np.full(len(qs),np.inf)))
    else:
        c[:n]=-(q[3] if kind=='late4' else q.sum(axis=0))
        if kind=='all_positive':
            z=lil_matrix((4,m));z[:,:n]=q;cons.append(LinearConstraint(z.tocsr(),np.full(4,.01),np.full(4,np.inf)))
    res=milp(c,integrality=integ,bounds=Bounds(lo,hi),constraints=cons,options={'time_limit':60,'mip_rel_gap':0.000001})
    if res.x is None:return {'status':int(res.status),'message':res.message,'selected':None}
    floor=float(res.x[-1]) if extra else None
    if extra:
        # Lexicographic: preserve maximin mean within 1e-6, then maximize total Net.
        lo[-1]=floor-1e-6;c[:n]=-q.sum(axis=0);c[-1]=0
        second=milp(c,integrality=integ,bounds=Bounds(lo,hi),constraints=cons,options={'time_limit':60,'mip_rel_gap':.000001})
        if second.x is not None:res=second
    selected=[r for i,r in enumerate(candidates) if res.x[i]>.5]
    return {'status':int(res.status),'message':res.message,'gap':float(res.mip_gap),'maximin_mean_floor':floor,'selected':selected}
def main():
    rows=sorted(read('inputs.json'),key=lambda r:(a.open_us(r),r['id']));groups=read('period_boundaries.json');qid={i:g['period']-1 for g in groups for i in g['ids']}
    protocol=read('protocol.json');baseline=unpack('B_frozen_outcomes.json.gz');old=unpack('A_frozen_outcomes.json.gz');cfg0=read('B_frozen_parameters.json')
    symbols=sorted(k for k,v in cfg0.items() if v);rr=[r for r in rows if r['symbol'] in symbols];counts=[sum(qid[r['id']]==q for r in rr) for q in range(4)]
    print('Loading the same cached paths; no network or production access',flush=True)
    tape=a.Tape();paths={r['id']:tape.path(r) for r in rows};pool=pd.read_csv(PRIOR/'search_records.csv');pool=pool[pool.eligible_KD & pool.symbol.isin(symbols)]
    candidates=[];fits={};front=[]
    for symbol in symbols:
        sr=[r for r in rr if r['symbol']==symbol];fit=Fit(sr,paths,protocol,symbol,'quarter_research',[]);fits[symbol]=fit
        for t in pool[pool.symbol==symbol].itertuples():
            cfg=(t.k_tp,t.k_sl);v=fit.result(cfg,150,'dynamic');pn=np.array([v[r['id']]['lower'] for r in sr]);qn=[float(sum(pn[i] for i,r in enumerate(sr) if qid[r['id']]==q)) for q in range(4)]
            candidates.append({'symbol':symbol,'k_tp':float(cfg[0]),'k_sl':float(cfg[1]),'ratio':float(cfg[0]/cfg[1]),'Net':float(pn.sum()),'quarter_net':qn,'wins':int(sum(pn>0)),'losses':int(sum(pn<0))})
        subset=[c for c in candidates if c['symbol']==symbol];ns=[sum(qid[r['id']]==q for r in sr) for q in range(4)]
        # Additional retrospective refinement targets the new objectives, not only the old full-Net optimum.
        centers=[max(subset,key=lambda c:c['quarter_net'][3]),max(subset,key=lambda c:min(c['quarter_net'][q]/ns[q] for q in range(4) if ns[q])),max(subset,key=lambda c:min(c['quarter_net'][q]/ns[q] for q in [2,3] if ns[q]))]
        seen={(round(c['k_tp'],8),round(c['k_sl'],8)) for c in subset}
        for center in centers:
            for x in [.6,.7,.8,.9,1,1.1,1.2,1.3,1.4]:
                for y in [.6,.7,.8,.9,1,1.1,1.2,1.3,1.4]:
                    cfg=(round(center['k_tp']*x,8),round(center['k_sl']*y,8))
                    if cfg in seen:continue
                    seen.add(cfg);record=fit.evaluate(cfg,'quarter_objective_refinement')
                    if not record['eligible_KD']:continue
                    v=fit.result(cfg,150,'dynamic');pn=np.array([v[r['id']]['lower'] for r in sr]);qn=[float(sum(pn[i] for i,r in enumerate(sr) if qid[r['id']]==q)) for q in range(4)]
                    candidates.append({'symbol':symbol,'k_tp':float(cfg[0]),'k_sl':float(cfg[1]),'ratio':float(cfg[0]/cfg[1]),'Net':float(pn.sum()),'quarter_net':qn,'wins':int(sum(pn>0)),'losses':int(sum(pn<0))})
        subset=[c for c in candidates if c['symbol']==symbol]
        front.append({'symbol':symbol,'N':len(sr),'quarter_counts':ns,'all_observed_quarters_positive_cells':sum(all(c['quarter_net'][q]>0 for q in range(4) if ns[q]) for c in subset),
                      'max_Q4':max(c['quarter_net'][3] for c in subset) if ns[3] else None,'baseline_Q4':sum(baseline[r['id']]['lower'] for r in sr if qid[r['id']]==3) if ns[3] else None})
        print(symbol,'eligible cells',len(subset),'max Q4',front[-1]['max_Q4'],flush=True)
    save('candidate_quarter_cube.json.gz',candidates);save('pair_feasibility.json',front)
    csvout('refinement_records.csv',[record for fit in fits.values() for record in fit.scans])
    models={'baseline':{'selected':[{'symbol':s,'k_tp':float(cfg0[s]['k_tp']),'k_sl':float(cfg0[s]['k_sl'])} for s in symbols]}}
    for kind in ['all_positive','balanced','late4','late2_balanced']:
        models[kind]=solve(candidates,symbols,counts,kind);print('SOLVED',kind,models[kind]['status'],flush=True)
    tables=[];quarter=[];decomp=[];outputs={};neighbors=[];races=[];trades=[]
    for name,model in models.items():
        if not model['selected']:continue
        values={}
        for p in model['selected']:
            sr=[r for r in rr if r['symbol']==p['symbol']];v=fits[p['symbol']].result((p['k_tp'],p['k_sl']),150,'dynamic');values.update(v)
            m=summary(sr,v)
            tables.append({'model':name,'symbol':p['symbol'],'k_tp':p['k_tp'],'k_sl':p['k_sl'],'coefficient_TP_SL':p['k_tp']/p['k_sl'],**m,
                           **{'Q'+str(q+1):summary([r for r in sr if qid[r['id']]==q],v)['Net'] for q in range(4)}})
            if name!='baseline':
                for x,y in [(x,y) for x in [.9,1,1.1] for y in [.9,1,1.1] if (x,y)!=(1,1)]:
                    nc=(round(p['k_tp']*x,8),round(p['k_sl']*y,8));fit=fits[p['symbol']];record=fit.evaluate(nc,'sensitivity')
                    vv=fit.result(nc,150,'dynamic');known=all(not z['unknown'] for z in vv.values())
                    neighbors.append({'model':name,'symbol':p['symbol'],'k_tp':nc[0],'k_sl':nc[1],'full_constraints':bool(record['eligible_KD']),
                                      **{'Q'+str(q+1):summary([r for r in sr if qid[r['id']]==q],vv)['Net'] if known else None for q in range(4)}})
        model['total']=summary(rr,values);model['quarters']=[]
        for q in range(4):
            sub=[r for r in rr if qid[r['id']]==q];m=summary(sub,values);model['quarters'].append(m);quarter.append({'model':name,'quarter':q+1,**m})
        outputs[name]=values
        for r in rr:
            z=values[r['id']];e=min(z['outcomes'],key=lambda x:x['net']);trades.append({'model':name,'id':r['id'],'symbol':r['symbol'],'side':r['side'],'opened_at':r['opened_at'],'quarter':qid[r['id']]+1,'Net':z['lower'],'TP':z['tp_price'],'SL':z['sl_price'],'exit_us':z['latest_us'],'reason':e['reason']})
    # Baseline diagnostics: all 533 signals remain in coverage, ADA/DOT have no eligible B configuration.
    for symbol in symbols:
        for q in range(4):
            sub=[r for r in rr if r['symbol']==symbol and qid[r['id']]==q];decomp.append({'symbol':symbol,'quarter':q+1,**summary(sub,baseline)})
    # Fixed ATR excursion race: descriptive, common 30-minute window and known-path bounds.
    for r in rr:
        for k in [.5,1,2]:
            sign=1 if r['side']=='long' else -1;cut=a.open_us(r)+30*60000000
            f=paths[r['id']].first(r['fill']+sign*k*r['atr_price'],True);b=paths[r['id']].first(r['fill']-sign*k*r['atr_price'],False)
            def at(e):return e['definite']['hi'] if e['definite'] else float('inf')
            fa,ba=at(f),at(b);fp=f['possible']['lo'] if f['possible'] else float('inf');bp=b['possible']['lo'] if b['possible'] else float('inf')
            races.append({'id':r['id'],'symbol':r['symbol'],'quarter':qid[r['id']]+1,'k':k,'full30_coverage':paths[r['id']].end>=cut,'favorable_by30':fa<=cut,'adverse_by30':ba<=cut,'favorable_first_by30':fa<bp and fa<=cut,'adverse_first_by30':ba<fp and ba<=cut,'equal_or_neither':not ((fa<bp and fa<=cut)or(ba<fp and ba<=cut))})
    # Rate/payoff decomposition Q4 versus pooled Q1-Q3; exact midpoint identity.
    early=summary([r for r in rr if qid[r['id']]<3],baseline);late=summary([r for r in rr if qid[r['id']]==3],baseline)
    p0,p1=early['WR'],late['WR'];w0,w1=early['avg_win'],late['avg_win'];l0,l1=early['avg_loss'],late['avg_loss'];pm=(p0+p1)/2
    attribution={'early':early,'late':late,'delta_mean':late['mean']-early['mean'],'win_rate_effect':(p1-p0)*((w0+w1+l0+l1)/2),'win_size_effect':pm*(w1-w0),'loss_size_effect':-(1-pm)*(l1-l0)}
    # Daily aggregates preserve clusters; intervals are historical descriptive uncertainty, not forecasts.
    df=pd.DataFrame([t for t in trades if t['model']=='baseline']);df['day']=df.opened_at.str[:10];day=df[df.quarter==4].groupby('day').Net.sum().to_numpy();rng=np.random.default_rng(20261214)
    bs=rng.choice(day,size=(5000,len(day)),replace=True).sum(axis=1)
    attribution['Q4_day_cluster_bootstrap']={'observed_days':len(day),'p05':float(np.quantile(bs,.05)),'p95':float(np.quantile(bs,.95)),'share_positive':float(np.mean(bs>0)),'note':'Descriptive resampling of observed Entry days, not confidence in future profit.'}
    save('models.json',models);save('baseline_attribution.json',attribution);save('selected_outcomes.json.gz',outputs)
    csvout('pair_parameters_and_periods.csv',tables);csvout('quarter_comparison.csv',quarter);csvout('baseline_pair_quarters.csv',decomp);csvout('neighbors.csv',neighbors);csvout('fixed_ATR_races.csv',races);csvout('trade_results.csv',trades)
    for n,h in protocol['production_files_before'].items():assert a.sha(ROOT/n)==h,n
    save('protocol.json',{'research_only':True,'production_unchanged':protocol['production_files_before'],'source_inputs_sha256':a.sha(PRIOR/'inputs.json'),'source_pool_sha256':a.sha(PRIOR/'search_records.csv'),'candidate_count':len(candidates),'original_533':533,'matched_n':len(rr),'excluded_NO_CONFIG':{'ADAUSDT':10,'DOTUSDT':15},'quarter_original_counts':[133,133,133,134],'quarter_matched_counts':counts,'objectives':{'all_positive':'Max total Net with portfolio Q1..Q4 each >=0.01USDT','balanced':'Max minimum portfolio mean Net per Entry over Q1..Q4; then max total','late4':'Max Q4 Net','late2_balanced':'Max min portfolio mean Net per Entry in Q3,Q4; then max total'},'hard_constraints':'Same as prior: full per-pair KD>1, WR>.5, Net>0, TP positive after fee, TP<=150bps after tick, planned SL net loss<=30, all outcomes resolved. Applies to eligible13, NOT every pair in every quarter.','search_scope':'Exact discrete optimization over previous eligible pool plus independent TP/SL multipliers 0.6..1.4 step0.1 around three per-pair centers: maxQ4, maximinQ1..4 and maximinQ3..4. Additional explored cells saved. Not continuous global optimum. All objectives fitted retrospectively; NOT out-of-sample.','costs':'Maker3.6+3.6bps,750notional,30margin,25x; no TIME30/45; fixed historical Entries, not regenerated signals.'})
    print(json.dumps({k:{'Net':v.get('total',{}).get('Net'),'quarters':[q['Net'] for q in v.get('quarters',[])]} for k,v in models.items()}),flush=True)
if __name__=='__main__':main()
