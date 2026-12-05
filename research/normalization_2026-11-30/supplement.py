"""Frozen-unit drift, breakout-policy stress labels and descriptive trade links."""
from pathlib import Path
import gzip,json
import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from study import OUT,PAIRS,MODELS,ms,save,decode


def main():
    candidates=json.loads(gzip.decompress((OUT/'candidate_events.json.gz').read_bytes()))
    market=json.loads((OUT/'market_comparison.json').read_text(encoding='utf-8'))
    result=json.loads((OUT/'candidate_comparison.json').read_text(encoding='utf-8'))
    trades=json.loads((OUT/'trade_analysis.json').read_text(encoding='utf-8'))
    snapshot=json.loads(sorted(OUT.glob('database_snapshot_*.json'))[-1].read_text(encoding='utf-8'))
    frames={s:pd.read_pickle(OUT/f'features_{s}.pkl.gz',compression='gzip') for s in PAIRS}
    threshold=next(r['threshold'] for r in result['summary'] if r['model']=='ATR14' and r['split']=='train')
    selected=[r for r in candidates if r['confirmed_ms']>=market['holdout_start_ms'] and r['evaluation_end_ms']<=market['end_ms'] and r['reaction_bps']/r['ATR14']>=threshold]
    policies=[]
    for model in ['fixed20']+['ATR14','ATR42','STD48','MedTR48','Q80TR7d','GeoATRMed']:
        for k in ([1] if model=='fixed20' else [.25,.5,1.]):
            for closes in (2,3):
                triggers=reclaimed=sustained=censored=0
                for r in selected:
                    f=frames[r['symbol']];i=r['index'];level=r['level'];path=f.close.iloc[i+4:i+52].to_numpy()
                    buffer=20 if model=='fixed20' else k*r[model]
                    beyond=path<level*(1-buffer/10000) if r['side']=='support' else path>level*(1+buffer/10000)
                    hit=np.flatnonzero(np.convolve(beyond.astype(int),np.ones(closes,dtype=int),'valid')==closes)
                    if len(hit)==0:continue
                    end=int(hit[0])+closes-1
                    if end+12>=len(path):censored+=1;continue
                    future=path[end+1:end+13]
                    raw=future<level if r['side']=='support' else future>level
                    triggers+=1;reclaimed+=int(np.any(~raw));sustained+=int(raw.sum()>=9)
                policies.append({'scale':model,'k':k,'consecutive_closes':closes,'candidate_set_n':len(selected),
                                 'fully_observed_triggers':triggers,'late_triggers_censored':censored,
                                 'reclaimed_at_least_one_close_next_hour_rate':reclaimed/triggers if triggers else None,
                                 'at_least_9_of12_closes_broken_side_next_hour_rate':sustained/triggers if triggers else None})
    drift=[]
    for model in MODELS[1:]:
        ratios=[]
        for r in candidates:
            if r['confirmed_ms']<market['holdout_start_ms'] or r['evaluation_end_ms']>market['end_ms']:continue
            f=frames[r['symbol']];ratios.append(float(f[model].iloc[r['index']+3])/r[model])
        trade_ratios=[]
        for r in trades['trades']:
            if not r['metadata_present']:continue
            f=frames[r['symbol']];j=int(np.searchsorted(f.end_ms.to_numpy(),ms(r['opened_at']),side='right')-1)
            trade_ratios.append(float(f[model].iloc[j])/r['unit_bps'][model])
        drift.append({'model':model,'pivot_to_confirm_unit_ratio_median':np.median(ratios),
                      'pivot_to_confirm_unit_ratio_p90':np.quantile(ratios,.9),
                      'pivot_to_confirm_change_over20pct':np.mean(np.abs(np.array(ratios)-1)>.2),
                      'scenario_to_entry_unit_ratio_p10':np.quantile(trade_ratios,.1),
                      'scenario_to_entry_unit_ratio_p90':np.quantile(trade_ratios,.9),
                      'scenario_to_entry_change_over20pct':np.mean(np.abs(np.array(trade_ratios)-1)>.2),
                      'scenario_to_entry_max_ratio':max(trade_ratios)})
    links=[]
    for model in ('ATR14','MedTR48','GeoATRMed'):
        for feature in ('p1_wall_bps_db','p2_from_p1_bps_db','wall_level_bps_db'):
            g=[r for r in trades['trades'] if r['metadata_present'] and r['normalised'][model][feature] is not None]
            x=np.array([r['normalised'][model][feature] for r in g])
            for outcome in ('mfe_bps_db','mae_bps_db'):
                y=np.array([r['normalised'][model][outcome] for r in g])
                links.append({'model':model,'feature':feature,'outcome':outcome,'n':len(g),
                              'spearman':spearmanr(x,y).statistic})
    depth=[]
    for r in trades['trades']:
        if not r['metadata_present']:continue
        depth.append({'id':r['id'],'symbol':r['symbol'],
          'description':'Bounds from fully inside vs covering 1m candles; not recorded maximum tick penetration',
          'bounds':{m:{'lower_VU':r.get('preentry_depth_lower_bps_candles')/r['unit_bps'][m] if r.get('preentry_depth_lower_bps_candles') is not None else None,
                       'upper_VU':r.get('preentry_depth_upper_bps_candles')/r['unit_bps'][m] if r.get('preentry_depth_upper_bps_candles') is not None else None} for m in MODELS[1:]}})
    liquidity=[]
    for r in trades['trades']:
        f=frames[r['symbol']];j=int(np.searchsorted(f.end_ms.to_numpy(),r['unit_anchor_ms'],side='right')-1)
        flow=f.turnover.iloc[max(0,j-47):j+1].median()
        liquidity.append({'id':r['id'],'symbol':r['symbol'],'wall_ratio_db':r['wall_ratio'],
                          'wall_notional_usdt_db':r['wall_notional_usdt'],
                          'wall_div_typical5m_traded_turnover':r['wall_notional_usdt']/flow if flow else None,
                          'warning':'Trade-flow proxy, NOT historical order-book depth or absorption probability'})
    # Paired day resampling compares selected candidate populations, not a
    # causal effect and not a simulated strategy with order-book signals.
    by_day={}
    all_df=pd.DataFrame(candidates)
    hold=(all_df.confirmed_ms>=market['holdout_start_ms'])&(all_df.evaluation_end_ms<=market['end_ms'])
    days=sorted(all_df.loc[hold,'date'].unique())
    for model in MODELS:
        t=next(r['threshold'] for r in result['summary'] if r['model']==model and r['split']=='train')
        g=all_df[hold&(all_df.reaction_bps/all_df[model]>=t)]
        by_day[model]=g.groupby('date').break20_48.agg(['sum','count']).reindex(days,fill_value=0).to_numpy()
    rng=np.random.default_rng(891);contrasts=[]
    for model in MODELS[1:]:
        diffs=[]
        for _ in range(500):
            indices=rng.integers(0,len(days),len(days))
            raw=by_day['bps'][indices].sum(axis=0);alt=by_day[model][indices].sum(axis=0)
            diffs.append(alt[0]/alt[1]-raw[0]/raw[1])
        contrasts.append({'model':model,'minus_bps_break20_4h_difference_day_bootstrap95':np.quantile(diffs,[.025,.975]).tolist(),
                          'warning':'Different selected events, descriptive population contrast only'})
    runtime=snapshot['runtime_state'][0]
    open_entry_fees=sum(float(r['entry_fee_usdt'] or 0) for r in snapshot['virtual_trades'] if r['status']=='open')
    cash_proxy=float(runtime['initial_balance_usdt'])+trades['metrics']['all']['net_usdt']-open_entry_fees
    save('supplement.json',{'breakout_policy':policies,'unit_drift':drift,'feature_excursion_links':links,
                           'penetration_bounds':depth,'liquidity_proxies':liquidity,'candidate_population_contrasts':contrasts,
                           'cash_reconciliation':{'runtime_balance_usdt':float(runtime['balance_usdt']),
                              'initial_plus_closed_net_minus_open_entry_fees':cash_proxy,
                              'difference':float(runtime['balance_usdt'])-cash_proxy}})
    print('supplement: frozen-unit drift, 38 breakout policies, bounds and liquidity proxies saved')


if __name__=='__main__':main()
