"""Actual accounting, causal covariates, lifecycle diagnostics and fee scenarios."""
from collections import Counter,defaultdict
from datetime import timedelta
import math
from core import *


def enrich(r,frames):
    meta=decode(r.get('strategy_metadata')) or {};sc=meta.get('scenario') or {};f=frames[r['symbol']]
    anchor=ms(sc.get('created_at') or r['created_at']);j=before(f,anchor);fill=float(r.get('entry_fill_price') or r['entry_price']);N=float(r['position_notional_usdt'] or r['stake_usdt']);side=1 if r['side']=='long' else -1
    entry=ms(r['opened_at']) if r['opened_at'] else None;end=ms(r['closed_at']) if r['closed_at'] else None;exit=float(r['exit_price']) if r['exit_price'] else None
    row={'id':r['id'],'signal_id':r['signal_id'],'symbol':r['symbol'],'side':r['side'],'status':r['status'],'created_at':r['created_at'],'opened_at':r['opened_at'],'closed_at':r['closed_at'],'entry_ms':entry,'close_ms':end,'pending_ms':ms(r['created_at']),'scenario_ms':ms(sc.get('created_at')),'anchor_ms':anchor,'anchor_source':'scenario.created_at' if sc else 'PENDING.created_at fallback; scenario unknown','feature_last_closed_ms':int(f.end_ms.iloc[j]),'strategy_version':meta.get('strategy_version'),'snapshot_complete':all(r.get(k) is not None for k in ['historical_level_price','historical_level_type','historical_level_status','wall_level_distance_bps']),'net_usdt':float(r['profit_usdt']) if r['profit_usdt'] is not None else None,'fees_usdt':float(r['entry_fee_usdt'] or 0)+float(r['exit_fee_usdt'] or 0),'entry_fee_usdt':float(r['entry_fee_usdt'] or 0),'exit_fee_usdt':float(r['exit_fee_usdt'] or 0),'notional_usdt':N,'stake_usdt':float(r['stake_usdt']),'leverage':float(r['leverage'] or 1),'entry_fill':fill,'entry_plan':float(r['entry_price']),'exit_fill':exit,'tp_price':float(r['take_profit']),'sl_price':float(r['stop_loss']),'tp_bps':float(r['take_profit_bps']),'sl_bps':float(r['stop_loss_bps']),'tick_size':float(r['tick_size'] or 0),'close_reason':r['close_reason'],'fee_rate':float(r['applied_fee_rate'] or r['fee_rate'] or 0),'commission_model':r['commission_model'],'wall_price':float(r['wall_price']),'wall_notional_usdt':float(r['wall_size']),'wall_ratio':float(r['wall_ratio']),'wall_level_bps':float(r['wall_level_distance_bps']) if r['wall_level_distance_bps'] is not None else None,'level_price':float(r['historical_level_price']) if r['historical_level_price'] else None,'level_type':r['historical_level_type'],'level_status':r['historical_level_status'],'level_detected_at':r['historical_level_detected_at'],'point1':sc.get('point_1'),'point2':sc.get('point_2'),'point1_ms':ms(sc.get('point_1_reached_at')),'point2_ms':ms(sc.get('point_2_reached_at')),'mfe_bps_db':meta.get('mfe_bps'),'mae_bps_db':meta.get('mae_bps'),'ATR14':float(f.ATR14.iloc[j]),'ATR42':float(f.ATR42.iloc[j]),'ADX14':float(f.ADX14.iloc[j]),'ER48':float(f.ER48.iloc[j]),'return48_bps':float(f.return48_bps.iloc[j]),'return12_bps':float(f.return12_bps.iloc[j]),'regime':str(f.regime.iloc[j]),'regime_anchor_causal':int(f.end_ms.iloc[j])<=anchor}
    row['wall_level_ATR']=row['wall_level_bps']/row['ATR14'] if row['wall_level_bps'] is not None else None
    row['point1_wall_bps']=abs(float(sc['point_1'])-row['wall_price'])/row['wall_price']*10000 if sc else None
    row['point2_from1_bps']=abs(float(sc['point_2'])-float(sc['point_1']))/float(sc['point_1'])*10000 if sc else None
    row['wall_age_at_scenario_seconds']=None
    wallid=str(r.get('wall_id') or '')
    try:row['wall_age_at_scenario_seconds']=(anchor-ms(wallid.split(':',3)[-1]))/1000 if sc else None
    except (ValueError,TypeError):pass
    for label,a,b in [('pending_wait_minutes',row['pending_ms'],entry),('p1_to_p2_minutes',row['point1_ms'],row['point2_ms']),('p2_to_pending_seconds',row['point2_ms'],row['pending_ms']),('p1_to_entry_minutes',row['point1_ms'],entry),('scenario_to_entry_minutes',row['scenario_ms'],entry)]:row[label]=(b-a)/(1000 if label.endswith('seconds') else 60000) if a is not None and b is not None else None
    if exit is not None:
        row['gross_usdt']=float(r['gross_pnl_usdt']) if r['gross_pnl_usdt'] is not None else N*side*(exit-fill)/fill
        row['gross_formula_difference']=row['gross_usdt']-N*side*(exit-fill)/fill;row['net_accounting_difference']=row['net_usdt']-(row['gross_usdt']-row['fees_usdt']);row['net_bps']=row['net_usdt']/N*10000;row['gross_bps']=row['gross_usdt']/N*10000
        row['duration_minutes']=(end-entry)/60000;row['close_day_utc']=dt(r['closed_at']).strftime('%Y-%m-%d');row['close_day_moscow']=(dt(r['closed_at'])+timedelta(hours=3)).strftime('%Y-%m-%d');row['experiment_day']=int((end-ms(RESET))//86400000)+1;row['close_hour_utc']=dt(r['closed_at']).hour
        row['entry_overshoot_bps']=side*(fill-row['entry_plan'])/row['entry_plan']*10000
        target=row['tp_price'] if r['close_reason']=='TAKE_PROFIT' else row['sl_price']
        row['exit_boundary_deviation_bps']=side*(exit-target)/fill*10000 if r['close_reason'] in ['TAKE_PROFIT','STOP_LOSS'] else None
        row['exit_rule_consistent']=(side*(exit-row['tp_price'])>=-1e-10) if r['close_reason']=='TAKE_PROFIT' else ((side*(exit-row['sl_price'])<=1e-10) if r['close_reason']=='STOP_LOSS' else None)
        row['entry_fill_direction_consistent']=side*(fill-row['entry_plan'])>=-1e-10
        row['entry_outside_level']=side*(fill-row['level_price'])<0 if row['level_price'] else None
        # Market OHLC extrema; these are not exactly the ticker samples seen by bot.
        bars=np.array(candles(r['symbol'],1));times=bars[:,0];inside=(times>=entry)&(times+60000<=end);cover=(times+60000>entry)&(times<end)
        def extrema(mask):
            a=bars[mask]
            if not len(a):return None,None
            fav=max(0,(a[:,2].max()-fill)/fill*10000) if side==1 else max(0,(fill-a[:,3].min())/fill*10000)
            adv=max(0,(fill-a[:,3].min())/fill*10000) if side==1 else max(0,(a[:,2].max()-fill)/fill*10000)
            return float(fav),float(adv)
        row['market_fullminute_mfe_bps'],row['market_fullminute_mae_abs_bps']=extrema(inside);row['market_covering_mfe_bps'],row['market_covering_mae_abs_bps']=extrema(cover)
        if row['level_price']:
            pre=(times>=anchor)&(times+60000<=entry);precover=(times+60000>anchor)&(times<entry);L=row['level_price']
            def depth(mask):
                z=bars[mask]
                return float(max(0,(L-z[:,3].min())/L*10000 if side==1 else (z[:,2].max()-L)/L*10000)) if len(z) else None
            row['preentry_penetration_fullminute_bps']=depth(pre);row['preentry_penetration_covering_bps']=depth(precover)
    return row


def union_archives(current):
    files=list((ROOT/'research/level_audit_2026-11-29').glob('database_snapshot*.json'))+list(PRIOR.glob('database_snapshot*.json'))+list((ROOT/'research/strict_levels_2026-11-30').glob('database_snapshot*.json'));versions=[];latest={}
    for file in files:
        d=json.loads(file.read_text());versions.append((ms(d['identity']['snapshot_at']),file,d))
    versions.append((ms(current['identity']['snapshot_at']),None,current))
    for _,file,d in sorted(versions,key=lambda z:z[0]):
        for r in d['virtual_trades']:
            if ms(r['created_at'])>=ms(RESET):latest[r['id']]={**r,'last_observed_snapshot':d['identity']['snapshot_at'],'currently_in_db':False}
    ids={r['id'] for r in current['virtual_trades']}
    for ident,r in latest.items():r['currently_in_db']=ident in ids
    save('archival_status_union.json',{'rows':list(latest.values()),'sources':[str(f) if f else 'current' for _,f,_ in sorted(versions,key=lambda z:z[0])],'warning':'Last observed states, not complete history; old cancelled rows were subject to bot cleanup'})
    return latest


def main():
    snap=snapshot();frames={s:frame(s) for s in PAIRS};raw=[r for r in snap['virtual_trades'] if ms(r['created_at'])>=ms(RESET)];rows=[enrich(r,frames) for r in raw];closed=sorted([r for r in rows if r['status']=='closed'],key=lambda r:(r['close_ms'],r['id']));opens=[r for r in rows if r['status']=='open'];runtime=snap['runtime_state'][0];initial=float(runtime['initial_balance_usdt']);end=ms(snap['identity']['snapshot_at']);cash=float(runtime['balance_usdt']);prices={r['symbol']:r for r in snap['market_prices']}
    events=[]
    for r in rows:
        if r['entry_ms']:
            events.append({'ms':r['entry_ms'],'time_utc':r['opened_at'],'id':r['id'],'kind':'ENTRY_FEE','delta':-r['entry_fee_usdt']})
        if r['status']=='closed':events.append({'ms':r['close_ms'],'time_utc':r['closed_at'],'id':r['id'],'kind':'CLOSE_GROSS_MINUS_EXIT_FEE','delta':r['gross_usdt']-r['exit_fee_usdt']})
    events.sort(key=lambda r:(dt(r['time_utc']),r['id'],r['kind']));balance=initial
    for e in events:balance+=e['delta'];e['cash_after']=balance
    save('cash_ledger.json',{'initial':initial,'reset_state_at':RESET,'events':events,'cash_reconstructed':balance,'cash_db':cash,'difference':cash-balance})
    # Minute-mark equity uses genuine cash events and public minute-close proxies.
    times=np.arange(ms(RESET)//60000*60000,end//60000*60000+1,60000,dtype=np.int64);deltas=np.array([e['delta'] for e in events]);et=np.array([e['ms'] for e in events],dtype=np.int64);cashgrid=initial+np.r_[0,np.cumsum(deltas)][np.searchsorted(et,times,side='right')];grossmark=np.zeros(len(times));exitfees=np.zeros(len(times));concurrency=np.zeros(len(times),dtype=int);margin=np.zeros(len(times))
    for r in rows:
        if not r['entry_ms']:continue
        active=(times>=r['entry_ms'])&(times<(r['close_ms'] if r['status']=='closed' else end+1));bars=np.array(candles(r['symbol'],1));idx=np.searchsorted(bars[:,0]+60000,times[active],side='right')-1;mark=bars[np.maximum(idx,0),4];direction=1 if r['side']=='long' else -1;grossmark[active]+=r['notional_usdt']*(mark/r['entry_fill']-1)*direction;exitfees[active]+=r['notional_usdt']*mark/r['entry_fill']*r['fee_rate'];concurrency[active]+=1;margin[active]+=r['stake_usdt']
    equity=cashgrid+grossmark-exitfees
    save('equity_minute_proxy.json.gz',{'columns':['ms','cash','gross_mark','estimated_exit_fees','equity_after_estimated_exit','open_positions','reserved_margin'],'rows':np.column_stack([times,cashgrid,grossmark,exitfees,equity,concurrency,margin]),'warning':'Cash event ledger exact to DB rounding; intraminute equity and ticker path unknown; market marks are 1m Bybit last-trade closes, not exchange mark-price equity'})
    for r in rows:
        if r['entry_ms']:
            r['simultaneous_OPEN_at_entry']=sum(o['entry_ms'] is not None and o['entry_ms']<=r['entry_ms'] and (o['close_ms'] is None or o['close_ms']>r['entry_ms']) for o in rows)
    open_stats=[]
    for r in opens:
        quote=prices.get(r['symbol']);mark=float(quote['last_price']) if quote else None;gross=r['notional_usdt']*(mark/r['entry_fill']-1)*(1 if r['side']=='long' else -1) if mark else None;exitfee=r['notional_usdt']*mark/r['entry_fill']*r['fee_rate'] if mark else None
        open_stats.append({'id':r['id'],'symbol':r['symbol'],'mark_db':mark,'observed_at':quote['observed_at'] if quote else None,'quote_age_seconds':(end-ms(quote['observed_at']))/1000 if quote else None,'gross_unrealized':gross,'net_unrealized_bot_convention':gross-r['entry_fee_usdt']-exitfee if gross is not None else None,'outstanding_entry_fee':r['entry_fee_usdt'],'estimated_exit_fee':exitfee})
    groups={}
    for field in ['symbol','side','close_day_utc','close_day_moscow','experiment_day','close_hour_utc','regime','snapshot_complete','simultaneous_OPEN_at_entry']:
        vals=PAIRS if field=='symbol' else sorted({r[field] for r in closed},key=str)
        groups[field]=[{field:value,**metrics([r for r in closed if r[field]==value])} for value in vals]
    dayrows=groups['close_day_utc']
    for d in dayrows:
        day=ms(d['close_day_utc']+'T00:00:00+00:00');mask=(times>=day)&(times<day+86400000);ii=np.flatnonzero(mask)
        d['cash_end_proxy_boundary']=float(cashgrid[ii[-1]]) if len(ii) else None;d['equity_end_minute_proxy']=float(equity[ii[-1]]) if len(ii) else None
        d['cash_end_exact']=initial+sum(e['delta'] for e in events if e['ms']<min(day+86400000,end+1))
    longest_win=longest_loss=0;w=l=0
    for r in closed:
        w=w+1 if r['net_usdt']>0 else 0;l=l+1 if r['net_usdt']<0 else 0;longest_win=max(longest_win,w);longest_loss=max(longest_loss,l)
    peak=max(events,key=lambda e:e['cash_after']);low=min(events,key=lambda e:e['cash_after']);actual=metrics(closed)
    facts={'snapshot':snap['identity'],'reset_state_timestamp':RESET,'first_pending_created_at':min(r['created_at'] for r in rows),'first_opened_at':min(r['opened_at'] for r in rows if r['opened_at']),'last_close_at':max(r['closed_at'] for r in closed),'elapsed_days_since_reset':(end-ms(RESET))/86400000,'status_counts':dict(Counter(r['status'] for r in rows)),'initial_balance':initial,'cash_balance':cash,'net_realized':actual['net_usdt'],'first168h':metrics([r for r in closed if r['close_ms']<ms(RESET)+7*86400000]),'rolling_last168h':metrics([r for r in closed if r['close_ms']>=end-7*86400000]),'cash_reconstruction_difference':cash-balance,'open_positions':open_stats,'equity_db_marks':cash+sum(r['gross_unrealized']-r['estimated_exit_fee'] for r in open_stats) if all(r['gross_unrealized'] is not None for r in open_stats) else None,'cash_peak':peak,'cash_min':low,'cash_max_drawdown':float(np.max(np.maximum.accumulate(np.r_[initial,[e['cash_after'] for e in events]])-np.r_[initial,[e['cash_after'] for e in events]])),'equity_minute_proxy_max_drawdown':float(np.max(np.maximum.accumulate(equity)-equity)),'max_simultaneous_open_minute':int(concurrency.max()),'max_nominal_exposure_usdt_minute':float(np.max(margin*25)),'longest_win_streak':longest_win,'longest_loss_streak':longest_loss,'all':actual,'expectancy_CI_day_blocks':block_ci(closed,block=1),'expectancy_CI_2day_blocks':block_ci(closed,block=2),'legacy_snapshot_missing':sum(not r['snapshot_complete'] for r in closed),'exit_rule_inconsistent_ids':[r['id'] for r in closed if r['exit_rule_consistent'] is False],'entry_fill_direction_inconsistent_ids':[r['id'] for r in closed if not r['entry_fill_direction_consistent']],'net_formula_max_abs_error':max(abs(r['net_accounting_difference']) for r in closed),'gross_formula_max_abs_error':max(abs(r['gross_formula_difference']) for r in closed)}
    save('trades_enriched.json',{'closed':closed,'all_current':rows});save('statistics.json',{'facts':facts,'groups':groups,'pair_CI':[{'symbol':s,'ci':block_ci([r for r in closed if r['symbol']==s])} for s in PAIRS]})
    union=union_archives(snap);cancelled=[r for r in union.values() if r['status']=='cancelled'];save('pending_history_coverage.json',{'current_cancelled':sum(r['status']=='cancelled' for r in rows),'archival_last_observed_cancelled':len(cancelled),'cancel_reasons':dict(Counter(r['close_reason'] for r in cancelled)),'old_archival_rows_absent_current_db':sum(not r['currently_in_db'] for r in union.values()),'warning':'Cancelled history is incomplete because production bot retention cleanup is automatic; no complete success-rate or timeout-policy backtest possible'})
    # Explicitly selected-population diagnostics; not alternate Scanner signals.
    diagnostics={}
    bins={'wall_level_bps':[0,3,5,8,13.000001],'wall_level_ATR':[0,.1,.25,.5,1,100],'pending_wait_minutes':[0,5,10,15,20,30,1e9],'p1_to_entry_minutes':[0,5,10,15,20,30,1e9],'wall_ratio':[0,2,3,5,10,100,1e9],'wall_age_at_scenario_seconds':[0,40,60,120,300,900,1e9]}
    for field,edges in bins.items():
        diagnostics[field]=[{'lower':a,'upper':b,**metrics([r for r in closed if r.get(field) is not None and a<=r[field]<b])} for a,b in zip(edges,edges[1:])]
    diagnostics['pending_timeout_selected_entries_only']=[{'minutes':limit,'retained':metrics([r for r in closed if r['pending_wait_minutes']<=limit]),'excluded':metrics([r for r in closed if r['pending_wait_minutes']>limit]),'warning':'Entry subset counterfactual only; incomplete cancelled and signal history'} for limit in [10,15,20]]
    save('diagnostics.json',diagnostics)
    # Fee models retain actual Bybit prices, quantity and entry cohort.
    fee_models=[];stress=[]
    for name,rates in [('actual',None),('OKX_MM_scenario',(.0002,.0002)),('OKX_MT_scenario',(.0002,.0005)),('OKX_TT_scenario',(.0005,.0005))]:
        rr=[]
        for r in closed:
            fees=r['fees_usdt'] if rates is None else r['notional_usdt']*(rates[0]+rates[1]*r['exit_fill']/r['entry_fill']);net=r['gross_usdt']-fees
            rr.append({**r,'fees_usdt':fees,'net_usdt':net,'net_bps':net/r['notional_usdt']*10000})
        fee_models.append({'model':name,'rates':rates,'all':metrics(rr),'pairs':[{'symbol':s,**metrics([r for r in rr if r['symbol']==s])} for s in PAIRS],'rows':[{'id':r['id'],'net':r['net_usdt'],'fees':r['fees_usdt']} for r in rr]})
        for slip in [0,1,3,5]:
            ss=[];total_slip=0.
            for r in rr:
                cost=r['notional_usdt']*(1+r['exit_fill']/r['entry_fill'])*slip/10000;net=r['net_usdt']-cost;total_slip+=cost;ss.append({**r,'net_usdt':net,'net_bps':net/r['notional_usdt']*10000})
            stress.append({'model':name,'slippage_bps_each_side':slip,'total_slippage_cost_usdt':total_slip,**metrics(ss)})
    mm=next(r for r in fee_models if r['model']=='OKX_MM_scenario');mrows=[{**r,'net_usdt':v['net'],'fees_usdt':v['fees']} for r,v in zip(closed,mm['rows'])];nonfills=[]
    for fraction in [.1,.25]:
        worst=sorted(mrows,key=lambda r:r['net_usdt'],reverse=True)[int(np.ceil(len(mrows)*fraction)):]
        nonfills.append({'missing_fraction':fraction,'random_missing_expected_net':mm['all']['net_usdt']*(1-fraction),'adverse_missing_best_trades_net':sum(r['net_usdt'] for r in worst),'partial_50pct_expected_net':mm['all']['net_usdt']*.5,'warning':'Sensitivity assumptions, no empirical queue/fill model'})
    save('fee_scenarios.json',{'models':fee_models,'slippage':stress,'nonfills':nonfills,'not_personal_OKX_tariff':True,'warning':'Reprice observed Bybit fills; not an OKX strategy backtest; funding separate'})
    # Intraday returns of all 15 pairs, not only the selected trades.
    returns=pd.concat([frames[s].set_index('end_ms').ret_bps.rename(s) for s in PAIRS],axis=1);recent=returns[returns.index>=ms(RESET)];corr=recent.corr()
    save('correlation.json',{'pairs':PAIRS,'5m_returns':corr.to_numpy(),'mean_off_diagonal':float(corr.to_numpy()[~np.eye(15,dtype=bool)].mean())})
    save('configuration_snapshot.json',{'trading_pairs':snap['trading_pairs'],'runtime_state':snap['runtime_state'],'strategy_change_events_after_reset':[r for r in snap['strategy_change_events'] if ms(r['changed_at'])>=ms(RESET)],'trade_TP_SL_variants':{s:sorted({(r['tp_bps'],r['sl_bps']) for r in closed if r['symbol']==s}) for s in PAIRS},'fee_model_variants':dict(Counter(str((r['commission_model'],r['fee_rate'])) for r in closed)),'leverage_variants':dict(Counter(r['leverage'] for r in closed))})
    print(json.dumps(clean({'all':actual,'first168h':facts['first168h'],'peak':peak,'dd_cash':facts['cash_max_drawdown'],'ci':facts['expectancy_CI_2day_blocks'],'cancelled_archival_lower_bound':len(cancelled)})),flush=True)


if __name__=='__main__':main()
