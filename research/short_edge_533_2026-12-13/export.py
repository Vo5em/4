from common import *
from metrics import stats
import collections
import numpy as np
def main():
    data=load('results.json');rows=load('inputs.json');byid={r['id']:r for r in rows};out={k:{int(i):v for i,v in vv.items()} for k,vv in json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes())).items()}
    models=['A','B','C','A_RISK30'];pair_rows=[];trade_rows=[];unknown=[];validation=[];neighbors=[];sides=[];periods=[];daily=[]
    for pair in sorted(data['pairs'],key=lambda x:x['models']['A']['metrics']['lower']['net'],reverse=True):
        rr=[r for r in rows if r['symbol']==pair['symbol']]
        for kind in ['current','old48']+models:
            v=pair['models'][kind]
            if v is None:
                pair_rows.append({'symbol':pair['symbol'],'model':kind,'n':pair['n'],'k_tp':None,'k_sl':None,'known_n':0,'UNKNOWN_market':0,'NO_QUALIFIED_CONFIG':pair['n'],'full_net_lower':None,'full_net_upper':None,'known_net_lower':None,'known_net_upper':None,'WR':None,'PF':None,'mean_net':None,'DD_entry':None,'TP30':None,'SL30':None,'OPEN30':None,'TP45':None,'SL45':None,'OPEN45':None,'fast45_net':None,'late45_net':None,'max_SL_loss':None,'without_best_net':None,'without_top3_net':None,'top3_share_positive':None,'wins':None,'losses':None,'good_days':None,'bad_days':None,'max_losing_streak':None,'late_fit_net':None,'late_fit_UNKNOWN':None,'small_sample':pair['small_sample']});continue
            m=v['metrics'];l=m['lower'];train=pair['validation'].get(kind)
            pair_rows.append({'symbol':pair['symbol'],'model':kind,'n':pair['n'],'k_tp':v['config'][0],'k_sl':v['config'][1],'known_n':m['known'],'UNKNOWN_market':m['unknown_market_n'],'NO_QUALIFIED_CONFIG':m['no_candidate_n'],
                'full_net_lower':m['full_net_lower'],'full_net_upper':m['full_net_upper'],'known_net_lower':l['net'],'known_net_upper':m['upper']['net'],'WR':l['WR'],'PF':l['PF'],'mean_net':l['mean_net'],'DD_entry':l['drawdown_entry_order'],
                'TP30':m['windows']['30']['lower']['TP'],'SL30':m['windows']['30']['lower']['SL'],'OPEN30':m['windows']['30']['lower']['OPEN'],
                'TP45':m['windows']['45']['lower']['TP'],'SL45':m['windows']['45']['lower']['SL'],'OPEN45':m['windows']['45']['lower']['OPEN'],
                'fast45_net':l['fast45_net_known'],'late45_net':l['late45_net_known'],'max_SL_loss':v['risk'],'without_best_net':l['without_best_trade_net'],'without_top3_net':l['without_top3_positive_net'],'top3_share_positive':l['top3_share_positive'],
                'wins':l['wins'],'losses':l['losses'],'good_days':l['profitable_days'],'bad_days':l['losing_days'],'max_losing_streak':l['max_losing_streak'],
                'late_fit_net':train['late_metrics']['full_net_lower'] if train else None,'late_fit_UNKNOWN':train['late_metrics']['unknown_market_n'] if train else None,'small_sample':pair['small_sample']})
            for side in ['long','short']:
                subset=[r for r in rr if r['side']==side];sm=stats(subset,out[kind]);sides.append({'symbol':pair['symbol'],'model':kind,'side':side,'n':len(subset),'known_n':sm['known'],'net_lower_known':sm['lower']['net'],'net_upper_known':sm['upper']['net'],'TP30':sm['windows']['30']['lower']['TP'],'SL30':sm['windows']['30']['lower']['SL']})
            for index,ids in enumerate(np.array_split(np.arange(len(rr)),3)):
                subset=[rr[i] for i in ids];sm=stats(subset,out[kind]);periods.append({'symbol':pair['symbol'],'model':kind,'period_third':index+1,'n':len(subset),'known_n':sm['known'],'net_lower_known':sm['lower']['net'],'net_upper_known':sm['upper']['net']})
            for day,net0 in l['day_net'].items():daily.append({'symbol':pair['symbol'],'model':kind,'Entry_day_UTC':day,'net_lower_known':net0})
        for kind in models:
            fw=pair['validation'][kind];hold=[r for r in rr if r['id'] in pair['late_ids']]
            vv=out['train_'+kind];matched=[r for r in hold if not vv[r['id']]['unknown'] and not out['current'][r['id']]['unknown']]
            fm=stats(matched,vv);cm=stats(matched,out['current'])
            validation.append({'symbol':pair['symbol'],'model':kind,'train_n':pair['train_n'],'late_n':pair['late_n'],'purged_n':len(pair['purged_ids']),
                'k_tp':fw['config'][0] if fw else None,'k_sl':fw['config'][1] if fw else None,'known_late_n':fw['late_metrics']['known'] if fw else 0,
                'UNKNOWN_market':fw['late_metrics']['unknown_market_n'] if fw else 0,'NO_TRAIN_CANDIDATE':0 if fw else len(hold),
                'net_known_lower':fw['late_metrics']['lower']['net'] if fw else None,'net_known_upper':fw['late_metrics']['upper']['net'] if fw else None,
                'unknown_SL_risk':fw['late_metrics']['lower']['unknown_planned_SL_risk'] if fw else None,'late_max_SL_loss':fw['late_risk'] if fw else None,
                'matched_known_n':len(matched),'matched_net_fit_lower':fm['lower']['net'] if fw else None,'matched_net_current_lower':cm['lower']['net'] if fw else None})
            for n in pair['neighbors'].get(kind,[]):neighbors.append({'symbol':pair['symbol'],'model':kind,'k_tp':n['config'][0],'k_sl':n['config'][1],'known_n':n['metrics']['known'],'UNKNOWN_market':n['metrics']['unknown_market_n'],'net_lower_known':n['metrics']['lower']['net'],'net_upper_known':n['metrics']['upper']['net'],'max_SL_loss':n['risk'],'min_TP_net':n['min_TP_net']})
    for model,values in out.items():
        for r in rows:
            v=values[r['id']];q={'model':model,'id':r['id'],'symbol':r['symbol'],'side':r['side'],'opened_at':r['opened_at'],'ATR_source':r['atr_source'],'ATR_price':r['atr_price'],'entry':r['fill'],
                'tp_price':v.get('tp_price'),'sl_price':v.get('sl_price'),'status':'NO_QUALIFIED_CONFIG' if v.get('no_candidate') else 'UNKNOWN' if v['unknown'] else 'AMBIGUOUS' if v['ambiguous'] else v['outcomes'][0]['reason'],
                'net_point':v['lower'] if not v['unknown'] and not v['ambiguous'] else None,'net_lower':v['lower'] if not v['unknown'] else None,'net_upper':v['upper'] if not v['unknown'] else None,
                'possible_reasons':';'.join(e['reason'] for e in v['outcomes']),'latest_or_censor_utc':datetime.fromtimestamp(v['latest_us']/1e6,timezone.utc).isoformat(),'data_end_us':v['data_end_us']}
            for window in [30,45]:
                possible=[];end=open_us(r)+window*60000000
                for e in v['outcomes']:
                    if e['event']['possible']['lo']<end:possible.append(e['reason'])
                if v['unknown'] or any((e['event']['definite']or e['event']['possible'])['hi']>=end for e in v['outcomes']):possible.append('OPEN')
                q['possible_status_'+str(window)]=';'.join(sorted(set(possible))) if not v.get('no_candidate') else 'NO_CONFIG'
            trade_rows.append(q)
            if v['unknown']:unknown.append({'model':model,'id':r['id'],'symbol':r['symbol'],'reason':'NO_QUALIFIED_CONFIG' if v.get('no_candidate') else 'NO_CONFIRMED_EXIT_BY_AVAILABLE_DATA_CUTOFF','planned_SL_loss':-net(r,v['sl_price']) if v.get('sl_price') else None})
    common=[r for r in rows if all(not out[k][r['id']].get('no_candidate') for k in models)]
    diag={'same_configured_sample_n':len(common),'same_configured_sample':{k:stats(common,out[k]) for k in ['current']+models},'portfolio_controls':{}}
    final_cut=max(v['data_end_us'] for v in out['A'].values())
    for kind in ['current']+models:
        values=out[kind];configured=[r for r in rows if not values[r['id']].get('no_candidate')];events=[];pair_events=collections.defaultdict(list)
        for r in configured:
            v=values[r['id']];end=final_cut+1 if v['unknown'] else v['latest_us']
            for dest in [events,pair_events[r['symbol']]]:dest.extend([(open_us(r),1),(end,-1)])
        def peak(events):
            n=high=0
            for t,delta in sorted(events,key=lambda x:(x[0],x[1])):n+=delta;high=max(n,high)
            return high
        active=[];accepted=[];skipped=[]
        for r in sorted(configured,key=lambda r:(open_us(r),r['id'])):
            active=[(i,end) for i,end in active if end>open_us(r)]
            reason='ONE_OPEN_PER_PAIR' if any(byid[i]['symbol']==r['symbol'] for i,end in active) else 'GLOBAL15' if len(active)>=15 else None
            if reason:skipped.append({'id':r['id'],'reason':reason})
            else:
                accepted.append(r);v=values[r['id']];active.append((r['id'],final_cut+1 if v['unknown'] else v['latest_us']))
        printed=[r for r in configured if values[r['id']].get('print_resolved')]
        diag['portfolio_controls'][kind]={'configured_n':len(configured),'no_config_n':533-len(configured),'max_OPEN_late_timing':peak(events),'max_same_pair_late_timing':max((peak(x) for x in pair_events.values()),default=0),
            'accepted_n':len(accepted),'accepted_ids':[r['id'] for r in accepted],'skipped':skipped,'metrics':stats(accepted,values),
            'matched_print_fill':{'n':len(printed),'ideal_net':sum(values[r['id']]['lower'] for r in printed),'first_print_net':sum(values[r['id']]['outcomes'][0]['first_print_net'] for r in printed)},
            'note':'Synthetic fixed-Entry gate with later-bound exit times and unknown positions never released. Not a new-signal portfolio backtest.'}
    # Risk and cost floor implied by each actual frozen ATR/Entry combination.
    fee_floor=[]
    for symbol in sorted({r['symbol'] for r in rows}):
        rr=[r for r in rows if r['symbol']==symbol];ks=[r['fill']*(2*.00036/(1-.00036) if r['side']=='long' else 2*.00036/(1+.00036))/r['atr_price'] for r in rr]
        fee_floor.append({'symbol':symbol,'n':len(rr),'raw_break_even_kTP_min':min(ks),'raw_break_even_kTP_median':float(np.median(ks)),'raw_break_even_kTP_max':max(ks),'note':'Before tick rounding, base7.2bps.'})
    nonpositive_TP=[];exit_days=[]
    for kind in ['current']+models:
        buckets=collections.defaultdict(float)
        for r in rows:
            v=out[kind][r['id']]
            if v['unknown']:continue
            e=min(v['outcomes'],key=lambda x:x['net']);event=e['event']['definite']or e['event']['possible'];day=datetime.fromtimestamp(event['hi']/1e6,timezone.utc).date().isoformat()
            buckets[(r['symbol'],day)]+=e['net']
            if kind=='current' and len(v['outcomes'])==1 and e['reason']=='TP' and e['net']<=0:nonpositive_TP.append({'id':r['id'],'symbol':r['symbol'],'Net':e['net'],'entry':r['fill'],'exit':e['price'],'reason':'TP_GROSS_PROFIT_NOT_ENOUGH_FOR_FEES'})
        for (symbol,day),net0 in buckets.items():exit_days.append({'symbol':symbol,'model':kind,'Exit_day_UTC_upper_event_time':day,'net_lower_known':net0})
    diag['current_nonpositive_TP']={'n':len(nonpositive_TP),'counts_by_pair':dict(collections.Counter(r['symbol'] for r in nonpositive_TP))}
    csvsave('current_TP_not_covering_fees.csv',nonpositive_TP);csvsave('daily_realized_profit.csv',exit_days)
    csvsave('pair_configuration.csv',pair_rows);save('pair_configuration.json',pair_rows);csvsave('trade_outcomes.csv',trade_rows);csvsave('unknown_outcomes.csv',unknown);csvsave('chronological_validation.csv',validation);csvsave('neighbors_10pct.csv',neighbors);csvsave('long_short_results.csv',sides);csvsave('chronological_thirds.csv',periods);csvsave('daily_profit.csv',daily);csvsave('fee_floor_ATR.csv',fee_floor);save('diagnostics.json',diag)
    save('candidate_parameters.json',{'research_only':True,'apply_automatically':False,'TIME30':False,'fee_bps':7.2,'variants':{k:{p['symbol']:({'k_tp':str(p['models'][k]['config'][0]),'k_sl':str(p['models'][k]['config'][1])} if p['models'][k] else None) for p in data['pairs']} for k in models}})
    print('Exported all533 x',len(out),'models; comparable configured sample',len(common))
if __name__=='__main__':main()
