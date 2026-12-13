"""Export research configurations, exact cohort accounting and diagnostics."""
from pathlib import Path
from datetime import datetime,timezone
import csv,gzip,json
from engine import metrics,net
from acquire_tapes import open_us
OUT=Path(__file__).resolve().parent
def read(name):return json.loads((OUT/name).read_text(encoding='utf-8'))
def write_csv(name,rows,fields=None):
    with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields or list(rows[0]),extrasaction='ignore');w.writeheader();w.writerows(rows)

def main():
    data=read('results.json');s=data['summary'];rows=read('inputs.json');byid={r['id']:r for r in rows}
    results=json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes()))
    results={name:{int(k):v for k,v in values.items()} for name,values in results.items()}
    validation=[];matched_ids=[]
    for pair in data['pairs']:
        rr=[r for r in rows if r['symbol']==pair['symbol'] and r['open_ms']*1000>=pair['holdout_boundary_us']]
        resolved=[r for r in rr if not results['forward'][r['id']]['unknown']]
        matched_current=metrics(resolved,results['current'])
        if pair['forward_individually_fitted']:matched_ids.extend(r['id'] for r in rr if not results['forward'][r['id']]['unknown'])
        validation.append({'symbol':pair['symbol'],'train_n':pair['training_n'],'purged_n':len(pair['purged_ids']),
            'holdout_n':pair['holdout_n'],'individual_train_fit':pair['forward_individually_fitted'],
            'train_kTP':pair['forward_config'][0] if pair['forward_individually_fitted'] else None,
            'train_kSL':pair['forward_config'][1] if pair['forward_individually_fitted'] else None,
            'late_known_n':pair['holdout_forward']['known'],'late_unknown_n':pair['holdout_forward']['unknown'],
            'late_current_lower':pair['holdout_current']['lower']['net'],'late_current_upper':pair['holdout_current']['upper']['net'],
            'late_train_fit_known_net':pair['holdout_forward']['lower']['net'],
            'late_current_same_known_lower':matched_current['lower']['net'],
            'late_current_same_known_upper':matched_current['upper']['net'],
            'late_full_fit_in_sample_net':pair['holdout_full_fit_in_sample']['lower']['net']})
    matched=[r for r in rows if r['id'] in matched_ids]
    extra={'same_resolved_holdout_current':metrics(matched,results['current']),
           'same_resolved_holdout_train_fit':metrics(matched,results['forward']),
           'print_fill_controls':{},'overlap_diagnostics':{},'unknown_outcomes':[]}
    for model in ('current','optimized','forward','scenario_ATR_sensitivity'):
        if model not in results:continue
        values=results[model]
        printed=[r for r in rows if r['id'] in values and values[r['id']].get('print_resolved')]
        extra['print_fill_controls'][model]={'matched_n':len(printed),'ideal_matched_net':sum(values[r['id']]['lower'] for r in printed),
            'first_public_print_matched_net':sum(values[r['id']]['outcomes'][0]['first_print_net'] for r in printed),
            'unavailable_print_n':len(rows)-len(printed)}
        events=[];pair_events={}
        for r in rows:
            if r['id'] not in values:continue
            v=values[r['id']]
            if v['unknown']:
                full_end=open_us(r)+48*3600000000
                reason='RIGHT_CENSORED_AT_PRICE_CUTOFF' if v['latest_us']<full_end else 'NO_CONFIRMED_EXIT_WITHIN_48H'
                extra['unknown_outcomes'].append({'model':model,'id':r['id'],'symbol':r['symbol'],'opened_at':r['opened_at'],'reason':reason})
                continue
            for dest in (events,pair_events.setdefault(r['symbol'],[])):
                dest.extend([(open_us(r),1),(v['latest_us'],-1)])
        def peak(events):
            n=high=0
            for t,delta in sorted(events,key=lambda x:(x[0],x[1])):n+=delta;high=max(high,n)
            return high
        extra['overlap_diagnostics'][model]={'max_simultaneous_virtual_positions':peak(events),
            'max_simultaneous_same_pair':max((peak(v) for v in pair_events.values()),default=0),
            'entries_removed':0,'note':'Diagnostic only: no additional entry filters/gates were applied.'}
    configs=[]
    for p in sorted(data['pairs'],key=lambda x:x['optimized']['lower']['net'],reverse=True):
        m=p['optimized'];c=p['current'];local=[x['metrics']['lower']['net'] for x in p['neighbors_no_refit'] if x['metrics']['unknown']==0]
        rr=[r for r in rows if r['symbol']==p['symbol']]
        risk=max(-net(r,results['optimized'][r['id']]['sl_price']) for r in rr)
        configs.append({'symbol':p['symbol'],'fit_fee_bps':7.2,'selected_n':p['selected_n'],'replay_n':p['replay_input_n'],
            'k_tp':p['optimized_config'][0],'k_sl':p['optimized_config'][1],
            'current_k_tp':p['current_config'][0],'current_k_sl':p['current_config'][1],
            'current_net_lower':c['lower']['net'],'current_net_upper':c['upper']['net'],
            'optimized_net_lower':m['lower']['net'],'optimized_net_upper':m['upper']['net'],
            'gain_vs_current_lower_case':m['lower']['net']-c['lower']['net'],
            'gain_conservative_vs_current_upper':m['lower']['net']-c['upper']['net'],
            'wins':m['lower']['wins'],'losses':m['lower']['losses'],'win_rate':m['lower']['WR'],
            'mean_net_usdt':m['lower']['mean_net'],'max_drawdown_entry_order_usdt':m['lower']['drawdown_entry_order'],
            'unambiguous_n':m['known']-m['ambiguous'],'ambiguous_n':m['ambiguous'],'unknown_n':m['unknown'],
            'train_n':p['training_n'],'late_n':p['holdout_n'],'late_unknown_n':p['holdout_forward']['unknown'],
            'late_train_fit_known_net':p['holdout_forward']['lower']['net'] if p['forward_individually_fitted'] else None,
            'small_sample_warning':p['small_sample_warning'],'coarse_boundary':p['full_fit']['edge_coarse'],
            'max_planned_SL_loss_usdt':p['max_planned_SL_loss_USDT'],
            'max_tick_rounded_SL_net_loss_usdt':risk,
            'neighbor_10pct_min_net':min(local) if local else None,'neighbor_10pct_max_net':max(local) if local else None,
            'ATR_source_note':'85 recorded scenario-frozen +448 Entry-reconstructed across full cohort',
            'research_only':True,'apply_automatically':False})
    write_csv('pair_configuration.csv',configs);write_csv('chronological_validation.csv',validation)
    write_csv('excluded_trades.csv',s['excluded_ATR'],fields=['id','symbol','reason'])
    write_csv('unknown_outcomes.csv',extra['unknown_outcomes'],fields=['model','id','symbol','opened_at','reason'])
    outcome_rows=[]
    for model in ('current','optimized','forward'):
        for r in rows:
            v=results[model][r['id']]
            outcome_rows.append({'model':model,'id':r['id'],'symbol':r['symbol'],'side':r['side'],'opened_at':r['opened_at'],
                'ATR_price':r['atr_price'],'ATR_source':r['atr_source'],'entry_fill':r['fill'],'tp_price':v.get('tp_price'),'sl_price':v.get('sl_price'),
                'net_lower':v.get('lower') if not v['unknown'] else None,'net_upper':v.get('upper') if not v['unknown'] else None,
                'unknown':v['unknown'],'ambiguous':v['ambiguous'],'first_print_resolved':v.get('print_resolved',False),
                'latest_exit_utc':datetime.fromtimestamp(v['latest_us']/1e6,timezone.utc).isoformat(),
                'possible_reasons':';'.join(x['reason'] for x in v['outcomes'])})
    write_csv('trade_outcomes.csv',outcome_rows)
    (OUT/'diagnostics.json').write_text(json.dumps(extra,indent=2),encoding='utf-8')
    (OUT/'pair_configuration.json').write_text(json.dumps(configs,indent=2),encoding='utf-8')
    (OUT/'candidate_parameters.json').write_text(json.dumps({'research_only':True,'roundtrip_fee_bps':7.2,
        'ATR_semantics':'Recorded scenario ATR for85; causal Entry reconstruction for448. Deployment requires separate review.',
        'pairs':{r['symbol']:{'k_tp':str(r['k_tp']),'k_sl':str(r['k_sl'])} for r in configs}},indent=2),encoding='utf-8')
    # Keep the genuinely predeclared search domain as the primary historical
    # holdout. The later boundary expansion saw full-sample boundaries and is
    # therefore an exploratory validation, despite train-only coefficient fits.
    initial=json.loads((OUT/'initial_search_0p05_8/results.json').read_text())
    initial_out=json.loads(gzip.decompress((OUT/'initial_search_0p05_8/selected_outcomes.json.gz').read_bytes()))
    initial_out={name:{int(k):v for k,v in values.items()} for name,values in initial_out.items()}
    primary_rows=[];primary_matched=[];primary_hold=[]
    for pair in initial['pairs']:
        late=[r for r in rows if r['symbol']==pair['symbol'] and r['open_ms']*1000>=pair['holdout_boundary_us']]
        resolved=[r for r in late if not initial_out['forward'][r['id']]['unknown']]
        cm=metrics(resolved,initial_out['current'])
        if pair['forward_individually_fitted']:primary_matched.extend(resolved);primary_hold.extend(late)
        primary_rows.append({'symbol':pair['symbol'],'training_n':pair['training_n'],'purged_n':len(pair['purged_ids']),
            'holdout_n':len(late),'known_n':len(resolved),'unknown_n':len(late)-len(resolved),
            'individual_fit':pair['forward_individually_fitted'],'training_config':pair['forward_config'] if pair['forward_individually_fitted'] else None,
            'current_same_known_net_lower':cm['lower']['net'],'current_same_known_net_upper':cm['upper']['net'],
            'trained_known_net':pair['holdout_forward']['lower']['net'] if pair['forward_individually_fitted'] else None})
    primary={'label':'Predeclared0.05..8 grid + local refinement; chronological train-only, 48h purge. Domain fixed before the initial fit.',
        'pairs':primary_rows,'holdout':metrics(primary_hold,initial_out['forward']),
        'same_known_current':metrics(primary_matched,initial_out['current']),
        'same_known_forward':metrics(primary_matched,initial_out['forward']),
        'warning':'Historical heldout portion, not fresh prospective data. Existing current coefficients had earlier been fitted on65 late-period trades.'}
    (OUT/'primary_validation.json').write_text(json.dumps(primary,indent=2),encoding='utf-8')
    scenario_known=[r for r in rows if r['id'] in results['scenario_ATR_sensitivity'] and not results['scenario_ATR_sensitivity'][r['id']]['unknown']]
    extra['scenario_ATR_same_known']={'n':len(scenario_known),'main_optimized':metrics(scenario_known,results['optimized']),
        'scenario_time_ATR_no_refit':metrics(scenario_known,results['scenario_ATR_sensitivity'])}
    (OUT/'diagnostics.json').write_text(json.dumps(extra,indent=2),encoding='utf-8')
    print(json.dumps({'matched_holdout_n':len(matched),'matched_current':extra['same_resolved_holdout_current']['lower']['net'],
        'matched_forward':extra['same_resolved_holdout_train_fit']['lower']['net'],'overlap_optimized':extra['overlap_diagnostics']['optimized'],
        'unknowns':len(extra['unknown_outcomes'])}))
if __name__=='__main__':main()
