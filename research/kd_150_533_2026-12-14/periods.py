"""Frozen-parameter historical allocation. NO fitting or optimization here."""
from adapter import *
import collections
def main():
    frozen_sha=sha(OUT/'B_frozen_parameters.json');selected=load('selection_results.json');assert selected['B_parameters_sha256']==frozen_sha
    protocol=load('protocol.json');assert sha(OUT/'A_frozen_parameters.json')==protocol['baseline_A_parameters_sha256'];assert sha(OUT/'A_frozen_outcomes.json.gz')==protocol['baseline_A_outcomes_sha256']
    rows=sorted(load('inputs.json'),key=lambda r:(open_us(r),r['id']));groups=load('period_boundaries.json');A={int(i):v for i,v in json.loads(gzip.decompress((OUT/'A_frozen_outcomes.json.gz').read_bytes())).items()};B={int(i):v for i,v in json.loads(gzip.decompress((OUT/'B_frozen_outcomes.json.gz').read_bytes())).items()};matched=[r for r in rows if not B[r['id']].get('no_candidate')];byid={r['id']:r for r in rows}
    models={'A_all533':(rows,A),'A_matched_to_B':(matched,A),'B_qualified':(matched,B),'B_full_coverage':(rows,B)}
    totals={k:stats(rr,vv) for k,(rr,vv) in models.items()};period_rows=[];pair_periods=[];period_full={};day_rows=[];week_rows=[];entry_calendar=[];trade_rows=[];pair_rows=[];neighbors=[]
    oldcfg=load('A_frozen_parameters.json');newcfg=load('B_frozen_parameters.json')
    def flat(m):
        l=m['lower'];return {'n':m['n'],'known_n':m['known'],'NO_CONFIG_n':m['no_candidate_n'],'UNKNOWN_market_n':m['unknown_market_n'],'TP':l['TP'],'SL':l['SL'],'wins':l['wins'],'losses':l['losses'],'KD':l['KD'],'WR':l['WR'],
            'Net_known_lower':l['net'],'Net_known_upper':m['upper']['net'],'full_Net':m['full_net_lower'],'mean_Net':l['mean_net'],'DD_Entry':l['drawdown_entry_order'],'Net_without_best':l['without_best_trade_net'],'Net_without_top3':l['without_top3_positive_net'],'top3_share_positive':l['top3_share_positive'],
            'closed15':m['closed_15']['lower'],'closed30':m['closed_30']['lower'],'closed45':m['closed_45']['lower'],'after45':l['after45_count'],'mean_duration_seconds':l.get('mean_duration_seconds'),
            'median_duration_seconds':l['median_duration_seconds'],'max_duration_seconds':l['max_duration_seconds'],'Net_extra1bp':l['extra_bps_each_side']['1'] if m['known'] else None,'Net_extra2bps':l['extra_bps_each_side']['2'] if m['known'] else None}
    for model,(rr,values) in models.items():
        period_full[model]=[]
        for g in groups:
            subset=[r for r in rr if r['id'] in g['ids']];m=stats(subset,values);period_full[model].append({'period':g['period'],'metrics':m})
            period_rows.append({'model':model,'period':g['period'],'start_UTC':g['start_UTC'],'end_exclusive_UTC':g['end_exclusive_UTC'],'original_Entry_n':g['n_original'],**flat(m),'parameter_hash':protocol['baseline_A_parameters_sha256'] if model.startswith('A_') else frozen_sha})
        # Actual modeled exit calendars; Entry quarters below still retain full
        # lifetime PnL even if an exit happens after an Entry-quarter boundary.
        buckets=collections.defaultdict(list);entry_buckets=collections.defaultdict(list);exit_periods=collections.defaultdict(list)
        for r in rr:
            v=values[r['id']]
            if v['unknown']:continue
            e=min(v['outcomes'],key=lambda x:x['net']);at=(e['event']['definite']or e['event']['possible'])['hi'];date=datetime.fromtimestamp(at/1e6,timezone.utc);buckets[date.date().isoformat()].append(e['net']);entry_buckets[r['opened_at'][:10]].append(e['net'])
            iso=date.isocalendar();week_rows.append({'model':model,'id':r['id'],'ISO_week':str(iso.year)+'-W'+str(iso.week).zfill(2),'Net':e['net']})
            period=next(g['period'] for g in groups if g['start_us']<=at<g['end_exclusive_us']);exit_periods[period].append(e['net'])
        for day,pn in buckets.items():day_rows.append({'model':model,'Exit_day_UTC':day,'n_closed':len(pn),'Net_lower':sum(pn)})
        for day,pn in entry_buckets.items():entry_calendar.append({'model':model,'Entry_day_UTC':day,'n':len(pn),'Net_lower':sum(pn)})
        totals[model]['realized_exit_periods']={str(i):{'n_closed':len(exit_periods[i]),'Net_lower':sum(exit_periods[i]) if exit_periods[i] else None} for i in range(1,5)}
    weekly=[]
    for model in models:
        for week in sorted({r['ISO_week'] for r in week_rows if r['model']==model}):
            rr=[r for r in week_rows if r['model']==model and r['ISO_week']==week];weekly.append({'model':model,'ISO_week':week,'n_closed':len(rr),'Net_lower':sum(r['Net'] for r in rr)})
    for symbol in sorted(oldcfg):
        rr=[r for r in rows if r['symbol']==symbol];pair=next(p for p in selected['pairs'] if p['symbol']==symbol);am=stats(rr,A);bm=stats(rr,B);sel=pair['selection']
        pair_rows.append({'symbol':symbol,'n_original':len(rr),'status':'ELIGIBLE' if sel else 'Допустимая конфигурация не найдена','B_k_tp':sel['config'][0] if sel else None,'B_k_sl':sel['config'][1] if sel else None,
            'B_wins':bm['lower']['wins'] if sel else None,'B_losses':bm['lower']['losses'] if sel else None,'B_KD':bm['lower']['KD'],'B_WR':bm['lower']['WR'],'B_Net':bm['lower']['net'],'B_Net_upper':bm['upper']['net'],'B_without_top3':bm['lower']['without_top3_positive_net'],'B_DD_Entry':bm['lower']['drawdown_entry_order'],
            'B_max_SL_loss':sel['max_SL_loss'] if sel else None,'B_max_TP_bps':sel['max_actual_TP_bps'] if sel else None,'A_k_tp':oldcfg[symbol]['k_tp'],'A_k_sl':oldcfg[symbol]['k_sl'],'A_KD':am['lower']['KD'],'A_WR':am['lower']['WR'],'A_Net':am['lower']['net'],'A_mean_Net':am['lower']['mean_net'],'A_DD_Entry':am['lower']['drawdown_entry_order'],'small_sample':pair['small_sample'],'searched_cells':pair['searched_cells'],'eligible_cells':pair['eligible_cells']})
        for model,values in [('A_all533',A),('B_full_coverage',B)]:
            for g in groups:
                subset=[r for r in rr if r['id'] in g['ids']];m=stats(subset,values)
                pair_periods.append({'symbol':symbol,'model':model,'period':g['period'],'status':'N=0' if not subset else 'NO_CONFIG' if not sel and model=='B_full_coverage' else 'OBSERVED',**flat(m),'parameter_hash':protocol['baseline_A_parameters_sha256'] if model.startswith('A_') else frozen_sha})
        if sel:
            for v in sel['neighbors']:neighbors.append({'symbol':symbol,'k_tp':v['config'][0],'k_sl':v['config'][1],'all_constraints_pass':v['all_constraints_pass'],'max_SL_loss':v['max_SL_loss'],'min_TP_net':v['min_TP_net'],**flat(v['metrics'])})
    for model,values in [('A',A),('B',B)]:
        for r in rows:
            v=values[r['id']];trade_rows.append({'model':model,'id':r['id'],'symbol':r['symbol'],'side':r['side'],'opened_at':r['opened_at'],'Entry_period':next(g['period'] for g in groups if r['id'] in g['ids']),
                'TP':v.get('tp_price'),'SL':v.get('sl_price'),'status':'NO_ADMISSIBLE_CONFIG' if v.get('no_candidate') else 'UNKNOWN' if v['unknown'] else 'AMBIGUOUS' if v['ambiguous'] else v['outcomes'][0]['reason'],
                'Net_point':v['lower'] if not v['unknown'] and not v['ambiguous'] else None,'Net_lower':v['lower'] if not v['unknown'] else None,'Net_upper':v['upper'] if not v['unknown'] else None,'exit_or_censor_UTC':datetime.fromtimestamp(v['latest_us']/1e6,timezone.utc).isoformat(),'parameter_hash':protocol['baseline_A_parameters_sha256'] if model=='A' else frozen_sha})
    distribution={}
    for model in ['A_all533','A_matched_to_B','B_qualified']:
        q=[p for p in period_rows if p['model']==model and p['known_n']>0];net0=totals[model]['lower']['net'];best=max(q,key=lambda p:p['Net_known_lower']) if q else None;worst=min(q,key=lambda p:p['Net_known_lower']) if q else None;positive=sum(max(0,p['Net_known_lower']) for p in q)
        distribution[model]={'n':totals[model]['n'],'n_observed_periods':len(q),'Net_known':net0,'best_period':best['period'] if best else None,'best_period_Net':best['Net_known_lower'] if best else None,
            'best_period_share_total_Net':best['Net_known_lower']/net0 if best and net0 and net0>0 else None,'best_period_share_positive_period_Net':max(0,best['Net_known_lower'])/positive if best and positive else None,
            'profitable_periods':sum(p['Net_known_lower']>0 for p in q),'losing_periods':sum(p['Net_known_lower']<0 for p in q),'worst_period':worst['period'] if worst else None,'worst_period_Net':worst['Net_known_lower'] if worst else None,
            'Net_without_best_period':net0-best['Net_known_lower'] if best and net0 is not None else None,'Net_without_top3_trades':totals[model]['lower']['without_top3_positive_net']}
    controls={};byid={r['id']:r for r in rows};end=max(v['data_end_us'] for v in A.values())
    for model in ['A_all533','A_matched_to_B','B_qualified']:
        rr,values=models[model];active=[];accepted=[];skipped=[];peaks=0;pair_peaks=collections.defaultdict(int);all_events=[]
        for r in rr:
            v=values[r['id']];all_events.extend([(open_us(r),1,r['symbol']),(end+1 if v['unknown'] else v['latest_us'],-1,r['symbol'])])
        counts=collections.Counter();total=0
        for at,delta,symbol in sorted(all_events,key=lambda x:(x[0],x[1])):total+=delta;counts[symbol]+=delta;peaks=max(peaks,total);pair_peaks[symbol]=max(pair_peaks[symbol],counts[symbol])
        for r in rr:
            active=[(i,at) for i,at in active if at>open_us(r)]
            reason='ONE_OPEN_PER_PAIR' if any(byid[i]['symbol']==r['symbol'] for i,at in active) else 'GLOBAL15' if len(active)>=15 else None
            if reason:skipped.append({'id':r['id'],'reason':reason})
            else:accepted.append(r);v=values[r['id']];active.append((r['id'],end+1 if v['unknown'] else v['latest_us']))
        controls[model]={'original_n':len(rr),'max_simultaneous_fixed_Entries':peaks,'max_simultaneous_same_pair':max(pair_peaks.values(),default=0),'accepted_n':len(accepted),'accepted_ids':[r['id'] for r in accepted],'skipped':skipped,'metrics':stats(accepted,values),'note':'Synthetic gate on fixed historical Entries, later-bound exits; not regenerated signals or full portfolio backtest.'}
    equity=[];balanceA=balanceB=balanceAM=0.;countB=0
    for index,r in enumerate(rows,1):
        av=A[r['id']];bv=B[r['id']];balanceA+=av['lower'];qualified=not bv.get('no_candidate') and not bv['unknown']
        if qualified:balanceB+=bv['lower'];balanceAM+=av['lower'];countB+=1
        equity.append({'Entry_index_all533':index,'id':r['id'],'symbol':r['symbol'],'opened_at':r['opened_at'],'A_Net':av['lower'],'A_cumulative':balanceA,
            'B_status':'QUALIFIED' if qualified else 'NO_CONFIG_OR_UNKNOWN','B_Net':bv['lower'] if qualified else None,'B_known_cumulative':balanceB if qualified else None,'A_matched_cumulative':balanceAM if qualified else None,'n_B_known_so_far':countB})
    csvsave('equity_sequence.csv',equity)
    assert sha(OUT/'B_frozen_parameters.json')==frozen_sha
    save('analysis.json',{'totals':totals,'periods':period_full,'distribution':distribution,'portfolio_controls':controls,'n_qualified':len(matched),'n_no_config':533-len(matched),'no_config_pairs':[p['symbol'] for p in selected['pairs'] if p['selection'] is None],'B_parameters_sha256':frozen_sha})
    csvsave('pair_configuration.csv',pair_rows);save('pair_configuration.json',pair_rows);csvsave('period_comparison.csv',period_rows);csvsave('pair_periods.csv',pair_periods);csvsave('daily_realized_Net.csv',day_rows);csvsave('weekly_realized_Net.csv',weekly);csvsave('daily_Entry_cohorts.csv',entry_calendar);csvsave('trade_outcomes.csv',trade_rows);csvsave('neighbors_10pct.csv',neighbors)
    print(json.dumps({'qualified_n':len(matched),'NO_CONFIG_n':533-len(matched),'B_Net':totals['B_qualified']['lower']['net'],'old_A_all533':totals['A_all533']['lower']['net'],'old_A_matched':totals['A_matched_to_B']['lower']['net'],'B_period_Nets':[x['metrics']['lower']['net'] for x in period_full['B_qualified']]}))
if __name__=='__main__':main()
