"""Exact cash, partial-lifecycle evidence and pair-confounding checks."""
from collections import defaultdict,Counter
from scipy.stats import spearmanr
import gzip
from core import *
from analyze_quality import selected_metrics,FEATURES


def main():
    snap=snapshot();new=read('trades_enriched.json')['closed'];old=read('old_enriched.json');life=read('lifecycle.json');events=[]
    for r in new:
        events.extend([{'at':r['opened_at'],'kind':'ENTRY_FEE','delta':-r['entry_fee_usdt'],'id':r['id']},
                       {'at':r['closed_at'],'kind':'CLOSE_GROSS_MINUS_EXIT_FEE','delta':r['gross_usdt']-(r['fees_usdt']-r['entry_fee_usdt']),'id':r['id']}])
    events.sort(key=lambda x:dt(x['at']));cash=peak=1000.;dd=0.
    for e in events:cash+=e['delta'];peak=max(peak,cash);dd=max(dd,peak-cash);e['cash_after']=cash;e['drawdown']=peak-cash
    save('cash_ledger.json',{'events':events,'cash_reconstructed':cash,'cash_db':float(snap['runtime_state'][0]['balance_usdt']),'difference':cash-float(snap['runtime_state'][0]['balance_usdt']),'max_cash_dd':dd})
    seen=defaultdict(set);limits=defaultdict(set);available=[]
    for r in snap['virtual_trades']:
        m=decode(r.get('strategy_metadata')) or {};sc=m.get('scenario') or {};available.append({'symbol':r['symbol'],**sc})
    available+=life['state_scenarios']
    for p in (OUT/'journals').glob('*.gz'):
        for line in gzip.decompress(p.read_bytes()).decode().splitlines():
            try:sc=json.loads(line)
            except ValueError:continue
            if sc.get('at') and ms(sc['at'])<=ms(snap['identity']['snapshot_at']):available.append(sc)
    for sc in available:
        key=(sc.get('symbol'),sc.get('wall_id'))
        if sc.get('point_1_reached_at'):seen[key].add(sc['point_1_reached_at'])
        if sc.get('p1_to_entry_timeout_seconds') is not None:limits[sc.get('symbol')].add(sc['p1_to_entry_timeout_seconds'])
    overruns=[]
    for r in snap['virtual_trades']:
        if r['close_reason']=='P1_TO_ENTRY_TIMEOUT':
            sc=(decode(r.get('strategy_metadata')) or {}).get('scenario',{});overruns.append((dt(r['closed_at'])-dt(sc['p1_to_entry_deadline_at'])).total_seconds())
    life.update(point1_changed_in_retained_evidence=[list(k) for k,v in seen.items() if len(v)>1],limits_observed_by_pair={k:sorted(v) for k,v in limits.items()},
                timeout_after_deadline_seconds={'n':len(overruns),'min':min(overruns) if overruns else None,'max':max(overruns) if overruns else None,'median':float(np.median(overruns)) if overruns else None},
                duplicate_current_wall_ids=[k for k,v in Counter(r['wall_id'] for r in snap['virtual_trades']).items() if v>1])
    save('lifecycle.json',life)
    links=[]
    for field in ['wall_ratio','wall_notional_usdt','wall_level_bps','wall_level_ATR','wall_age_at_scenario_seconds','p1_to_entry_seconds_exact','p1_to_p2_minutes','decision_reclaim_ATR','countertrend_return30_ATR','decision_ADX14','decision_ER48','relative_volatility']:
        rr=[r for r in new if r.get(field) is not None];a=[];b=[]
        for r in rr:
            peers=[x for x in rr if x['symbol']==r['symbol']]
            a.append(r[field]-np.mean([x[field] for x in peers]));b.append(r['net_bps']-np.mean([x['net_bps'] for x in peers]))
        rho,p=spearmanr(a,b) if len(set(a))>1 else (None,None)
        links.append({'feature':field,'n':len(rr),'within_pair_demeaned_spearman':rho,'warning':'One day, correlated trades; no reliable cluster p-value or causal effect.'})
    save('within_pair_links.json',links)
    fast=[r for r in old if r['p1_to_entry_seconds_exact'] is not None and r['p1_to_entry_seconds_exact']<600];decomp=[]
    for symbol in PAIRS:
        a=[r for r in fast if r['symbol']==symbol];b=[r for r in new if r['symbol']==symbol]
        decomp.append({'symbol':symbol,'old_fast_n':len(a),'new_n':len(b),'actual_new_net':sum(r['net_usdt'] for r in b),'old_mean_applied_to_new_count':len(b)*np.mean([r['net_usdt'] for r in a]) if a else None})
    save('pair_standardisation.json',{'rows':decomp,'note':'Conditional old-mean benchmark; sparse cells/confounding and reused history preclude causal attribution.'})
    # Native pre-timer history: separate known slow and unknown timestamps.
    save('old_timer_selection.json',{'known_fast':selected_metrics(fast),
        'known_slow':selected_metrics([r for r in old if r['p1_to_entry_seconds_exact'] is not None and r['p1_to_entry_seconds_exact']>=600]),
        'unknown_P1':selected_metrics([r for r in old if r['p1_to_entry_seconds_exact'] is None]),
        'warning':'Descriptive removal from old observed entry cohort; not prevented actual future outcomes under a changed lifecycle.'})
    joint=[];detailed=[];regime_stage=[]
    for period,rows in [('old_fast',fast),('new',new)]:
        for lo,hi in [(0,180),(180,450),(450,600)]:
            for broken in [False,True]:
                z=[r for r in rows if r.get('formal_broken')==broken and lo<=r['p1_to_entry_seconds_exact']<hi]
                joint.append({'period':period,'age_lower':lo,'age_upper':hi,'formal_broken':broken,**selected_metrics(z)})
        for symbol in PAIRS:
            for regime in ['strong_up','strong_down','consolidation','transition']:
                for side in ['long','short']:
                    z=[r for r in rows if r['symbol']==symbol and r['decision_regime']==regime and r['side']==side]
                    if z:detailed.append({'period':period,'symbol':symbol,'regime':regime,'side':side,**selected_metrics(z)})
        for stage,field in [('scenario','regime'),('entry','decision_regime')]:
            for regime in ['strong_up','strong_down','consolidation','transition']:
                z=[r for r in rows if r[field]==regime];regime_stage.append({'period':period,'stage':stage,'regime':regime,**selected_metrics(z)})
    save('joint_phase_duration.json',joint);save('pair_regime_side.json',detailed);save('regimes_by_stage.json',regime_stage)
    print('cash',cash,'dd',dd,'P1changes',life['point1_changed_in_retained_evidence'],'observed limits',len(limits),flush=True)


if __name__=='__main__':main()
