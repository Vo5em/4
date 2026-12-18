from support import *
import unittest
def row(side='long',entry=100,tick=.03,atr=1):return {'id':1,'side':side,'fill':entry,'tick':tick,'atr_price':atr,'notional':750.}
class CapTests(unittest.TestCase):
    def test_long_cap_rounds_inward_when_outward_would_exceed(self):
        r=row();p=cap_prices(r,10,1,25,'dynamic');self.assertEqual(p['TP'],100.23);self.assertLessEqual(p['actual_TP_bps'],25);self.assertTrue(p['inner_tick_adjusted'])
    def test_short_cap_rounds_inward(self):
        r=row('short',entry=100,tick=.07);p=cap_prices(r,10,1,25,'dynamic');self.assertEqual(p['TP'],99.75);self.assertLessEqual(p['actual_TP_bps'],25)
    def test_fixed_never_silently_clips(self):
        r=row();p=cap_prices(r,10,1,25,'fixed');self.assertFalse(p['cap_ok']);self.assertGreater(p['actual_TP_bps'],25)
    def test_nonbinding_dynamic_equals_original(self):
        r=row(tick=.01);p=cap_prices(r,.1,.25,100,'dynamic');self.assertEqual((p['TP'],p['SL']),original_prices(r,.1,.25));self.assertFalse(p['binding'])
    def test_SL_outward_rounding_unchanged(self):
        for side in ['long','short']:
            r=row(side)
            for cap in [25,50,75,100,150]:self.assertEqual(cap_prices(r,.1,.825,cap,'dynamic')['SL'],original_prices(r,.1,.825)[1])
    def test_tick_larger_than_cap_has_no_valid_target(self):
        r=row(entry=100,tick=1);self.assertFalse(cap_prices(r,10,1,25,'dynamic')['cap_ok'])
    def test_fees_and_no_extra_leverage(self):
        self.assertAlmostEqual(net(row(),101),7.5-.27-.2727);self.assertAlmostEqual(net(row('short'),99),7.5-.27-.2673)
    def test_input_identity_and_ATR85_448(self):
        self.assertEqual((OUT/'inputs.json').read_bytes(),(SOURCE/'inputs.json').read_bytes());rr=load('inputs.json');self.assertEqual(len(rr),533);self.assertEqual(sum(r['atr_source']=='saved_scenario_frozen' for r in rr),85)
        self.assertTrue(all(0<=r['p1_to_entry_seconds']<600 for r in rr))
    def test_ATR_summary_and_comparisons(self):
        summary=load('ATR_summary.json');self.assertEqual(sum(r['n'] for r in summary),533)
        for r in summary:self.assertLessEqual(r['min_ATR_bps'],r['p10']);self.assertLessEqual(r['p90'],r['max_ATR_bps'])
        check=load('saved_ATR_minute_crosscheck.json');self.assertEqual(check['n_available'],85);self.assertLessEqual(check['max_abs_diff_pct'],1e-9)
    def test_all_full_configurations_obey_post_tick_caps_fees_and_SL_risk(self):
        rr=load('inputs.json');data=load('results.json')
        for p in data['pairs']:
            sample=[r for r in rr if r['symbol']==p['symbol']]
            for v in p['variants']:
                selected=v['selection']
                if not selected:continue
                self.assertEqual(selected['metrics']['known'],p['n'])
                for r in sample:
                    g=cap_prices(r,*selected['config'],v['cap_bps'],v['model']);self.assertTrue(g['cap_ok']);self.assertLessEqual(g['actual_TP_bps'],v['cap_bps']+1e-10);self.assertGreater(net(r,g['TP']),0);self.assertLessEqual(-net(r,g['SL']),30+1e-8)
                self.assertEqual(selected['stable_eligible'],selected['metrics']['lower']['net']>0 and selected['metrics']['lower']['without_top3_positive_net']>0)
    def test_dynamic_all533_at_each_cap_includes_failed_pairs(self):
        s=load('results.json')['summary']
        for cap in [25,50,75,100,150]:
            m=s['dynamic_'+str(cap)];self.assertEqual(m['n'],533);self.assertEqual(m['known'],533);self.assertEqual(m['no_candidate_n'],0)
        pairs=load('pair_configuration.json');self.assertTrue(any(r['model']=='dynamic' and not r['stable_eligible'] for r in pairs))
    def test_fixed_best_trim_nondecreasing_on_common_fitted_rows(self):
        data=load('results.json')
        for p in data['pairs']:
            values=[v['selection']['metrics']['lower']['without_top3_positive_net'] for v in p['variants'] if v['model']=='fixed' and v['selection']]
            self.assertTrue(all(b>=a-1e-8 for a,b in zip(values,values[1:])))
    def test_train_data_do_not_overlap_validation(self):
        rr={r['id']:r for r in load('inputs.json')}
        for p in load('results.json')['pairs']:
            bound=min(open_us(rr[i]) for i in p['late_ids']);self.assertLess(p['train_cut_us'],bound)
            self.assertTrue(all(open_us(rr[i])+120*60000000<bound for i in p['train_ids']))
            for v in p['variants']:
                if v['validation']:self.assertEqual(v['validation']['training_metrics']['unknown'],0)
    def test_export_unknown_not_zero_and_allEntry_coverage(self):
        with (OUT/'trade_outcomes.csv').open(encoding='utf-8-sig') as f:rr=list(csv.DictReader(f))
        self.assertEqual(len(rr),533*20)
        for r in rr:
            if r['status'] in ['UNKNOWN','NO_FEASIBLE_CONFIG']:self.assertEqual(r['net_point'],'');self.assertEqual(r['net_lower'],'')
    def test_no_TIME30_and_late_exits_retained(self):
        out=json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes()));rows={str(r['id']):r for r in load('inputs.json')};late=0
        for key,vv in out.items():
            for ident,v in vv.items():
                for e in v['outcomes']:self.assertIn(e['reason'],['TP','SL'])
                if key=='dynamic_100' and not v['unknown'] and v['latest_us']>open_us(rows[ident])+45*60000000:late+=1
        self.assertGreater(late,0)
    def test_price_path_matches_previous_unmodified_replay_when_not_capped(self):
        r=load('inputs.json')[0];tape=Tape();path=tape.path(r);T,S=original_prices(r,.1,.2);self.assertEqual(outcome_at_prices(path,T,S)['lower'],path.outcome(.1,.2)['lower'])
    def test_100bps_bounds_planned_TP_profit(self):
        data=json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes()))['dynamic_100']
        for v in data.values():
            for e in v['outcomes']:
                if e['reason']=='TP':self.assertLessEqual(e['net'],7.5-.27-.2673+1e-8)
    def test_raw_validation(self):
        d=load('raw_validation.json');self.assertTrue(d['passed']);self.assertEqual(d['pairs'],15);self.assertGreaterEqual(d['n_cases'],40);self.assertGreater(d['binding_cases'],0)
    def test_production_unchanged(self):
        for name,value in load('protocol.json')['production_files_before'].items():self.assertEqual(sha(ROOT/name),value,name)
if __name__=='__main__':unittest.main(verbosity=2)
