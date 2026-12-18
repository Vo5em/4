from support import *
import collections
def main():
    data=load('results.json');rows=load('inputs.json');byid={r['id']:r for r in rows};out={k:{int(i):v for i,v in vv.items()} for k,vv in json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes())).items()};atr={r['symbol']:r for r in load('ATR_summary.json')}
    main_rows=[];validation=[];neighbors=[];daily=[];sides=[];trade_rows=[];unknown=[];summary=[];diagnostics={'portfolio_controls':{},'common_samples':{}}
    for pair in data['pairs']:
        a=atr[pair['symbol']];rr=[r for r in rows if r['symbol']==pair['symbol']]
        for variant in pair['variants']:
            cap=variant['cap_bps'];model=variant['model'];v=variant['selection'];fw=variant['validation'];key=model+'_'+str(cap)
            row={'symbol':pair['symbol'],'n':pair['n'],'mean_ATR_bps':a['mean_ATR_bps'],'median_ATR_bps':a['median_ATR_bps'],'model':model,'TP_CAP_BPS':cap,
                'k_tp':None,'k_sl':None,'stable_eligible':False,'status':'NO_FEASIBLE_CONFIG','Net':None,'Net_upper':None,'Net_without_best':None,'Net_without_top3':None,'top3_share_positive':None,
                'WR':None,'PF':None,'mean_net':None,'TP':None,'SL':None,'UNKNOWN_market':0,'DD_Entry':None,'max_losing_streak':None,'closed15':None,'closed30':None,'closed45':None,'after45':None,
                'max_SL_loss':None,'max_actual_TP_bps':None,'min_actual_TP_bps':None,'cap_binding_n':None,'inward_tick_adjustment_n':None,
                'positive_profit_share30':None,'positive_profit_share45':None,'positive_profit_share_late45':None,'net30':None,'net45':None,'net_late45':None,
                'late_n':pair['late_n'],'late_Net_known':fw['late_metrics']['lower']['net'] if fw else None,'late_UNKNOWN':fw['late_metrics']['unknown_market_n'] if fw else None,
                'late_cap_violations':fw['late_cap_violation_n'] if fw else None,'late_max_SL_loss':fw['late_max_SL_loss'] if fw else None,'small_sample':pair['small_sample']}
            if v:
                m=v['metrics'];l=m['lower'];row.update(k_tp=v['config'][0],k_sl=v['config'][1],stable_eligible=v['stable_eligible'],status='STABLE_IN_SAMPLE_ONLY' if v['stable_eligible'] else 'FAILED_STABILITY',Net=l['net'],Net_upper=m['upper']['net'],
                    Net_without_best=l['without_best_trade_net'],Net_without_top3=l['without_top3_positive_net'],top3_share_positive=l['top3_share_positive'],WR=l['WR'],PF=l['PF'],mean_net=l['mean_net'],TP=l['TP'],SL=l['SL'],UNKNOWN_market=m['unknown_market_n'],
                    DD_Entry=l['drawdown_entry_order'],max_losing_streak=l['max_losing_streak'],closed15=m['closed_15']['lower'],closed30=m['closed_30']['lower'],closed45=m['closed_45']['lower'],after45=l['after45_count'],
                    max_SL_loss=v['max_SL_loss'],max_actual_TP_bps=v['max_actual_TP_bps'],min_actual_TP_bps=v['min_actual_TP_bps'],cap_binding_n=v['cap_binding_n'],inward_tick_adjustment_n=v['inward_tick_adjustment_n'],
                    positive_profit_share30=l['positive_profit_share']['30'],positive_profit_share45=l['positive_profit_share']['45'],positive_profit_share_late45=l['positive_profit_share_late45'],
                    net30=l['net_early']['30'],net45=l['net_early']['45'],net_late45=l['late45_net_known'])
                for n in v['neighbors']:neighbors.append({'symbol':pair['symbol'],'model':model,'cap_bps':cap,'k_tp':n['config'][0],'k_sl':n['config'][1],'known_n':n['metrics']['known'],'UNKNOWN_market':n['metrics']['unknown_market_n'],'net_known_lower':n['metrics']['lower']['net'],'net_known_upper':n['metrics']['upper']['net'],'max_SL_loss':n['max_SL_loss'],'cap_violation_n':n['cap_violation_n'],'nonpositive_TP_n':n['nonpositive_TP_n']})
                for day,pnl in l['day_net'].items():daily.append({'symbol':pair['symbol'],'model':model,'cap_bps':cap,'Entry_day_UTC':day,'net_lower':pnl})
                for side in ['long','short']:
                    subset=[r for r in rr if r['side']==side];sm=stats(subset,out[key]);sides.append({'symbol':pair['symbol'],'model':model,'cap_bps':cap,'side':side,'n':len(subset),'Net':sm['lower']['net'],'known_n':sm['known']})
            main_rows.append(row)
            validation.append({'symbol':pair['symbol'],'model':model,'cap_bps':cap,'train_n':pair['train_n'],'late_n':pair['late_n'],'purged_n':len(pair['purged_ids']),
                'k_tp':fw['config'][0] if fw else None,'k_sl':fw['config'][1] if fw else None,'training_Net':fw['training_metrics']['lower']['net'] if fw else None,'training_trim3_Net':fw['training_metrics']['lower']['without_top3_positive_net'] if fw else None,
                'late_Net_lower_known':fw['late_metrics']['lower']['net'] if fw else None,'late_Net_upper_known':fw['late_metrics']['upper']['net'] if fw else None,'late_known_n':fw['late_metrics']['known'] if fw else 0,'late_UNKNOWN_market':fw['late_metrics']['unknown_market_n'] if fw else 0,
                'NO_TRAIN_CANDIDATE':0 if fw else pair['late_n'],'late_cap_violation_n':fw['late_cap_violation_n'] if fw else None,'late_max_TP_bps':fw['late_max_TP_bps'] if fw else None,
                'late_max_SL_loss':fw['late_max_SL_loss'] if fw else None,'late_SL_risk_exceeds30':fw['late_SL_risk_exceeds30'] if fw else None,'late_nonpositive_TP_n':fw['late_nonpositive_TP_n'] if fw else None})
    for key,values in out.items():
        for r in rows:
            v=values[r['id']];g=v.get('cap_geometry') or {};no_cfg=v.get('no_candidate',False)
            trade_rows.append({'model_key':key,'id':r['id'],'symbol':r['symbol'],'side':r['side'],'opened_at':r['opened_at'],'entry':r['fill'],'ATR_source':r['atr_source'],'ATR_price':r['atr_price'],'TP':v.get('tp_price'),'SL':v.get('sl_price'),
                'actual_TP_bps':g.get('actual_TP_bps'),'cap_ok':g.get('cap_ok'),'cap_binding':g.get('binding'),'inward_tick_adjusted':g.get('inner_tick_adjusted'),
                'status':'NO_FEASIBLE_CONFIG' if no_cfg else 'UNKNOWN' if v['unknown'] else 'AMBIGUOUS' if v['ambiguous'] else v['outcomes'][0]['reason'],
                'net_point':v['lower'] if not v['unknown'] and not v['ambiguous'] else None,'net_lower':v['lower'] if not v['unknown'] else None,'net_upper':v['upper'] if not v['unknown'] else None,
                'latest_or_censor_utc':datetime.fromtimestamp(v['latest_us']/1e6,timezone.utc).isoformat(),'data_end_us':v['data_end_us']})
            if v['unknown']:unknown.append({'model_key':key,'id':r['id'],'symbol':r['symbol'],'reason':'NO_FEASIBLE_CONFIG' if no_cfg else 'NO_CONFIRMED_EXIT_BY_DATA_CUTOFF','planned_SL_loss':-net(r,v['sl_price']) if v.get('sl_price') else None})
    caps=load('protocol.json')['caps_bps'];lateids={i for p in data['pairs'] for i in p['late_ids']};last=max(v['data_end_us'] for v in out['dynamic_100'].values())
    for model in ['dynamic','fixed']:
        keys=[model+'_'+str(c) for c in caps];common=[r for r in rows if all(not out[k][r['id']].get('no_candidate') for k in keys)]
        diagnostics['common_samples'][model]={'n':len(common),'ids':[r['id'] for r in common],'caps':{str(c):stats(common,out[model+'_'+str(c)]) for c in caps}}
        common_late=[r for r in rows if r['id'] in lateids and all(not out['train_'+k][r['id']].get('no_candidate') for k in keys)]
        diagnostics['common_samples']['late_'+model]={'n':len(common_late),'ids':[r['id'] for r in common_late],'caps':{str(c):stats(common_late,out['train_'+model+'_'+str(c)]) for c in caps}}
        for cap in caps:
            key=model+'_'+str(cap);m=data['summary'][key];selected=[p for p in data['pairs'] if next(v for v in p['variants'] if v['model']==model and v['cap_bps']==cap)['selection']]
            variant=lambda p:next(v for v in p['variants'] if v['model']==model and v['cap_bps']==cap)
            eligible=[p['symbol'] for p in selected if variant(p)['selection']['stable_eligible']]
            nofit=[p['symbol'] for p in data['pairs'] if not variant(p)['selection']];failed=[p['symbol'] for p in selected if not variant(p)['selection']['stable_eligible']]
            late=data['summary']['late_'+key];fw=[variant(p)['validation'] for p in data['pairs'] if variant(p)['validation']]
            l=m['lower'];summary.append({'model':model,'cap_bps':cap,'n_all':533,'known_n':m['known'],'NO_CONFIG_n':m['no_candidate_n'],'UNKNOWN_market_n':m['unknown_market_n'],'full_Net':m['full_net_lower'],'known_Net_lower':l['net'],'known_Net_upper':m['upper']['net'],
                'Net_without_best':l['without_best_trade_net'],'Net_without_global_top3':l['without_top3_positive_net'],'sum_pair_trim3_scores':sum(variant(p)['selection']['metrics']['lower']['without_top3_positive_net'] for p in selected),
                'stable_pairs_n':len(eligible),'stable_pairs':';'.join(eligible),'failed_pairs':';'.join(failed),'no_feasible_pairs':';'.join(nofit),
                'top3_share_positive':l['top3_share_positive'],'WR':l['WR'],'PF':l['PF'],'DD_Entry':l['drawdown_entry_order'],'max_losing_streak':l['max_losing_streak'],
                'closed15':m['closed_15']['lower'],'closed30':m['closed_30']['lower'],'closed45':m['closed_45']['lower'],'after45':l['after45_count'],'TP':l['TP'],'SL':l['SL'],
                'positive_profit_share30':l['positive_profit_share']['30'],'positive_profit_share45':l['positive_profit_share']['45'],'positive_profit_share_late45':l['positive_profit_share_late45'],'net30':l['net_early']['30'],'net45':l['net_early']['45'],'net_late45':l['late45_net_known'],
                'cost_plus1bp_each_side':l['extra_bps_each_side']['1'],'cost_plus2bps_each_side':l['extra_bps_each_side']['2'],
                'late_known_n':late['known'],'late_NO_CONFIG_n':late['no_candidate_n'],'late_UNKNOWN_market_n':late['unknown_market_n'],'late_Net_known':late['lower']['net'],
                'late_cap_violation_n':sum(v['late_cap_violation_n'] for v in fw),'late_risk_violating_pairs':sum(v['late_SL_risk_exceeds30'] for v in fw),'late_nonpositive_TP_n':sum(v['late_nonpositive_TP_n'] for v in fw)})
            configured=[r for r in rows if not out[key][r['id']].get('no_candidate')];events=[];perpair=collections.defaultdict(list)
            for r in configured:
                v=out[key][r['id']];end=last+1 if v['unknown'] else v['latest_us']
                for ev in [events,perpair[r['symbol']]]:ev.extend([(open_us(r),1),(end,-1)])
            def peak(events):
                active=high=0
                for t,delta in sorted(events,key=lambda x:(x[0],x[1])):active+=delta;high=max(active,high)
                return high
            accepted=[];active=[];skipped=[]
            for r in sorted(configured,key=lambda x:(open_us(x),x['id'])):
                active=[(i,end) for i,end in active if end>open_us(r)]
                reason='ONE_OPEN_PER_PAIR' if any(byid[i]['symbol']==r['symbol'] for i,end in active) else 'GLOBAL15' if len(active)>=15 else None
                if reason:skipped.append({'id':r['id'],'reason':reason})
                else:
                    accepted.append(r);v=out[key][r['id']];active.append((r['id'],last+1 if v['unknown'] else v['latest_us']))
            diagnostics['portfolio_controls'][key]={'configured_n':len(configured),'max_OPEN_late_timing':peak(events),'max_same_pair_late_timing':max((peak(x) for x in perpair.values()),default=0),'accepted_n':len(accepted),'accepted_ids':[r['id'] for r in accepted],'skipped':skipped,'metrics':stats(accepted,out[key]),'note':'Fixed-Entry synthetic gate, not regenerated signals or full portfolio backtest.'}
    # Do not let failed training fits masquerade as proposed trading policies.
    # This qualification uses ONLY early Net/trim scores, never late profit.
    diagnostics['stable_training_late']={};qualified_sets={}
    for model in ['dynamic','fixed']:
        for cap in caps:
            key=model+'_'+str(cap);qualified=[];late_rows=[];capbad=feebad=riskbad=0
            for pair in data['pairs']:
                fw=next(v for v in pair['variants'] if v['model']==model and v['cap_bps']==cap)['validation']
                if fw and fw['training_metrics']['lower']['net']>0 and fw['training_metrics']['lower']['without_top3_positive_net']>0:
                    qualified.append(pair['symbol']);late_rows.extend(r for r in rows if r['id'] in pair['late_ids']);capbad+=fw['late_cap_violation_n'];feebad+=fw['late_nonpositive_TP_n'];riskbad+=int(fw['late_SL_risk_exceeds30'])
            qualified_sets[key]={r['id'] for r in late_rows}
            diagnostics['stable_training_late'][key]={'qualified_pairs':qualified,'n_late':len(late_rows),'metrics':stats(late_rows,out['train_'+key]),'late_cap_violation_n':capbad,'late_nonpositive_TP_n':feebad,'late_risk_violating_pairs':riskbad,
                'note':'Pairs selected solely by positive early full and top3-trimmed Net; all their late Entries retained, including losses.'}
        common_ids=set.intersection(*(qualified_sets[model+'_'+str(cap)] for cap in caps));common=[r for r in rows if r['id'] in common_ids]
        diagnostics['common_samples']['qualified_late_'+model]={'n':len(common),'ids':sorted(common_ids),'caps':{str(cap):stats(common,out['train_'+model+'_'+str(cap)]) for cap in caps}}
    csvsave('pair_configuration.csv',main_rows);save('pair_configuration.json',main_rows);csvsave('chronological_validation.csv',validation);csvsave('neighbors_10pct.csv',neighbors);csvsave('trade_outcomes.csv',trade_rows);csvsave('unknown_outcomes.csv',unknown);csvsave('daily_profit.csv',daily);csvsave('long_short_results.csv',sides);csvsave('portfolio_comparison.csv',summary);save('portfolio_comparison.json',summary);save('diagnostics.json',diagnostics)
    save('candidate_parameters.json',{'research_only':True,'apply_automatically':False,'TIME30':False,'fee_bps':7.2,'variants':{model:{str(cap):{p['symbol']:({'k_tp':str(variant['selection']['config'][0]),'k_sl':str(variant['selection']['config'][1]),'stable_in_sample':variant['selection']['stable_eligible']} if variant['selection'] else None) for p in data['pairs'] for variant in p['variants'] if variant['cap_bps']==cap and variant['model']==model} for cap in caps} for model in ['dynamic','fixed']}})
    print(json.dumps({x['cap_bps']:{'Net533':x['full_Net'],'stable_pairs':x['stable_pairs_n'],'late_known':x['late_known_n'],'late_Net':x['late_Net_known'],'late_risk_violating_pairs':x['late_risk_violating_pairs']} for x in summary if x['model']=='dynamic'}))
if __name__=='__main__':main()
