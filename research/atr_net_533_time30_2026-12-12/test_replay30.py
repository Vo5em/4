import json,gzip,unittest,hashlib,csv
from datetime import datetime,timezone
import numpy as np
from engine30 import OUT,OLD,Path30,prices,net,metrics
from acquire_tapes import open_us

def row(side='long',start=0):
    return {'id':1,'symbol':'TEST','side':side,'fill':100.,'atr_price':1.,'tick':.01,'notional':750.,'opened_at':datetime.fromtimestamp(start/1e6,timezone.utc).isoformat(),'open_ms':start//1000}
def quote(price=100,t=1800000001,source='public_print'):
    return {'price':price,'us':t,'source':source,'delay_seconds':(t-1800000000)/1e6}
class Fake:
    def __init__(self,r,ticks=None,bars=None):self.r=r;self.points=ticks;self.bars_data=bars;self.cut=3600000000;self.good={('TEST','1970-01-01'):1} if ticks is not None else {}
    def day(self,*args):
        start=open_us(self.r);d={'lo_us':start,'hi_us':self.cut,'up':[],'down':[]};direction=1 if self.r['side']=='long' else -1
        for kind,sign in [('up',direction),('down',-direction)]:
            best=-float('inf')
            for t,p in self.points:
                if not start<=t<self.cut:continue
                dist=(p-100)*sign
                if dist>best:d[kind].append([dist,t,p]);best=dist
        return {'1':d}
    def bars(self,*args):return np.array(self.bars_data,dtype=float)

class Replay30Tests(unittest.TestCase):
    def test_fee_72_bps_and_no_extra_leverage(self):
        self.assertAlmostEqual(net(row(),101),7.5-.27-.2727)
        self.assertAlmostEqual(net(row('short'),99),7.5-.27-.2673)
    def test_tick_rounding(self):
        r=row();r['tick']=.1;self.assertEqual(prices(r,.05,.15),(100.1,99.8))
        r['side']='short';self.assertEqual(prices(r,.05,.15),(99.9,100.2))
    def test_long_TP_before_SL(self):
        r=row();v=Path30(Fake(r,[(1,100),(10,102),(20,98)]),r,quote()).outcome(1,1)
        self.assertEqual([e['reason'] for e in v['outcomes']],['TP'])
    def test_short_SL_before_TP(self):
        r=row('short');v=Path30(Fake(r,[(1,100),(10,102),(20,98)]),r,quote()).outcome(1,1)
        self.assertEqual([e['reason'] for e in v['outcomes']],['SL'])
    def test_timeout_first_price_not_later_favorable_price(self):
        r=row();v=Path30(Fake(r,[(1,100),(1800000001,100.2),(1900000000,105)]),r,quote(100.2)).outcome(1,1)
        self.assertEqual([e['reason'] for e in v['outcomes']],['TIME30']);self.assertAlmostEqual(v['lower'],net(r,100.2))
    def test_after_deadline_barrier_is_not_exit(self):
        r=row();v=Path30(Fake(r,[(1,100),(1800000001,102)]),r,quote(102)).outcome(1,1)
        self.assertEqual(v['outcomes'][0]['reason'],'TIME30');self.assertEqual(v['outcomes'][0]['price'],102)
    def test_exact_deadline_barrier_has_priority(self):
        r=row();v=Path30(Fake(r,[(1,100),(1800000000,102)]),r,quote(102,1800000000)).outcome(1,1)
        self.assertEqual(v['outcomes'][0]['reason'],'TP')
    def test_timestamp_tie_ambiguous(self):
        r=row();v=Path30(Fake(r,[(1,100),(10,102),(10,98)]),r,quote()).outcome(1,1)
        self.assertTrue(v['ambiguous']);self.assertLess(v['lower'],v['upper'])
    def test_missing_timeout_is_unknown_not_zero(self):
        r=row();v=Path30(Fake(r,[(1,100)]),r,None).outcome(1,1)
        self.assertTrue(v['unknown']);self.assertIsNone(v['lower'])
    def test_confirmed_barrier_does_not_need_timeout_quote(self):
        r=row();v=Path30(Fake(r,[(1,100),(2,102)]),r,None).outcome(1,1)
        self.assertFalse(v['unknown']);self.assertEqual(v['outcomes'][0]['reason'],'TP')
    def test_OHLC_both_barriers_preserves_ambiguity(self):
        r=row();bars=[[i*60000,100,100,100,100] for i in range(30)];bars[0]=[0,100,102,98,100]
        v=Path30(Fake(r,bars=bars),r,quote()).outcome(1,1);self.assertTrue(v['ambiguous']);self.assertFalse(v['unknown'])
    def test_last_partial_minute_extremes_not_used(self):
        r=row(start=30000000);bars=[[i*60000,100,100,100,100] for i in range(31)];bars[-1]=[1800000,100,1000,1,999]
        q=quote(100,1860000000,'minute_open');q['delay_seconds']=30
        v=Path30(Fake(r,bars=bars),r,q).outcome(1,1)
        self.assertTrue(v['unknown']);self.assertEqual(v['unknown_reason'],'UNOBSERVED_LAST_PARTIAL_MINUTE')
        self.assertIn('TIME30',[e['reason'] for e in v['outcomes']]);self.assertEqual(v['upper'],net(r,101))
    def test_pre_deadline_TP_ignores_later_partial_gap(self):
        r=row(start=30000000);bars=[[i*60000,100,100,100,100] for i in range(31)];bars[2]=[120000,100,102,100,101]
        v=Path30(Fake(r,bars=bars),r,quote()).outcome(1,1);self.assertFalse(v['unknown']);self.assertEqual(v['outcomes'][0]['reason'],'TP')
    def test_last_partial_minute_open_is_known_before_deadline(self):
        r=row(start=30000000);bars=[[i*60000,100,100,100,100] for i in range(31)];bars[-1]=[1800000,102,1000,1,999]
        v=Path30(Fake(r,bars=bars),r,quote(100,1860000000,'minute_open')).outcome(1,1)
        self.assertFalse(v['unknown']);self.assertEqual(v['outcomes'][0]['reason'],'TP');self.assertEqual(v['outcomes'][0]['source'],'minute_open');self.assertEqual(v['latest_us'],1800000000)
    def test_additional_cost_only_for_timeout(self):
        r=row();v=Path30(Fake(r,[(1,100)]),r,quote(100.2)).outcome(1,1);m=metrics([r],{1:v})
        self.assertAlmostEqual(m['lower']['force_exit_cost_sensitivity']['1'],v['lower']-750*1.002/10000)
    def test_input_identity_and_ATR_counts(self):
        self.assertEqual((OUT/'inputs.json').read_bytes(),(OLD/'inputs.json').read_bytes())
        rows=json.loads((OUT/'inputs.json').read_text());self.assertEqual(len(rows),533)
        self.assertEqual(sum(r['atr_source']=='saved_scenario_frozen' for r in rows),85)
        self.assertTrue(all(r['p1_to_entry_seconds']<600 and r['notional']==750 and r['stake']==30 and r['leverage']==25 for r in rows))
    def test_risk_cap_includes_tick_and_fees(self):
        data=json.loads((OUT/'results.json').read_text());rows=json.loads((OUT/'inputs.json').read_text())
        for p in data['pairs']:
            cfg=p['models']['risk30']['config']
            self.assertTrue(all(-net(r,prices(r,*cfg)[1])<=30+1e-9 for r in rows if r['symbol']==p['symbol']))
    def test_best_is_max_of_all_explored_cells(self):
        data=json.loads((OUT/'results.json').read_text());scans=json.loads(gzip.decompress((OUT/'search_records.json.gz').read_bytes()))
        for p in data['pairs']:
            rr=[r for r in scans if r['symbol']==p['symbol']]
            self.assertAlmostEqual(p['models']['optimized']['metrics']['lower']['net'],max(r['net_lower'] for r in rr))
            self.assertAlmostEqual(p['models']['risk30']['metrics']['lower']['net'],max(r['net_lower'] for r in rr if r['max_SL_net_loss']<=30+1e-9))
            self.assertAlmostEqual(p['models']['robust']['metrics']['lower']['without_top3_positive_net'],max(r['trim_top3_lower'] for r in rr))
    def test_training_horizons_do_not_overlap_late(self):
        data=json.loads((OUT/'results.json').read_text());rows=json.loads((OUT/'inputs.json').read_text());q=json.loads((OUT/'timeout_prices.json').read_text())
        for p in data['pairs']:
            rr=sorted([r for r in rows if r['symbol']==p['symbol']],key=open_us);early=rr[:int(len(rr)*.7)];boundary=min(open_us(r) for r in rr if r['id'] in p['late_ids'])
            train=[r for r in early if max(open_us(r)+1800000000,q[str(r['id'])]['us'])<boundary]
            self.assertEqual(len(train),p['train_n'])
    def test_all_entries_exported_unknowns_have_no_point_PnL(self):
        rows=list(csv.DictReader((OUT/'trade_outcomes.csv').open(encoding='utf-8-sig')))
        models={r['model'] for r in rows}
        for m in models:self.assertEqual(sum(r['model']==m for r in rows),533)
        for r in rows:
            if r['unknown']=='True':self.assertEqual(r['net_point'],'')
    def test_timeout_quotes_after_boundary_and_preserved_current_config(self):
        q=json.loads((OUT/'timeout_prices.json').read_text());self.assertEqual(len(q),533)
        self.assertTrue(all(v['us']>=v['deadline_us'] and v['delay_seconds']>=0 for v in q.values()))
        self.assertEqual(json.loads((OUT/'current_configuration.json').read_text()),json.loads((OUT.parents[1]/'script/false_breakout_atr_exits.json').read_text()))
    def test_raw_validation(self):
        d=json.loads((OUT/'raw_validation.json').read_text());self.assertTrue(d['passed']);self.assertEqual(d['pairs'],15);self.assertGreaterEqual(d['tested_cases'],30);self.assertGreaterEqual(d['TIME30_cases'],10)
    def test_selected_exit_horizons_and_point_control(self):
        data=json.loads(gzip.decompress((OUT/'selected_outcomes.json.gz').read_bytes()))
        for model,values in data.items():
            self.assertEqual(len(values),533)
            for v in values.values():
                for e in v['outcomes']:
                    if e['reason']=='TIME30':self.assertGreaterEqual(e['lo_us'],v['deadline_us'])
                    else:self.assertLessEqual(e['hi_us'],v['deadline_us'])
                if model=='point_only':
                    self.assertFalse(v['unknown']);self.assertFalse(v['ambiguous']);self.assertEqual(v['lower'],v['upper'])
if __name__=='__main__':unittest.main(verbosity=2)
