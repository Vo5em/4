import json,gzip,unittest
from datetime import datetime,timezone
import numpy as np
from engine import PathData,prices,net,metrics,OUT

def row(side='long',start_us=0):
    return {'id':1,'symbol':'TEST','side':side,'fill':100.,'atr_price':1.,'tick':.01,'notional':750.,
            'opened_at':datetime.fromtimestamp(start_us/1e6,timezone.utc).isoformat(),'open_ms':start_us//1000}

class Fake:
    def __init__(self,r,ticks=None,bars=None,cut=120000000):
        self.cut=cut;self.good={('TEST','1970-01-01'):True} if ticks is not None else {};self.r=r;self.points=ticks;self.b=bars
    def day(self,*args):
        start=int(datetime.fromisoformat(self.r['opened_at']).timestamp()*1e6);direction=1 if self.r['side']=='long' else -1
        data={'lo_us':start,'hi_us':self.cut,'up':[],'down':[]}
        for kind,sign in [('up',direction),('down',-direction)]:
            best=-float('inf')
            for t,p in self.points:
                if not start<=t<self.cut:continue
                distance=(p-self.r['fill'])*sign
                if distance>best:data[kind].append([distance,t,p]);best=distance
        return {'1':data}
    def bars(self,*args):return np.array(self.b,dtype=float)

class ReplayTests(unittest.TestCase):
    def test_exact_fee_model(self):
        self.assertAlmostEqual(net(row(),101),7.5-.27-.2727)
        self.assertAlmostEqual(net(row('short'),99),7.5-.27-.2673)
        self.assertLess(net(row(),100.01),0)
    def test_tick_rounding_independent_axes(self):
        r=row();r['tick']=.1
        self.assertEqual(prices(r,.05,.15),(100.1,99.8))
        r['side']='short';self.assertEqual(prices(r,.3,.7),(99.7,100.7))
    def test_print_TP_SL_order(self):
        r=row();f=Fake(r,[(1000000,100),(2000000,101.2),(3000000,98)])
        a=PathData(f,r).outcome(1,1);self.assertEqual([x['reason'] for x in a['outcomes']],['TP'])
        r=row('short');f=Fake(r,[(1000000,100),(2000000,101.2),(3000000,98)])
        a=PathData(f,r).outcome(1,1);self.assertEqual([x['reason'] for x in a['outcomes']],['SL'])
    def test_equal_timestamp_keeps_uncertainty(self):
        r=row();f=Fake(r,[(1000000,102),(1000000,98)])
        a=PathData(f,r).outcome(1,1)
        self.assertTrue(a['ambiguous']);self.assertLess(a['lower'],a['upper']);self.assertFalse(a['print_resolved'])
    def test_OHLC_both_orders_conservative(self):
        r=row();a=PathData(Fake(r,bars=[[0,100,102,98,100]]),r).outcome(1,1)
        self.assertTrue(a['ambiguous']);self.assertAlmostEqual(a['lower'],net(r,99));self.assertAlmostEqual(a['upper'],net(r,101))
    def test_OHLC_open_precedes_extrema(self):
        r=row();a=PathData(Fake(r,bars=[[0,101.5,102,98,100]]),r).outcome(1,1)
        self.assertEqual([x['reason'] for x in a['outcomes']],['TP'])
    def test_partial_first_candle_is_not_fully_post_entry(self):
        r=row(start_us=30000000);a=PathData(Fake(r,bars=[[0,100,102,98,100]]),r).outcome(1,1)
        self.assertTrue(a['unknown']);self.assertTrue(a['ambiguous'])
    def test_partial_optional_hit_then_later_definite_opposite(self):
        r=row(start_us=30000000);a=PathData(Fake(r,bars=[[0,100,102,99.5,100],[60000,100,100.1,98,98.5]]),r).outcome(1,1)
        self.assertFalse(a['unknown']);self.assertTrue(a['ambiguous'])
    def test_no_forced_horizon_exit_or_future_price(self):
        r=row();a=PathData(Fake(r,[(1000000,100),(121000000,102)]),r).outcome(1,1)
        self.assertTrue(a['unknown']);self.assertEqual(a['outcomes'],[])
    def test_unknown_is_not_zero_return(self):
        r=row();a=PathData(Fake(r,[(1000000,100)]),r).outcome(1,1);m=metrics([r],{1:a})
        self.assertEqual(m['unknown'],1);self.assertEqual(m['known'],0);self.assertIsNone(m['lower']['mean_net'])
    def test_fixed_cohort_and_no_ATR_exclusion(self):
        rows=json.loads((OUT/'inputs.json').read_text(encoding='utf-8'));self.assertEqual(len(rows),533)
        self.assertEqual(len({r['signal_id'] for r in rows}),533)
        self.assertEqual(sum(r['atr_source']=='saved_scenario_frozen' for r in rows),85)
        self.assertEqual(sum(r['atr_source']=='reconstructed_at_Entry_499_closed' for r in rows),448)
        self.assertTrue(all(r['atr_price']>0 and r['notional']==750 and r['leverage']==25 for r in rows))

    def test_completed_search_maximizes_sum_net_on_same_complete_sample(self):
        data=json.loads((OUT/'results.json').read_text());scans=json.loads(gzip.decompress((OUT/'search_records.json.gz').read_bytes()))
        for pair in data['pairs']:
            candidates=[s for s in scans if s['scope']==pair['symbol']+'_full' and s['known']==pair['selected_n'] and s['unknown']==0]
            self.assertTrue(candidates)
            self.assertAlmostEqual(max(s['net_lower'] for s in candidates),pair['optimized']['lower']['net'])
            self.assertGreaterEqual(pair['optimized']['lower']['net']+1e-8,pair['current']['lower']['net'])
            self.assertEqual(pair['optimized']['known'],pair['selected_n'])

    def test_no_dropped_rows_and_no_unknown_as_zero_in_selected_full_fit(self):
        d=json.loads((OUT/'results.json').read_text())['summary']
        self.assertEqual(d['cohort_n'],533);self.assertEqual(d['replay_input_n'],533)
        self.assertEqual(d['portfolio_full_fit']['known'],533);self.assertEqual(d['portfolio_full_fit']['unknown'],0)
        self.assertFalse(d['excluded_ATR']);self.assertFalse(d['actual_accounting_errors'])

    def test_chronological_embargo_is_independent_of_holdout_results(self):
        data=json.loads((OUT/'results.json').read_text());rows=json.loads((OUT/'inputs.json').read_text())
        for pair in data['pairs']:
            rr=[r for r in rows if r['symbol']==pair['symbol']];split=max(1,int(len(rr)*.7));hold=rr[split:]
            boundary=hold[0]['open_ms']*1000
            training=[r for r in rr[:split] if int(datetime.fromisoformat(r['opened_at'].replace('Z','+00:00')).timestamp()*1e6)+48*3600000000<=boundary]
            self.assertEqual(len(training),pair['training_n'])
            self.assertTrue(all(r['open_ms']<hold[0]['open_ms'] for r in training))
            if pair['train_fit']:self.assertEqual(pair['train_fit']['fit_n'],len(training))

    def test_reconstructed_ATR_has_no_future_candle(self):
        rows=json.loads((OUT/'inputs.json').read_text())
        for r in rows:
            end=r['atr_candle_end']
            end=int(datetime.fromisoformat(end.replace('Z','+00:00')).timestamp()*1000) if isinstance(end,str) else end
            self.assertLessEqual(end,r['open_ms'])

    def test_original_raw_public_prints_agree(self):
        d=json.loads((OUT/'raw_validation.json').read_text())
        self.assertTrue(d['passed']);self.assertFalse(d['errors']);self.assertEqual(d['pairs'],15);self.assertGreaterEqual(d['tested_cases'],30)

    def test_current_configuration_was_not_replaced_by_candidates(self):
        copied=json.loads((OUT/'current_configuration.json').read_text())
        actual=json.loads((OUT.parents[1]/'script/false_breakout_atr_exits.json').read_text())
        self.assertEqual(copied,actual)

if __name__=='__main__':unittest.main(verbosity=2)
