"""Causal unit conversion and observed-history accounting; no alternative strategy backtest."""
from pathlib import Path
from datetime import datetime,timezone,timedelta
from collections import defaultdict,Counter
import json,gzip,hashlib,csv,sys
import numpy as np
import pandas as pd
from geometry import GEOMETRY,ACTIVE,values,factor
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
PAIRS='1000PEPEUSDT ADAUSDT APTUSDT ARBUSDT AVAXUSDT BTCUSDT DOGEUSDT DOTUSDT LINKUSDT LTCUSDT NEARUSDT OPUSDT SOLUSDT SUIUSDT XRPUSDT'.split()
REF_START='2026-11-29T21:00:00+00:00';REF_END='2026-11-30T21:00:00+00:00'
def dt(v):return datetime.fromisoformat(v.replace('Z','+00:00')).astimezone(timezone.utc)
def ms(v):return int(dt(v).timestamp()*1000)
def iso(t):return datetime.fromtimestamp(float(t)/1000,timezone.utc).isoformat()
def decode(v):return json.loads(v) if isinstance(v,str) else v
def clean(v):
    if isinstance(v,dict):return {str(k):clean(x) for k,x in v.items()}
    if isinstance(v,(list,tuple,np.ndarray)):return [clean(x) for x in v]
    if isinstance(v,(np.integer,)):return int(v)
    if isinstance(v,(float,np.floating)):return float(v) if np.isfinite(v) else None
    if isinstance(v,np.bool_):return bool(v)
    return v
def save(n,d):
    b=json.dumps(clean(d),ensure_ascii=False,allow_nan=False,separators=(',',':')).encode();(OUT/n).write_bytes(gzip.compress(b) if n.endswith('.gz') else b)
def read(n):return json.loads((OUT/n).read_text(encoding='utf-8-sig'))
def export(n,rows):
    keys=list(dict.fromkeys(k for r in rows for k in r))
    with (OUT/n).open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(rows)
def wilder(x,n=14):
    x=np.asarray(x,float);a=np.full(len(x),np.nan)
    if len(x)>=n:
        a[n-1]=np.mean(x[:n])
        for i in range(n,len(x)):a[i]=a[i-1]+(x[i]-a[i-1])/n
    return a
def frame(rows):
    f=pd.DataFrame(rows,columns=['start','open','high','low','close','volume','turnover']);f['end']=f.start+300000
    prev=f.close.shift(1).fillna(f.close.iloc[0]);f['TR']=np.maximum(f.high-f.low,np.maximum(abs(f.high-prev),abs(f.low-prev)))
    f['ATR_price']=wilder(f.TR);f['ATR_bps']=f.ATR_price/f.close*10000
    return f
def at(f,t):
    i=int(np.searchsorted(f.end.to_numpy(),t,side='right')-1)
    return f.iloc[i] if i>=13 else None
def dist(z):
    x=np.asarray([v for v in z if v is not None and np.isfinite(v)],float)
    return {'n':len(x),**({k:float(v) for k,v in zip(['min','p05','p10','q25','median','q75','p90','p95','max'],np.quantile(x,[0,.05,.1,.25,.5,.75,.9,.95,1]))} if len(x) else {k:None for k in ['min','p05','p10','q25','median','q75','p90','p95','max']})}
def metrics(rr):
    rr=sorted(rr,key=lambda r:dt(r['closed_at']));x=np.array([float(r['profit_usdt']) for r in rr]);c=np.r_[0,np.cumsum(x)];fees=sum(float(r.get('entry_fee_usdt') or 0)+float(r.get('exit_fee_usdt') or 0) for r in rr)
    win=x[x>0];loss=x[x<0]
    return {'n':len(rr),'wins':len(win),'losses':len(loss),'net':sum(x),'fees':fees,'gross':sum(x)+fees,'mean_net':np.mean(x) if len(x) else None,'PF':sum(win)/-sum(loss) if len(loss) else None,'closed_net_dd':np.max(np.maximum.accumulate(c)-c),'first_entry':min((r['opened_at'] for r in rr),key=dt) if rr else None,'last_close':rr[-1]['closed_at'] if rr else None}
def source_config():
    paths=['research/level_audit_2026-11-29/database_snapshot_20261129T171515283083Z.json','research/normalization_2026-11-30/database_snapshot_20261130T114557243619Z.json','research/audit7d_2026-12-03/database_snapshot_20261203T113502Z.json']
    snaps=[json.loads(((ROOT/p) if (ROOT/p).exists() else OUT/'inputs'/p.replace('/','__')).read_text()) for p in paths];cfg={r['symbol']:r for r in snaps[1]['trading_pairs']};evidence=[]
    for symbol in PAIRS:
        rows=[next(r for r in d['trading_pairs'] if r['symbol']==symbol) for d in snaps]
        changes=[k for k in cfg[symbol] if k!='updated_at' and any(str(rows[0].get(k))!=str(r.get(k)) for r in rows[1:])]
        evidence.append({'symbol':symbol,'paths':paths,'between_snapshot_changed_fields':changes,'updated_at':cfg[symbol]['updated_at'],'updated_before_reference':ms(cfg[symbol]['updated_at'])<ms(REF_START),'basis':'bracketing stored DB settings plus actual executed-scenario/exit snapshots; no complete append-only parameter audit'})
    return cfg,evidence
def main():
    history=read('history_union.json');raw=[x['trade'] for x in history];snap=read('current_snapshot.json');current={r['symbol']:r for r in snap['trading_pairs']};cfg,evidence=source_config()
    frames={s:frame(json.loads(gzip.decompress((OUT/f'candles/{s}_5m.json.gz').read_bytes()))['candles']) for s in PAIRS}
    feature_rows=[]
    for r in raw:
        f=frames[r['symbol']];entry=at(f,ms(r['opened_at']));meta=decode(r.get('strategy_metadata')) or {};sc=meta.get('scenario') or {};created=sc.get('created_at');ca=at(f,ms(created)) if created else None
        feature_rows.append({'id':r['id'],'signal_id':r['signal_id'],'symbol':r['symbol'],'side':r['side'],'opened_at':r['opened_at'],'closed_at':r['closed_at'],'scenario_at':created,'net':float(r['profit_usdt']),'notional':float(r.get('position_notional_usdt') or r['stake_usdt']),'entry_price':float(r.get('entry_fill_price') or r['entry_price']),'wall_price':float(r['wall_price']),'tick_size':float(r['tick_size']) if r.get('tick_size') else None,'actual_tp_bps':float(r['take_profit_bps']) if r.get('take_profit_bps') else None,'actual_sl_bps':float(r['stop_loss_bps']) if r.get('stop_loss_bps') else None,'actual_p1_bps':sc.get('point_1_offset_bps'),'actual_p2_bps':sc.get('point_2_distance_bps'),'entry_atr':float(entry.ATR_bps) if entry is not None else None,'entry_atr_price':float(entry.ATR_price) if entry is not None else None,'entry_atr_bar_end':int(entry.end) if entry is not None else None,'scenario_atr':float(ca.ATR_bps) if ca is not None else None,'scenario_atr_bar_end':int(ca.end) if ca is not None else None,'p1_at':sc.get('point_1_reached_at'),'wall_level_bps':float(r['wall_level_distance_bps']) if r.get('wall_level_distance_bps') is not None else sc.get('level_distance_bps')})
    refs=[];conversions=[];periods=[];risk=[];model_summary=[];daily_atr=[];reference_bars=[];by_pair_evidence={x['symbol']:x for x in evidence};candle_manifest=read('candle_manifest.json');minimum=ms(min((r['opened_at'] for r in raw),key=dt))
    ranges=[('pre_reset_CSV','2026-11-15T20:25:00+00:00','2026-11-25T21:52:21.487589+00:00'),('old_after_reset','2026-11-25T21:52:21.487589+00:00','2026-12-05T14:22:56.725282+00:00'),('reference_MSK',REF_START,REF_END),('reference_UTC','2026-11-30T00:00:00+00:00','2026-12-01T00:00:00+00:00'),('new_after_600','2026-12-05T15:01:46+00:00',snap['identity']['snapshot_at']),('post_reference_before_600',REF_END,'2026-12-05T14:22:56.725282+00:00'),('current_last24h',iso(candle_manifest['end_ms']-86400000),iso(candle_manifest['end_ms']))]
    for symbol in PAIRS:
        f=frames[symbol];day=f[(f.start>=ms(REF_START))&(f.start<ms(REF_END))];utc=f[(f.start>=ms('2026-11-30T00:00:00+00:00'))&(f.start<ms('2026-12-01T00:00:00+00:00'))];assert len(day)==288 and len(utc)==288
        events=[r for r in feature_rows if r['symbol']==symbol];entryday=[r for r in events if ms(REF_START)<=ms(r['opened_at'])<ms(REF_END)];signalday=[r for r in events if r['scenario_at'] and ms(REF_START)<=ms(r['scenario_at'])<ms(REF_END)];closedday=[r for r in raw if r['symbol']==symbol and ms(REF_START)<=ms(r['closed_at'])<ms(REF_END)]
        primary=dist(day.ATR_bps);signal=dist([r['scenario_atr'] for r in signalday]);entries=dist([r['entry_atr'] for r in entryday]);now=f.iloc[-1];R=primary['median'];cur=float(now.ATR_bps);s=cur/R;sc=factor(cur,R,'C');price=float(now.close);tick=float(next(x for x in candle_manifest['series'] if x['symbol']==symbol)['current_tick_size']);tickbps=tick/price*10000
        for bar in day.itertuples():reference_bars.append({'symbol':symbol,'bar_start_utc':iso(bar.start),'bar_end_utc':iso(bar.end),'close':float(bar.close),'TR_price':float(bar.TR),'ATR14_price':float(bar.ATR_price),'ATR14_bps':float(bar.ATR_bps)})
        rr={'symbol':symbol,'closed_day':metrics(closedday),'daily_atr':primary,'signal_atr':signal,'entry_atr':entries,'reference':R,'utc_reference':float(utc.ATR_bps.median()),'signal_to_day_ratio':signal['median']/R if signal['n'] else None,'current_atr':cur,'current_atr_price':float(now.ATR_price),'current_bar_end':iso(now.end),'current_price':price,'current_last24h_atr':dist(f.iloc[-288:].ATR_bps),'scale_B':s,'scale_C':sc,'tick':tick,'tick_bps':tickbps,'actual_param_variants':{key:sorted(set(r[key] for r in entryday if r[key] is not None)) for key in ['actual_p1_bps','actual_p2_bps','actual_tp_bps','actual_sl_bps']},'reference_status':'provisional closest available calendar day, NOT verified +160 day'}
        refs.append(rr)
        changes=[k for k in GEOMETRY if str(current[symbol].get(k))!=str(cfg[symbol].get(k))];by_pair_evidence[symbol]['current_changed_geometry_fields']=changes
        by_pair_evidence[symbol]['observed_variants']=rr['actual_param_variants'];by_pair_evidence[symbol]['entry_count']=len(entryday)
        for key,bps in values(cfg[symbol]).items():
            conversions.append({'symbol':symbol,'parameter':key,'label':GEOMETRY[key][0],'active_V1':key in ACTIVE,'anchor':GEOMETRY[key][1],'historical_bps':bps,'current_setting_bps':values(current[symbol]).get(key),'reference_day_atr_bps':R,'coefficient_ATR':bps/R,'reference_signal_atr_bps':signal['median'],'coefficient_signal_ATR':bps/signal['median'] if signal['n'] else None,'current_atr_bps':cur,'A_current_bps':values(current[symbol]).get(key),'B_current_bps':bps*s,'C_current_bps':bps*sc,'B_signal_reference_current_bps':bps*cur/signal['median'] if signal['n'] else None,'B_UTC_reference_current_bps':bps*cur/float(utc.ATR_bps.median()),'ideal_current_ticks_B':price*bps*s/10000/tick,'current_tick_bps':tickbps})
        for name,a,b in ranges:
            market=f[(f.start>=ms(a))&(f.end<=ms(b))];z=[r for r in events if ms(a)<=ms(r['opened_at'])<ms(b)];known=[r for r in z if r['scenario_atr'] is not None];valid=[r for r in known if ms(r['scenario_at'])>=ms(REF_END)]
            for model in ['A','B','C']:
                scale=np.array([factor(float(v),R,model) for v in market.ATR_bps]);base=values(current[symbol]) if model=='A' else values(cfg[symbol]);p2=base['false_breakout_point_2_distance_bps'];sl=base['false_breakout_stop_loss_bps'];tp=base['false_breakout_take_profit_bps'];atr=market.ATR_bps.to_numpy();eventscale=np.array([factor(r['scenario_atr'],R,model) for r in known]);entry_sig=[base['false_breakout_point_2_distance_bps']*g/r['entry_atr'] for r,g in zip(known,eventscale)]
                periods.append({'symbol':symbol,'period':name,'model':model,'market_bars':len(market),'ATR':dist(atr),'scale':dist(scale),'p2_in_ATR_at_creation_grid':dist(p2*scale/atr),'SL_in_ATR_at_creation_grid':dist(sl*scale/atr),'fee_to_TP':dist(7.2/(tp*scale)),'C_lower_share':float(np.mean(atr/R<.5)) if len(atr) else None,'C_upper_share':float(np.mean(atr/R>2)) if len(atr) else None,'original_entries':len(z),'executed_scenarios_with_timestamp':len(known),'post_reference_executed_scenarios':len(valid),'frozen_scale_on_observed_scenarios':dist(eventscale),'frozen_p2_in_ATR_at_actual_entry':dist(entry_sig),'warning':'closed-bar grid is unit comparison, NOT simulated scenarios; observed-entry application conditions on original signals'})
        for model in ['A','B','C']:
            base=values(current[symbol]) if model=='A' else values(cfg[symbol]);scale=factor(cur,R,model);tp=base['false_breakout_take_profit_bps']*scale;sl=base['false_breakout_stop_loss_bps']*scale
            risk.append({'symbol':symbol,'model':model,'scale':scale,'notional':750,'TP_bps':tp,'SL_bps':sl,'nominal_gross_stop_loss_USDT':750*sl/10000,'nominal_stop_plus_maker_fees_USDT':750*(sl+7.2)/10000,'roundtrip_maker_fees_approx_USDT':.54,'net_target_approx_USDT':750*(tp-7.2)/10000,'net_RR_approx':(tp-7.2)/(sl+7.2),'notional_if_preserve_gross_SL_risk':750/scale,'notional_if_preserve_fee_inclusive_risk':750*(base['false_breakout_stop_loss_bps']+7.2)/(sl+7.2),'ATR_bps':cur})
        for date,g in f[f.end>=minimum].groupby(pd.to_datetime(f.start,unit='ms',utc=True).dt.strftime('%Y-%m-%d')):
            daily_atr.append({'symbol':symbol,'day_utc':date,**dist(g.ATR_bps)})
    save('references.json',refs);save('configuration_evidence.json',{'pairs':cfg,'evidence':evidence,'current_pairs':current});save('period_comparison.json',periods);save('risk.json',risk);save('trade_atr.json.gz',feature_rows);save('daily_atr.json',daily_atr);export('parameter_conversion.csv',conversions);export('entry_ATR_all_history.csv',feature_rows);export('current_risk.csv',risk)
    export('reference_ATR.csv',[{'symbol':r['symbol'],'day_median':r['reference'],'day_p10':r['daily_atr']['p10'],'day_p90':r['daily_atr']['p90'],'signal_n':r['signal_atr']['n'],'signal_median':r['signal_atr']['median'],'entry_n':r['entry_atr']['n'],'entry_median':r['entry_atr']['median'],'UTC_median':r['utc_reference'],'current_ATR':r['current_atr'],'scale_B':r['scale_B'],'scale_C':r['scale_C']} for r in refs])
    export('reference_candles_ATR.csv',reference_bars)
    # Actual accounting remains separate across resets and unknown old settings.
    finance=[]
    for name,a,b in ranges[:5]:
        z=[r for r in raw if ms(a)<=ms(r['closed_at'])<ms(b)];info=metrics(z);info.update(period=name,from_utc=a,to_utc=b,recorded_closures_per_calendar_hour=len(z)/((ms(b)-ms(a))/3600000),configuration='actual historical settings; not a replay of current A')
        finance.append(info)
        ledger=[]
        for r in raw:
            if ms(a)<=ms(r['opened_at'])<ms(b):ledger.append((ms(r['opened_at']),-float(r.get('entry_fee_usdt') or 0)))
            if ms(a)<=ms(r['closed_at'])<ms(b):ledger.append((ms(r['closed_at']),float(r['profit_usdt'])+float(r.get('entry_fee_usdt') or 0)))
        cash=np.r_[0,np.cumsum([v for _,v in sorted(ledger)])];info['observed_cash_ledger_dd']=float(np.max(np.maximum.accumulate(cash)-cash));info['cash_dd_boundary']='Only observable entry-fee/close-cash events; no mark-to-market, no risk before window. Earlier CSV may be incomplete.'
    save('observed_finance.json',finance)
    daily=read('daily_pnl.json');peaks=[]
    for row in daily:
        offset=3 if row['timezone']=='Europe/Moscow' else 0;z=sorted([r for r in raw if (dt(r['closed_at'])+timedelta(hours=offset)).date().isoformat()==row['day']],key=lambda r:dt(r['closed_at']));cs=np.cumsum([float(r['profit_usdt']) for r in z]);i=int(np.argmax(cs));peaks.append({**row,'peak_closed_net_from_day_start':max(0,float(cs[i])),'peak_at_utc':z[i]['closed_at']})
    save('day_search_with_peaks.json',peaks)
    # Descriptor scope, including all bps fields that are not FB price geometry.
    excluded=[{'parameter':k,'reason':'strategy allocation probability, not price distance' if 'share_bps' in k else 'other strategy / legacy fallback; dedicated FB value is non-null and takes precedence'} for k in current[PAIRS[0]] if 'bps' in k and k not in GEOMETRY]
    save('scope.json',{'included':GEOMETRY,'active_full_geometry':ACTIVE,'excluded_bps_fields':excluded,'unchanged_nonprice':['STABLE40 seconds','P1→Entry600 seconds','PENDING900 seconds','observation timeout','min wall notional','Wall Ratio','touch count','confirmation candle count','500-bar window','timeframe5m','OPEN limits15/global,1/pair','leverage/stake/fee rate'],'code_sha256':{str(p.relative_to(ROOT)).replace('\\','/'):hashlib.sha256(p.read_bytes().replace(b'\r\n',b'\n')).hexdigest() for folder in ['script','database','app'] for p in (ROOT/folder).glob('*.py')}})
    print('union',len(raw),'reference close',next(x for x in finance if x['period']=='reference_MSK'));print('refs',[(r['symbol'],round(r['reference'],2),r['signal_atr']['n'],round(r['current_atr'],2),round(r['scale_B'],2)) for r in refs]);print('config evidence',[(e['symbol'],e['between_snapshot_changed_fields'],e['current_changed_geometry_fields']) for e in evidence]);print('intraday highest',sorted([(r['day'],r['timezone'],round(r['peak_closed_net_from_day_start'],2),round(r['net'],2)) for r in peaks],key=lambda x:-x[2])[:5])
if __name__=='__main__':main()
