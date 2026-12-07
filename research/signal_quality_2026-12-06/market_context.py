"""Causal market comparisons and retrospective common-loss episodes."""
from collections import defaultdict
from core import *
from analyze_quality import selected_metrics,export,START,OLDRESET


def describe(f):
    out={'n_bars':len(f)}
    for k in ['ATR14','ADX14','ER48','return1_bps','return3_bps','return6_bps','return12_bps']:
        z=f[k].to_numpy();out[k]={'median':float(np.nanmedian(z)) if len(z) else None,'q10_q90':np.nanquantile(z,[.1,.9]).tolist() if len(z) else None}
    out['sharp_move_3ATR_share']=float(np.mean(np.abs(f.return1_bps)>3*f.ATR14)) if len(f) else None
    out['regime_shares']={r:float(np.mean(f.regime==r)) if len(f) else None for r in ['strong_up','strong_down','consolidation','transition']}
    # Correction known at this bar's close, relative to the preceding25m move.
    impulse=f.return6_bps-f.return1_bps;mask=(np.sign(impulse)!=np.sign(f.return1_bps))&(np.abs(impulse)>f.ATR14)
    ratio=np.abs(f.return1_bps[mask]/impulse[mask]);out['correction_5m_after25m_impulse_n']=len(ratio)
    out['correction_fraction_median']=float(np.median(ratio)) if len(ratio) else None
    return out


def main():
    old=read('old_enriched.json');new=read('trades_enriched.json')['closed'];end=ms(snapshot()['identity']['snapshot_at']);start=ms(START);daily_start=(start%86400000);daily_end=end%86400000
    result=[];retold={};retnew={};entries={}
    for symbol in PAIRS:
        f=frame(symbol);o=f[(f.end_ms>=ms(OLDRESET))&(f.end_ms<ms(RESET))];n=f[(f.end_ms>=start)&(f.end_ms<=end)]
        matched=o[(o.end_ms%86400000>=daily_start)&(o.end_ms%86400000<=daily_end)]
        recent=f[(f.end_ms>=start-86400000)&(f.end_ms<=end-86400000)]
        for period,z,rr in [('old_all',o,old),('old_same_UTC_hours',matched,old),('old_previous_day_same_UTC_hours',recent,old),('new_active_period',n,new)]:
            signalbars={int(f.end_ms.iloc[before(f,r['entry_ms'])]) for r in rr if r['symbol']==symbol}
            at=z[z.end_ms.isin(signalbars)];away=z[~z.end_ms.isin({t+d for t in signalbars for d in [-300000,0,300000]})]
            result.append({'symbol':symbol,'period':period,'all_market':describe(z),'before_recorded_entries':describe(at),'without_nearby_recorded_entry':describe(away)})
        retold[symbol]=matched.set_index('end_ms').return1_bps;retnew[symbol]=n.set_index('end_ms').return1_bps
    correlations={}
    for name,d in [('old_same_UTC_hours',retold),('new_active_period',retnew)]:
        joined=pd.DataFrame(d).dropna();corr=joined.corr();a=corr.to_numpy();correlations[name]={'n_simultaneous_5m':len(joined),'matrix':corr.to_dict(),'mean_off_diagonal':float(a[~np.eye(len(a),dtype=bool)].mean())}
    overlap=[];clusters=[]
    for period,rows in [('old',old),('new',new)]:
        events=sorted([(dt(r['opened_at']),1,r) for r in rows]+[(dt(r['closed_at']),-1,r) for r in rows],key=lambda t:(t[0],t[1]));active={};peak=0;badpeak=0;points=[]
        for t,sign,r in events:
            if sign==1:active[r['id']]=r
            else:active.pop(r['id'],None)
            losers=[x['id'] for x in active.values() if x['net_usdt']<0];peak=max(peak,len(active));badpeak=max(badpeak,len(losers))
            points.append({'at_utc':t.isoformat(),'open':len(active),'eventual_losers_open':len(losers),'ids':list(active),'eventual_loss_ids':losers})
        overlap.append({'period':period,'max_observed_open':peak,'max_simultaneous_eventual_losers':badpeak,'points':points,'warning':'Eventual outcome is a retrospective label, never a pre-entry predictor.'})
        rr=sorted(rows,key=lambda r:r['entry_ms'])
        for i,r in enumerate(rr):
            bunch=[x for x in rr[i:] if x['entry_ms']<=r['entry_ms']+60000]
            if len({x['symbol'] for x in bunch})>=3:clusters.append({'period':period,'start_utc':iso(r['entry_ms']),'ids':[x['id'] for x in bunch],'pairs':len({x['symbol'] for x in bunch}),**selected_metrics(bunch)})
    summary={'market':result,'correlations':correlations,'overlap':overlap,'entry_clusters_60s':clusters,
             'note':'Non-entry bars mean no nearby recorded opened trade; rejected/unopened signals unknown. Same-UTC-hours control reduces time-of-day mix; indicators are not independent samples. No claim of market-wide historical level break frequency without rolling saved level catalog.'}
    save('market_context.json',summary)
    # Common-regime standardisation: descriptive, not a causal model.
    fast=[r for r in old if r['p1_to_entry_seconds_exact'] is not None and r['p1_to_entry_seconds_exact']<600]
    expected=[]
    for regime in ['strong_up','strong_down','consolidation','transition']:
        a=[r for r in fast if r['decision_regime']==regime];b=[r for r in new if r['decision_regime']==regime]
        expected.append({'regime':regime,'old_fast':selected_metrics(a),'new':selected_metrics(b),'new_n_times_old_mean_net':len(b)*np.mean([r['net_usdt'] for r in a]) if a else None})
    save('regime_standardisation.json',{'rows':expected,'note':'Pair, direction, time and regime remain confounded; sparse strata and reused history prevent causal attribution.'})
    print('market and overlap complete',flush=True)


if __name__=='__main__':main()
