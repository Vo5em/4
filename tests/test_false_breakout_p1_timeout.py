from tests.exit_policy_fixtures import use_legacy_exit_policy
"""P1 clock, real strategy/execution paths, atomic persistence and restart.

No network/production DB. Repository round trips use disposable SQLite JSON.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from threading import Barrier
from time import monotonic
import unittest
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://127.0.0.1/crypto_bot_test")

from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from database import request as repository
from database.models import VirtualTrade, PairStrategyConfig, RuntimeState
from app.runtime import RuntimeController
from script.engine import TradingEngine
from script.false_breakout_timeout import p1_deadline, p1_expiry_reason
from script.settings import PairSettings, TradingSettings
from script.strategies import FalseBreakoutStrategy, StrategyContext, _wall_id
from script.trade_levels import FALSE_BREAKOUT_PENDING_TIMEOUT_SECONDS, calculate_levels_from_entry
from script.trade_manager import TradeManager
from script.wall_tracker import WallTracker
from tests.test_false_breakout_level_snapshot import LocalSession, run_immediate

T0 = datetime(2026, 12, 4, 10, tzinfo=timezone.utc)


class Clock(datetime):
    fixed = T0

    @classmethod
    def now(cls, tz=None):
        value = cls.fromtimestamp(cls.fixed.timestamp(), tz or timezone.utc)
        return value if tz else value.replace(tzinfo=None)


class P1Harness(unittest.TestCase):
    def setUp(self):
        use_legacy_exit_policy(self)
        Clock.fixed = T0
        for module in ("script.strategies", "script.trade_manager", "script.engine"):
            p = patch(module + ".datetime", Clock);p.start();self.addCleanup(p.stop)
        p = patch("script.strategies.record_scenario_event");self.journal = p.start();self.addCleanup(p.stop)
        self.pair = PairSettings("ETHUSDT", max_wall_distance_bps=1000,
                                 false_breakout_point_1_offset_bps=5,
                                 false_breakout_point_2_distance_bps=10,
                                 false_breakout_observation_timeout_seconds=3600,
                                 false_breakout_take_profit_bps=20,
                                 false_breakout_stop_loss_bps=15)

    def at(self, seconds):
        Clock.fixed = T0 + timedelta(seconds=seconds)

    def context(self, side="sell", **kwargs):
        wall = {"side":side,"price":100.,"first_seen_at":"p1-clock-"+side,
                "current_size":5000.,"wall_ratio":900.,"age":60.}
        level = {"price":100.,"type":"RESISTANCE" if side=="sell" else "SUPPORT",
                 "trading_status":"ACTIVE","price_position":"ABOVE" if side=="sell" else "BELOW",
                 "trading_filter_eligible":True,"touch_count":2}
        return replace(StrategyContext(symbol="ETHUSDT", last_price=100.,stable_walls=(wall,),
                       wall_events=(),settings=self.pair,historical_levels=(level,),tick_size=.01),**kwargs)

    def point1(self, side="sell", **kwargs):
        strategy = FalseBreakoutStrategy();ctx = self.context(side, **kwargs)
        strategy.evaluate(ctx)
        scenario, = strategy._scenarios[ctx.symbol].values()
        strategy.evaluate(replace(ctx,last_price=scenario['point_1']))
        return strategy,ctx,scenario

    def pending(self, side="sell", seconds=10):
        strategy,ctx,scenario = self.point1(side)
        self.at(seconds)
        signal, = strategy.evaluate(replace(ctx,last_price=scenario['point_2']))
        manager = TradeManager(TradingSettings())
        manager.last_prices[ctx.symbol] = scenario['point_2']
        trade = manager.create_trade(signal,ctx.settings)
        self.assertIsNotNone(trade)
        return strategy,ctx,scenario,manager,trade


class P1TimeoutTests(P1Harness):
    def test_entry_before_deadline_for_long_and_short(self):
        for side in ('buy','sell'):
            self.at(0)
            _,ctx,sc,manager,trade = self.pending(side,590)
            self.at(599.999999)
            manager.on_price(ctx.symbol,sc['point_1'])
            self.assertEqual(trade['status'],'open')
            self.assertLess(trade['opened_at'],T0+timedelta(seconds=600))

    def test_exact_boundary_and_later_entry_cancel_without_fee(self):
        for age in (600,600.000001,900):
            self.at(0)
            _,ctx,sc,manager,trade = self.pending(seconds=590)
            self.at(age)
            events = manager.on_price(ctx.symbol,sc['point_1'])
            self.assertEqual(trade['status'],'cancelled')
            self.assertEqual(trade['close_reason'],'P1_TO_ENTRY_TIMEOUT')
            self.assertEqual(manager.balance_usdt,1000)
            self.assertEqual(sum(e['event']=='ENTRY_CANCELLED' for e in events),1)
            self.assertEqual(manager.on_price(ctx.symbol,sc['point_2']),[])

    def test_point2_at_deadline_never_creates_pending(self):
        strategy,ctx,sc = self.point1()
        self.at(600)
        self.assertEqual(strategy.evaluate(replace(ctx,last_price=sc['point_2'])),[])
        self.assertEqual(sc['status'],'CANCELLED')
        self.assertEqual(sc['cancel_reason'],'P1_TO_ENTRY_TIMEOUT')

    def test_late_point2_does_not_restart_budget_at_pending(self):
        strategy,ctx,sc,manager,trade = self.pending(seconds=599)
        self.assertEqual(trade['strategy_metadata']['scenario']['point_1_reached_at'],T0.isoformat())
        self.assertEqual(p1_deadline(sc,600),T0+timedelta(seconds=600))
        self.at(600)
        self.assertEqual(manager.cancel_expired_false_breakout_pending()[0]['reason'],'P1_TO_ENTRY_TIMEOUT')
        self.assertEqual(strategy.evaluate(replace(ctx,trade_states=tuple(manager.trades))),[])
        self.assertEqual(strategy.diagnostics(ctx.symbol)['cancelled_scenarios'],1)

    def test_repeated_point1_and_wall_refresh_do_not_extend_timer(self):
        strategy,ctx,sc = self.point1()
        original=(sc['point_1_reached_at'],sc['p1_to_entry_deadline_at'])
        for seconds,price in ((50,100.),(100,sc['point_1']),(500,100.)):
            self.at(seconds)
            wall={**ctx.stable_walls[0],'current_size':9000.,'wall_ratio':950.}
            strategy.evaluate(replace(ctx,last_price=price,stable_walls=(wall,),
                                      false_breakout_p1_to_entry_timeout_seconds=900))
        self.assertEqual((sc['point_1_reached_at'],sc['p1_to_entry_deadline_at']),original)
        self.at(600);strategy.evaluate(replace(ctx,price_updated=False))
        self.assertEqual(sc['cancel_reason'],'P1_TO_ENTRY_TIMEOUT')

    def test_broken_after_admission_does_not_cancel_unexpired_scenario(self):
        strategy,ctx,sc=self.point1();self.at(599)
        levels=tuple({**l,'trading_status':'BROKEN','trading_filter_eligible':False} for l in ctx.historical_levels)
        signal,=strategy.evaluate(replace(ctx,last_price=sc['point_2'],historical_levels=levels))
        self.assertEqual(signal.strategy_metadata['scenario']['level_status'],'ACTIVE')
        self.at(600);strategy.evaluate(replace(ctx,price_updated=False,historical_levels=levels))
        self.assertEqual(sc['cancel_reason'],'P1_TO_ENTRY_TIMEOUT')

    def test_v2_wait_for_reclaim_is_inside_same_timer(self):
        pair=replace(self.pair,false_breakout_v2_share_bps=10000)
        strategy,ctx,sc=self.point1(settings=pair);self.at(590)
        self.assertEqual(strategy.evaluate(replace(ctx,last_price=sc['point_2'])),[])
        self.assertEqual(sc['status'],'POINT_2_REACHED')
        self.at(600);strategy.evaluate(replace(ctx,price_updated=False))
        self.assertEqual(sc['cancel_reason'],'P1_TO_ENTRY_TIMEOUT')

    def test_delayed_price_uses_original_event_time_not_processing_time(self):
        strategy= FalseBreakoutStrategy();ctx=self.context();strategy.evaluate(ctx)
        sc,=strategy._scenarios[ctx.symbol].values()
        self.at(599)
        strategy.evaluate(replace(ctx,last_price=sc['point_1'],price_event_at=T0))
        self.assertEqual(sc['point_1_reached_at'],T0.isoformat())
        self.at(600);strategy.evaluate(replace(ctx,last_price=sc['point_2']))
        self.assertEqual(sc['cancel_reason'],'P1_TO_ENTRY_TIMEOUT')

    def test_future_event_time_cannot_extend_deadline(self):
        strategy,ctx,sc=self.point1(price_event_at=T0+timedelta(hours=1))
        self.assertEqual(sc['point_1_reached_at'],T0.isoformat())

    def test_two_support_scenarios_have_independent_clocks(self):
        ctx=self.context('buy')
        walls=tuple({**ctx.stable_walls[0],'price':price,'first_seen_at':str(price)} for price in (100.,101.))
        levels=tuple({**ctx.historical_levels[0],'price':price} for price in (100.,101.))
        ctx=replace(ctx,stable_walls=walls,historical_levels=levels,last_price=102.)
        strategy=FalseBreakoutStrategy();strategy.evaluate(ctx)
        lower,upper=sorted(strategy._scenarios[ctx.symbol].values(),key=lambda s:s['wall_price'])
        strategy.evaluate(replace(ctx,last_price=upper['point_1']))
        self.at(200);strategy.evaluate(replace(ctx,last_price=lower['point_1']))
        self.at(590);strategy.evaluate(replace(ctx,last_price=lower['point_2']))
        self.at(600);signals=strategy.evaluate(replace(ctx,price_updated=False))
        self.assertEqual(upper['status'],'CANCELLED');self.assertEqual(lower['status'],'PENDING')
        self.assertEqual([s.wall_id for s in signals],[lower['wall_id']])
        self.assertEqual(p1_deadline(lower,600),T0+timedelta(seconds=800))

    def test_two_resistance_scenarios_have_independent_clocks(self):
        ctx=self.context('sell')
        walls=tuple({**ctx.stable_walls[0],'price':price,'first_seen_at':str(price)} for price in (100.,101.))
        levels=tuple({**ctx.historical_levels[0],'price':price} for price in (100.,101.))
        ctx=replace(ctx,stable_walls=walls,historical_levels=levels,last_price=99.)
        strategy=FalseBreakoutStrategy();strategy.evaluate(ctx)
        lower,upper=sorted(strategy._scenarios[ctx.symbol].values(),key=lambda s:s['wall_price'])
        strategy.evaluate(replace(ctx,last_price=lower['point_1']))
        self.at(200);strategy.evaluate(replace(ctx,last_price=upper['point_1']))
        self.at(590);strategy.evaluate(replace(ctx,last_price=upper['point_2']))
        self.at(600);signals=strategy.evaluate(replace(ctx,price_updated=False))
        self.assertEqual(lower['status'],'CANCELLED');self.assertEqual(upper['status'],'PENDING')
        self.assertEqual([s.wall_id for s in signals],[upper['wall_id']])
        self.assertEqual(p1_deadline(upper,600),T0+timedelta(seconds=800))

    def test_market_entry_cannot_bypass_missing_or_expired_first_point1(self):
        strategy,ctx,sc,_,trade=self.pending()
        data={**trade,'entry_mode':'market','signal_id':'market-test'}
        for metadata,age,reason in ((None,599,'P1_TO_ENTRY_TIME_UNAVAILABLE'),
                                    (trade['strategy_metadata'],600,'P1_TO_ENTRY_TIMEOUT')):
            self.at(age);manager=TradeManager()
            self.assertIsNone(manager.create_trade({**data,'strategy_metadata':metadata},ctx.settings))
            self.assertEqual(manager.last_create_rejection_reason,reason)
            self.assertEqual(manager.trades,[])

    def test_wall_lifecycle_restoration_does_not_mix_symbols_at_same_price(self):
        _,ctx,_,manager,trade=self.pending()
        other={**deepcopy(trade),'symbol':'BTCUSDT','wall_id':'BTCUSDT:sell:100:btc-wall',
               'signal_id':'false_breakout:BTCUSDT:sell:100:btc-wall'}
        manager.trades.append(other)
        engine=TradingEngine({ctx.symbol:ctx.settings},trade_manager=manager)
        self.assertEqual(engine.get_wall_lifecycle_identities('ETHUSDT')[('sell',100.)],'p1-clock-sell')
        self.assertEqual(engine.get_wall_lifecycle_identities('BTCUSDT')[('sell',100.)],'btc-wall')

    def test_timeout_tombstone_survives_qualification_loss_but_new_wall_is_independent(self):
        strategy,ctx,sc=self.point1();self.at(600)
        strategy.evaluate(replace(ctx,stable_walls=(),price_updated=False))
        for _ in range(3):self.assertEqual(strategy.evaluate(ctx),[])
        self.assertEqual(strategy.export_symbol_state(ctx.symbol)['counters']['created'],1)
        self.assertEqual(strategy.diagnostics(ctx.symbol)['cancelled_scenarios'],1)
        wall=ctx.stable_walls[0]
        strategy.evaluate(replace(ctx,stable_walls=(),wall_events=({**wall,'event':'REMOVED'},)))
        newwall={**wall,'first_seen_at':'genuinely-new-lifecycle'}
        strategy.evaluate(replace(ctx,stable_walls=(newwall,)))
        self.assertEqual(strategy.diagnostics(ctx.symbol)['observing'],1)

    def test_pre_pending_restart_preserves_wall_identity_and_first_point1(self):
        strategy,ctx,sc=self.point1()
        state=json.loads(json.dumps(strategy.export_symbol_state(ctx.symbol)))
        engine=TradingEngine({ctx.symbol:ctx.settings},strategy_states={ctx.symbol:{'false_breakout':state}})
        ids=engine.get_wall_lifecycle_identities(ctx.symbol)
        self.assertEqual(ids[('sell',100.)],'p1-clock-sell')
        tracker=WallTracker();tracker.seed_lifecycle_identities(ids)
        self.assertEqual(tracker._restored_lifecycle_identities[('sell',100.)],'p1-clock-sell')
        restored=next(s for s in engine.strategy_registry.get_enabled() if s.strategy_id=='false_breakout')
        self.at(600)
        self.assertEqual(restored.evaluate(ctx),[])
        self.assertEqual(restored.diagnostics(ctx.symbol)['cancelled_scenarios'],1)

    def test_known_wall_end_survives_restart_without_seeding_old_trade_identity(self):
        strategy,ctx,sc,manager,trade=self.pending();self.at(600)
        manager.cancel_expired_false_breakout_pending()
        oldwall=ctx.stable_walls[0]
        strategy.evaluate(replace(ctx,stable_walls=(),wall_events=({**oldwall,'event':'REMOVED'},),
                                  trade_states=tuple(manager.trades)))
        state=json.loads(json.dumps(strategy.export_symbol_state(ctx.symbol)))
        self.assertEqual(state['scenarios'],{})
        engine=TradingEngine({ctx.symbol:ctx.settings},trade_manager=manager,
                            strategy_states={ctx.symbol:{'false_breakout':state}})
        self.assertNotIn(('sell',100.),engine.get_wall_lifecycle_identities(ctx.symbol))
        self.at(601)
        fresh={**oldwall,'first_seen_at':Clock.now(timezone.utc).isoformat()}
        restored=next(s for s in engine.strategy_registry.get_enabled() if s.strategy_id=='false_breakout')
        restored.evaluate(replace(ctx,stable_walls=(fresh,)))
        self.assertEqual(restored.diagnostics(ctx.symbol)['observing'],1)
        self.assertEqual(engine.get_wall_lifecycle_identities(ctx.symbol)[('sell',100.)],fresh['first_seen_at'])

    def test_expired_signal_is_rejected_without_new_cancelled_trade_row(self):
        strategy,ctx,sc,_,_=self.pending()
        self.at(599);signal,=strategy.evaluate(replace(ctx,last_price=sc['point_2']))
        self.at(600);manager=TradeManager()
        self.assertIsNone(manager.create_trade(signal,ctx.settings))
        self.assertEqual(manager.last_create_rejection_reason,'P1_TO_ENTRY_TIMEOUT')
        self.assertEqual(manager.trades,[])

    def test_final_guard_catches_time_advance_during_entry_calculation(self):
        _,ctx,sc,manager,trade=self.pending();self.at(599.999)
        def delayed(**kw):
            self.at(600)
            return calculate_levels_from_entry(**kw)
        with patch('script.trade_manager.calculate_levels_from_entry',side_effect=delayed):
            manager.on_price(ctx.symbol,sc['point_1'])
        self.assertEqual(trade['close_reason'],'P1_TO_ENTRY_TIMEOUT');self.assertEqual(manager.balance_usdt,1000)

    def test_thread_race_expiry_vs_entry_cancels_once_at_600(self):
        _,ctx,sc,manager,trade=self.pending();self.at(600);barrier=Barrier(2)
        def enter():barrier.wait();return manager.on_price(ctx.symbol,sc['point_1'])
        def expire():barrier.wait();return manager.cancel_expired_false_breakout_pending()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(enter),pool.submit(expire)];events=[e for f in futures for e in f.result()]
        self.assertEqual(sum(e['event']=='ENTRY_CANCELLED' for e in events),1)
        self.assertEqual(trade['status'],'cancelled');self.assertIsNone(trade['opened_at'])

    def test_restart_pending_does_not_reset_first_time(self):
        _,ctx,sc,manager,trade=self.pending(seconds=590)
        restored=TradeManager();restored.restore_state(deepcopy(manager.trades),manager.balance_usdt)
        self.at(600);restored.on_price(ctx.symbol,sc['point_2'])
        r,=restored.trades
        self.assertEqual(r['close_reason'],'P1_TO_ENTRY_TIMEOUT')
        self.assertEqual(r['strategy_metadata']['scenario']['point_1_reached_at'],T0.isoformat())

    def test_missing_legacy_p1_is_not_invented_and_open_closed_are_untouched(self):
        _,ctx,sc,manager,trade=self.pending()
        trade['strategy_metadata']=None
        manager.on_price(ctx.symbol,sc['point_1'])
        self.assertEqual(trade['close_reason'],'P1_TO_ENTRY_TIME_UNAVAILABLE')
        for status in ('open','closed'):
            trade.update(status=status,profit_usdt=12.34)
            old=deepcopy(trade);self.at(1200)
            self.assertEqual(manager.cancel_expired_false_breakout_pending(),[])
            self.assertEqual(trade,old)

    def test_global_configuration_and_unrelated_runtime_updates_preserve_limit(self):
        with patch.dict(os.environ,{'FALSE_BREAKOUT_P1_TO_ENTRY_TIMEOUT_SECONDS':'321'}):
            settings=TradingSettings();self.assertEqual(settings.false_breakout_p1_to_entry_timeout_seconds,321)
        for v in (0,-1,float('nan'),float('inf'),True,'600'):
            with self.assertRaises(ValueError):TradingSettings(false_breakout_p1_to_entry_timeout_seconds=v)
        engine=TradingEngine({self.pair.symbol:self.pair},settings)
        runtime=RuntimeController(engine)
        run_immediate(runtime.update_stake(12));run_immediate(runtime.update_max_open_trades(15))
        self.assertEqual(engine.trading_settings.false_breakout_p1_to_entry_timeout_seconds,321)
        self.assertEqual(FALSE_BREAKOUT_PENDING_TIMEOUT_SECONDS,900)

    def test_timezone_and_microsecond_boundary(self):
        sc={'point_1_reached_at':'2026-12-04T13:00:00+03:00'}
        self.assertIsNone(p1_expiry_reason(sc,T0+timedelta(seconds=599.999999),600))
        self.assertEqual(p1_expiry_reason(sc,T0+timedelta(seconds=600),600),'P1_TO_ENTRY_TIMEOUT')


class RepositorySpy:
    def __init__(self,fail=False):self.calls=[];self.fail=fail
    async def save_trades_with_strategy_states(self,trades,balance,mode,states):
        if self.fail:raise OSError('simulated failure')
        self.calls.append((deepcopy(trades),deepcopy(states)))
    async def save_trades(self,trades,balance,engine_mode=None):
        if self.fail:raise OSError('simulated failure')
        self.calls.append((deepcopy(trades),{}))


class P1EnginePersistenceTests(P1Harness):
    def engine_pending(self):
        from tests import level_snapshot_engine_fixture as fixture
        engine,wall,_=fixture.make_engine(None)
        with patch.object(fixture,'datetime',Clock):
            for seconds,price in ((.1,999.8),(.2,1000.30),(.3,1000.61),(.4,1000.61)):
                self.at(seconds);run_immediate(fixture.market_tick(engine,wall,price))
        trade,=engine.trade_manager.get_pending_trades()
        self.assertIn(trade['signal_id'],engine._entry_eligible_pending_ids['ETHUSDT'])
        return engine,trade

    def publish(self,engine,price):
        from script.engine import MARKET_PRICE_SOURCE
        now=Clock.now(timezone.utc);stamp=int(now.timestamp()*1000);tick=monotonic()
        engine.record_orderbook_market_data('ETHUSDT',message_time_ms=stamp,cts_ms=stamp,
            sequence=stamp,update_id=stamp,received_monotonic=tick,received_at=now,
            delivery_lag_ms=0,synchronized=True,generation=1)
        engine.record_price_market_data('ETHUSDT',event_time_ms=stamp,message_time_ms=stamp,
            sequence=stamp,trade_id=str(stamp),received_monotonic=tick,received_at=now,
            delivery_lag_ms=0,price_value=price,source=MARKET_PRICE_SOURCE,connection_generation=1,
            value_updated_at_ms=stamp,value_updated_monotonic=tick)

    def test_production_confirmed_ticker_path_rechecks_exact_deadline(self):
        for at,expected in ((599.2,'open'),(600.2,'cancelled')):
            self.at(0);engine,trade=self.engine_pending();self.at(at)
            self.publish(engine,trade['entry_price'])
            run_immediate(engine.process_confirmed_entry_tick('ETHUSDT',trade['entry_price']))
            self.assertEqual(trade['status'],expected)
            if expected=='cancelled':self.assertEqual(trade['close_reason'],'P1_TO_ENTRY_TIMEOUT')

    def test_production_entry_waiting_on_persistence_cannot_cross_deadline(self):
        engine,trade=self.engine_pending()
        other=deepcopy(trade);other.update(signal_id='other-pending',symbol='BTCUSDT',wall_id='BTCUSDT:sell:100:old')
        other['strategy_metadata']['scenario']['point_1_reached_at']=(T0-timedelta(seconds=10)).isoformat()
        other['strategy_metadata']['scenario'].pop('p1_to_entry_deadline_at')
        engine.trade_manager.trades.append(other)
        test=self
        class SuspendOnce:
            def __await__(self):
                yield None
        class DelayedRepository(RepositorySpy):
            async def save_trades(self,trades,balance,engine_mode=None):
                test.at(600.2)
                await SuspendOnce()
                await super().save_trades(trades,balance,engine_mode)
        engine.repository=DelayedRepository()
        self.at(599.2);self.publish(engine,trade['entry_price'])
        coroutine=engine.process_confirmed_entry_tick('ETHUSDT',trade['entry_price'])
        try:
            self.assertIsNone(coroutine.send(None))
            # Resume the real async engine path after the persistence wait.
            # Second cancellation persistence can also suspend once.
            while True:
                try:coroutine.send(None)
                except StopIteration:break
        finally:coroutine.close()
        self.assertEqual(trade['status'],'cancelled');self.assertIsNone(trade['opened_at'])
        self.assertEqual(trade['close_reason'],'P1_TO_ENTRY_TIMEOUT')
        self.assertEqual(engine.trade_manager.balance_usdt,1000)

    def test_quiet_timer_persists_only_one_state_change_no_trade_rows(self):
        strategy,ctx,sc=self.point1();repo=RepositorySpy()
        engine=TradingEngine({ctx.symbol:ctx.settings},repository=repo,
                            strategy_states={ctx.symbol:{'false_breakout':strategy.export_symbol_state(ctx.symbol)}})
        self.at(599);self.assertEqual(run_immediate(engine.expire_false_breakout_pending()),0)
        self.at(600);self.assertEqual(run_immediate(engine.expire_false_breakout_pending()),1)
        for _ in range(3):self.assertEqual(run_immediate(engine.expire_false_breakout_pending()),0)
        self.assertEqual(len(repo.calls),1);self.assertEqual(repo.calls[0][0],[])
        self.assertEqual(engine.trade_manager.trades,[])

    def test_failed_atomic_cancel_restores_scenario_and_pending_then_retries(self):
        strategy,ctx,sc,manager,trade=self.pending();repo=RepositorySpy(fail=True)
        engine=TradingEngine({ctx.symbol:ctx.settings},trade_manager=manager,repository=repo,
                            strategy_states={ctx.symbol:{'false_breakout':strategy.export_symbol_state(ctx.symbol)}})
        self.at(600);self.assertEqual(run_immediate(engine.expire_false_breakout_pending()),0)
        self.assertEqual(engine.trade_manager.trades[0]['status'],'pending')
        self.assertEqual(next(iter(engine.export_strategy_states(ctx.symbol)['false_breakout']['scenarios'].values()))['status'],'PENDING')
        repo.fail=False;self.assertEqual(run_immediate(engine.expire_false_breakout_pending()),1)
        self.assertEqual(len(repo.calls),1)
        self.assertEqual(repo.calls[0][0][0]['close_reason'],'P1_TO_ENTRY_TIMEOUT')

    def test_real_repository_json_roundtrip_restart_and_single_cancelled_row(self):
        db=create_engine('sqlite:///:memory:');self.addCleanup(db.dispose)
        for table in (VirtualTrade.__table__,PairStrategyConfig.__table__,RuntimeState.__table__):table.create(db)
        with patch.object(repository,'async_session',lambda:LocalSession(db)):
            strategy,ctx,sc,manager,trade=self.pending(seconds=590)
            state={ctx.symbol:{'false_breakout':strategy.export_symbol_state(ctx.symbol)}}
            run_immediate(repository.save_trades_with_strategy_states([trade],1000,'running',state))
            def reload():
                with Session(db) as session:
                    trade=repository._trade_dict(session.scalar(select(VirtualTrade)))
                    states={ctx.symbol:deepcopy(session.get(PairStrategyConfig,ctx.symbol).strategy_state)}
                    return trade,states
            loaded,states=reload()
            engine=TradingEngine({ctx.symbol:ctx.settings},strategy_states=states,repository=repository)
            engine.trade_manager.restore_state([loaded],1000)
            self.at(600);self.assertEqual(run_immediate(engine.expire_false_breakout_pending()),1)
            cancelled,states=reload()
            self.assertEqual(cancelled['close_reason'],'P1_TO_ENTRY_TIMEOUT')
            self.assertEqual(cancelled['strategy_metadata']['scenario']['point_1_reached_at'],T0.isoformat())
            with Session(db) as session:self.assertEqual(session.scalar(select(func.count()).select_from(VirtualTrade)),1)
            again=TradingEngine({ctx.symbol:ctx.settings},strategy_states=states,repository=repository)
            again.trade_manager.restore_state([cancelled],1000)
            self.at(900);self.assertEqual(run_immediate(again.expire_false_breakout_pending()),0)


if __name__=='__main__':unittest.main()
