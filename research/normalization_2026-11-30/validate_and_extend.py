"""Independent reproducibility and no-lookahead checks; no bot imports or DB writes."""
import gzip, hashlib, json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from study import OUT, PAIRS, MODELS, features, load, candidate_rows, save, ms


def main():
    snapshot=json.loads(next(OUT.glob('database_snapshot*.json')).read_text())
    manifest=json.loads((OUT/'candle_manifest.json').read_text())
    checks=[]
    for row in manifest['series']:
        p=OUT/'candles'/f"{row['symbol']}_{row['interval_minutes']}m.json.gz"
        assert hashlib.sha256(p.read_bytes()).hexdigest()==row['sha256']
        raw=load(row['symbol'],row['interval_minutes'])
        assert len(raw)==row['rows'] and not row['gaps']
        assert all(b[0]-a[0]==row['interval_minutes']*60000 for a,b in zip(raw,raw[1:]))
    checks.append('29 candle files: SHA256, row counts and regular spacing verified')
    for symbol in ('BTCUSDT','1000PEPEUSDT','OPUSDT'):
        raw=load(symbol,5);full=features(raw)
        for cut in (2300,10000,25000):
            prefix=features(raw[:cut])
            for model in MODELS[1:]:
                np.testing.assert_allclose(prefix[model],full[model].iloc[:cut],equal_nan=True)
        # Replace everything after the anchor, including the pivot itself.
        anchor=2500;changed=[r[:] for r in raw[:2600]]
        for row in changed[anchor:]:
            for k in (1,2,3,4):row[k]*=2
        bumped=features(changed)
        np.testing.assert_allclose(bumped[MODELS].iloc[anchor-1],full[MODELS].iloc[anchor-1])
        # Same candidate and CDF reference when future beyond its label horizon is removed.
        cropped=candidate_rows(features(raw[:2700]),symbol)
        whole=candidate_rows(full.iloc[:3100].copy(),symbol)
        lookup={(r['index'],r['side']):r for r in whole}
        for row in cropped:
            other=lookup[(row['index'],row['side'])]
            for key in ('reaction_bps','reaction_percentile_28d',*MODELS):
                np.testing.assert_allclose(row[key],other[key],equal_nan=True)
    checks.append('3 instruments x 3 truncations: past scales unchanged by future candles')
    checks.append('Pre-pivot units unchanged by a 100% pivot/future price shock')
    checks.append('Candidate reaction, scales and empirical CDF invariant to later-history truncation')
    events=json.loads(gzip.decompress((OUT/'candidate_events.json.gz').read_bytes()))
    assert all(r['confirmed_ms']==r['pivot_end_ms']+900000 and r['reference_cutoff_ms']==r['pivot_end_ms']-300000 for r in events)
    checks.append(f'{len(events)} candidates: exact 3 closed bars and pre-pivot reference cutoff verified')
    root=OUT.parents[1]
    changed=[p for p,h in snapshot['source_sha256'].items() if hashlib.sha256((root/p).read_bytes()).hexdigest()!=h]
    assert not changed
    checks.append(f"All {len(snapshot['source_sha256'])} script/database source hashes unchanged")
    assert snapshot['identity']['read_only']=='on'
    checks.append('Snapshot transaction_read_only=on')
    trades=json.loads((OUT/'trade_analysis.json').read_text())['trades']
    corr=[];bins=[];regimes=[]
    for model in MODELS[1:]:
        for field in ('wall_level_bps_db','p1_wall_bps_db','p2_from_p1_bps_db','preentry_depth_lower_bps_candles','preentry_depth_upper_bps_candles'):
            rows=[r for r in trades if r['metadata_present'] and r.get(field) is not None]
            def x(r):return r[field]/r['unit_bps'][model]
            for outcome in ('net_bps_on_notional','win','mfe_bps_db','mae_bps_db'):
                g=[r for r in rows if r.get(outcome) is not None]
                corr.append({'model':model,'feature':field,'outcome':outcome,'n':len(g),'spearman':spearmanr([x(r) for r in g],[r[outcome] for r in g]).statistic})
            earlier=[x(r) for r in rows if r['descriptive_split']=='earlier70']
            cuts=np.quantile(earlier,[.25,.5,.75])
            for q in range(4):
                g=[r for r in rows if r['descriptive_split']=='later30' and np.searchsorted(cuts,x(r),side='right')==q]
                bins.append({'model':model,'feature':field,'quartile':q+1,'train_cutpoints':cuts,'n':len(g),'win_rate':np.mean([r['win'] for r in g]) if g else None,'net_usdt':sum(r['net_usdt'] for r in g),'mean_mfe_bps':np.mean([r['mfe_bps_db'] for r in g]) if g else None,'mean_mae_bps':np.mean([r['mae_bps_db'] for r in g]) if g else None})
    market=json.loads((OUT/'market_comparison.json').read_text())
    threshold=market['er48_train_q75']
    for split in ('earlier70','later30'):
        for high in (False,True):
            g=[r for r in trades if r['descriptive_split']==split and (r['regime_ER48']>=threshold)==high]
            regimes.append({'split':split,'high_ER48':high,'n':len(g),'net_usdt':sum(r['net_usdt'] for r in g),'win_rate':np.mean([r['win'] for r in g]) if g else None})
    candidate=json.loads((OUT/'candidate_comparison.json').read_text())
    equal_pair=[]
    for model in MODELS+['ReactionCDF28d']:
        group=[r for r in candidate['by_pair'] if r['model']==model and r['n']>0]
        equal_pair.append({'model':model,'pairs':len(group),'equal_pair_mean_break20_4h':np.mean([r['break20_4h'] for r in group])})
    ticks=[]
    for r in snapshot['virtual_trades']:
        if r['status']=='closed':
            tick=float(r['tick_size'] or 0)/float(r['entry_price'])*10000
            ticks.append({'id':r['id'],'symbol':r['symbol'],'entry_tick_bps_db':tick})
    save('extended_analysis.json',{'trade_correlations':corr,'later30_bins':bins,'trade_regimes':regimes,'equal_pair_candidate_labels':equal_pair,'entry_ticks':ticks})
    save('validation.json',{'passed':True,'checks':checks,'source_changed':changed,'production_writes':False})
    print(json.dumps({'passed':True,'checks':checks},indent=2))


if __name__=='__main__':main()
