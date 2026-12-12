"""Audit invariants and a diagnostic-only reproducer. No DB/network writes."""
import sys,unittest,json,gzip
from pathlib import Path
from copy import deepcopy
from unittest.mock import Mock
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from analyze import load,OUT,replay,net_at,levels,ms
from script.trade_manager import TradeManager
from script.engine import TradingEngine
from script.settings import PairSettings
def immediate(c):
    try:c.send(None)
    except StopIteration as e:return e.value
    raise AssertionError('Unexpected async IO')
class AuditTests(unittest.TestCase):
    def test_all_observed_geometry_checks_pass(self):
        s=load('summary.json');self.assertFalse(s['failed_checks']);self.assertEqual(s['performance']['n'],37)
        self.assertEqual(len(s['reference_checks']),15)
        self.assertTrue(all(x['n']==288 and x['relative_error']<1e-12 for x in s['reference_checks']))
    def test_bounds_and_fee_identity(self):
        for r in load('features.json'):
            self.assertLessEqual(r['candle_mfe_lower'],r['candle_mfe_upper']);self.assertLessEqual(r['candle_mae_lower'],r['candle_mae_upper'])
            self.assertLessEqual(r['net_positive_seconds_lower'],r['net_positive_seconds_upper'])
            self.assertAlmostEqual(net_at(r,r['exit']),r['profit_usdt'],places=7)
            self.assertLess(r['open_ms'],r['close_ms'])
    def test_chronological_embargo(self):
        s=load('summary.json')['split'];boundary=ms(s['first_holdout_entry']);rr=load('features.json')
        train=[r for r in rr[:len(rr)*2//3] if r['id'] not in s['embargo_ids']]
        self.assertTrue(all(r['close_ms']<boundary for r in train));self.assertEqual(len(train),23)
    def test_replay_partial_bar_does_not_assume_pre_entry_high(self):
        r={'id':1,'side':'long','fill':100,'tick':.01,'tp_bps':100,'sl_bps':100,'notional':750,'entry_fee':.27,'rate':.00036,'open_ms':30000,'close_ms':90000,'exit':100}
        x=replay(r,[[0,100,102,100,100],[60000,100,100,100,100]],1,1)
        self.assertTrue(x['ambiguous']);self.assertTrue(x['censored_branch']);self.assertLess(x['lower'],0);self.assertGreater(x['upper'],0)
    def test_replay_both_barriers_branches(self):
        r={'id':1,'side':'long','fill':100,'tick':.01,'tp_bps':100,'sl_bps':100,'notional':750,'entry_fee':.27,'rate':.00036,'open_ms':0,'close_ms':120000,'exit':100}
        x=replay(r,[[0,100,102,98,100]],1,1);self.assertTrue(x['both_barriers_same_bar']);self.assertEqual(len(x['outcomes']),2)
    def test_restart_MFE_loss_reproducer_real_engine_persistence(self):
        # The point is to reproduce the current defect, not pretend it is fixed.
        d=json.loads(next(OUT.glob('database_snapshot*')).read_text(encoding='utf-8'));t=deepcopy(next(t for t in d['virtual_trades'] if t['id']==73245))
        t['strategy_metadata']=json.loads(t['strategy_metadata']);t['strategy_metadata']['mfe_bps']=0;t['strategy_metadata']['mae_bps']=0;t['status']='open'
        for k in ['entry_price','entry_fill_price','take_profit','stop_loss','position_notional_usdt','stake_usdt','entry_fee_usdt','applied_fee_rate']:t[k]=float(t[k])
        persisted=deepcopy(t);tm=TradeManager();tm.restore_state([deepcopy(t)],1000);events=tm.on_price(t['symbol'],2.947)
        self.assertEqual(events,[]);self.assertGreater(tm.trades[0]['strategy_metadata']['mfe_bps'],70)
        repo=Mock();e=TradingEngine({t['symbol']:PairSettings(t['symbol'])},trade_manager=tm,repository=repo)
        self.assertTrue(immediate(e.persist_events(events)));repo.save_trades.assert_not_called()
        fresh=TradeManager();fresh.restore_state([persisted],1000);self.assertEqual(fresh.trades[0]['strategy_metadata']['mfe_bps'],0)
    def test_baseline_levels_match_but_ideal_fill_is_not_actual_tick_fill(self):
        rr={r['id']:r for r in load('features.json')};mismatches=0
        for r in load('exit_replay.json')['baseline']['details']:
            t=rr[r['id']];tp,sl=levels(t['side'],t['fill'],t['tick'],t['tp_bps'],t['sl_bps'])
            self.assertEqual((tp,sl),(t['tp'],t['sl']))
            mismatches+=t['profit_usdt']<r['lower']-2e-8 or t['profit_usdt']>r['upper']+2e-8
        # This limitation must remain visible; do not calibrate away overshoot.
        self.assertGreater(mismatches,0)
if __name__=='__main__':unittest.main(verbosity=2)
