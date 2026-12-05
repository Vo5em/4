"""Use all available later entries without deleting right-censored cases.

Secondary analysis keeps the preselected training center. It does NOT tune on
the additional recent losses or relabel incomplete 24h outcomes as exact.
"""
from collections import defaultdict
from core import *
from optimize_exits import summary


def main():
    primary=read('tp_sl_optimization.json');records=read('tp_sl_replay_records.json.gz');cut=ms(primary['split_at_utc']);out=[]
    for prop in primary['by_pair']:
        symbol=prop['symbol'];base=[r for r in records if r['symbol']==symbol and r['config_id']=='pair_1_1' and r['entry_ms']>=cut and r['split'] not in ['excluded_external_close','excluded_entry_bar_inconsistency']];chosen=prop.get('exploratory_center_not_a_recommendation');alt=[r for r in records if r['symbol']==symbol and chosen and r['config_id']==chosen['id'] and r['entry_ms']>=cut and r['split'] not in ['excluded_external_close','excluded_entry_bar_inconsistency']];byid={r['id']:r for r in base};deltas=[]
        for r in alt:
            b=byid[r['id']];deltas.append({'close_day_utc':r['entry_day_utc'],'net_usdt':r['lower_net']-b['upper_net']})
        neighbors=[]
        if chosen:
            ids={r['config']['id']:r['config'] for r in primary['grid'] if r['symbol']==symbol and r['config']['family']=='individual'}
            for name,c in ids.items():
                if abs(c['i']-chosen['i'])+abs(c['j']-chosen['j'])>1:continue
                rr=[r for r in records if r['symbol']==symbol and r['config_id']==name and r['entry_ms']>=cut and r['split'] not in ['excluded_external_close','excluded_entry_bar_inconsistency']];neighbors.append({'config_id':name,'tp_bps':c['tp'],'sl_bps':c['sl'],**summary(rr)})
        out.append({'symbol':symbol,'current':summary(base),'train_selected_center':summary(alt),'paired_conservative_delta_ci':block_ci(deltas,block=1),'neighborhood_asof':neighbors,'warning':'Secondary all-available holdout. Unresolved 24h/bracket outcomes retained as intervals; no additional tuning. Intrabar and fixed-entry scheduling limitations remain.'})
    save('tp_sl_asof_holdout.json',out)
    base=[r for r in records if r['config_id']=='pair_1_1' and r['split']!='excluded_external_close'];point=[r for r in base if not r['ambiguous'] and not r['right_censored']]
    errors=[r['actual_net']-r['lower_net'] for r in point]
    save('replay_calibration.json',{'n_original_bracket_rows':len(base),'n_unambiguous_minute_threshold_rows':len(point),'actual_minus_threshold_net_median':np.median(errors) if errors else None,'actual_minus_threshold_net_abs_p90':np.quantile(np.abs(errors),.9) if errors else None,'actual_outside_conditional_threshold_range_n':sum(r['actual_net']<r['lower_net']-1e-6 or r['actual_net']>r['upper_net']+1e-6 for r in base),'warning':'These are bounds over candle touch-order possibilities under threshold fills, NOT bounds on the actual ticker/queue/gap execution model. Differences are expected and preclude exact-backtest claims.'})
    print([(r['symbol'],r['current']['n'],r['current']['lower_net'],r['train_selected_center']['lower_net']) for r in out])


if __name__=='__main__':main()
