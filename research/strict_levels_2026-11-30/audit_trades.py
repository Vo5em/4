"""Reconstruct saved decisions, keeping database facts apart from candle evidence."""
import sys,json,gzip
from datetime import datetime,timezone,timedelta
from experiment import *
sys.path.insert(0,str(ROOT))
from script.level_phase import analyze_level_phase,classify_level_trading_status
sys.path.insert(0,str(BASE));from study import ms,decode


def audit_frame(symbol):
    original=json.loads(gzip.decompress((BASE/'candles'/f'{symbol}_5m.json.gz').read_bytes()))['candles']
    tail=read(f'tail_{symbol}.json.gz');rows={r[0]:r for r in original}
    changes=[r[0] for r in tail if r[0] in rows and r[1:5]!=rows[r[0]][1:5]]
    # Old frozen candles stay authoritative over their original interval.
    for r in tail:rows.setdefault(r[0],r)
    return features([rows[t] for t in sorted(rows)]),changes


def candles(f,a,b):
    return [{'start_time':datetime.fromtimestamp(float(r.ms)/1000,timezone.utc),'low':r.low,'high':r.high,'close':r.close} for r in f.iloc[a:b].itertuples()]


def idx(f,stamp):return int(np.searchsorted(f.end_ms.to_numpy(),ms(stamp),side='right')-1)


def main():
    snap=json.loads(next(OUT.glob('database_snapshot*.json')).read_text());frames={};changes={}
    for s in PAIRS:frames[s],changes[s]=audit_frame(s)
    audited=[]
    for r in sorted(snap['virtual_trades'],key=lambda r:r['id']):
        meta=decode(r['strategy_metadata']) or {};sc=meta.get('scenario') or {}
        rec={'id':r['id'],'symbol':r['symbol'],'status':r['status'],'db':r,'scenario':sc,'flags':[],'pivots':[]}
        if not r.get('historical_level_price') or not sc:
            rec['flags'].append('missing_saved_snapshot');audited.append(rec);continue
        f=frames[r['symbol']];p=float(r['historical_level_price']);side=1 if r['historical_level_type']=='SUPPORT' else -1
        cut=idx(f,r['historical_level_detected_at']);admit=idx(f,sc['created_at']);start=cut-498
        cc=candles(f,start,cut+1);phase_data=analyze_level_phase(p,cc)
        groups=clusters((f.low if side==1 else f.high).iloc[start:cut+1].to_numpy(),side,start)
        group=min(groups,key=lambda g:abs(g[0]-p)) if groups else None
        rec['cluster_match']=bool(group and abs(group[0]-p)/p*10000<1e-6);rec['phase_at_calculation_reconstruction']=phase_data
        rec['calculation_last_closed_index']=cut;rec['admission_last_closed_index']=admit
        rec['recorded_active_is_admission_snapshot']=True
        rec['recorded_point1_beyond_historical_level']=float(sc['point_1'])<p if side==1 else float(sc['point_1'])>p
        transitions=phase_data.get('confirmed_transitions') or []
        seen_wrong=False;recovered=False
        for tr in transitions:
            wrong=(tr['side']=='below') if side==1 else (tr['side']=='above')
            if wrong:seen_wrong=True
            elif seen_wrong:recovered=True
        if recovered:rec['flags'].append('phase_recovery_in_current_window')
        rec['transition_times_note']='Production phase records candle OPEN timestamp; decision became knowable 5 minutes later.'
        rec['transition_closed_at']=[{**tr,'known_at':(datetime.fromisoformat(tr['at'])+timedelta(minutes=5)).isoformat()} for tr in transitions]
        for label,time_value in [('pending',r['created_at']),('entry',r['opened_at'])]:
            if time_value:
                j=idx(f,time_value);phase_later=analyze_level_phase(p,candles(f,max(0,j-498),j+1))
                rec[f'phase_at_{label}_reconstruction']={k:phase_later.get(k) for k in ['current_phase_side','phase_origin_known','current_phase_touch_count','confirmed_transitions']}
                if r.get('entry_fill_price') and label=='entry':
                    gate=classify_level_trading_status({'price':p,'type':r['historical_level_type'],**phase_later},float(r['entry_fill_price']),float(r['tick_size']),price_fresh=True,snapshot_fresh=True)
                    rec['hypothetical_recheck_at_entry']=gate['trading_status']
                    if gate['trading_status']=='BROKEN':rec['flags'].append('phase_broken_by_entry_closed_candles')
        if rec['cluster_match']:
            proved=False
            for ti,tr in enumerate(transitions):
                wrong=(tr['side']=='below') if side==1 else (tr['side']=='above')
                if not wrong or not any(t['side']!=tr['side'] for t in transitions[ti+1:]):continue
                bj=int(np.searchsorted(f.ms.to_numpy(),ms(tr['at'])));bs=max(0,bj-498)
                if bj<max(group[1])+3:continue
                bg=clusters((f.low if side==1 else f.high).iloc[bs:bj+1].to_numpy(),side,bs)
                if any(ids==group[1] and abs(px-p)/p*10000<1e-6 for px,ids in bg):proved=True
            rec['reactivation_proved_with_unchanged_cluster']=proved
            if proved:rec['flags'].append('current_model_reactivated_after_phase_recovery')
            for pivot in group[1]:
                available=pivot+3;level=float(f.low.iloc[pivot] if side==1 else f.high.iloc[pivot]);u={m:float(f[m].iloc[pivot-1]) for m in ['ATR14','ATR42','MedTR48']}
                survived=(float(f.low.iloc[pivot+1:pivot+4].min())>=level if side==1 else float(f.high.iloc[pivot+1:pivot+4].max())<=level)
                react=side*(float(f.close.iloc[available])-level)/level*10000 if available<len(f) else None
                wrong=side*(f.close.iloc[available+1:admit+1].to_numpy()-level)/level*10000 < -.5*u['ATR14']
                br=np.flatnonzero(wrong[:-1]&wrong[1:])+1 if len(wrong)>1 else []
                left=(level<float(f.low.iloc[pivot-3:pivot].min()) if side==1 else level>float(f.high.iloc[pivot-3:pivot].max()))
                status='REJECTED' if not survived or not left or react/u['ATR14']<2 else ('BROKEN' if len(br) else 'ACTIVE')
                pr={'index':pivot,'price':level,'pivot_open_utc':datetime.fromtimestamp(float(f.ms.iloc[pivot])/1000,timezone.utc).isoformat(),'confirmation_known_at':datetime.fromtimestamp(float(f.end_ms.iloc[available])/1000,timezone.utc).isoformat(),'three_next_candles':[{'index':i,'open_ms':int(f.ms.iloc[i]),'end_ms':int(f.end_ms.iloc[i]),'open':float(f.open.iloc[i]),'high':float(f.high.iloc[i]),'low':float(f.low.iloc[i]),'close':float(f.close.iloc[i])} for i in range(pivot+1,min(pivot+4,len(f)))],'survived3':survived,'strict_left3':left,'reaction_bps':react,'unit_bps':u,'reaction_units':{m:react/x for m,x in u.items()},'C_at_scenario':status,'first_C_break_index':available+1+int(br[0]) if len(br) else None}
                rec['pivots'].append(pr)
            latest=rec['pivots'][-1];rec['latest_source_reaction_ATR14']=latest['reaction_units']['ATR14']
            if latest['reaction_units']['ATR14']<2:rec['flags'].append('latest_source_reaction_below_2ATR')
            rec['cluster_mean_is_exact_pivot']=any(abs(pr['price']-p)/p*10000<1e-6 for pr in rec['pivots'])
            rec['C_exact_same_price']='NOT_DEFINED' if not rec['cluster_mean_is_exact_pivot'] else next(pr['C_at_scenario'] for pr in rec['pivots'] if abs(pr['price']-p)/p*10000<1e-6)
            if not rec['cluster_mean_is_exact_pivot']:rec['flags'].append('cluster_mean_not_a_source_extreme')
            pp=group[1][-1];strength=side*(float(f.close.iloc[pp+3])-p)/p*10000/float(f.ATR14.iloc[pp-1]) if pp+3<=admit else None
            if strength is None:rec['B_at_scenario']='NOT_3_BARS_YET'
            elif not latest['survived3']:rec['B_at_scenario']='REJECTED_NEW_EXTREME'
            elif strength<2:rec['B_at_scenario']='REJECTED_REACTION'
            else:
                wrong=side*(f.close.iloc[pp+4:admit+1].to_numpy()-p)/p*10000 < -.5*float(f.ATR14.iloc[pp-1]);br=np.flatnonzero(wrong[:-1]&wrong[1:])
                rec['B_at_scenario']='BROKEN' if len(br) else 'ACTIVE'
            rec['B_reaction_ATR14']=strength
        rec['reconstruction_warning']='Uses fetched closed candles and present settings verified unchanged since earlier snapshot; original exact 499/500 input and ticker admission price not fully logged. Stored level/status are database facts; reconstructed pivots, phases and alternative states are analysis.'
        audited.append(rec)
    selected=[next(r for r in audited if r['id']==49460)]
    # Outcomes are deliberately not used for selection.
    for symbol in PAIRS:
        eligible=[r for r in audited if r['symbol']==symbol and r['status']=='closed' and r.get('cluster_match') and r['id']!=49460]
        flags=[r for r in eligible if 'phase_broken_by_entry_closed_candles' in r['flags'] or 'current_model_reactivated_after_phase_recovery' in r['flags']]
        if flags:selected.append(sorted(flags,key=lambda r:r['id'])[0])
    write('trade_audit.json',{'snapshot':snap['identity'],'rows':audited,'selected_ids':[r['id'] for r in selected],'flags_closed':dict(Counter(flag for r in audited if r['status']=='closed' for flag in r['flags'])),'tail_overlap_OHLC_differences':changes,'selection':'APT49460 first, then earliest closed suspicious record per pair, no PnL selection'})
    # APT's independently strong pivot is broken throughout the tested range;
    # this check is not a coefficient chosen to reject one losing trade.
    apt=selected[0];f=frames['APTUSDT'];pr=next(pr for pr in apt['pivots'] if abs(pr['price']-.3833)<1e-12);begin=pr['index']+3;end=apt['admission_last_closed_index']
    path=-(f.close.iloc[begin+1:end+1].to_numpy()-pr['price'])/pr['price']*10000/pr['unit_bps']['ATR14'];robust=[]
    for k in [.5,1.]:
        for count in [2,3]:
            ids=np.flatnonzero(np.convolve((path < -k).astype(int),np.ones(count,dtype=int),'valid')==count)+count-1
            j=begin+1+int(ids[0]) if len(ids) else None
            robust.append({'k':k,'closes':count,'broken_known_at':datetime.fromtimestamp(float(f.end_ms.iloc[j])/1000,timezone.utc).isoformat() if j is not None else None})
    write('APT_parameter_robustness.json',robust)
    print('audit',len(audited),'selected',[r['id'] for r in selected]);print('APT',json.dumps({k:v for k,v in selected[0].items() if k not in ['db','scenario','pivots','phase_at_calculation_reconstruction']},ensure_ascii=True));print('APT pivots',json.dumps(selected[0]['pivots'],ensure_ascii=True))


if __name__=='__main__':main()
