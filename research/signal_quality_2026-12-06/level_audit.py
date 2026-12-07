"""Per-trade closed-candle evidence, with original DB snapshot kept separate."""
import sys,importlib.util
from datetime import datetime,timezone
from core import *
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'research/strict_levels_2026-11-30'))
from experiment import clusters,swing_candidates
from script.level_phase import analyze_level_phase,classify_level_trading_status


def as_candles(f,a,b):return [{'low':r.low,'high':r.high,'close':r.close,'start_time':datetime.fromtimestamp(float(r.ms)/1000,timezone.utc)} for r in f.iloc[a:b].itertuples()]


def main():
    snap=snapshot();raw={r['id']:r for r in snap['virtual_trades']};data=read('trades_enriched.json')['closed'];frames={s:frame(s) for s in PAIRS};c_levels={};out=[]
    for symbol in PAIRS:
        f=frames[symbol];cc=f.close.to_numpy();rr=[]
        for r in swing_candidates(f):
            p=r['pivot'];u=float(f.ATR14.iloc[p-1])
            if not r['survived'] or r['reaction_bps']<2*u:continue
            a=r['available'];price=r['price'];side=r['side'];bad=side*(cc[a+1:]-price)/price*10000 < -.5*u;br=np.flatnonzero(bad[:-1]&bad[1:])+1 if len(bad)>1 else []
            rr.append({'pivot':p,'available':a,'price':price,'side':side,'unit':u,'broken':a+1+int(br[0]) if len(br) else None})
        c_levels[symbol]=rr
    for r in data:
        db=raw[r['id']];meta=decode(db['strategy_metadata']) or {};sc=meta.get('scenario') or {};rec={'id':r['id'],'symbol':r['symbol'],'flags':[],'level_saved':r['level_price'],'saved_status':r['level_status'],'metadata_present':bool(sc),'net_usdt':r['net_usdt'],'close_day_utc':r['close_day_utc'],'pivots':[]}
        if not r['snapshot_complete'] or not sc:rec['flags']=['missing_saved_snapshot'];rec['quality_group']='unknown_snapshot';out.append(rec);continue
        f=frames[r['symbol']];price=r['level_price'];side=1 if r['level_type']=='SUPPORT' else -1;cut=before(f,ms(db['historical_level_detected_at']));a=before(f,r['anchor_ms']);entry=before(f,r['entry_ms']);window_start=cut-498
        candidates=clusters((f.low if side==1 else f.high).iloc[window_start:cut+1].to_numpy(),side,window_start);closest=min(candidates,key=lambda x:abs(x[0]-price)) if candidates else None
        rec['cluster_price_reproduced']=bool(closest and abs(closest[0]-price)/price*10000<1e-6);rec['snapshot_last_closed_ms']=int(f.end_ms.iloc[cut]);phase=analyze_level_phase(price,as_candles(f,window_start,cut+1));rec['phase_at_calculation']=phase
        rec['structural_match_at_calculation']=phase.get('phase_origin_known') is True and phase.get('current_phase_side')==('above' if side==1 else 'below') and (phase.get('current_phase_touch_count') or 0)>=1
        if not rec['structural_match_at_calculation']:rec['flags'].append('closed_candle_snapshot_structure_not_confirmed')
        pe=analyze_level_phase(price,as_candles(f,max(0,entry-498),entry+1));gate=classify_level_trading_status({'price':price,'type':r['level_type'],**pe},r['entry_fill'],r['tick_size'],price_fresh=True,snapshot_fresh=True);rec['hypothetical_status_at_entry']=gate['trading_status'];rec['phase_at_entry']=pe
        pe500=analyze_level_phase(price,as_candles(f,max(0,entry-499),entry+1));gate500=classify_level_trading_status({'price':price,'type':r['level_type'],**pe500},r['entry_fill'],r['tick_size'],price_fresh=True,snapshot_fresh=True);rec['entry_499_vs500_status_same']=gate['trading_status']==gate500['trading_status']
        if gate['trading_status']=='BROKEN':rec['flags'].append('formal_BROKEN_by_entry')
        recent=f.close.iloc[max(0,entry-2):entry+1].to_numpy();rec['prior3_all_beyond20bps']=bool(len(recent)==3 and np.all(side*(recent-price)/price*10000<=-20))
        if rec['prior3_all_beyond20bps']:rec['flags'].append('prior3_closes_opposite_beyond20bps')
        rec['entry_reclaims_original_level']=bool(side*(r['entry_fill']-price)>=0)
        one=np.array(candles(r['symbol'],1));start=r['entry_ms'];move=side*(one[:,4]-price)/price*10000
        for minutes in [30,60]:
            ix=(one[:,0]+60000>start)&(one[:,0]+60000<=start+minutes*60000);rec[f'close_reclaim_within{minutes}m']=bool(np.any(move[ix]>=0)) if np.any(ix) else None
        transitions=phase.get('confirmed_transitions') or [];wrong_seen=False;recovered=False
        for tr in transitions:
            wrong=(tr['side']=='below') if side==1 else (tr['side']=='above')
            if wrong:wrong_seen=True
            elif wrong_seen:recovered=True
        rec['phase_recovery_in_window']=recovered
        if rec['cluster_price_reproduced']:
            ids=closest[1];rec['cluster_pivot_count']=len(ids);rec['cluster_mean_is_exact_pivot']=any(abs(float((f.low if side==1 else f.high).iloc[p])-price)/price*10000<1e-6 for p in ids)
            if not rec['cluster_mean_is_exact_pivot']:rec['flags'].append('mean_not_actual_extreme')
            proved=False
            for ti,tr in enumerate(transitions):
                wrong=(tr['side']=='below') if side==1 else (tr['side']=='above')
                if not wrong or not any(x['side']!=tr['side'] for x in transitions[ti+1:]):continue
                bj=int(np.searchsorted(f.ms.to_numpy(),ms(tr['at'])));bs=max(0,bj-498)
                if bj<max(ids)+3:continue
                groups=clusters((f.low if side==1 else f.high).iloc[bs:bj+1].to_numpy(),side,bs)
                if any(pivs==ids and abs(px-price)/price*10000<1e-6 for px,pivs in groups):proved=True
            rec['unchanged_cluster_reactivation_proved']=proved
            if proved:rec['flags'].append('unchanged_cluster_reactivated')
            for p in ids:
                rawprice=float((f.low if side==1 else f.high).iloc[p]);conf=p+3
                survived=bool(f.low.iloc[p+1:min(conf,cut)+1].min()>=rawprice if side==1 else f.high.iloc[p+1:min(conf,cut)+1].max()<=rawprice);left=bool(rawprice<f.low.iloc[p-3:p].min() if side==1 else rawprice>f.high.iloc[p-3:p].max());reaction=side*(float(f.close.iloc[min(conf,cut)])-rawprice)/rawprice*10000;unit=float(f.ATR14.iloc[p-1]);match=next((x for x in c_levels[r['symbol']] if x['pivot']==p and x['side']==side),None);state='REJECTED' if match is None else ('BROKEN' if match['broken'] is not None and match['broken']<=a else 'ACTIVE')
                rec['pivots'].append({'index':p,'open_ms':int(f.ms.iloc[p]),'price':rawprice,'survived3':survived if conf<=cut else None,'left3_strict':left,'reaction3_bps':reaction if conf<=cut else None,'pre_pivot_ATR14':unit,'reaction3_ATR14':reaction/unit if conf<=cut else None,'reaction3_available_at_snapshot':conf<=cut,'C_state_at_scenario':state,'C_broken_ms':int(f.end_ms.iloc[match['broken']]) if match and match['broken'] is not None else None,'next3_candles':[[int(f.ms.iloc[x]),*map(float,f.loc[x,['open','high','low','close']]) ] for x in range(p+1,min(conf,cut)+1)]})
            rec['latest_source_reaction3_ATR14']=rec['pivots'][-1]['reaction3_ATR14']
            if rec['latest_source_reaction3_ATR14'] is not None and rec['latest_source_reaction3_ATR14']<2:rec['flags'].append('source_reaction_below_research_2ATR')
        alternatives=[]
        for lev in c_levels[r['symbol']]:
            if lev['side']!=side or lev['available']>a or (lev['broken'] is not None and lev['broken']<=a):continue
            dist=abs(r['wall_price']-lev['price'])/lev['price']*10000
            if dist<=13:alternatives.append((dist,lev))
        alternatives.sort(key=lambda z:(z[0],z[1]['price']));rec['C_active_near_same_wall_at_scenario_count']=len(alternatives);rec['C_chosen_structural_alternative']=alternatives[0][1] if alternatives else None
        if alternatives:
            lev=alternatives[0][1];rec['C_chosen_broken_by_entry']=lev['broken'] is not None and lev['broken']<=entry
        rec['quality_group']='formal_BROKEN_at_entry' if gate['trading_status']=='BROKEN' else ('unchanged_reactivated' if rec.get('unchanged_cluster_reactivation_proved') else 'no_formal_BROKEN_at_entry')
        rec['evidence_note']='Saved ACTIVE is immutable scenario admission fact. Pivots/phase states reconstructed from current version and closed candles; no live ticker price at scenario, exact original input array or historical config log. BROKEN is diagnostic, not automatically a trading error.'
        out.append(rec)
    groups=[]
    for name,predicate in [('formal_BROKEN_at_entry',lambda r:r.get('hypothetical_status_at_entry')=='BROKEN'),('no_formal_BROKEN_at_entry',lambda r:r.get('metadata_present') and r.get('hypothetical_status_at_entry')!='BROKEN'),('prior3_closes_beyond20bps',lambda r:r.get('prior3_all_beyond20bps')),('C_structural_level_near_wall',lambda r:r.get('C_active_near_same_wall_at_scenario_count',0)>0),('no_C_structural_level_near_wall',lambda r:r.get('metadata_present') and r.get('C_active_near_same_wall_at_scenario_count',0)==0)]:
        ids={r['id'] for r in out if predicate(r)};g=[r for r in data if r['id'] in ids];groups.append({'group':name,**metrics(g),'close_reclaim30m_share':np.mean([r['close_reclaim_within30m'] for r in out if r['id'] in ids and r.get('close_reclaim_within30m') is not None]) if ids else None})
    save('level_audit.json',{'rows':out,'groups':groups,'counts':{'closed':len(data),'with_snapshot':sum(r['metadata_present'] for r in out),'price_reproduced':sum(r.get('cluster_price_reproduced',False) for r in out),'formal_BROKEN':sum(r.get('hypothetical_status_at_entry')=='BROKEN' for r in out),'strong_prior3':sum(r.get('prior3_all_beyond20bps',False) for r in out),'unchanged_reactivation_proved':sum(r.get('unchanged_cluster_reactivation_proved',False) for r in out),'status_499_500_disagreements':sum(r.get('entry_499_vs500_status_same') is False for r in out)},'C_warning':'Previous model C is not proven superior; matching a different level to recorded wall does not replay alternative signals.'})
    print(read('level_audit.json')['counts'],flush=True)


if __name__=='__main__':main()
