import unittest
from common import *
from replay import Path as ReplayPath
from metrics import stats,annotated
import numpy as np
def row(side='long',start=0):return {'id':1,'symbol':'TEST','side':side,'fill':100.,'atr_price':1.,'tick':.01,'notional':750.,'opened_at':datetime.fromtimestamp(start/1e6,timezone.utc).isoformat(),'open_ms':start//1000}
class Fake:
    def __init__(self,r,points=None,bars=None,cut=4*DAY_US):
        self.r=r;self.points=points;self.bb=bars;self.cut=cut;self.coverage={'TEST':{'cut_us':cut}};self.good={('TEST',datetime.fromtimestamp(d/1e6,timezone.utc).strftime('%Y-%m-%d')):True for d in range(0,cut,DAY_US)} if points is not None else {}
    def day(self,symbol,day):
        ds=int(datetime.fromisoformat(day+'T00:00:00+00:00').timestamp()*1e6);lo=max(open_us(self.r),ds);hi=min(self.cut,ds+DAY_US);v={'lo_us':lo,'hi_us':hi,'up':[],'down':[]};direction=1 if self.r['side']=='long' else -1
        for kind,sign in [('up',direction),('down',-direction)]:
            best=-float('inf')
            for at,p in self.points:
                if lo<=at<hi:
                    distance=(p-self.r['fill'])*sign
                    if distance>best:v[kind].append([distance,at,p]);best=distance
        return {'1':v}
    def bars(self,*args):return np.array(self.bb,dtype=float)
class ResearchTests(unittest.TestCase):
    def test_fee_and_notional(self):
        self.assertAlmostEqual(net(row(),101),7.5-.27-.2727);self.assertAlmostEqual(net(row('short'),99),7.5-.27-.2673)
    def test_outward_tick_rounding(self):
        r=row();r['tick']=.1;self.assertEqual(prices(r,.05,.15),(100.1,99.8));r['side']='short';self.assertEqual(prices(r,.05,.15),(99.9,100.2))
    def test_no_TIME30_and_late_exit(self):
        r=row();p=ReplayPath(Fake(r,[(1,100),(46*60000000,102)]),r);v=p.outcome(1,1)
        self.assertFalse(v['unknown']);self.assertEqual(v['outcomes'][0]['reason'],'TP');self.assertEqual(v['latest_us'],46*60000000)
    def test_exit_beyond48h(self):
        r=row();p=ReplayPath(Fake(r,[(1,100),(3*DAY_US,102)]),r);v=p.outcome(1,1);self.assertEqual(v['latest_us'],3*DAY_US)
    def test_SL_precedes_later_MFE(self):
        r=row();p=ReplayPath(Fake(r,[(1,100),(60*1000000,98),(20*60000000,103)]),r)
        self.assertEqual(p.outcome(1,1)['outcomes'][0]['reason'],'SL');self.assertEqual(p.excursion()['lower_ATR'],3)
    def test_unknown_not_closed_or_assigned_zero(self):
        r=row();p=ReplayPath(Fake(r,[(1,100)]),r);v=annotated(p,(1,1));m=stats([r],{1:v})
        self.assertTrue(v['unknown']);self.assertEqual(v['outcomes'],[]);self.assertIsNone(v['lower']);self.assertIsNone(m['full_net_lower']);self.assertEqual(m['unknown_market_n'],1)
    def test_horizon_causality(self):
        r=row();p=ReplayPath(Fake(r,[(1,100),(31*60000000,110)]),r,30*60000000)
        self.assertEqual(p.excursion()['lower_ATR'],0);self.assertIsNone(p.first(101)['definite'])
    def test_tied_prints_keep_order_ambiguity(self):
        r=row();p=ReplayPath(Fake(r,[(1,100),(10,102),(10,98)]),r);self.assertTrue(p.outcome(1,1)['ambiguous'])
    def test_short_MFE_MAE(self):
        r=row('short');p=ReplayPath(Fake(r,[(1,100),(10,98),(20,101)]),r)
        self.assertEqual(p.excursion()['lower_ATR'],2);self.assertEqual(p.excursion(False)['lower_ATR'],1)
    def test_partial_tail_future_extremes_not_used(self):
        r=row(start=30000000);bars=[[i*60000,100,100,100,100] for i in range(32)];bars[30]=[1800000,100,1000,1,999]
        p=ReplayPath(Fake(r,bars=bars,cut=32*60000000),r,1830000000)
        self.assertTrue(p.tail_unknown);self.assertIsNone(p.excursion()['upper_ATR']);self.assertEqual(p.excursion()['lower_ATR'],0)
    def test_fixed_cohort_and_no_reconstruction_changes(self):
        self.assertEqual((OUT/'inputs.json').read_bytes(),(OLD/'inputs.json').read_bytes());rr=load('inputs.json');self.assertEqual(len(rr),533)
        self.assertEqual(sum(r['atr_source']=='saved_scenario_frozen' for r in rr),85)
        self.assertTrue(all(0<=r['p1_to_entry_seconds']<600 and r['notional']==750 for r in rr))
    def test_all_windows_and_levels_have_all_Entries(self):
        import pandas as pd
        df=pd.read_csv(OUT/'movement_trade_windows.csv');self.assertEqual(len(df),533*8*7)
        self.assertTrue((df.groupby(['window_minutes','level_ATR']).size()==533).all())
    def test_all_selected_TPs_cover_both_fees_and_BC_risk(self):
        d=load('results.json');rr=load('inputs.json')
        for p in d['pairs']:
            for k in ['A','B','C','A_RISK30']:
                model=p['models'][k]
                if model is None:continue
                self.assertEqual(model['metrics']['known'],p['n']);self.assertGreater(model['min_TP_net'],0)
                if k!='A':self.assertLessEqual(model['risk'],30+1e-8)
                if k in ['B','C']:self.assertGreater(model['metrics']['lower']['without_top3_positive_net'],0)
                for r in rr:
                    if r['symbol']==p['symbol']:self.assertGreater(net(r,prices(r,*model['config'])[0]),0)
    def test_maximum_and_objectives_match_explored_cells(self):
        d=load('results.json');scans=json.loads(gzip.decompress((OUT/'search_records.json.gz').read_bytes()))
        for p in d['pairs']:
            cells=[r for r in scans if r['symbol']==p['symbol'] and r['scope']=='full' and r['unknown']==0 and r['min_TP_net']>1e-10]
            self.assertAlmostEqual(max(r['net_known_lower'] for r in cells),p['models']['A']['metrics']['lower']['net'])
            for kind in ['B','C']:
                q=[r for r in cells if r['max_SL_net_loss']<=30+1e-9 and r['net_known_lower']>0 and r['trim_top3_lower']>0]
                if not q:self.assertIsNone(p['models'][kind]);continue
                m=p['models'][kind]['metrics']
                if kind=='B':self.assertAlmostEqual(max(r['trim_top3_lower'] for r in q),m['lower']['without_top3_positive_net'])
                else:self.assertEqual(max((r['TP30_definite'],r['TP45_definite'],r['trim_top3_lower']) for r in q),(m['windows']['30']['lower']['TP'],m['windows']['45']['lower']['TP'],m['lower']['without_top3_positive_net']))
    def test_train_is_purged_and_has_no_late_prices(self):
        d=load('results.json');rr={r['id']:r for r in load('inputs.json')}
        for p in d['pairs']:
            boundary=min(open_us(rr[i]) for i in p['late_ids']);self.assertLess(p['train_cut_us'],boundary)
            self.assertTrue(all(open_us(rr[i])+120*60000000<boundary for i in p['train_ids']))
            for v in p['validation'].values():
                if v:self.assertEqual(v['training_metrics']['unknown'],0)
    def test_unknown_export_has_no_point_PnL(self):
        with (OUT/'trade_outcomes.csv').open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
        self.assertEqual(len(rows),533*10)
        for r in rows:
            if r['status'] in ['UNKNOWN','NO_QUALIFIED_CONFIG']:self.assertEqual(r['net_point'],'');self.assertEqual(r['net_lower'],'')
            self.assertNotIn('TIME30',r['possible_reasons'])
    def test_inference_corrects_all30_and840_tests(self):
        values=load('edge_inference.json');self.assertEqual(len(values),30)
        for v in values:
            self.assertTrue(0<=v['BH_q_30tests']<=1)
            if v['directional_evidence']:self.assertGreater(v['day_bootstrap_CI_lower'],0);self.assertFalse(v['small_sample'])
    def test_raw_validation(self):
        d=load('raw_validation.json');self.assertTrue(d['passed']);self.assertEqual(d['pairs'],15);self.assertEqual(d['movement_windows_checked'],120);self.assertGreaterEqual(d['exit_cases'],30);self.assertGreater(d['beyond48h_exit_cases'],0)
    def test_production_unchanged(self):
        p=load('protocol.json')
        for name,value in p['production_files_before'].items():self.assertEqual(sha(ROOT/name),value,name)
        self.assertEqual(load('tape_manifest.json')['downloads'],0)
if __name__=='__main__':unittest.main(verbosity=2)
