"""Selected-cohort associations and fixed-observed-entry risk diagnostics."""
from collections import Counter
from scipy.stats import spearmanr
from core import *


def main():
    snap=snapshot();data=read('trades_enriched.json')['closed'];levels={r['id']:r for r in read('level_audit.json')['rows']};cut=ms(read('tp_sl_optimization.json')['split_at_utc']);rows=[{**r,'period':'earlier_calendar70' if r['entry_ms']<cut else 'later_calendar30','formal_BROKEN':levels[r['id']].get('hypothetical_status_at_entry')=='BROKEN','persistent_prior3':levels[r['id']].get('prior3_all_beyond20bps',False)} for r in data]
    cross=[]
    for regime in ['consolidation','strong_down','strong_up','transition']:
        for side in ['long','short']:
            g=[r for r in rows if r['regime']==regime and r['side']==side];cross.append({'regime':regime,'side':side,**metrics(g),'ci':block_ci(g)})
    periods=[]
    for period in ['earlier_calendar70','later_calendar30']:
        for group,fn in [('all',lambda r:True),('formal_BROKEN',lambda r:r['formal_BROKEN']),('persistent_prior3',lambda r:r['persistent_prior3']),('not_persistent_prior3',lambda r:r['snapshot_complete'] and not r['persistent_prior3']),('pending_under5',lambda r:r['pending_wait_minutes']<5),('pending_5_10',lambda r:5<=r['pending_wait_minutes']<10),('pending_10_15',lambda r:10<=r['pending_wait_minutes']<=15)]:
            g=[r for r in rows if r['period']==period and fn(r)];periods.append({'period':period,'group':group,**metrics(g),'ci':block_ci(g)})
    by_pair_regime=[{'symbol':s,'regime':regime,**metrics([r for r in rows if r['symbol']==s and r['regime']==regime])} for s in PAIRS for regime in ['consolidation','strong_down','strong_up','transition']]
    links=[]
    for field in ['wall_ratio','wall_notional_usdt','wall_level_bps','wall_level_ATR','wall_age_at_scenario_seconds','pending_wait_minutes','p1_to_entry_minutes','point1_wall_bps','point2_from1_bps','ATR14','ADX14','ER48','return48_bps','mfe_bps_db','mae_bps_db']:
        rr=[r for r in rows if r.get(field) is not None];x=np.array([r[field] for r in rr]);y=np.array([r['net_bps'] for r in rr]);xd=x.copy();yd=y.copy()
        for symbol in PAIRS:
            ii=np.array([r['symbol']==symbol for r in rr]);
            if ii.any():xd[ii]-=x[ii].mean();yd[ii]-=y[ii].mean()
        links.append({'feature':field,'n':len(rr),'spearman_with_net_bps':spearmanr(x,y).statistic if len(rr)>2 else None,'within_pair_demeaned_spearman':spearmanr(xd,yd).statistic if len(rr)>2 else None,'warning':'Exploratory selected-trade association; not a causal parameter effect'})
    # Within-pair trend-vs-consolidation descriptive contrast, not pooled mixing.
    matched=[]
    for symbol in PAIRS:
        calm=[r for r in rows if r['symbol']==symbol and r['regime']=='consolidation'];strong=[r for r in rows if r['symbol']==symbol and r['regime'] in ['strong_up','strong_down']]
        matched.append({'symbol':symbol,'consolidation_n':len(calm),'strong_n':len(strong),'consolidation_mean':np.mean([r['net_bps'] for r in calm]) if calm else None,'strong_mean':np.mean([r['net_bps'] for r in strong]) if strong else None})
    schedules=[]
    for limit in [1,3,5,10,15]:
        accepted=[];active=[];blocked=[]
        for r in sorted(rows,key=lambda r:(r['entry_ms'],r['id'])):
            active=[a for a in active if a['close_ms']>r['entry_ms']]
            if len(active)>=limit or any(a['symbol']==r['symbol'] for a in active):blocked.append(r);continue
            accepted.append(r);active.append(r)
        schedules.append({'max_OPEN':limit,'retained':metrics(sorted(accepted,key=lambda r:r['close_ms'])),'blocked':metrics(blocked),'warning':'Subset replay of original entry/exit schedule only; global-block rearming and unseen signals not reconstructed'})
    baseline=ROOT/'research/reset_2026-11-26/settings_baseline_20261125T213835651507Z.json';old=json.loads(baseline.read_text());oldpairs=decode(old['trading_pairs']);oldpairs={r['symbol']:r for r in oldpairs};newpairs={r['symbol']:r for r in snap['trading_pairs']};diff=[]
    for symbol in PAIRS:
        for key,value in oldpairs[symbol].items():
            if key=='updated_at':continue
            current=newpairs[symbol].get(key)
            try:equal=abs(float(value)-float(current))<1e-10 if value is not None and current is not None else value==current
            except (TypeError,ValueError):equal=value==current
            if not equal:diff.append({'symbol':symbol,'field':key,'at_reset':value,'current':current})
    priors=list((ROOT/'research/strict_levels_2026-11-30').glob('database_snapshot*.json'));prior=json.loads(priors[0].read_text());raw={r['id']:r for r in snap['virtual_trades']};closedchanges=[];matchedclosed=0
    for r in prior['virtual_trades']:
        if r['status']!='closed':continue
        if r['id'] not in raw:closedchanges.append({'id':r['id'],'field':'absent_current'});continue
        matchedclosed+=1
        for k in ['entry_fill_price','exit_price','profit_usdt','entry_fee_usdt','exit_fee_usdt','opened_at','closed_at','take_profit','stop_loss']:
            if r[k]!=raw[r['id']][k]:closedchanges.append({'id':r['id'],'field':k})
    ledger=read('cash_ledger.json')['events'];values=np.array([1000]+[r['cash_after'] for r in ledger]);peak=np.maximum.accumulate(values);didx=int(np.argmax(peak-values));pidx=int(np.argmax(values[:didx+1]));dd={'peak_value':float(values[pidx]),'peak_event':ledger[pidx-1] if pidx else None,'trough_value':float(values[didx]),'trough_event':ledger[didx-1] if didx else None,'max_dd':float((peak-values)[didx])}
    milestones=[]
    for n in range(1,9):
        end=ms(RESET)+n*86400000
        if end>ms(snap['identity']['snapshot_at']):break
        g=[r for r in data if r['close_ms']<end];cash=1000+sum(e['delta'] for e in ledger if e['ms']<end)
        milestones.append({'elapsed_days':n,'utc':iso(end),'closed':metrics(g),'cash_exact':cash})
    rolling=[]
    for i in range(25,len(rows)+1):
        g=rows[max(0,i-50):i];rolling.append({'last_id':g[-1]['id'],'end_utc':g[-1]['closed_at'],'n':len(g),**metrics(g)})
    # Quantify how much of the retained sample can be explained by cold legacy metadata.
    robustness=[{'group':label,**metrics([r for r in rows if fn(r)])} for label,fn in [('exclude_1000PEPE',lambda r:r['symbol']!='1000PEPEUSDT'),('legacy_no_level_snapshot',lambda r:not r['snapshot_complete']),('saved_level_snapshot',lambda r:r['snapshot_complete'])]]
    save('hypotheses.json',{'split_at':iso(cut),'regime_by_side':cross,'period_groups':periods,'by_pair_regime':by_pair_regime,'within_pair_regime_comparison':matched,'feature_links':links,'observed_schedule_maxopen_controls':schedules,'configuration_differences_from_reset':diff,'prior_closed_rows_compared':matchedclosed,'prior_closed_value_changes':closedchanges,'cash_drawdown_episode':dd,'elapsed_day_milestones':milestones,'rolling_last50':rolling,'robustness':robustness})
    print('settings differences',diff,'priorclosed changes',closedchanges,'DD',dd,flush=True)


if __name__=='__main__':main()
