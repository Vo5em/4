import unittest,json,gzip
import numpy as np
from passage import PathData,prices,net,OUT
def row(side='long',start=0):return {'id':1,'symbol':'TEST','side':side,'fill':100.,'atr_price':1.,'tick':.01,'tp':101. if side=='long' else 99.,'sl':99. if side=='long' else 101.,'notional':10000.,'open_ms':start}
class Fake:
    def __init__(self,ticks=None,bars=None):self.cut=3600000;self.good={('TEST','1970-01-01'):True} if ticks is not None else {};self._t=ticks;self._b=bars
    def ticks(self,*a):return np.array([t for t,p in self._t],dtype=np.int64),np.array([p for t,p in self._t],dtype=float)
    def bars(self,*a):return np.array(self._b,dtype=float)
class Tests(unittest.TestCase):
    def test_roundtrip_is_two_half_rates(self):
        r=row();self.assertAlmostEqual(net(r,101,4),100-2-2.02);self.assertAlmostEqual(net(r,101,7.2),100-3.6-3.636);self.assertAlmostEqual(net(r,101,4,flat=True),96)
    def test_actual_recorded_fee_reconstruction(self):
        r=json.loads((OUT/'inputs/trades65.json').read_text(encoding='utf-8'))
        for x in r:self.assertAlmostEqual(net(x,x['exit'],7.2),x['profit_usdt'],places=7)
    def test_print_order_TP_first(self):
        x=PathData(Fake(ticks=[(1000000,100),(2000000,101.1),(3000000,98)]),row(),end_ms=60000).outcome(1,1)
        self.assertEqual([v['reason'] for v in x['outcomes']],['TP']);self.assertTrue(x['print_fill_resolved']);self.assertEqual(x['first_SL']['possible']['lo'],3000000)
    def test_print_order_SL_first(self):
        x=PathData(Fake(ticks=[(1000000,100),(2000000,98.9),(3000000,102)]),row(),end_ms=60000).outcome(1,1);self.assertEqual([v['reason'] for v in x['outcomes']],['SL'])
    def test_short_direction(self):
        x=PathData(Fake(ticks=[(1000000,100),(2000000,98.9),(3000000,102)]),row('short'),end_ms=60000).outcome(1,1);self.assertEqual([v['reason'] for v in x['outcomes']],['TP'])
    def test_equal_timestamp_opposite_barriers_not_invented(self):
        x=PathData(Fake(ticks=[(1000000,102),(1000000,98)]),row(),end_ms=60000).outcome(1,1);self.assertTrue(x['ambiguous']);self.assertFalse(x['unknown']);self.assertFalse(x['print_fill_resolved'])
    def test_OHLC_both_orders(self):
        x=PathData(Fake(bars=[[0,100,102,98,100]]),row(),end_ms=60000).outcome(1,1);self.assertTrue(x['ambiguous']);self.assertEqual(len(x['outcomes']),2)
    def test_OHLC_open_precedes_extrema(self):
        x=PathData(Fake(bars=[[0,101.5,102,98,100]]),row(),end_ms=60000).outcome(1,1);self.assertEqual([v['reason'] for v in x['outcomes']],['TP'])
    def test_entry_partial_extrema_may_be_before_entry(self):
        x=PathData(Fake(bars=[[0,100,102,98,100]]),row(start=30000),end_ms=60000).outcome(1,1);self.assertTrue(x['unknown']);self.assertTrue(x['ambiguous'])
    def test_partial_optional_hit_and_later_definite_opposite(self):
        x=PathData(Fake(bars=[[0,100,102,99.5,100],[60000,100,100.1,98,98.5]]),row(start=30000),end_ms=120000).outcome(1,1);self.assertFalse(x['unknown']);self.assertTrue(x['ambiguous'])
    def test_no_horizon_forced_exit_and_no_future(self):
        x=PathData(Fake(ticks=[(1000000,100),(61000000,102)]),row(),end_ms=60000).outcome(1,1);self.assertTrue(x['unknown']);self.assertEqual(x['outcomes'],[])
    def test_tick_rounding_independent_axes(self):
        r=row();r['tick']=.1;self.assertEqual(prices(r,.05,.15),(100.1,99.8));self.assertEqual(prices(row('short'),.3,.7),(99.7,100.7))
    def test_small_TP_can_be_net_loss(self):
        r=row();self.assertLess(net(r,100.01,4),0)
    def test_snapshot_and_small_pair_guards(self):
        d=json.loads((OUT/'results.json').read_text(encoding='utf-8'));self.assertEqual(d['cohort_n'],65);self.assertFalse(d['actual_fee_validation_errors'])
        for rr in d['pair_fits'].values():
            for r in rr:
                if r['n']<3:self.assertIsNone(r['full_fit']);self.assertIn('Недостаточно данных',r['status'])
    def test_forward_labels_before_boundary(self):
        d=json.loads((OUT/'results.json').read_text(encoding='utf-8'));results=json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes()));boundary=1760000000000
        from passage import ms
        boundary=ms(d['split']['boundary'])
        for name,v in results.items():
            if 'FORWARD' in name:
                for ident in d['split']['development_ids']:
                    x=v[str(ident)];self.assertFalse(x['unknown']);self.assertLess(x['latest_label_ms'],boundary)
    def test_selected_global_is_maximum_net_among_its_search(self):
        d=json.loads((OUT/'results.json').read_text(encoding='utf-8'));scans=json.loads(gzip.decompress((OUT/'search_records.json.gz').read_bytes()))
        for fee,scope in [('4','global_full_4'),('72','global_full_72')]:
            vals=[r['net_lower'] for r in scans if r['scope']==scope and r['known']==65 and not r['unknown']]
            self.assertAlmostEqual(max(vals),d['global_fits'][fee]['full']['summary']['lower']['net'])
    def test_joint_hybrid_is_sum_of_individual_and_shared_pool(self):
        d=json.loads((OUT/'results.json').read_text(encoding='utf-8'))
        for fee,tag in [('4','4'),('72','7.2')]:
            individual=d['comparisons']['INDIVIDUAL_ELIGIBLE_ONLY_FEE'+fee][tag]['all']['lower']['net'];pool=d['global_fits'][fee]['residual_pool_full']['summary']['lower']['net'];total=d['comparisons']['HYBRID_JOINT_FULL_FEE'+fee][tag]['all']['lower']['net']
            self.assertAlmostEqual(individual+pool,total)
    def test_independent_raw_csv_validation(self):
        x=json.loads((OUT/'raw_validation.json').read_text());self.assertTrue(x['passed']);self.assertFalse(x['errors']);self.assertGreaterEqual(x['tested_trade_model_pairs'],200)
if __name__=='__main__':unittest.main(verbosity=2)
