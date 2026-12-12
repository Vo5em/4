import unittest,json,gzip
from copy import deepcopy
from replay import replay,barriers
from study import load,OUT,ms
def trade(side='long'):
    return {'id':1,'side':side,'fill':100.,'tick':.01,'tp':102. if side=='long' else 98.,'sl':99. if side=='long' else 101.,'atr_price':1.,'notional':750.,'rate':.00036,'taker_rate':.001,'open_ms':0}
class ResearchTests(unittest.TestCase):
    def test_long_TP(self):
        x=replay(trade(),[[0,100,102.2,99.5,101]],{'name':'CURRENT'},60000);self.assertEqual(x['reasons'],['TP']);self.assertFalse(x['unknown']);self.assertGreater(x['net_lower'],0)
    def test_short_TP(self):
        x=replay(trade('short'),[[0,100,100.5,97.8,99]],{'name':'CURRENT'},60000);self.assertEqual(x['reasons'],['TP']);self.assertGreater(x['net_lower'],0)
    def test_both_barriers_branches(self):
        x=replay(trade(),[[0,100,103,98,100]],{'name':'CURRENT'},60000);self.assertEqual(x['reasons'],['SL','TP']);self.assertTrue(x['ambiguous'])
    def test_partial_first_bar_preserves_unknown_branch(self):
        r=trade();r['open_ms']=30000;x=replay(r,[[0,100,103,98,100]],{'name':'CURRENT'},60000);self.assertTrue(x['unknown']);self.assertIn('TP',x['reasons']);self.assertIn('SL',x['reasons'])
    def test_gap_fills_open(self):
        x=replay(trade(),[[0,100,100.5,99.5,100],[60000,98,98.5,97,98]],{'name':'CURRENT'},120000);self.assertEqual(x['worst']['legs'][-1][1],98)
    def test_no_forced_horizon_exit(self):
        x=replay(trade(),[[0,100,100.2,99.8,100]],{'name':'CURRENT'},60000);self.assertTrue(x['unknown']);self.assertEqual(x['known_outcomes'],0)
    def test_BE_fee_adjusted(self):
        x=replay(trade(),[[0,100,100.6,100,100.1]],{'name':'BE_05ATR','arm_ATR':.5},60000);self.assertTrue(x['unknown']);self.assertIn('BE',x['reasons']);self.assertGreaterEqual(x['net_lower'],-1e-8)
    def test_trailing_has_order_uncertainty(self):
        x=replay(trade(),[[0,100,101,99.8,100.6],[60000,100.6,102.2,100.5,102]],{'name':'TRAIL_075_05ATR','arm_ATR':.75,'trail_ATR':.5},120000);self.assertTrue(x['ambiguous'])
    def test_partial_fraction_and_fees(self):
        x=replay(trade(),[[0,100,102.2,100,102]],{'name':'PARTIAL50_05ATR','arm_ATR':.5,'fraction':.5},60000)
        legs=x['best']['legs'];self.assertAlmostEqual(sum(v[0] for v in legs),1);self.assertEqual(len(legs),2)
        expected=750*(.5*.005+.5*.02)-750*.00036-750*(.5*1.005+.5*1.02)*.00036;self.assertAlmostEqual(x['net_upper'],expected)
    def test_time_exit_uses_first_closed_minute_at_deadline(self):
        bars=[[i*60000,100,100.2,99.8,100] for i in range(16)];r=trade();r['open_ms']=30000
        x=replay(r,bars,{'name':'TIME15','minutes':15},960000);self.assertFalse(x['unknown']);self.assertEqual(x['reasons'],['TIME']);self.assertEqual(x['best']['exit_ms'],960000)
    def test_saved_current_barriers_exact(self):
        for r in load('study_features.json'):
            d,t,s=barriers(r);self.assertAlmostEqual(r['fill']+d*t*r['atr_price'],r['tp']);self.assertAlmostEqual(r['fill']+d*s*r['atr_price'],r['sl'])
    def test_frozen_ATR_and_accounting(self):
        s=load('study_summary.json');self.assertFalse(s['failed_geometry_checks']);self.assertEqual(s['actual']['n'],65);self.assertEqual(s['grid_size'],48)
        self.assertAlmostEqual(sum(v['actual']['net'] for v in s['categories'].values()),s['actual']['net']);self.assertEqual(len(s['pairs']),15)
    def test_small_pair_guard(self):
        for r in load('study_summary.json')['pairs']:
            if r['n']<3:self.assertIsNone(r['historical_best']);self.assertIn('Недостаточно данных',r['status'])
    def test_purged_selection_labels_precede_holdout(self):
        s=load('study_summary.json');rr=load('study_features.json');cut=s['split']['initial_development_n'];boundary=ms(s['split']['boundary']);results=json.loads(gzip.decompress((OUT/'replay_results.json.gz').read_bytes()))
        for r in rr[:cut]:
            if r['id'] not in s['split']['purged_ids']:
                for name,v in results.items():
                    x=v[str(r['id'])];self.assertFalse(x['unknown']);self.assertLess(x['latest_label_ms'],boundary)
if __name__=='__main__':unittest.main(verbosity=2)
