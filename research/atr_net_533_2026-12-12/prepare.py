"""Freeze the 533 IDs and restore causal ATR; no bot/database imports."""
from pathlib import Path
import json,sys,hashlib,collections
ROOT=Path(__file__).resolve().parents[2];OUT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'research/historical_entry_inventory_2026-12-12'))
from audit import load_candles,atr_at,ms

def main():
    selected=json.loads((ROOT/'research/p1_entry_inventory_2026-12-12/eligible_trades.json').read_text(encoding='utf-8'))
    originals={t['key']:t for t in json.loads((ROOT/'research/historical_entry_inventory_2026-12-12/unique_trades.json').read_text(encoding='utf-8'))}
    assert len(selected)==533 and len({r['signal_id'] for r in selected})==533
    series,origins,conflicts=load_candles();rows=[];excluded=[]
    for chosen in selected:
        raw=originals[chosen['original_record_key']]['row'];sc=(raw.get('strategy_metadata')or{}).get('scenario')or{}
        frozen=sc.get('atr_geometry')or(raw.get('strategy_metadata')or{}).get('atr_geometry')
        at_entry=atr_at(series,raw['symbol'],ms(raw['opened_at']),conflicts)
        at_scenario=atr_at(series,raw['symbol'],ms(sc.get('created_at')),conflicts)
        atr=float(frozen['atr_price']) if frozen else at_entry['price'] if at_entry else None
        if atr is None:excluded.append({'id':raw['id'],'symbol':raw['symbol'],'reason':'No causal ATR snapshot or closed-5m reconstruction'})
        r=dict(id=int(raw['id']),signal_id=raw['signal_id'],symbol=raw['symbol'],side=raw['side'],
            fill=float(raw.get('entry_fill_price')or raw['entry_price']),tick=float(raw['tick_size']),
            notional=float(raw['position_notional_usdt']),stake=float(raw['stake_usdt']),leverage=float(raw['leverage']),
            opened_at=raw['opened_at'],closed_at=raw['closed_at'],open_ms=ms(raw['opened_at']),close_ms=ms(raw['closed_at']),
            scenario_at=sc.get('created_at'),atr_price=atr,atr_source='saved_scenario_frozen' if frozen else 'reconstructed_at_Entry_499_closed',
            atr_candle_end=frozen['candle_end'] if frozen else at_entry['bar_end'] if at_entry else None,
            scenario_atr_price=at_scenario['price'] if at_scenario else float(frozen['atr_price']) if frozen else None,
            actual_exit=float(raw['exit_price']),actual_net=float(raw['profit_usdt']),
            actual_tp=float(raw['take_profit']),actual_sl=float(raw['stop_loss']),p1_to_entry_seconds=float(chosen['p1_to_entry_seconds']),
            source=chosen['source'],source_locator=chosen['source_locator'])
        rows.append(r)
    rows.sort(key=lambda r:r['open_ms']);OUT.mkdir(exist_ok=True)
    protocol={'cohort_n':533,'cohort_ids':[r['id'] for r in rows],
        'cohort_sha256':hashlib.sha256((ROOT/'research/p1_entry_inventory_2026-12-12/eligible_trades.json').read_bytes()).hexdigest(),
        'price_cutoff_utc':'2026-12-12T14:08:00+00:00','horizon_hours':48,'roundtrip_fee_bps':7.2,
        'coefficients':[.05,.1,.15,.2,.3,.4,.5,.75,1,1.5,2,2.5,3,4,6,8],
        'refinement_multipliers':[.8,.9,1,1.1,1.2],
        'objective':'Maximize SUM Net lower chronology envelope; require every retained trade to have a resolved horizon outcome. Independently search TP and SL.',
        'fit_scope':'All entries fixed. No additional entry gates or outcome-based sample removal.',
        'ATR_policy':'Recorded scenario-frozen ATR for85; for448 missing snapshots reconstruct RMA14 at Entry from last499 closed5m, min250 continuous. Scenario-time reconstruction is separate sensitivity.',
        'fills':'Primary ideal outward tick-rounded barriers, previous65 convention. First observed public print sensitivity; public trade tape is not the accepted bot LastPrice ticker stream or maker queue proof.',
        'censoring':'No forced 48h close, no old Exit reuse, no zero PnL assignment. Any unresolved row disqualifies a configuration from full-sample point maximum; unknowns still reported.',
        'split':'Per pair chronological first70% train candidates, last30% holdout; purge train entries whose 48h window overlaps first holdout Entry. Fit and local refine only remaining train.',
        'costs':'Maker3.6bps on initial notional + Maker3.6bps on exit notional. Funding/queue/impact unavailable, not invented.',
        'production_changes':False}
    for name,value in [('inputs.json',rows),('protocol.json',protocol),('ATR_unavailable.json',excluded),('ATR_candle_sources.json',origins)]:
        (OUT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    current=json.loads((ROOT/'script/false_breakout_atr_exits.json').read_text(encoding='utf-8'))
    (OUT/'current_configuration.json').write_text(json.dumps(current,indent=2),encoding='utf-8')
    print(json.dumps({'n':len(rows),'ATR_sources':dict(collections.Counter(r['atr_source'] for r in rows)),'missing':len(excluded),
        'max_ATR_fraction':max(r['atr_price']/r['fill'] for r in rows if r['atr_price']),'notionals':dict(collections.Counter(r['notional'] for r in rows))},indent=2))

if __name__=='__main__':main()
