"""Independent checks of frozen inputs, accounting, causality and score leakage."""
import unittest,hashlib
from copy import deepcopy
from core import *
from analyze_quality import predict,FEATURES


class ResearchChecks(unittest.TestCase):
    def test_exact_level_fields_and_independent_position_intervals(self):
        for r in snapshot()['virtual_trades']:
            if r['status']=='closed':
                for key in ['historical_level_price','historical_level_type','historical_level_status','historical_level_detected_at','wall_level_distance_bps']:
                    self.assertIsNotNone(r[key])
                self.assertEqual(r['historical_level_status'],'ACTIVE');self.assertTrue((decode(r['strategy_metadata']) or {}).get('scenario'))
        self.assertFalse(read('episodes.json')['same_pair_open_overlap'])

    def test_cohorts_and_user_prefix(self):
        new=read('trades_enriched.json')['closed'];raw=snapshot()['virtual_trades'];self.assertEqual(len(new),54)
        self.assertEqual(len(new),sum(r['status']=='closed' for r in raw));self.assertEqual(sum(r['net_usdt']>0 for r in new[:46]),12)
        self.assertAlmostEqual(sum(r['net_usdt'] for r in new[:46]),-65.93481919,places=7)
        old=read('old_enriched.json');self.assertEqual(len(old),612);self.assertFalse({r['id'] for r in old}&{r['id'] for r in new})
        self.assertTrue(all(ms(r['created_at'])>=ms(RESET) for r in raw))
        raw_status={r['id']:r['status'] for r in raw}
        self.assertTrue(all(r['status']==raw_status[r['id']] for r in read('trades_enriched.json')['all_current']))
        self.assertTrue(all(r['status']=='closed' for r in old))

    def test_money_independent_raw_formula(self):
        for r in snapshot()['virtual_trades']:
            if r['status']!='closed':continue
            e=float(r['entry_fill_price']);x=float(r['exit_price']);n=float(r['position_notional_usdt']);side=1 if r['side']=='long' else -1
            gross=side*n*(x-e)/e;fees=float(r['entry_fee_usdt'])+float(r['exit_fee_usdt']);self.assertAlmostEqual(gross-fees,float(r['profit_usdt']),places=7)
        self.assertLess(abs(read('cash_ledger.json')['difference']),1e-6)
        self.assertAlmostEqual(drawdown([10,-3,-5,2]),8)

    def test_candle_hashes_spacing_snapshot(self):
        for m in read('candle_manifest.json')['series']:
            p=OUT/'candles'/f"{m['symbol']}_{m['interval']}m.json.gz";self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),m['sha256'])
            rows=candles(m['symbol'],m['interval']);self.assertTrue(all(b[0]-a[0]==m['interval']*60000 for a,b in zip(rows,rows[1:])))
            self.assertLessEqual(rows[-1][0]+m['interval']*60000,ms(snapshot()['identity']['snapshot_at']))

    def test_decision_information_cutoffs(self):
        for r in read('old_enriched.json')+read('trades_enriched.json')['closed']:
            self.assertLessEqual(r['decision_last_closed_ms'],r['entry_ms']);self.assertLessEqual(r['feature_last_closed_ms'],r['anchor_ms'])
        f=frame('BTCUSDT');raw=candles('BTCUSDT',5);cut=18000;p=features(raw[:cut]);np.testing.assert_allclose(p.ATR14,f.ATR14.iloc[:cut],equal_nan=True)
        for r in read('phase_comparison.json'):
            if r['available']:
                t=next(x for x in read('old_enriched.json')+read('trades_enriched.json')['closed'] if x['id']==r['id'])
                self.assertLessEqual(r['phase_last_closed_ms'],t['entry_ms'])

    def test_timer_invariants_from_original_timestamps(self):
        life=read('lifecycle.json');self.assertFalse(life['opened_age_violation_ids']);self.assertFalse(life['point1_changed_in_retained_evidence']);self.assertEqual(set(life['limits_observed_by_pair']),set(PAIRS)-{'ADAUSDT'});self.assertTrue(all(v==[600.] for v in life['limits_observed_by_pair'].values()))
        for r in life['trades']:
            if r['status']=='closed':self.assertTrue(r['deadline_math_correct']);self.assertGreaterEqual(r['p1_entry_seconds'],0);self.assertLess(r['p1_entry_seconds'],600)

    def test_score_does_not_read_future_outcomes(self):
        model=read('filter_results.json')['models']['10']
        self.assertNotIn('mfe_bps_db',FEATURES);self.assertNotIn('mae_bps_db',FEATURES)
        for r in read('trades_enriched.json')['closed']:
            original=predict(model,r);changed=deepcopy(r);changed.update(net_usdt=99999,exit_fill=1e9,closed_at='2099-01-01',mfe_bps_db=9999,mae_bps_db=-9999)
            np.testing.assert_allclose(original,predict(model,changed),rtol=0,atol=0)
        cut=ms(read('filter_results.json')['split_utc']);fit=[r for r in read('old_enriched.json') if r['p1_to_entry_seconds_exact'] is not None and r['p1_to_entry_seconds_exact']<600 and r['entry_ms']+21600000<=cut and r['close_ms']<=cut]
        self.assertEqual(len(fit),119);self.assertTrue(all(ms(RESET)>r['entry_ms'] for r in fit))

    def test_filter_accounting_and_no_hidden_retuning(self):
        f=read('filter_results.json');self.assertEqual(f['comparisons_n'],15)
        for r in f['rows']:
            self.assertEqual(r['accepted']['n']+r['excluded']['n'],r['population_n']);self.assertAlmostEqual(r['net_delta_from_exclusion'],-r['excluded']['net_usdt'])
        new=[r for r in f['rows'] if r['period']=='new_diagnostic'];self.assertEqual(len(new),15)
        self.assertTrue(all(r['accepted']['net_usdt']<0 for r in new))

    def test_frozen_sources_and_scope(self):
        s=snapshot();self.assertEqual(s['identity']['read_only'],'on');self.assertFalse(s['semantic_source_differences'])
        for name,h in s['vps_source_sha256'].items():
            self.assertEqual(hashlib.sha256((OUT/'source_reference'/name).read_bytes()).hexdigest(),h)
            self.assertEqual(hashlib.sha256((ROOT/name).read_bytes().replace(b'\r\n',b'\n')).hexdigest(),h)


if __name__=='__main__':unittest.main(verbosity=2)
