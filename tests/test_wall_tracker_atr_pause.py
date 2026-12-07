"""Unknown qualification is a pause, not a checked negative Scanner result."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch
import unittest

from script.market_data import analyze_synced_orderbook
from script.orderbook import LocalOrderBook
from script.wall_tracker import WallTracker
from script.trade_flow import TradeFlow
from tests.test_atr_geometry import ATRHarness,Clock,T0,pair
from tests.test_false_breakout_level_snapshot import run_immediate


class WallTrackerATRPauseTests(ATRHarness):
    def setUp(self):
        super().setUp()
        self.seconds=230.
        for target in ['script.wall_tracker.time.monotonic','script.market_data.monotonic']:
            p=patch(target,side_effect=lambda:self.seconds);p.start();self.addCleanup(p.stop)
        p=patch('script.wall_tracker.datetime',Clock);p.start();self.addCleanup(p.stop)
        self.at(230)
        self.tracker=WallTracker(min_age_seconds=40)
        self.book=LocalOrderBook()
        self.book.load_snapshot({'u':1,'seq':1,'b':[[99.899,1]],
            'a':[[100.,10000],[100.001,1],[100.002,1]]})
        self.flow=TradeFlow().get_flow()

    def at(self,seconds):
        self.seconds=float(seconds);Clock.fixed=T0+timedelta(seconds=seconds)

    def scan(self,g,settings=None,generation=1,last_price=99.9):
        return analyze_synced_orderbook(self.book,last_price,self.flow,settings or pair(),self.tracker,
            atr_required=True,atr_geometry=g,connection_generation=generation)

    def wall(self):return self.tracker.walls[('sell',100.)]

    def credit39(self):
        g=self.geometry();self.scan(g);self.at(269);self.scan(g)
        self.assertAlmostEqual(self.tracker.qualification_age(self.wall()),39)
        return g

    def credit40(self):
        self.at(220);g=self.geometry();self.scan(g);self.at(260);result=self.scan(g)
        self.assertEqual(len(result['stable_walls']),1)
        return g

    def test_boundary_missing_new_candle_freezes_instead_of_qualifying_or_resetting(self):
        old=self.credit39();identity=self.wall()['first_seen_at'];start=self.wall()['first_seen']
        self.at(270)
        with patch.object(self.tracker,'update',wraps=self.tracker.update) as observe:
            result=self.scan(old)  # Previous bar became stale exactly at10:05:00.
        self.assertIsNone(observe.call_args.args[0])
        self.assertFalse(result['qualification_available']);self.assertTrue(result['atr_error'])
        self.assertEqual(result['wall_events'],[]);self.assertEqual(result['stable_walls'],())
        self.assertEqual(self.wall()['qualification_state'],'unknown')
        self.assertEqual(self.wall()['first_seen'],start)
        self.assertEqual(self.wall()['first_seen_at'],identity)
        self.assertEqual(self.tracker.qualification_transitions,{'lost':0,'restored':0})
        self.at(310);self.scan(None)
        self.assertAlmostEqual(self.tracker.qualification_age(self.wall()),39)
        self.assertAlmostEqual(self.scan(None)['tracked_walls'][0]['age_seconds'],39)

    def test_REST_delay_excluded_and_same_predicates_resume_only_after_new_check(self):
        old=self.credit39();self.at(270);self.scan(None);self.at(290);self.scan(None)
        self.at(300);new=self.geometry();self.assertNotEqual(old.snapshot_id,new.snapshot_id)
        resumed=self.scan(new)
        self.assertEqual(resumed['stable_walls'],())
        self.assertAlmostEqual(self.tracker.qualification_age(self.wall()),39)
        self.at(301);stable=self.scan(new)
        self.assertEqual(len(stable['stable_walls']),1)
        self.assertAlmostEqual(stable['stable_walls'][0]['age'],40)
        self.assertEqual(stable['stable_walls'][0]['atr_geometry_id'],new.snapshot_id)

    def test_boundary_during_scan_is_unknown_not_a_new_qualification(self):
        from script import market_data
        old=self.credit39();real_find=market_data.find_walls
        def cross_boundary(*args,**kwargs):
            result=real_find(*args,**kwargs);self.at(270);return result
        with patch.object(market_data,'find_walls',side_effect=cross_boundary),patch.object(self.tracker,'update',wraps=self.tracker.update) as observe:
            result=self.scan(old)
        self.assertIsNone(observe.call_args.args[0]);self.assertFalse(result['qualification_available'])
        self.assertAlmostEqual(self.tracker.qualification_age(self.wall()),39)
        self.assertEqual(self.tracker.qualification_transitions,{'lost':0,'restored':0})

    def test_already_STABLE_is_not_published_during_error_and_rechecked_on_resume(self):
        old=self.credit40();identity=self.wall()['first_seen_at']
        self.at(265);error=self.scan(None)  # HTTP/ATR error can occur within the same bar.
        self.assertFalse(error['stable_walls']);self.assertFalse(self.tracker.get_stable_walls())
        self.at(268);resumed=self.scan(old)
        self.assertEqual(len(resumed['stable_walls']),1)
        self.assertAlmostEqual(resumed['stable_walls'][0]['age'],40)
        self.assertEqual(self.wall()['first_seen_at'],identity)

    def test_new_scale_restarts_even_when_current_wall_passes_both_geometries(self):
        for scale in [.75,2.]:
            with self.subTest(scale=scale):
                self.tracker=WallTracker(min_age_seconds=40)
                self.credit40();identity=self.wall()['first_seen_at']
                self.at(270);self.scan(None);self.at(300)
                new=self.geometry(scale=scale);result=self.scan(new)
                self.assertTrue(result['candidates']);self.assertFalse(result['stable_walls'])
                self.assertAlmostEqual(self.tracker.qualification_age(self.wall()),0)
                self.assertEqual(self.wall()['first_seen_at'],identity)
                self.at(339);self.assertFalse(self.scan(new)['stable_walls'])
                self.at(340);self.assertEqual(len(self.scan(new)['stable_walls']),1)

    def test_scale_change_without_pause_also_revalidates_STABLE_history(self):
        self.credit40();self.at(261);new=self.geometry(scale=2)
        self.assertFalse(self.scan(new)['stable_walls'])
        self.assertAlmostEqual(self.tracker.qualification_age(self.wall()),0)

    def test_same_geometry_ID_does_not_hide_changed_nonATR_criteria_or_generation(self):
        for change in ['ratio','notional','generation']:
            with self.subTest(change=change):
                self.tracker=WallTracker(min_age_seconds=40);g=self.credit40();self.at(261)
                settings=replace(pair(),**({'min_wall_ratio':3} if change=='ratio' else
                    {'min_wall_notional_usdt':200} if change=='notional' else {}))
                result=self.scan(g,settings,2 if change=='generation' else 1)
                self.assertTrue(result['candidates']);self.assertFalse(result['stable_walls'])
                self.assertAlmostEqual(self.tracker.qualification_age(self.wall()),0)

    def test_checked_empty_still_resets_qualification_normally(self):
        g=self.credit40();self.at(261);self.book.asks[100.]=1
        with patch.object(self.tracker,'update',wraps=self.tracker.update) as observe:
            result=self.scan(g)
        self.assertEqual(observe.call_args.args[0],[])
        self.assertTrue(result['qualification_available']);self.assertIsNone(result['atr_error'])
        self.assertFalse(self.wall()['qualifies']);self.assertEqual(self.wall()['qualification_state'],'verified')
        self.assertEqual(self.tracker.qualification_transitions['lost'],1)
        self.assertEqual(result['wall_events'],[])

    def test_new_geometry_rejecting_wall_resets_without_fake_disappearance(self):
        self.credit40();self.at(270);self.scan(None);self.at(300)
        result=self.scan(self.geometry(scale=.1))  # Wall still exists, but outside new radius.
        self.assertFalse(self.wall()['qualifies']);self.assertFalse(result['stable_walls'])
        self.assertEqual(result['wall_events'],[])
        self.assertEqual(self.tracker.qualification_transitions['lost'],1)

    def test_real_disappearance_is_checked_even_during_ATR_pause(self):
        self.credit40();old_identity=self.wall()['first_seen_at'];self.at(270);self.scan(None)
        self.book.asks.pop(100.);self.at(280);result=self.scan(None)
        self.assertEqual([e['event'] for e in result['wall_events']],['REMOVED'])
        self.assertNotIn(('sell',100.),self.tracker.walls)
        self.book.asks[100.]=10000;self.at(300);self.scan(self.geometry())
        self.assertNotEqual(self.wall()['first_seen_at'],old_identity)
        self.assertAlmostEqual(self.tracker.qualification_age(self.wall()),0)

    def test_aggressive_flow_kept_once_across_pause_and_true_consumption(self):
        self.credit40();self.at(270);self.scan(None)
        self.flow['buy_volume_by_price_total']={100.:1000000.}
        self.at(280);self.scan(None);self.at(290);self.scan(None)
        self.assertEqual(self.wall()['aggressive_volume'],1000000.)
        self.book.asks.pop(100.);self.at(295);result=self.scan(None)
        self.assertEqual([e['event'] for e in result['wall_events']],['CONSUMED'])
        self.assertEqual(result['wall_events'][0]['aggressive_volume'],1000000.)

    def test_unchecked_book_never_asserts_removal_and_cannot_preserve_continuity(self):
        self.credit40();self.at(270);self.book.synchronized=False;self.book.asks.pop(100.)
        result=self.tracker.update(None,self.book,self.flow)
        self.assertEqual(result,[]);self.assertIn(('sell',100.),self.tracker.walls)
        self.assertFalse(self.wall()['qualification_continuity'])
        self.book.synchronized=True;self.book.asks[100.]=10000;self.at(300)
        self.assertFalse(self.scan(self.geometry())['stable_walls'])
        self.assertAlmostEqual(self.tracker.qualification_age(self.wall()),0)

    def test_ratio_break_during_pause_forbids_reusing_old_qualification(self):
        self.credit40();self.at(270);self.book.asks[100.]=1;self.scan(None)
        self.assertFalse(self.wall()['qualification_continuity'])
        self.assertAlmostEqual(self.tracker.qualification_age(self.wall()),40)
        self.book.asks[100.]=10000;self.at(300);result=self.scan(self.geometry())
        self.assertTrue(result['candidates']);self.assertFalse(result['stable_walls'])
        self.assertAlmostEqual(self.tracker.qualification_age(self.wall()),0)

    def test_median_break_while_wall_itself_unchanged_also_invalidates_history(self):
        self.credit40();self.at(270)
        self.book.asks[100.001]=10000;self.book.asks[100.002]=10000
        self.scan(None);self.assertFalse(self.wall()['qualification_continuity'])
        self.book.asks[100.001]=1;self.book.asks[100.002]=1;self.at(300)
        self.assertFalse(self.scan(self.geometry())['stable_walls'])
        self.assertAlmostEqual(self.tracker.qualification_age(self.wall()),0)

    def test_quiet_ATR_expiry_does_not_keep_publishing_or_credit_unknown_gap(self):
        self.credit40();self.at(300)
        self.assertFalse(self.tracker.get_stable_walls())
        self.assertAlmostEqual(self.tracker.qualification_age(self.wall()),40)
        self.assertFalse(self.scan(self.geometry())['stable_walls'])
        self.assertAlmostEqual(self.tracker.qualification_age(self.wall()),0)

    def test_unknown_initial_ATR_creates_no_walls_or_scenarios(self):
        result=self.scan(None)
        self.assertEqual(self.tracker.walls,{})
        self.assertEqual(result['wall_events'],[]);self.assertEqual(result['stable_walls'],())
        self.assertFalse(result['qualification_available'])

    def test_pause_at_monotonic_zero_does_not_accrue_time(self):
        self.at(0);g=self.geometry();self.scan(g)
        self.at(1);self.scan(None)
        self.assertEqual(self.wall()['qualification_paused_at'],0.)
        self.at(100);self.scan(None)
        self.assertEqual(self.tracker.qualification_age(self.wall()),0.)
        self.at(200);self.assertFalse(self.scan(g)['stable_walls'])
        self.assertEqual(self.tracker.qualification_age(self.wall()),0.)
        self.at(240);self.assertEqual(len(self.scan(g)['stable_walls']),1)

    def test_existing_PENDING_geometry_and_entry_survive_pause_without_new_admissions(self):
        e,w,g,_=self.engine();p,scenario=self.pending(e,w)
        frozen=deepcopy(p['strategy_metadata']['atr_geometry'])
        self.tracker.seed_lifecycle_identities({('sell',100.):w['first_seen_at']})
        self.scan(g);self.at(240);e.set_historical_levels('BTCUSDT',(),'ATR_TEST_FAILURE')
        for price in [scenario['point_2'],scenario['point_1']]:
            self.record_tick(e,w,price)
            result=self.scan(None,last_price=price)
            e.record_wall_analysis('BTCUSDT',price,result)
            with patch.object(e.trade_manager,'get_expired_manual_wall_block_ids') as release:
                run_immediate(e.process_market_update('BTCUSDT',price,result['stable_walls'],
                    result['wall_events'],result['candidates'],event_source='ticker'))
                release.assert_not_called()
        self.assertEqual(p['status'],'open')
        self.assertEqual(p['strategy_metadata']['atr_geometry'],frozen)
        state=e.export_strategy_states('BTCUSDT')['false_breakout']
        current=next(iter(state['scenarios'].values()))
        self.assertEqual(current['point_1'],scenario['point_1']);self.assertEqual(current['point_2'],scenario['point_2'])
        self.record_tick(e,w,p['take_profit'])
        result=self.scan(None,last_price=p['take_profit'])
        e.record_wall_analysis('BTCUSDT',p['take_profit'],result)
        run_immediate(e.process_market_update('BTCUSDT',p['take_profit'],result['stable_walls'],
            result['wall_events'],result['candidates'],event_source='ticker'))
        self.assertEqual(p['status'],'closed')
        state=e.export_strategy_states('BTCUSDT')['false_breakout']
        self.assertEqual(state['counters']['created'],1)
        self.assertEqual(p['strategy_metadata']['atr_geometry'],frozen)

if __name__=='__main__':unittest.main(verbosity=2)
