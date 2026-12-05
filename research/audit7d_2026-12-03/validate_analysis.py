"""Independent checks of accounting, time cutoffs, simulator bounds and scope."""
import unittest,hashlib,sys
from core import *
from optimize_exits import levels,simulate,net_at
from tick_refinement import first_passage,ARCHIVE_END
sys.path.insert(0,str(ROOT))
from script.trade_levels import calculate_levels_from_entry,calculate_false_breakout_points


class ResearchValidation(unittest.TestCase):
    def test_tick_archive_provenance_and_replay_cutoffs(self):
        m=read('tick_manifest.json');self.assertFalse(m['errors']);self.assertEqual(len(m['series']),90)
        for x in m['series']:
            self.assertTrue(x['gzip_crc_read_to_eof'])
            p=OUT/'ticks'/f"{x['symbol']}{x['day']}.npz"
            self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),x['npz_sha256'])
            a=np.load(p)['ticks'];self.assertTrue(np.all(np.diff(a[:,0])>=0))
        rr=read('tick_replay_records.json.gz')
        for x in rr:
            if x['first_passage_ms'] is not None:
                self.assertGreaterEqual(x['first_passage_ms'],x['entry_ms']);self.assertLessEqual(x['first_passage_ms'],min(ARCHIVE_END,x['entry_ms']+86400000))
        self.assertEqual(len({x['id'] for x in rr if x['config']=='current'}),292)

    def test_public_print_first_passage_is_ordered_and_causal(self):
        r={'id':1,'symbol':'TEST','entry_ms':ARCHIVE_END-100000,'entry_fill':100.,'tick_size':.01,'side':'long','notional_usdt':750.,'entry_fee_usdt':.27,'fee_rate':.00036,'net_usdt':0.,'close_day_utc':'2026-12-02'}
        t=r['entry_ms'];a=np.array([[t-1,102],[t,100],[t+100,98.8],[t+200,101.2],[ARCHIVE_END+1,105.]])
        z=first_passage(r,a,100,100)
        self.assertEqual(z['price'],98.8);self.assertEqual(z['first_passage_ms'],t+100);self.assertFalse(z['right_censored'])
        r['side']='short';z=first_passage(r,a,100,100);self.assertEqual(z['price'],98.8);self.assertGreater(z['lower_net'],0)
        z=first_passage(r,a,500,500);self.assertTrue(z['right_censored']);self.assertIsNone(z['price']);self.assertLess(z['lower_net'],z['upper_net'])

    def test_drawdown_accumulates_pnl(self):
        self.assertAlmostEqual(drawdown([10,-3,-5,2]),8.)

    def test_financial_reconciliation(self):
        s=read('statistics.json');r=read('trades_enriched.json')['closed'];raw=snapshot()['virtual_trades'];self.assertEqual(len(r),sum(x['status']=='closed' for x in raw));self.assertAlmostEqual(sum(x['net_usdt'] for x in r),s['facts']['net_realized'],places=6)
        for x in r:self.assertLess(abs(x['net_accounting_difference']),1e-6);self.assertLess(abs(x['gross_formula_difference']),1e-6)
        self.assertLess(abs(read('cash_ledger.json')['difference']),1e-6)
        self.assertAlmostEqual(sum(x['net_usdt'] for x in s['groups']['symbol']),s['facts']['net_realized'],places=6)

    def test_causal_market_features_and_snapshot_time(self):
        for r in read('trades_enriched.json')['closed']:self.assertLessEqual(r['feature_last_closed_ms'],r['anchor_ms'])
        for m in read('candle_manifest.json')['series']:
            data=candles(m['symbol'],m['interval']);self.assertFalse(m['gaps']);self.assertEqual(len(data),m['rows']);self.assertLessEqual(data[-1][0]+m['interval']*60000,ms(snapshot()['identity']['snapshot_at']))
            p=OUT/'candles'/f"{m['symbol']}_{m['interval']}m.json.gz";self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),m['sha256'])
        f=frame('BTCUSDT');raw=candles('BTCUSDT',5);cut=11000;prefix=features(raw[:cut]);np.testing.assert_allclose(prefix.ATR14,f.ATR14.iloc[:cut],equal_nan=True)

    def test_saved_tp_sl_and_points_match_pure_code(self):
        snap=snapshot();source={r['id']:r for r in snap['virtual_trades']};bad=[];pointbad=[]
        for r in read('trades_enriched.json')['closed']:
            expected=calculate_levels_from_entry(side=r['side'],entry_price=r['entry_fill'],tick_size=r['tick_size'],take_profit_bps=r['tp_bps'],stop_loss_bps=r['sl_bps'])
            if abs(float(expected['take_profit'])-r['tp_price'])>r['tick_size']/2 or abs(float(expected['stop_loss'])-r['sl_price'])>r['tick_size']/2:bad.append(r['id'])
            meta=decode(source[r['id']]['strategy_metadata']) or {};sc=meta.get('scenario') or {}
            if sc:
                p1,p2=calculate_false_breakout_points(wall_side=source[r['id']]['wall_side'],wall_price=r['wall_price'],tick_size=r['tick_size'],point_1_offset_bps=sc['point_1_offset_bps'],point_2_distance_bps=sc['point_2_distance_bps'])
                if abs(float(p1)-float(sc['point_1']))>r['tick_size']/2 or abs(float(p2)-float(sc['point_2']))>r['tick_size']/2:pointbad.append(r['id'])
        save('price_rule_validation.json',{'tp_sl_mismatch_ids':bad,'point_mismatch_ids':pointbad});self.assertFalse(bad);self.assertFalse(pointbad)

    def test_simulator_both_touch_and_partial_minute(self):
        r={'entry_fill':100.,'tick_size':.01,'side':'long','notional_usdt':750.,'entry_fee_usdt':.27,'fee_rate':.00036,'entry_ms':60000,'id':1,'close_day_utc':'2026-01-01','net_usdt':0.}
        bars=np.array([[0,100,100,100,100,1,1],[60000,100,102,98,100,1,1],[120000,100,100,100,100,1,1]],float)
        result=simulate(r,bars,100,100);self.assertTrue(result['dual_touch_full_bar']);self.assertLess(result['lower_net'],result['upper_net'])
        r['entry_ms']=90000;result=simulate(r,bars,100,100);self.assertTrue(result['partial_entry_minute_possible_exit']);self.assertLess(result['lower_net'],result['upper_net'])
        r['side']='short';tp,sl=levels(r,100,100);self.assertEqual((tp,sl),(99.,101.))

    def test_purge_holdout_and_no_silent_censoring(self):
        cut=ms(read('tp_sl_optimization.json')['split_at_utc']);end=ms(snapshot()['identity']['snapshot_at'])
        for r in read('tp_sl_replay_records.json.gz'):
            self.assertLessEqual(r['lower_net'],r['upper_net']+1e-9)
            if r['split']=='train':self.assertLessEqual(r['entry_ms']+86400000,cut)
            if r['split']=='test':self.assertGreaterEqual(r['entry_ms'],cut);self.assertLessEqual(r['entry_ms']+86400000,end)
        self.assertTrue(all(not r['robust_proposal_gate'] for r in read('tp_sl_optimization.json')['by_pair']))

    def test_same_pair_never_has_two_observed_open_positions(self):
        rows=read('trades_enriched.json')['all_current']
        for symbol in PAIRS:
            r=sorted([x for x in rows if x['symbol']==symbol and x['entry_ms']],key=lambda x:x['entry_ms'])
            for a,b in zip(r,r[1:]):self.assertIsNotNone(a['close_ms']);self.assertLessEqual(dt(a['closed_at']),dt(b['opened_at']))

    def test_only_authorized_ui_source_changed(self):
        s=snapshot();changed=[p for p,h in s['local_source_sha256'].items() if hashlib.sha256((ROOT/p).read_bytes()).hexdigest()!=h];self.assertEqual(changed,['app/admin.py']);self.assertEqual(s['identity']['read_only'],'on')


if __name__=='__main__':unittest.main(verbosity=2)
