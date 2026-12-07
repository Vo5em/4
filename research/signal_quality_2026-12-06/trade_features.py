"""Pure copied enrich helper from frozen Dec3 research; new additions separate."""
from core import *
from datetime import timedelta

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


