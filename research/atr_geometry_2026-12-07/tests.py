"""Local tests of research calculations, causal inputs and immutable geometry."""
import unittest
from decimal import Decimal
from dataclasses import FrozenInstanceError
from analyze import *
from geometry import freeze,FrozenGeometry

class ResearchTests(unittest.TestCase):
    def test_calendar_search_and_no_double_count(self):
        u=read('history_union.json');self.assertEqual(len(u),1217);self.assertEqual(len({(x['trade']['id'],x['trade']['signal_id']) for x in u}),1217)
        self.assertEqual(read('history_sources.json')['conflicts'],[])
        z=[x['trade'] for x in u if ms(REF_START)<=ms(x['trade']['closed_at'])<ms(REF_END)]
        self.assertEqual(len(z),82);self.assertEqual(sum(Decimal(str(x['profit_usdt'])) for x in z),Decimal('139.03852722'))
        closest=min(read('daily_pnl.json'),key=lambda x:abs(x['net']-160));self.assertEqual((closest['day'],closest['timezone']),('2026-11-30','Europe/Moscow'))
    def test_ATR_manual_wilder_and_last_closed_boundary(self):
        rr=[[i*300000,10.,11.,9.,10.,1.,10.] for i in range(14)]+[[14*300000,14.,15.,13.,14.,1.,14.]]
        f=frame(rr);self.assertAlmostEqual(f.ATR_price.iloc[13],2);self.assertAlmostEqual(f.ATR_price.iloc[14],31/14)
        self.assertIsNone(at(f,14*300000-1));self.assertAlmostEqual(at(f,14*300000).ATR_price,2)
        self.assertEqual(at(f,15*300000-1).end,14*300000);self.assertAlmostEqual(at(f,15*300000).ATR_price,31/14)
    def test_prefix_causality_and_future_perturbation(self):
        p=OUT/'candles/BTCUSDT_5m.json.gz';rr=json.loads(gzip.decompress(p.read_bytes()))['candles'];i=10000;short=frame(rr[:i]);full=frame(rr);self.assertAlmostEqual(short.ATR_price.iloc[-1],full.ATR_price.iloc[i-1])
        changed=[r.copy() for r in rr];changed[i][2]*=10;self.assertAlmostEqual(frame(changed).ATR_bps.iloc[i-1],full.ATR_bps.iloc[i-1])
    def test_all15_complete_reference_and_entry_causality(self):
        refs=read('references.json');self.assertEqual({r['symbol'] for r in refs},set(PAIRS));self.assertTrue(all(r['daily_atr']['n']==288 for r in refs))
        rr=json.loads(gzip.decompress((OUT/'trade_atr.json.gz').read_bytes()));self.assertEqual(len(rr),1217)
        for r in rr:
            self.assertGreater(r['entry_atr'],0);self.assertLessEqual(r['entry_atr_bar_end'],ms(r['opened_at']))
            if r['scenario_at']:
                self.assertLessEqual(r['scenario_atr_bar_end'],ms(r['scenario_at']));self.assertGreater(r['scenario_atr'],0)
        near=next(r for r in refs if r['symbol']=='NEARUSDT');self.assertEqual(near['signal_atr']['n'],0);self.assertIsNone(near['signal_atr']['median'])
    def test_hashes_candle_continuity_and_no_open_candles(self):
        manifest=read('candle_manifest.json');end=manifest['end_ms']
        for s in manifest['series']:
            p=OUT/f'candles/{s["symbol"]}_5m.json.gz';self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),s['sha256'])
            a=json.loads(gzip.decompress(p.read_bytes()))['candles'];self.assertEqual(a[-1][0]+300000,end);self.assertTrue(all(b[0]-x[0]==300000 for x,b in zip(a,a[1:])))
        self.assertLessEqual(end,ms(read('current_snapshot.json')['identity']['snapshot_at']))
    def test_full_scope_common_scale_and_fraction_units(self):
        pair=read('configuration_evidence.json')['pairs']['BTCUSDT'];v=values(pair);self.assertEqual(v['historical_level_pctbound'],20.)
        z=freeze(pair,50,25,1000000,900000,'B');out=dict(z.geometry_bps)
        self.assertEqual(set(out),set(GEOMETRY));self.assertEqual(len(ACTIVE),10)
        for k,b in v.items():self.assertEqual(out[k],2*b)
        self.assertEqual(out['false_breakout_point_1_offset_bps']/out['false_breakout_point_2_distance_bps'],v['false_breakout_point_1_offset_bps']/v['false_breakout_point_2_distance_bps'])
    def test_C_boundaries_and_extremes(self):
        for a,b,w in [(1,100,.5),(50,100,.5),(200,100,2),(1000,100,2)]:self.assertEqual(factor(a,b,'C'),w)
        self.assertEqual(factor(1000,100,'B'),10);self.assertEqual(factor(1,100,'B'),.01)
        for a in [0,-1,float('nan'),float('inf')]:
            with self.assertRaises(ValueError):factor(a,25,'C')
    def test_immutable_scenario_and_serialized_restart(self):
        p=read('configuration_evidence.json')['pairs']['BTCUSDT'];z=freeze(p,50,25,1000000,900000,'B');before=z.to_json_value();restored=FrozenGeometry.from_json_value(json.loads(json.dumps(before)))
        self.assertEqual(z,restored)
        with self.assertRaises(FrozenInstanceError):restored.scale=3
        later=freeze(p,100,25,1300000,1200000,'B');self.assertEqual(z.scale,2);self.assertEqual(later.scale,4);self.assertEqual(z.to_json_value(),before)
        for event,bar in [(1000000,1000001),(1000000,400000)]:
            with self.assertRaises(ValueError):freeze(p,50,25,event,bar)
    def test_risk_and_rounding(self):
        for r in read('risk.json'):
            self.assertAlmostEqual(r['nominal_gross_stop_loss_USDT'],750*r['SL_bps']/10000)
            self.assertAlmostEqual(r['nominal_stop_plus_maker_fees_USDT'],r['nominal_gross_stop_loss_USDT']+.54)
        for r in read('quantization.json'):
            self.assertGreaterEqual(r['ticks'],1-1e-6);self.assertAlmostEqual(r['ticks'],round(r['ticks']),places=6)
            self.assertGreaterEqual(r['rounding_relative_error'],-1e-9)
    def test_actual_money_and_settings_evidence(self):
        for x in read('history_union.json'):
            r=x['trade'];e=float(r.get('entry_fill_price') or r['entry_price']);side=1 if r['side']=='long' else -1;n=float(r.get('position_notional_usdt') or r['stake_usdt']);net=n*side*(float(r['exit_price'])-e)/e-float(r.get('entry_fee_usdt') or 0)-float(r.get('exit_fee_usdt') or 0)
            self.assertAlmostEqual(net,float(r['profit_usdt']),places=6)
        config=read('configuration_evidence.json')
        for e in config['evidence']:
            self.assertEqual(e['between_snapshot_changed_fields'],[]);self.assertTrue(e['updated_before_reference'])
            keys={'actual_p1_bps':'false_breakout_point_1_offset_bps','actual_p2_bps':'false_breakout_point_2_distance_bps','actual_tp_bps':'false_breakout_take_profit_bps','actual_sl_bps':'false_breakout_stop_loss_bps'}
            for k,variants in e['observed_variants'].items():self.assertTrue(all(v==float(config['pairs'][e['symbol']][keys[k]]) for v in variants))
    def test_production_source_unchanged_and_READ_ONLY(self):
        snap=read('current_snapshot.json');self.assertEqual(snap['identity']['read_only'],'on');scope=read('scope.json')
        for k,h in scope['code_sha256'].items():
            self.assertEqual(h,hashlib.sha256((ROOT/k).read_bytes().replace(b'\r\n',b'\n')).hexdigest());self.assertEqual(h,snap['source_sha256'][k])

if __name__=='__main__':unittest.main(verbosity=2)
