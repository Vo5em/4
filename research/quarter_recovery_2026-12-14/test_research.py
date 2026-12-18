import unittest,json,gzip
from analyze import OUT,PRIOR,ROOT,a,read,summary
import numpy as np,pandas as pd
class ResearchQA(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models=json.loads((OUT/'models.json').read_text());cls.p=json.loads((OUT/'protocol.json').read_text());cls.rows=read('inputs.json');cls.values={k:{int(i):v for i,v in z.items()} for k,z in json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes())).items()};cls.groups=read('period_boundaries.json');cls.candidates=json.loads(gzip.decompress((OUT/'candidate_quarter_cube.json.gz').read_bytes()))
    def test_exact_coverage(self):
        self.assertEqual(len(self.rows),533)
        for name,v in self.values.items():self.assertEqual(len(v),508);self.assertEqual(len({r['symbol'] for r in self.rows if r['id'] in v}),13)
        self.assertEqual(sum(self.p['excluded_NO_CONFIG'].values()),25)
    def test_no_production_changes(self):
        for n,h in self.p['production_unchanged'].items():self.assertEqual(a.sha(ROOT/n),h)
    def test_baseline_identical(self):
        old={int(i):v for i,v in json.loads(gzip.decompress((PRIOR/'B_frozen_outcomes.json.gz').read_bytes())).items()}
        for i,v in self.values['baseline'].items():self.assertAlmostEqual(v['lower'],old[i]['lower'],9);self.assertEqual(v['latest_us'],old[i]['latest_us'])
    def test_all_outcomes_and_costs(self):
        byid={r['id']:r for r in self.rows}
        for name,values in self.values.items():
            for i,z in values.items():
                self.assertFalse(z['unknown']);r=byid[i]
                self.assertLessEqual(abs(z['tp_price']/r['fill']-1)*10000,150+1e-8)
                self.assertLessEqual(-a.net(r,z['sl_price']),30+1e-8)
                self.assertGreater(a.net(r,z['tp_price']),0)
                self.assertAlmostEqual(z['lower'],min(a.net(r,e['price']) for e in z['outcomes']),8)
    def test_full_pair_requirements(self):
        for name,values in self.values.items():
            for symbol in {r['symbol'] for r in self.rows if r['id'] in values}:
                m=summary([r for r in self.rows if r['symbol']==symbol],values)
                self.assertGreater(m['Net'],0);self.assertGreater(m['wins'],m['losses']);self.assertGreater(m['WR'],.5)
    def test_quarter_sums_and_constant_parameters(self):
        for name,model in self.models.items():
            self.assertEqual([x['N'] for x in model['quarters']],[118,126,131,133])
            self.assertAlmostEqual(sum(x['Net'] for x in model['quarters']),model['total']['Net'],8)
            self.assertEqual(len(model['selected']),13)
    def test_optimizer_results(self):
        for name,m in self.models.items():
            if name!='baseline':self.assertEqual(m['status'],0);self.assertLessEqual(m['gap'],1e-6)
        self.assertTrue(all(x['Net']>=.01-1e-6 for x in self.models['all_positive']['quarters']))
        bmin=min(x['mean'] for x in self.models['baseline']['quarters']);newmin=min(x['mean'] for x in self.models['balanced']['quarters']);self.assertGreaterEqual(newmin,bmin-1e-6)
    def test_late_objective_independent_maximum(self):
        best=sum(max(c['quarter_net'][3] for c in self.candidates if c['symbol']==s) for s in {c['symbol'] for c in self.candidates})
        self.assertAlmostEqual(best,self.models['late4']['quarters'][3]['Net'],6)
    def test_attribution_exact_identity(self):
        d=json.loads((OUT/'baseline_attribution.json').read_text());self.assertAlmostEqual(d['delta_mean'],d['win_rate_effect']+d['win_size_effect']+d['loss_size_effect'],8)
        c=json.loads((OUT/'composition_decomposition.json').read_text());self.assertAlmostEqual(c['delta'],c['mix_effect']+c['within_pair_effect'],8)
    def test_empty_observations(self):
        m=summary([],{});self.assertEqual(m['N'],0);self.assertIsNone(m['Net']);self.assertIsNone(m['WR'])
    def test_no_implicit_time_cut(self):
        for name,v in self.values.items():self.assertTrue(any(z['latest_us']-a.open_us(next(r for r in self.rows if r['id']==i))>45*60000000 for i,z in v.items()))
    def test_report_links(self):
        import re
        for ref in re.findall(r'(?:href|src)="([^"]+)"',(OUT/'report.html').read_text(encoding='utf-8')):
            if not ref.startswith(('http','#','data:')):self.assertTrue((OUT/ref).is_file(),ref)
    def test_independent_raw_validation(self):
        z=json.loads((OUT/'raw_validation.json').read_text());self.assertTrue(z['passed']);self.assertEqual(z['n_cases'],19);self.assertEqual(z['pairs'],13)
    def test_source_groups_sum_and_missing(self):
        z=pd.read_csv(OUT/'baseline_ATR_source_groups.csv');self.assertEqual(z.N.sum(),508);self.assertEqual(z[z.source=='saved_scenario_frozen'].N.sum(),84)
        self.assertAlmostEqual(z.Net.sum(),self.models['baseline']['total']['Net'],8)
        self.assertTrue(z[z.N==0].Net.isna().all())
    def test_window_diagnostics(self):
        z=pd.read_csv(OUT/'fixed_ATR_races.csv');self.assertEqual(len(z),508*3)
        self.assertFalse((z.favorable_first_by30&z.adverse_first_by30).any())
        self.assertTrue((~z.favorable_first_by30|z.favorable_by30).all());self.assertTrue((~z.adverse_first_by30|z.adverse_by30).all())
    def test_capacity_control(self):
        control=json.loads((OUT/'one_open_control.json').read_text());byid={r['id']:r for r in self.rows}
        for name,c in control.items():
            ends={};values=self.values[name]
            for i in c['accepted_ids']:
                r=byid[i];self.assertLessEqual(ends.get(r['symbol'],-1),a.open_us(r));ends[r['symbol']]=values[i]['latest_us']
            self.assertAlmostEqual(c['Net'],sum(values[i]['lower'] for i in c['accepted_ids']),8)
    def test_no_refit_sensitivity_keeps_saved_ATR(self):
        d=json.loads(gzip.decompress((OUT/'scenario_ATR_sensitivity.json.gz').read_bytes()));saved=[r['id'] for r in self.rows if r['atr_source']=='saved_scenario_frozen' and r['id'] in self.values['baseline']]
        for name,model in d.items():
            self.assertEqual(len(model['facts']),508)
            for i in saved:
                self.assertAlmostEqual(model['outcomes'][str(i)]['lower'],self.values[name][i]['lower'],8)
if __name__=='__main__':unittest.main(verbosity=2)
