"""Independent research calculations on frozen files. No bot or DB imports."""
from pathlib import Path
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from collections import Counter, defaultdict
from bisect import bisect_right
import json,gzip,hashlib,math,csv
import numpy as np
from scipy.stats import spearmanr, fisher_exact
OUT=Path(__file__).resolve().parent; ROOT=OUT.parents[1]
def load(p): return json.loads((OUT/p).read_text(encoding='utf-8'))
def save(p,d): (OUT/p).write_text(json.dumps(d,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def obj(x): return json.loads(x) if isinstance(x,str) else x or {}
def ms(x): return int(datetime.fromisoformat(x.replace('Z','+00:00')).timestamp()*1000)
def iso(x): return datetime.fromtimestamp(x/1000,timezone.utc).isoformat()
def q(a,p=.5): return float(np.quantile(a,p)) if len(a) else None
def stats(rr):
    n=[float(r['profit_usdt']) for r in rr]; w=[x for x in n if x>0]; l=[x for x in n if x<0]
    ordered=sorted(rr,key=lambda r:r['closed_at']);eq=peak=dd=0
    for r in ordered:
        eq+=float(r['profit_usdt']);peak=max(peak,eq);dd=max(dd,peak-eq)
    count=len(n); win=len(w);z=1.96
    den=1+z*z/count if count else 1
    center=(win/count+z*z/(2*count))/den if count else 0
    half=z*math.sqrt(win/count*(1-win/count)/count+z*z/(4*count*count))/den if count else 0
    return {'n':count,'wins':win,'losses':len(l),'win_rate':win/count if count else None,'win_rate_wilson_95':[max(0,center-half),min(1,center+half)] if count else None,'net':sum(n),'gross':sum(float(r.get('gross_pnl_usdt') or 0) for r in rr),'fees':sum(float(r.get('entry_fee_usdt') or 0)+float(r.get('exit_fee_usdt') or 0) for r in rr),'PF':sum(w)/-sum(l) if l else None,'mean_win':q(w) if False else sum(w)/len(w) if w else None,'mean_loss':sum(l)/len(l) if l else None,'mean_net':sum(n)/count if count else None,'closed_equity_drawdown':dd,'first_entry':min((r['opened_at'] for r in rr),default=None),'last_exit':max((r['closed_at'] for r in rr),default=None)}
def rma(rows):
    tr=[];prev=None
    for r in rows:
        tr.append(max(r[2]-r[3],abs(r[2]-prev),abs(r[3]-prev)) if prev is not None else r[2]-r[3]);prev=r[4]
    a=sum(tr[:14])/14;out=[None]*13+[a]
    for v in tr[14:]: a+=(v-a)/14;out.append(a)
    return out
def levels(side,entry,tick,tp,sl):
    e,t=Decimal(str(entry)),Decimal(str(tick));tp,sl=Decimal(str(tp))/10000,Decimal(str(sl))/10000
    if side=='long': raw=[e*(1+tp),e*(1-sl)];rounds=[ROUND_CEILING,ROUND_FLOOR]
    else:raw=[e*(1-tp),e*(1+sl)];rounds=[ROUND_FLOOR,ROUND_CEILING]
    return [float((v/t).to_integral_value(rounding=rd)*t) for v,rd in zip(raw,rounds)]
def points(wside,wall,tick,p1,p2):
    w,t=Decimal(str(wall)),Decimal(str(tick));direction=1 if wside=='sell' else -1;rd=ROUND_CEILING if direction==1 else ROUND_FLOOR
    p=(w*(1+direction*Decimal(str(p1))/10000)/t).to_integral_value(rounding=rd)*t
    p2=(p*(1+direction*Decimal(str(p2))/10000)/t).to_integral_value(rounding=rd)*t
    return float(p),float(p2)
def net_at(r,price,rate=None):
    direction=1 if r['side']=='long' else -1
    return r['notional']*(price/r['fill']-1)*direction-r['entry_fee']-r['notional']*price/r['fill']*(rate if rate is not None else r['rate'])
def replay(r,bars,tp_mul,sl_mul):
    tp,sl=levels(r['side'],r['fill'],r['tick'],r['tp_bps']*tp_mul,r['sl_bps']*sl_mul)
    direction=1 if r['side']=='long' else -1
    outcomes=[];alive=True;partial=False;double=False
    def finish(price,why,at): outcomes.append({'net':net_at(r,price),'reason':why,'at':at})
    for b in bars:
        if not alive:break
        full=b[0]>=r['open_ms'] and b[0]+60000<=r['close_ms']
        th=b[2]>=tp if direction==1 else b[3]<=tp
        sh=b[3]<=sl if direction==1 else b[2]>=sl
        if not (th or sh):continue
        if not full:
            partial=True
            if th: finish(tp,'TP_partial_possible',b[0])
            if sh: finish(sl,'SL_partial_possible',b[0])
            continue # Also possible the extremum was outside Entry..Exit.
        # A known full-bar open beyond a barrier is ordered before its extrema.
        if (b[1]-tp)*direction>=0:finish(b[1],'TP_gap_open',b[0]);alive=False;continue
        if (b[1]-sl)*direction<=0:finish(b[1],'SL_gap_open',b[0]);alive=False;continue
        if th:finish(tp,'TP_ideal_barrier',b[0])
        if sh:finish(sl,'SL_ideal_barrier',b[0])
        double|=th and sh;alive=False
    censored=False
    if alive:
        if (r['exit']-tp)*direction>=0:finish(r['exit'],'TP_observed_exit',r['close_ms'])
        elif (r['exit']-sl)*direction<=0:finish(r['exit'],'SL_observed_exit',r['close_ms'])
        else:finish(r['exit'],'CENSORED_original_exit',r['close_ms']);censored=True
    values=[x['net'] for x in outcomes]
    return {'id':r['id'],'lower':min(values),'upper':max(values),'ambiguous':len(outcomes)>1,'partial_bar':partial,'both_barriers_same_bar':double,'censored_branch':censored,'outcomes':outcomes}
def main():
    d=json.loads(next(OUT.glob('database_snapshot*')).read_text());ref=load('source_reference/script/false_breakout_atr_reference.json')
    canonical=json.dumps(ref,sort_keys=True,separators=(',',':')).encode();confhash=hashlib.sha256(canonical).hexdigest()
    pairs=sorted(p['symbol'] for p in d['trading_pairs']); fives={}; ones={}; indicators={}; reference_checks=[]
    for s in pairs:
        fives[s]=json.loads(gzip.decompress((OUT/f'candles/{s}_5m.json.gz').read_bytes()))['candles'];ones[s]=json.loads(gzip.decompress((OUT/f'candles/{s}_1m.json.gz').read_bytes()))['candles']
        rows=fives[s];aa=rma(rows);ends=[r[0]+300000 for r in rows];indicators[s]=(ends,aa)
        selected=[a/r[4]*10000 for r,a in zip(rows,aa) if a is not None and ms(ref['reference_start_utc'])<=r[0] and r[0]+300000<=ms(ref['reference_end_utc'])]
        calc=q(selected);stored=ref['pairs'][s]['reference_atr_bps'];reference_checks.append({'symbol':s,'n':len(selected),'stored':stored,'recomputed':calc,'relative_error':abs(calc/stored-1)})
    journal=[x['lifecycle'] for x in load('lifecycle.json') if 'lifecycle' in x]
    checks=[]; features=[]; rawmap={};nulls=Counter();rejected=[]
    def check(t,name,ok,error=0): checks.append({'id':t['id'],'check':name,'ok':bool(ok),'error':float(error)})
    for t in sorted(d['virtual_trades'],key=lambda t:t['opened_at'] or t['created_at']):
        m=obj(t['strategy_metadata']);sc=m.get('scenario') or {};g=sc.get('atr_geometry')
        for field in ['historical_level_price','historical_level_type','historical_level_status','historical_level_detected_at','wall_level_distance_bps','strategy_metadata']:
            if t.get(field) is None:nulls[field]+=1
        if not t.get('opened_at') or not g:
            rejected.append({'id':t['id'],'status':t['status'],'has_atr':bool(g),'reason':t['close_reason']});continue
        rawmap[t['id']]=t
        s=t['symbol'];rows=fives[s];ends,aa=indicators[s];cend=ms(g['candle_end']);idx=bisect_right(ends,cend)-1; fullatr=aa[idx];rolling499=rma(rows[idx-498:idx+1])[-1];rolling500=rma(rows[idx-499:idx+1])[-1]
        stored=g['atr_price'];rel499=abs(rolling499/stored-1);rel500=abs(rolling500/stored-1)
        check(t,'ATR_closed_5m_RMA499_or500',min(rel499,rel500)<1e-10,min(rel499,rel500));check(t,'ATR_bps',math.isclose(stored/g['last_close']*10000,g['atr_bps'],rel_tol=1e-12))
        check(t,'reference',g['reference_atr_bps']==ref['pairs'][s]['reference_atr_bps']);check(t,'config_hash',g['configuration_sha256']==confhash);check(t,'original_parameters',g['original_parameters']==ref['pairs'][s]['original'])
        scale=g['atr_bps']/g['reference_atr_bps'];check(t,'scale',math.isclose(scale,g['scale'],rel_tol=1e-12))
        payload={k:v for k,v in g.items() if k!='snapshot_id'};digest=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        check(t,'snapshot_checksum',digest==g['snapshot_id']);check(t,'frozen_top_equal_scenario',m.get('atr_geometry')==g)
        for name,value in g['original_parameters'].items():check(t,'parameter:'+name,math.isclose(value*scale,g['applied_parameters'][name],rel_tol=1e-12))
        created=ms(sc['created_at']);op=ms(t['opened_at']);cl=ms(t['closed_at']);fill=float(t['entry_fill_price'] or t['entry_price']);tick=float(t['tick_size']);tpbps=g['applied_parameters']['false_breakout_take_profit_bps'];slbps=g['applied_parameters']['false_breakout_stop_loss_bps']
        check(t,'fresh_ATR_at_scenario',cend==created//300000*300000 and ms(g['calculated_at'])<=created)
        actualpoints=points(t['wall_side'],t['wall_price'],tick,sc['point_1_offset_bps'],sc['point_2_distance_bps']);check(t,'point_1_rounding',abs(actualpoints[0]-sc['point_1'])<tick/1000);check(t,'point_2_rounding',abs(actualpoints[1]-sc['point_2'])<tick/1000)
        tpl, sll=levels(t['side'],fill,tick,tpbps,slbps);check(t,'TP_from_frozen_fill',abs(tpl-float(t['take_profit']))<tick/1000);check(t,'SL_from_frozen_fill',abs(sll-float(t['stop_loss']))<tick/1000)
        for column,val in [('take_profit_bps',tpbps),('stop_loss_bps',slbps)]:check(t,column+'_numeric_rounding',abs(float(t[column])-val)<=5.01e-9,abs(float(t[column])-val))
        for col,key in [('historical_level_price','level_price'),('wall_level_distance_bps','level_distance_bps')]:check(t,col+'_snapshot',math.isclose(float(t[col]),float(sc[key]),rel_tol=1e-12))
        check(t,'historical_ACTIVE',t['historical_level_status']==sc['level_status']=='ACTIVE');check(t,'type',t['historical_level_type']==sc['level_type'])
        p1=ms(sc['point_1_reached_at']);check(t,'P1_600s',0<=(op-p1)<600000)
        direction=1 if t['side']=='long' else -1;exit=float(t['exit_price']);rate=float(t['applied_fee_rate']);notional=float(t['position_notional_usdt'])
        r={'id':t['id'],'symbol':s,'side':t['side'],'scenario_at':sc['created_at'],'pending_at':t['created_at'],'opened_at':t['opened_at'],'closed_at':t['closed_at'],'open_ms':op,'close_ms':cl,'duration_minutes':(cl-op)/60000,'p1_entry_seconds':(op-p1)/1000,'fill':fill,'planned_entry':float(t['entry_price']),'point_1':sc['point_1'],'point_2':sc['point_2'],'wall':float(t['wall_price']),'wall_notional':float(t['wall_size']),'wall_ratio':float(t['wall_ratio']),'level':float(t['historical_level_price']),'level_type':t['historical_level_type'],'level_status':t['historical_level_status'],'wall_level_bps':float(t['wall_level_distance_bps']),'tick':tick,'tick_bps':tick/fill*10000,'exit':exit,'tp':tpl,'sl':sll,'tp_bps':tpbps,'sl_bps':slbps,'actual_tp_bps':abs(tpl/fill-1)*10000,'actual_sl_bps':abs(sll/fill-1)*10000,'scale':scale,'atr_bps':g['atr_bps'],'atr_price':stored,'reference_atr_bps':g['reference_atr_bps'],'atr_candle_end':g['candle_end'],'atr_recalc499':rolling499,'atr_recalc500':rolling500,'atr_full_history':fullatr,'atr_full_relative_error':abs(fullatr/stored-1),'atr_seed_relative_error':min(rel499,rel500),'original':g['original_parameters'],'applied':g['applied_parameters'],'notional':notional,'entry_fee':float(t['entry_fee_usdt']),'exit_fee':float(t['exit_fee_usdt']),'rate':rate,'profit_usdt':float(t['profit_usdt']),'gross_pnl_usdt':float(t['gross_pnl_usdt']),'entry_fee_usdt':float(t['entry_fee_usdt']),'exit_fee_usdt':float(t['exit_fee_usdt']),'close_reason':t['close_reason'],'entry_signed_gap_bps':direction*(fill/sc['point_1']-1)*10000,'entry_gap_ticks':abs(fill-sc['point_1'])/tick,'atr_age_entry_minutes':(op-cend)/60000}
        check(t,'net_PnL',abs(net_at(r,exit)-r['profit_usdt'])<1.6e-8,abs(net_at(r,exit)-r['profit_usdt']))
        check(t,'maker_entry_fee',abs(notional*rate-r['entry_fee'])<=5.1e-9);check(t,'maker_exit_fee',abs(notional*exit/fill*rate-r['exit_fee'])<=5.1e-9)
        observed_mfe=max(float(m.get('mfe_bps',0)),0);observed_mae=abs(min(float(m.get('mae_bps',0)),0));r.update(mfe_bps=observed_mfe,mae_bps=observed_mae,mfe_tp=observed_mfe/r['actual_tp_bps'],mae_sl=observed_mae/r['actual_sl_bps'],tp_ATR=tpbps/g['atr_bps'],sl_ATR=slbps/g['atr_bps'])
        ei=bisect_right(ends,op)-1;r['entry_ATR_bps']=aa[ei]/rows[ei][4]*10000;r['mfe_entry_ATR']=observed_mfe/r['entry_ATR_bps']
        favourable=fill*(1+direction*observed_mfe/10000);r['mfe_net_usdt']=net_at(r,favourable);r['mfe_gross_usdt']=notional*observed_mfe/10000;r['remaining_TP_bps']=max(0,r['actual_tp_bps']-observed_mfe);r['mfe_favourable_price']=favourable
        bars=[b for b in ones[s] if b[0]<cl and b[0]+60000>op];whole=[b for b in bars if b[0]>=op and b[0]+60000<=cl]
        fav=lambda b: ((b[2] if direction==1 else b[3])/fill-1)*direction*10000
        adv=lambda b: -((b[3] if direction==1 else b[2])/fill-1)*direction*10000
        r['candle_mfe_lower']=max([observed_mfe]+[fav(b) for b in whole]);r['candle_mfe_upper']=max([r['candle_mfe_lower']]+[fav(b) for b in bars]);r['candle_mae_lower']=max([observed_mae]+[adv(b) for b in whole]);r['candle_mae_upper']=max([r['candle_mae_lower']]+[adv(b) for b in bars]);r['trajectory_bars']=len(bars)
        r['market_mfe_tp_lower']=r['candle_mfe_lower']/r['actual_tp_bps'];r['market_mfe_tp_upper']=r['candle_mfe_upper']/r['actual_tp_bps']
        r['market_mfe_ATR_lower']=r['candle_mfe_lower']/r['entry_ATR_bps'];r['market_mfe_ATR_upper']=r['candle_mfe_upper']/r['entry_ATR_bps']
        r['market_mfe_net_lower']=net_at(r,fill*(1+direction*r['candle_mfe_lower']/10000));r['market_mfe_net_upper']=net_at(r,fill*(1+direction*r['candle_mfe_upper']/10000))
        r['market_remaining_TP_bps_lower']=max(0,r['actual_tp_bps']-r['candle_mfe_upper']);r['market_remaining_TP_bps_upper']=max(0,r['actual_tp_bps']-r['candle_mfe_lower'])
        r['crosses_process_restart']=op<ms('2026-12-08T06:17:20.588522+00:00')<cl
        r['MFE_metadata_under_market_lower']=r['candle_mfe_lower']-observed_mfe
        candidates=[b for b in bars if fav(b)+1e-7>=r['candle_mfe_lower']]
        r['mfe_time_candidate_intervals']=[[iso(max(b[0],op)),iso(min(b[0]+60000,cl))] for b in candidates];r['mfe_exact_time_available']=False
        # Net-positive liquidation price using saved maker fees.
        be=fill*(1+r['entry_fee']/notional)/(1-rate) if direction==1 else fill*(1-r['entry_fee']/notional)/(1+rate)
        positive_low=positive_up=0;first_possible=last_possible=None
        for b in bars:
            dt=max(0,min(cl,b[0]+60000)-max(op,b[0]))/1000
            low_net=net_at(r,b[3] if direction==1 else b[2]);high_net=net_at(r,b[2] if direction==1 else b[3])
            if low_net>0:positive_low+=dt
            if high_net>0:
                positive_up+=dt;first_possible=first_possible or max(op,b[0]);last_possible=min(cl,b[0]+60000)
        r.update(net_breakeven_price=be,net_positive_seconds_lower=positive_low,net_positive_seconds_upper=positive_up,first_possible_net_positive=iso(first_possible) if first_possible else None,last_possible_net_positive=iso(last_possible) if last_possible else None)
        r['suspicious']=r['tp_bps']>=100 or r['sl_bps']>=60
        logs=[x for x in journal if x['plan_id']==t['signal_id']]
        opens=[x for x in logs if x['event']=='OPEN_CREATED']
        crosses=[x for x in logs if x['event']=='ENTRY_CROSS_DETECTED' and ms(x['time_utc'])<=op]
        cross=crosses[-1] if crosses else None
        check(t,'one_OPEN_journal',len(opens)==1);check(t,'Entry_has_cross_journal',cross is not None)
        if cross:
            before,after=cross['last_price_before'],cross['last_price_after'];p=sc['point_1']
            check(t,'actual_lastPrice_cross',before<p<=after if direction==1 else before>p>=after)
            check(t,'fill_matches_cross_ticker',abs(after-fill)<tick/1000)
            r.update(entry_previous_ticker=before,entry_cross_ticker=after,entry_cross_at=cross['time_utc'],entry_source=cross['source'],entry_exchange_ms=cross['exchange_timestamp_ms'],entry_activation_lag_seconds=(op-ms(cross['time_utc']))/1000,entry_exchange_to_open_seconds=(op-cross['exchange_timestamp_ms'])/1000)
        if r['suspicious']:
            r['large_distance_explanation']=('Высокий исходный TP/SL пары' if r['original']['false_breakout_take_profit_bps']>=100 or r['original']['false_breakout_stop_loss_bps']>=60 else 'Исходные значения ниже порога')+('; ATR выше эталона' if scale>1 else '; ATR не выше эталона')+'; арифметика/эталон/округление проверяются отдельно'
        features.append(r)
    features.sort(key=lambda r:r['open_ms']);cut=len(features)*2//3;boundary=features[cut]['open_ms'];train=[r for r in features[:cut] if r['close_ms']<boundary];embargo=[r for r in features[:cut] if r['close_ms']>=boundary];test=features[cut:]
    replay_results={};protocol=load('base_protocol.json')
    for h in protocol['hypotheses']:
        rr=[replay(r,[b for b in ones[r['symbol']] if b[0]<r['close_ms'] and b[0]+60000>r['open_ms']],h['tp_multiplier'],h['sl_multiplier']) for r in features]
        def summarize(ids):
            subset=[x for x in rr if x['id'] in ids];return {'n':len(subset),'net_lower':sum(x['lower'] for x in subset),'net_upper':sum(x['upper'] for x in subset),'ambiguous':sum(x['ambiguous'] for x in subset),'both_barriers_same_bar':sum(x['both_barriers_same_bar'] for x in subset),'partial_bars':sum(x['partial_bar'] for x in subset),'censored':sum(x['censored_branch'] for x in subset)}
        replay_results[h['name']]={'hypothesis':h,'all':summarize({r['id'] for r in features}),'development':summarize({r['id'] for r in train}),'holdout':summarize({r['id'] for r in test}),'details':rr}
    grouped={}
    for key in ['scale','tp_bps','tp_ATR','sl_ATR','market_mfe_tp_lower','duration_minutes']:
        edges=[q([r[key] for r in features],x) for x in [1/3,2/3]];gg=[]
        for idx in range(3):
            rr=[r for r in features if (0 if r[key]<=edges[0] else 1 if r[key]<=edges[1] else 2)==idx];gg.append({'group':idx+1,'edges':edges,'min':min((r[key] for r in rr),default=None),'max':max((r[key] for r in rr),default=None),'stats':stats(rr),'median_mfe_tp':q([r['market_mfe_tp_lower'] for r in rr]),'median_mfe_ATR':q([r['market_mfe_ATR_lower'] for r in rr]),'TP_exits':sum(r['close_reason']=='TAKE_PROFIT' for r in rr)})
        grouped[key]=gg
    correlations={}
    for key in ['mfe_bps','mfe_tp','candle_mfe_lower','market_mfe_tp_lower','profit_usdt']:
        res=spearmanr([r['scale'] for r in features],[r[key] for r in features]);correlations[key]={'rho':float(res.statistic),'p_exploratory_unadjusted':float(res.pvalue)}
    high=[r for r in features if r['scale']>1];low=[r for r in features if r['scale']<=1];tab=[[sum(r['close_reason']=='TAKE_PROFIT' for r in v),sum(r['close_reason']!='TAKE_PROFIT' for r in v)] for v in [high,low]]
    correlations['scale_above_reference_TP']={'table_high_low':tab,'fisher_p':float(fisher_exact(tab).pvalue)}
    losers=[r for r in features if r['profit_usdt']<0];thresholds={str(x):sum(r['mfe_tp']>=x for r in losers) for x in [.25,.5,.75,.9,.95]}
    old=load('inputs/previous_fixed_snapshot.json')['snapshot']['data']['virtual_trades'];old=[t for t in old if t['status']=='closed' and not (obj(t.get('strategy_metadata')).get('scenario') or {}).get('atr_geometry')]
    perf=stats(features);previous=stats(old);rng=np.random.default_rng(20261209);boot=np.array([rng.choice([r['profit_usdt'] for r in features],len(features),replace=True).mean() for _ in range(10000)])
    summary={'snapshot':d['identity'],'git_head':d['git_head'],'source_differences':d['semantic_source_differences'],'service':d['service'],'post_reset_start_utc':'2026-12-07T21:18:23.826457+00:00','first_post_ATR_file_restart_utc':'2026-12-07T19:08:54.423634+00:00','performance':perf,'previous_fixed':previous,'null_counts':dict(nulls),'excluded':rejected,'checks':len(checks),'failed_checks':[c for c in checks if not c['ok']],'reference_checks':reference_checks,'pairs':[{'symbol':s,**stats([r for r in features if r['symbol']==s]),'median_scale':q([r['scale'] for r in features if r['symbol']==s]),'median_TP':q([r['tp_bps'] for r in features if r['symbol']==s]),'median_SL':q([r['sl_bps'] for r in features if r['symbol']==s]),'median_MFE_TP':q([r['mfe_tp'] for r in features if r['symbol']==s]),'median_MAE_SL':q([r['mae_sl'] for r in features if r['symbol']==s])} for s in pairs],'losers':{'n':len(losers),'threshold_counts':thresholds,'never_observed_net_positive':sum(r['mfe_net_usdt']<=0 for r in losers),'observed_net_positive':sum(r['mfe_net_usdt']>0 for r in losers),'near90_then_SL':sum(r['mfe_tp']>=.9 and r['close_reason']=='STOP_LOSS' for r in losers),'near95_then_SL':sum(r['mfe_tp']>=.95 and r['close_reason']=='STOP_LOSS' for r in losers)},'bootstrap_iid_mean_95_exploratory':[float(np.quantile(boot,.025)),float(np.quantile(boot,.975))],'groups':grouped,'correlations':correlations,'split':{'development_n':len(train),'holdout_n':len(test),'embargo_ids':[r['id'] for r in embargo],'first_holdout_entry':iso(boundary),'development_actual':stats(train),'holdout_actual':stats(test)},'suspicious_ids':[r['id'] for r in features if r['suspicious']],'median_mfe_tp':q([r['mfe_tp'] for r in features]),'median_mae_sl':q([r['mae_sl'] for r in features]),'median_duration_minutes':q([r['duration_minutes'] for r in features]),'entry_gap_max_ticks':max(r['entry_gap_ticks'] for r in features),'entry_gap_nonzero':sum(r['entry_gap_ticks']>.01 for r in features),'all_maker':all(t['commission_model']=='MAKER_MAKER_SIMULATION' for t in rawmap.values()),'entry_latency_ATR_age_minutes':[min(r['atr_age_entry_minutes'] for r in features),q([r['atr_age_entry_minutes'] for r in features]),max(r['atr_age_entry_minutes'] for r in features)],'sensitivity':{'one_bps_per_side_net':perf['net']-sum(r['notional']*.0002 for r in features),'taker_SL_instead_of_maker_net':perf['net']-sum(r['notional']*r['exit']/r['fill']*(float(rawmap[r['id']]['taker_fee_rate'])-r['rate']) for r in features if r['close_reason']=='STOP_LOSS')},'lifecycle_counts':dict(Counter(x['event'] for x in journal))}
    summary['market_losers']={'n':len(losers),'threshold_counts_lower':{str(x):sum(r['market_mfe_tp_lower']+1e-10>=x for r in losers) for x in [.25,.5,.75,.9,.95]},'threshold_counts_upper':{str(x):sum(r['market_mfe_tp_upper']+1e-10>=x for r in losers) for x in [.25,.5,.75,.9,.95]},'net_positive_lower':sum(r['market_mfe_net_lower']>0 for r in losers),'net_positive_upper':sum(r['market_mfe_net_upper']>0 for r in losers)}
    summary['restart_crossing_ids']=[r['id'] for r in features if r['crosses_process_restart']]
    summary['MFE_market_gaps_over_one_tick']=[r['id'] for r in features if r['MFE_metadata_under_market_lower']>r['tick_bps']*1.1]
    save('features.json',features);save('checks.json',checks);save('summary.json',summary);save('exit_replay.json',replay_results)
    flat=[{k:v for k,v in r.items() if not isinstance(v,(dict,list))} for r in features]
    with (OUT/'trades.csv').open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for row in flat for k in row)));w.writeheader();w.writerows(flat)
    paramrows=[{'id':r['id'],'symbol':r['symbol'],'parameter':k,'original':v,'scale':r['scale'],'applied':r['applied'][k],'independent_expected':v*r['scale']} for r in features for k,v in r['original'].items()]
    with (OUT/'geometry_checks.csv').open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=paramrows[0]);w.writeheader();w.writerows(paramrows)
    print(json.dumps({k:summary[k] for k in ['performance','previous_fixed','checks','failed_checks','suspicious_ids','losers','split','correlations','entry_gap_max_ticks','median_mfe_tp','sensitivity']},ensure_ascii=False,indent=2))
if __name__=='__main__':main()
