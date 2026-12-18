from adapter import *
import unittest,ast
class KDTests(unittest.TestCase):
    def test_same533_no_entry_changes(self):
        self.assertEqual((OUT/'inputs.json').read_bytes(),(PREVIOUS/'inputs.json').read_bytes());r=load('inputs.json');self.assertEqual(len(r),533);self.assertEqual(len({x['signal_id'] for x in r}),533)
    def test_every_selected_pair_passes_every_hard_condition(self):
        r=load('inputs.json');s=load('selection_results.json')
        for p in s['pairs']:
            v=p['selection']
            if not v:self.assertEqual(p['eligible_cells'],0);continue
            self.assertTrue(required(v['metrics'],v['max_SL_loss'],v['min_TP_net'],v['max_actual_TP_bps']));m=v['metrics']['lower'];self.assertGreater(m['wins'],m['losses']);self.assertGreater(m['WR'],.5);self.assertGreater(m['net'],0)
            for row in r:
                if row['symbol']==p['symbol']:
                    g=cap_prices(row,*v['config'],150,'dynamic');self.assertTrue(g['cap_ok']);self.assertGreater(net(row,g['TP']),0);self.assertLessEqual(-net(row,g['SL']),30+1e-8)
    def test_best_is_max_Net_among_eligible_not_max_trim(self):
        scans=json.loads(gzip.decompress((OUT/'search_records.json.gz').read_bytes()))
        for p in load('selection_results.json')['pairs']:
            rr=[r for r in scans if r['symbol']==p['symbol'] and r['eligible_KD']]
            if p['selection']:self.assertAlmostEqual(max(r['Net_lower'] for r in rr),p['selection']['metrics']['lower']['net'])
            else:self.assertEqual(rr,[])
    def test_A_is_original_unoptimized_baseline(self):
        protocol=load('protocol.json');self.assertEqual(sha(OUT/'A_frozen_parameters.json'),protocol['baseline_A_parameters_sha256']);self.assertEqual(sha(OUT/'A_frozen_outcomes.json.gz'),protocol['baseline_A_outcomes_sha256'])
        a=load('analysis.json')['totals']['A_all533'];self.assertEqual(a['n'],533);self.assertAlmostEqual(a['lower']['net'],865.9388418277928)
        old=read(PREVIOUS/'results.json')
        for p in old['pairs']:
            source=next(v for v in p['variants'] if v['model']=='dynamic' and v['cap_bps']==150)['selection']['config'];frozen=load('A_frozen_parameters.json')[p['symbol']];self.assertEqual(source,[frozen['k_tp'],frozen['k_sl']])
    def test_common_time_boundaries_cover_all_entries_once(self):
        groups=load('period_boundaries.json');rr=load('inputs.json');self.assertEqual(len(groups),4);self.assertEqual(sum(g['n_original'] for g in groups),533)
        self.assertTrue(max(g['n_original'] for g in groups)-min(g['n_original'] for g in groups)<=1)
        for r in rr:self.assertEqual(sum(g['start_us']<=open_us(r)<g['end_exclusive_us'] for g in groups),1)
        for a,b in zip(groups,groups[1:]):self.assertEqual(a['end_exclusive_us'],b['start_us'])
    def test_N0_has_no_zero_profit_or_KD(self):
        with (OUT/'pair_periods.csv').open(encoding='utf-8-sig') as f:rr=list(csv.DictReader(f))
        empty=[r for r in rr if r['n']=='0'];self.assertTrue(empty)
        for r in empty:self.assertEqual(r['Net_known_lower'],'');self.assertEqual(r['KD'],'');self.assertEqual(r['mean_Net'],'')
    def test_frozen_hash_identical_in_every_period(self):
        shaB=sha(OUT/'B_frozen_parameters.json');self.assertEqual(shaB,load('selection_results.json')['B_parameters_sha256'])
        with (OUT/'period_comparison.csv').open(encoding='utf-8-sig') as f:
            for r in csv.DictReader(f):self.assertEqual(r['parameter_hash'],shaB if r['model'].startswith('B_') else load('protocol.json')['baseline_A_parameters_sha256'])
        tree=ast.parse((OUT/'periods.py').read_text(encoding='utf-8'));self.assertFalse(any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr in ['fit','search','search_kd','evaluate'] for n in ast.walk(tree)))
    def test_quarter_PnL_sums_and_matched_coverage(self):
        a=load('analysis.json')
        for model in ['A_all533','A_matched_to_B','B_qualified']:
            self.assertAlmostEqual(sum(q['metrics']['lower']['net'] for q in a['periods'][model] if q['metrics']['known']),a['totals'][model]['lower']['net'])
        self.assertEqual(a['totals']['A_matched_to_B']['n'],a['totals']['B_qualified']['n']);self.assertEqual(a['totals']['B_full_coverage']['n'],533)
    def test_missing_configuration_is_not_zero_PnL(self):
        a=load('analysis.json');self.assertEqual(a['n_qualified']+a['n_no_config'],533)
        with (OUT/'trade_outcomes.csv').open(encoding='utf-8-sig') as f:
            for r in csv.DictReader(f):
                if r['status']=='NO_ADMISSIBLE_CONFIG':self.assertEqual(r['Net_point'],'');self.assertEqual(r['Net_lower'],'')
        if a['n_no_config']:self.assertIsNone(a['totals']['B_full_coverage']['full_net_lower'])
    def test_infinity_is_allowed_only_positive_winners(self):
        self.assertEqual(kd(6,0,6),'infinity');self.assertIsNone(kd(0,0,0));self.assertEqual(kd(2,2,4),1)
    def test_cumulative_no_config_entries_are_gaps(self):
        with (OUT/'equity_sequence.csv').open(encoding='utf-8-sig') as f:rr=list(csv.DictReader(f))
        self.assertEqual(len(rr),533)
        for r in rr:
            if r['B_status']!='QUALIFIED':self.assertEqual(r['B_known_cumulative'],'');self.assertEqual(r['B_Net'],'')
        known=[r for r in rr if r['B_status']=='QUALIFIED'];self.assertAlmostEqual(float(known[-1]['B_known_cumulative']),load('analysis.json')['totals']['B_qualified']['lower']['net'])
    def test_no_TIME30_and_all_late_outcomes_retained(self):
        vv=json.loads(gzip.decompress((OUT/'B_frozen_outcomes.json.gz').read_bytes()));rr={str(r['id']):r for r in load('inputs.json')};late=0
        for i,v in vv.items():
            for e in v['outcomes']:self.assertIn(e['reason'],['TP','SL'])
            if not v['unknown'] and v['latest_us']>open_us(rr[i])+45*60000000:late+=1
        self.assertGreater(late,0)
    def test_raw_validation(self):
        d=load('raw_validation.json');self.assertTrue(d['passed']);self.assertEqual(d['pairs'],15);self.assertGreaterEqual(d['n_cases'],25)
    def test_production_unchanged(self):
        for name,value in load('protocol.json')['production_files_before'].items():self.assertEqual(sha(ROOT/name),value,name)
if __name__=='__main__':unittest.main(verbosity=2)
