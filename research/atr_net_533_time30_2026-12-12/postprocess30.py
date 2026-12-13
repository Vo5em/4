"""Export all fixed Entries, uncertainty, costs and synthetic capacity controls."""
import json,gzip,collections
from datetime import datetime,timezone
from optimize30 import read,save,csvsave
from engine30 import OUT,OLD,metrics
from acquire_tapes import open_us
def main():
    data=read(OUT/'results.json');rows=read(OUT/'inputs.json');byid={r['id']:r for r in rows}
    values={m:{int(k):v for k,v in vv.items()} for m,vv in json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes())).items()}
    pair_rows=[];trades=[];unknown=[];stability=[];late=[];risk=[];diag={'models':{}}
    for pair in sorted(data['pairs'],key=lambda x:x['models']['optimized']['metrics']['lower']['net'],reverse=True):
        m=pair['models'];b=m['optimized'];mtr=b['metrics'];lo=mtr['lower'];up=mtr['upper'];cfg=b['config']
        pair_rows.append({'symbol':pair['symbol'],'n':pair['n'],'k_tp_current':m['current']['config'][0],'k_sl_current':m['current']['config'][1],
            'k_tp_old48':m['old48_coefficients']['config'][0],'k_sl_old48':m['old48_coefficients']['config'][1],
            'k_tp':cfg[0],'k_sl':cfg[1],'fee_bps':7.2,'hold_seconds':1800,
            'current_net_lower':m['current']['metrics']['lower']['net'],'current_net_upper':m['current']['metrics']['upper']['net'],
            'old48_coeff_net30_lower':m['old48_coefficients']['metrics']['lower']['net'],'old48_coeff_net30_upper':m['old48_coefficients']['metrics']['upper']['net'],
            'optimized_net_lower':lo['net'],'optimized_net_upper':up['net'],'unknown_n':mtr['unknown_n'],'ambiguous_n':mtr['ambiguous_n'],
            'wins_lower_case':lo['wins'],'losses_lower_case':lo['losses'],'WR_lower_case':lo['WR'],'PF_lower_case':lo['PF'],
            'mean_net_lower_case':lo['mean_net'],'mean_win_lower_case':lo['mean_win'],'mean_loss_lower_case':lo['mean_loss'],
            'DD_entry_order_lower_case':lo['drawdown_entry_order'],'mean_duration_seconds_lower_case':lo['mean_duration_seconds'],
            'median_duration_seconds_lower_case':lo['median_duration_seconds'],'TP_lower_case':lo['TP'],'SL_lower_case':lo['SL'],'TIME30_lower_case':lo['TIME30'],
            'late_train_fit_net_lower':m['forward']['late_metrics']['lower']['net'] if pair['forward_individual_fit'] else None,
            'late_train_fit_net_upper':m['forward']['late_metrics']['upper']['net'] if pair['forward_individual_fit'] else None,
            'late_unknown_n':m['forward']['late_metrics']['unknown_n'],'max_SL_net_loss':b['max_SL_net_loss'],
            'small_sample':pair['small_sample'],'boundary':b['boundary'],'research_only':True,'apply_automatically':False})
        for model in ['optimized','robust','risk30','complete_only','point_only']:
            if model not in m:continue
            t=m[model];l=t['metrics']['lower'];neighbors=pair['neighbors'].get(model,[])
            stability.append({'symbol':pair['symbol'],'model':model,'k_tp':t['config'][0],'k_sl':t['config'][1],
                'net_lower':l['net'],'net_upper':t['metrics']['upper']['net'],'unknown_n':t['metrics']['unknown_n'],
                'without_best_trade_net':l['without_best_trade_net'],'without_top3_positive_net':l['without_top3_positive_net'],
                'top3_share_positive':l['top3_share_positive'],'profitable_days_UTC_Entry':l['profitable_days'],
                'losing_days_UTC_Entry':l['losing_days'],'max_losing_streak':l['max_losing_streak'],
                'positive_only_with_best_trade':l['net']>0 and l['without_best_trade_net']<=0,
                'positive_only_with_top3':l['net']>0 and l['without_top3_positive_net']<=0,
                'neighbor_10pct_min_net':min((x['metrics']['lower']['net'] for x in neighbors),default=None),
                'neighbor_10pct_max_net':max((x['metrics']['lower']['net'] for x in neighbors),default=None)})
            risk.append({'symbol':pair['symbol'],'model':model,'k_tp':t['config'][0],'k_sl':t['config'][1],
                'max_SL_net_loss':t['max_SL_net_loss'],'exceeds_stake30':t['max_SL_net_loss']>30+1e-9,
                'net_lower':l['net'],'net_upper':t['metrics']['upper']['net'],'unknown_n':t['metrics']['unknown_n']})
        f=m['forward'];cfg=f['config'];holdids=set(pair['late_ids']);rr=[r for r in rows if r['id'] in holdids]
        for model in ['current','old48_coefficients','forward']:
            t=m[model]
            risk.append({'symbol':pair['symbol'],'model':model,'k_tp':t['config'][0],'k_sl':t['config'][1],
                'max_SL_net_loss':t['max_SL_net_loss'],'exceeds_stake30':t['max_SL_net_loss']>30+1e-9,
                'net_lower':t['metrics']['lower']['net'],'net_upper':t['metrics']['upper']['net'],'unknown_n':t['metrics']['unknown_n']})
        matched=[r for r in rr if not values['forward'][r['id']]['unknown'] and not values['current'][r['id']]['unknown']]
        cm=metrics(matched,values['current']);fm=metrics(matched,values['forward'])
        late.append({'symbol':pair['symbol'],'training_n':pair['train_n'],'purged_n':len(pair['purged_ids']),'late_n':pair['late_n'],
            'individually_fitted':pair['forward_individual_fit'],'k_tp':cfg[0] if pair['forward_individual_fit'] else None,
            'k_sl':cfg[1] if pair['forward_individual_fit'] else None,'net_lower':f['late_metrics']['lower']['net'] if pair['forward_individual_fit'] else None,
            'net_upper':f['late_metrics']['upper']['net'] if pair['forward_individual_fit'] else None,'unknown_n':f['late_metrics']['unknown_n'],
            'current_same_late_lower':m['current']['late_metrics']['lower']['net'],'current_same_late_upper':m['current']['late_metrics']['upper']['net'],
            'matched_known_n':len(matched),'matched_known_current_lower':cm['lower']['net'],'matched_known_forward_lower':fm['lower']['net']})
    for model,vv in values.items():
        if len(vv)!=533:continue
        for r in rows:
            v=vv[r['id']];q=v.get('timeout_quote')
            trades.append({'model':model,'id':r['id'],'symbol':r['symbol'],'side':r['side'],'opened_at':r['opened_at'],
                'ATR_price':r['atr_price'],'ATR_source':r['atr_source'],'entry':r['fill'],'tp_price':v['tp_price'],'sl_price':v['sl_price'],
                'deadline_utc':datetime.fromtimestamp(v['deadline_us']/1e6,timezone.utc).isoformat(),
                'decision_seconds_max':1800,'possible_exit_reasons':';'.join(e['reason'] for e in v['outcomes']),
                'net_point':v['lower'] if not v['unknown'] and not v['ambiguous'] else None,
                'net_bound_lower':v['lower'],'net_bound_upper':v['upper'],'unknown':v['unknown'],'ambiguous':v['ambiguous'],
                'duration_min_seconds':(v['earliest_us']-open_us(r))/1e6,'duration_max_seconds':(v['latest_us']-open_us(r))/1e6,
                'timeout_price':q['price'] if q else None,'timeout_source':q['source'] if q else None,'timeout_delay_seconds':q['delay_seconds'] if q else None,
                'unknown_reason':v.get('unknown_reason')})
            if v['unknown']:unknown.append({'model':model,'id':r['id'],'symbol':r['symbol'],'reason':v['unknown_reason'],'net_lower_bound':v['lower'],'net_upper_bound':v['upper']})
        def peak(events):
            n=high=0
            for t,delta in sorted(events,key=lambda x:(x[0],x[1])):n+=delta;high=max(n,high)
            return high
        events=[];perpair=collections.defaultdict(list)
        for r in rows:
            v=vv[r['id']]
            for dest in [events,perpair[r['symbol']]]:dest.extend([(open_us(r),1),(v['latest_us'],-1)])
        gates={}
        for timing in ['earliest_us','latest_us']:
            active=[];accepted=[];skipped=[];uncertain_checks=0
            for r in sorted(rows,key=lambda x:(open_us(x),x['id'])):
                now=open_us(r)
                if any(vv[i]['earliest_us']<=now<vv[i]['latest_us'] for i in active):uncertain_checks+=1
                active=[i for i in active if vv[i][timing]>now]
                reason='ONE_OPEN_PER_PAIR' if any(byid[i]['symbol']==r['symbol'] for i in active) else 'GLOBAL15' if len(active)>=15 else None
                if reason:skipped.append({'id':r['id'],'reason':reason})
                else:accepted.append(r);active.append(r['id'])
            gates[timing]={'accepted_n':len(accepted),'skipped_n':len(skipped),'metrics':metrics(accepted,vv),'skipped':skipped,'accepted_ids':[r['id'] for r in accepted],
                'uncertain_occupancy_checks':uncertain_checks,'note':'Synthetic fixed-Entry scheduling control, not full signal replay. earliest/latest are explicit timing cases, not guaranteed portfolio PnL bounds.'}
        diag['models'][model]={'fixed_entries_n':533,'max_simultaneous_upper_case':peak(events),'max_same_pair_upper_case':max(peak(e) for e in perpair.values()),
            'definite_TIME30_n':sum(len(v['outcomes'])==1 and v['outcomes'][0]['reason']=='TIME30' for v in vv.values()),
            'possible_TIME30_n':sum(any(e['reason']=='TIME30' for e in v['outcomes']) for v in vv.values()),'gating_controls':gates}
    quotes=read(OUT/'timeout_prices.json');delays=[q['delay_seconds'] for q in quotes.values()]
    diag['all_timeout_quotes']={'n':len(quotes),'public_print':sum(q['source']=='public_print' for q in quotes.values()),
        'minute_open':sum(q['source']=='minute_open' for q in quotes.values()),'delayed_n':sum(d>0 for d in delays),'max_delay_seconds':max(delays),
        'mean_delay_seconds':sum(delays)/len(delays)}
    lateids=set(data['training_late_ids']);matched=[r for r in rows if r['id'] in lateids and not values['forward'][r['id']]['unknown'] and not values['current'][r['id']]['unknown']]
    diag['late_same_known']={'n':len(matched),'forward':metrics(matched,values['forward']),'current':metrics(matched,values['current'])}
    scans=json.loads(gzip.decompress((OUT/'search_records.json.gz').read_bytes()))
    diag['optimistic_grid_envelope']={'net':sum(max(r['net_upper'] for r in scans if r['symbol']==p['symbol']) for p in data['pairs']),
        'note':'Sum of best upper bounds per pair across all explored cells, not achievable known PnL or the upper bound of a single jointly selected configuration.'}
    csvsave('pair_configuration.csv',pair_rows);save('pair_configuration.json',pair_rows)
    save('candidate_parameters.json',{'research_only':True,'apply_automatically':False,'hold_seconds':1800,'fee_bps':7.2,
        'objective':'Maximum conservative envelope, unknown outcomes remain intervals.',
        'variants':{model:{p['symbol']:{'k_tp':str(p['models'][model]['config'][0]),'k_sl':str(p['models'][model]['config'][1])} for p in data['pairs'] if model in p['models']} for model in ['optimized','robust','risk30','complete_only','point_only']}})
    csvsave('trade_outcomes.csv',trades);csvsave('unknown_outcomes.csv',unknown);csvsave('stability.csv',stability);csvsave('risk.csv',risk);csvsave('chronological_validation.csv',late)
    save('diagnostics.json',diag)
    print(json.dumps({'timeout_quotes':diag['all_timeout_quotes'],'optimized_overlap':{k:v for k,v in diag['models']['optimized'].items() if k!='gating_controls'},'matched_late_n':len(matched)}))
if __name__=='__main__':main()
