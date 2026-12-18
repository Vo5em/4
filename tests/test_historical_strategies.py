from tests.exit_policy_fixtures import use_legacy_exit_policy
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, Mock, patch

from script.engine import TradingEngine
from script.historical_levels import calculate_horizontal_levels
from app.runtime import RuntimeController
from script.settings import PairSettings, TradingSettings
from script.strategies import (
    BOUNCE_STRATEGY_ID, BREAKOUT_STRATEGY_ID, COMBINED_STRATEGY_ID,
    FALSE_BREAKOUT_PENDING_TIMEOUT_SECONDS, FALSE_BREAKOUT_STRATEGY_ID,
    BounceStrategy, BreakoutStrategy, CombinedStrategy, FalseBreakoutStrategy,
    StrategyContext,
)
from script.trade_manager import TradeManager


def run(coro):
    try:
        coro.send(None)
    except StopIteration as result:
        return result.value
    finally:
        coro.close()
    raise AssertionError("test coroutine unexpectedly blocked")


def make_context(*, strategy_settings=None, side="sell", price=100.0,
                 levels=None, tick_size=0.01, price_updated=True, trades=(), closed_candles=()):
    settings = strategy_settings or PairSettings(
        "ETHUSDT", max_wall_distance_bps=1000,
        max_wall_level_distance_bps=13,
    )
    wall = {
        "side": side, "price": 100.0, "first_seen_at": "fixed-wall",
        "current_size": 5000.0, "initial_size": 5000.0,
        "wall_ratio": 900.0, "age": 60.0,
    }
    return StrategyContext(
        symbol="ETHUSDT", last_price=price, stable_walls=(wall,), wall_events=(),
        settings=settings, price_updated=price_updated,
        historical_levels=tuple(levels or ({
            "price": 100.0, "type": "RESISTANCE" if side == "sell" else "SUPPORT",
            "timeframe": "5m", "touch_count": 2,
            "trading_status": "ACTIVE",
            "price_position": "ABOVE" if side == "sell" else "BELOW",
            "trading_filter_eligible": True,
        },)),
        trade_states=tuple(trades), tick_size=tick_size,
        closed_candles=tuple(closed_candles),
    )


class HistoricalLevelAdapterTests(unittest.TestCase):
    def test_trendln_values_are_passed_through_without_recounting(self):
        fake = SimpleNamespace(get_horizontal_levels=Mock(return_value=(
            [(99.5, 1, [2])], [(101.0, 3, [1, 4, 7])],
        )))
        candles = [{"low": 99.5, "high": 101.0}] * 5
        with patch("script.historical_levels.importlib.import_module", return_value=fake):
            levels = calculate_horizontal_levels(candles, "5m")
        self.assertEqual(levels, (
            {"price": 99.5, "type": "SUPPORT", "timeframe": "5m", "touch_count": 1},
            {"price": 101.0, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 3},
        ))
        fake.get_horizontal_levels.assert_called_once()
        self.assertEqual(fake.get_horizontal_levels.call_args.kwargs, {
            "pctbound": 0.05,
            "min_touches": 1,
            "extmethod": "METHOD_NUMDIFF",
            "accuracy": 2,
        })

    def test_pair_trendln_parameters_are_validated_and_independent(self):
        btc = PairSettings("BTCUSDT")
        eth = PairSettings(
            "ETHUSDT", historical_level_pctbound=0.005,
            historical_level_min_touches=3,
            historical_level_extmethod="METHOD_NAIVE",
            historical_level_accuracy=4,
        )
        self.assertEqual(
            (btc.historical_level_pctbound, btc.historical_level_min_touches,
             btc.historical_level_extmethod, btc.historical_level_accuracy),
            (0.05, 1, "METHOD_NUMDIFF", 2),
        )
        self.assertEqual(
            (eth.historical_level_pctbound, eth.historical_level_min_touches,
             eth.historical_level_extmethod, eth.historical_level_accuracy),
            (0.005, 3, "METHOD_NAIVE", 4),
        )
        invalid = (
            {"historical_level_pctbound": 0},
            {"historical_level_min_touches": True},
            {"historical_level_extmethod": "METHOD_NCUBED"},
            {"historical_level_accuracy": 3},
            {"historical_level_break_confirm_candles": 0},
            {"historical_level_break_confirm_bps": 0},
        )
        for values in invalid:
            with self.subTest(values=values), self.assertRaises(ValueError):
                PairSettings("BTCUSDT", **values)

    def test_trendln_snapshot_records_exact_applied_settings_and_candle_count(self):
        from script import historical_levels

        settings = PairSettings(
            "ETHUSDT", historical_level_pctbound=0.01,
            historical_level_min_touches=2,
            historical_level_extmethod="METHOD_NAIVECONSEC",
            historical_level_accuracy=4,
        )
        candles = [{"low": 99.0, "high": 101.0, "close": 100.0}] * 17
        levels = ({"price": 100.0, "type": "SUPPORT", "timeframe": "5m", "touch_count": 12},)
        with (
            patch.object(historical_levels, "fetch_closed_bybit_candles", new=AsyncMock(return_value=candles)),
            patch.object(historical_levels.asyncio, "to_thread", new=AsyncMock(return_value=levels)) as to_thread,
        ):
            snapshot = run(historical_levels.fetch_historical_level_snapshot("ETHUSDT", settings))
        level, = snapshot["levels"]
        self.assertEqual(levels, ({
            "price": 100.0, "type": "SUPPORT", "timeframe": "5m", "touch_count": 12,
        },))
        self.assertEqual(level["touch_count"], 12)
        self.assertEqual(level["pivot_count"], 12)
        self.assertEqual(level["independent_touch_count"], 1)
        self.assertEqual(level["independent_touch_parameters"], {
            "touch_zone_bps": 10.0, "reset_bps": 30.0,
            "min_separation_candles": 3,
        })
        self.assertEqual(len(level["independent_touch_diagnostics"]), 1)
        self.assertEqual(level["independent_touch_diagnostics"][0]["level_price"], 100.0)
        self.assertEqual(level["independent_touch_diagnostics"][0]["confirmation_reason"], "FIRST_ZONE_INTERACTION")
        self.assertEqual(level["independent_touch_calculated_at"], snapshot["calculated_at"])
        self.assertIn(level["freshness_state"], {"UNCONFIRMED", "CONFIRMED", "CONFIRMED_AFTER_BREAK"})
        self.assertIsNone(level["current_phase_touch_count"])
        self.assertEqual(snapshot["settings"]["historical_level_break_confirm_bps"], 20.0)
        self.assertEqual(snapshot["settings"]["historical_level_break_confirm_candles"], 2)
        self.assertIn("independent_touch_count", snapshot["strategy_levels"][0])
        self.assertIn("current_phase_touch_count", snapshot["strategy_levels"][0])
        engine = TradingEngine({"ETHUSDT": settings})
        existing_trades = [
            {"id": 1, "status": "PENDING", "symbol": "ETHUSDT", "signal_id": "pending-1"},
            {"id": 2, "status": "OPEN", "symbol": "ETHUSDT", "signal_id": "open-1"},
        ]
        engine.trade_manager.trades.extend(dict(trade) for trade in existing_trades)
        engine.set_historical_levels(
            "ETHUSDT", snapshot["strategy_levels"],
            diagnostic_levels=snapshot["levels"],
        )
        self.assertEqual(engine.trade_manager.trades, existing_trades)
        self.assertIn("independent_touch_count", engine.historical_levels["ETHUSDT"][0])
        self.assertEqual(
            engine.historical_level_diagnostic_levels["ETHUSDT"][0]["independent_touch_count"], 1
        )
        self.assertEqual(snapshot["candles_analyzed"], 17)
        self.assertEqual(snapshot["settings"]["historical_level_pctbound"], 0.01)
        self.assertEqual(snapshot["settings"]["historical_level_min_touches"], 2)
        self.assertEqual(snapshot["settings"]["historical_level_extmethod"], "METHOD_NAIVECONSEC")
        self.assertEqual(snapshot["settings"]["historical_level_accuracy"], 4)
        self.assertEqual(snapshot["settings"]["historical_level_touch_zone_bps"], 10.0)
        self.assertEqual(snapshot["settings"]["historical_level_touch_reset_bps"], 30.0)
        self.assertEqual(snapshot["settings"]["historical_level_touch_min_separation_candles"], 3)
        self.assertEqual(to_thread.call_args.kwargs["accuracy"], 4)

    def test_wall_requires_matching_level_type_and_distance(self):
        strategy = BreakoutStrategy()
        context = make_context(levels=(
            {"price": 100.0, "type": "SUPPORT", "timeframe": "5m", "touch_count": 4},
        ))
        signals, _ = strategy.evaluate_with_diagnostics(context)
        self.assertEqual(signals, [])
        context = make_context(levels=(
            {"price": 100.3, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 4},
        ))
        signals, _ = strategy.evaluate_with_diagnostics(context)
        self.assertEqual(signals, [])


class StrategyLevelFilterTests(unittest.TestCase):
    def setUp(self):
        use_legacy_exit_policy(self)

    def test_opt_in_filter_rejects_broken_and_unconfirmed_levels(self):
        settings = PairSettings(
            "ETHUSDT", max_wall_distance_bps=1000,
            max_wall_level_distance_bps=100,
            historical_level_active_filter_enabled=True,
        )
        for state in ("BROKEN", "UNCONFIRMED", "INACTIVE"):
            with self.subTest(state=state):
                context = make_context(
                    strategy_settings=settings, side="sell", price=99.5,
                    levels=({
                        "price": 100.0, "type": "RESISTANCE", "timeframe": "5m",
                        "touch_count": 3, "trading_status": state,
                        "price_position": "BELOW", "trading_filter_eligible": False,
                        "trading_status_reason": f"{state} test reason",
                    },),
                )
                signals, traces = BreakoutStrategy().evaluate_with_diagnostics(context)
                self.assertEqual(signals, [])
                self.assertFalse(traces[0]["historical_level_filter"]["passed"])
                self.assertIn(state, traces[0]["reasons"][0])

    def test_filter_disabled_keeps_previous_strategy_selection(self):
        context = make_context(
            strategy_settings=PairSettings(
                "ETHUSDT", max_wall_distance_bps=1000,
                max_wall_level_distance_bps=100,
                historical_level_active_filter_enabled=False,
            ),
            price=99.5,
            levels=({
                "price": 100.0, "type": "RESISTANCE", "timeframe": "5m",
                "touch_count": 2, "trading_status": "BROKEN",
                "price_position": "BELOW", "trading_filter_eligible": False,
            },),
        )
        signal, = BreakoutStrategy().evaluate(context)
        self.assertEqual(signal.strategy_id, BREAKOUT_STRATEGY_ID)

    def test_active_filter_does_not_retroactively_cancel_false_breakout_observation(self):
        strategy = FalseBreakoutStrategy()
        settings = PairSettings(
            "ETHUSDT", max_wall_distance_bps=1000,
            max_wall_level_distance_bps=100,
            false_breakout_point_1_offset_bps=5,
            false_breakout_point_2_distance_bps=10,
            false_breakout_observation_timeout_seconds=300,
        )
        old_context = make_context(
            strategy_settings=settings, price=100.0,
            levels=({"price": 100.0, "type": "RESISTANCE", "touch_count": 2,
                     "trading_status": "ACTIVE", "price_position": "ABOVE",
                     "trading_filter_eligible": True},),
        )
        strategy.evaluate(old_context)
        wall_id = next(iter(strategy._scenarios["ETHUSDT"]))
        active_filter = replace(settings, historical_level_active_filter_enabled=True)
        context_after_toggle = make_context(
            strategy_settings=active_filter, price=100.0,
            levels=({
                "price": 100.0, "type": "RESISTANCE", "touch_count": 2,
                "trading_status": "BROKEN", "price_position": "ABOVE",
                "trading_filter_eligible": False,
            },),
        )
        strategy.evaluate(context_after_toggle)
        self.assertEqual(strategy._scenarios["ETHUSDT"][wall_id]["status"], "OBSERVING")

    def test_active_filter_blocks_creation_of_new_false_breakout_scenario(self):
        strategy = FalseBreakoutStrategy()
        settings = PairSettings(
            "ETHUSDT", max_wall_distance_bps=1000,
            max_wall_level_distance_bps=100,
            false_breakout_point_1_offset_bps=5,
            false_breakout_point_2_distance_bps=10,
            false_breakout_observation_timeout_seconds=300,
            historical_level_active_filter_enabled=True,
        )
        context = make_context(
            strategy_settings=settings,
            levels=({
                "price": 100.0, "type": "RESISTANCE", "touch_count": 2,
                "trading_status": "BROKEN", "price_position": "BELOW",
                "trading_filter_eligible": False,
            },),
        )
        signals, traces = strategy.evaluate_with_diagnostics(context)
        self.assertEqual(signals, [])
        self.assertEqual(len(traces), 1)
        self.assertIn("status=BROKEN", traces[0]["reasons"][0])
        self.assertEqual(strategy.diagnostics("ETHUSDT")["observing"], 0)

    def test_bounce_accepts_one_touch_and_breakout_requires_two(self):
        one_touch = make_context(price=99.5, levels=(
            {"price": 100.0, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 1,
             "pivot_count": 1, "independent_touch_count": 7},
        ))
        two_touches = make_context(price=99.5, levels=(
            {"price": 100.0, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 2,
             "pivot_count": 2, "independent_touch_count": 1},
        ))
        self.assertEqual(len(BounceStrategy().evaluate(one_touch)), 1)
        self.assertEqual(BounceStrategy().evaluate(two_touches), [])
        self.assertEqual(BreakoutStrategy().evaluate(one_touch), [])
        self.assertEqual(len(BreakoutStrategy().evaluate(two_touches)), 1)

    def test_combined_chooses_exactly_one_policy_from_touch_count(self):
        strategy = CombinedStrategy()
        one_touch = make_context(price=99.5, levels=(
            {"price": 100.0, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 1},
        ))
        two_touches = make_context(price=99.5, levels=(
            {"price": 100.0, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 2},
        ))
        bounce_signal, = strategy.evaluate(one_touch)
        breakout_signal, = strategy.evaluate(two_touches)
        self.assertEqual(bounce_signal.level_policy_strategy_id, BOUNCE_STRATEGY_ID)
        self.assertEqual(breakout_signal.level_policy_strategy_id, BREAKOUT_STRATEGY_ID)


class FalseBreakoutTests(unittest.TestCase):
    def setUp(self):
        use_legacy_exit_policy(self)

    def configured_settings(self):
        return PairSettings(
            "ETHUSDT", max_wall_distance_bps=1000,
            max_wall_level_distance_bps=13,
            false_breakout_point_1_offset_bps=5,
            false_breakout_point_2_distance_bps=10,
            false_breakout_observation_timeout_seconds=300,
            false_breakout_take_profit_bps=20,
            false_breakout_stop_loss_bps=15,
        )

    def test_unset_observation_parameters_fail_closed(self):
        strategy = FalseBreakoutStrategy()
        signals, _ = strategy.evaluate_with_diagnostics(make_context())
        self.assertEqual(signals, [])
        self.assertEqual(strategy.diagnostics("ETHUSDT")["observing"], 0)

    def test_false_breakout_fails_closed_on_non_active_levels_even_if_setting_off(self):
        strategy = FalseBreakoutStrategy()
        settings = replace(self.configured_settings(), historical_level_active_filter_enabled=False)
        for status in ("BROKEN", "INACTIVE", "UNCONFIRMED"):
            context = make_context(strategy_settings=settings, levels=({
                "price": 100.0, "type": "RESISTANCE", "touch_count": 2,
                "trading_status": status, "price_position": "ABOVE",
                "trading_filter_eligible": True,
            },))
            self.assertEqual(strategy.evaluate(context), [])
        self.assertEqual(strategy.diagnostics("ETHUSDT")["observing"], 0)

    def test_v2_requires_two_closed_candle_reclaims_before_pending(self):
        settings = replace(self.configured_settings(), false_breakout_v2_share_bps=10000,
                           false_breakout_v2_reclaim_candles=2)
        strategy = FalseBreakoutStrategy()
        strategy.evaluate(make_context(strategy_settings=settings, price=100.0))
        strategy.evaluate(make_context(strategy_settings=settings, price=100.06))
        self.assertEqual(strategy.evaluate(make_context(strategy_settings=settings, price=100.16)), [])
        scenario = next(iter(strategy._scenarios["ETHUSDT"].values()))
        self.assertEqual(scenario["status"], "POINT_2_REACHED")
        point2_time = datetime.fromisoformat(scenario["point_2_reached_at"])
        one = {"start_time": point2_time + timedelta(minutes=5), "close": 99.7}
        two = {"start_time": point2_time + timedelta(minutes=10), "close": 99.7}
        self.assertEqual(strategy.evaluate(make_context(strategy_settings=settings, price=100.10,
            closed_candles=(one,))), [])
        signal, = strategy.evaluate(make_context(strategy_settings=settings, price=100.10,
            closed_candles=(one, two)))
        self.assertEqual(scenario["status"], "PENDING")
        self.assertEqual(signal.strategy_metadata["strategy_version"], "V2")

    def test_v3_is_opt_in_and_keeps_fixed_exit_without_active_obstacle(self):
        settings = replace(
            self.configured_settings(), false_breakout_v3_adaptive_share_bps=10000,
        )
        strategy = FalseBreakoutStrategy()
        self.assertEqual(strategy.evaluate(make_context(strategy_settings=settings, price=100.0)), [])
        self.assertEqual(strategy.evaluate(make_context(strategy_settings=settings, price=100.06)), [])
        signal, = strategy.evaluate(make_context(strategy_settings=settings, price=100.16))
        self.assertEqual(signal.strategy_metadata["strategy_version"], "V3_ADAPTIVE")
        self.assertEqual(
            signal.strategy_metadata["adaptive_exit"]["policy"],
            "FIXED_FALLBACK_NO_ACTIVE_OBSTACLE",
        )
        self.assertEqual(signal.take_profit_bps, settings.false_breakout_take_profit_bps)

    def test_v3_zero_share_preserves_v1_assignment(self):
        settings = replace(self.configured_settings(), false_breakout_v3_adaptive_share_bps=0)
        strategy = FalseBreakoutStrategy()
        strategy.evaluate(make_context(strategy_settings=settings, price=100.0))
        strategy.evaluate(make_context(strategy_settings=settings, price=100.06))
        signal, = strategy.evaluate(make_context(strategy_settings=settings, price=100.16))
        self.assertEqual(signal.strategy_metadata["strategy_version"], "V1")

    def test_two_points_create_reverse_pending_only_at_point_two(self):
        strategy = FalseBreakoutStrategy()
        settings = self.configured_settings()
        first = make_context(strategy_settings=settings, price=100.0, price_updated=True)
        self.assertEqual(strategy.evaluate(first), [])
        point1 = make_context(strategy_settings=settings, price=100.06)
        self.assertEqual(strategy.evaluate(point1), [])
        self.assertEqual(strategy.diagnostics("ETHUSDT")["point_1_reached"], 1)
        point2 = make_context(strategy_settings=settings, price=100.16)
        signal, = strategy.evaluate(point2)
        self.assertEqual(signal.strategy_id, FALSE_BREAKOUT_STRATEGY_ID)
        self.assertEqual(signal.side, "short")
        self.assertEqual(signal.entry_trigger_direction, "cross_down")
        self.assertAlmostEqual(signal.entry_price, 100.05)

    def test_point2_pending_opens_only_on_subsequent_reverse_cross_at_last_price(self):
        settings = self.configured_settings()
        engine = TradingEngine(
            {"ETHUSDT": settings},
            TradingSettings(stake_usdt=10, initial_balance_usdt=1000, max_open_trades=1),
            enabled_strategies={"ETHUSDT": {FALSE_BREAKOUT_STRATEGY_ID}},
        )
        engine.instrument_tick_sizes["ETHUSDT"] = 0.01
        engine.set_historical_levels("ETHUSDT", (
            {"price": 100.0, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 1,
             "trading_status": "ACTIVE", "price_position": "ABOVE",
             "trading_filter_eligible": True},
        ))
        engine.start()
        wall = dict(make_context(strategy_settings=settings).stable_walls[0])
        active_level = {"price": 100.0, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 1,
                        "trading_status": "ACTIVE", "price_position": "ABOVE",
                        "trading_filter_eligible": True}
        # This fixed-bps fixture is a restored pre-ATR signal. Missing ATR may
        # not admit a NEW signal, but must not stop its existing 1→2→1 lifecycle.
        from tests.level_snapshot_engine_fixture import seed_legacy_observing
        seed_legacy_observing(engine,wall,active_level)
        with patch.object(engine, "_historical_levels_for_market", return_value=(active_level,)):
            engine.on_market_update("ETHUSDT", 100.0, [wall], (), [wall], price_updated=True)
            engine.on_market_update("ETHUSDT", 100.06, [wall], (), [wall])
            events = engine.on_market_update("ETHUSDT", 100.16, [wall], (), [wall])
        pending, = engine.trade_manager.get_pending_trades()
        self.assertEqual([e["event"] for e in events if e["event"] == "TRADE_CREATED"], ["TRADE_CREATED"])
        self.assertEqual(pending["side"], "short")
        self.assertEqual(pending["status"], "pending")
        eligible = {pending["signal_id"]}
        events = engine.trade_manager.on_price(
            "ETHUSDT", 100.10, process_open=False, eligible_signal_ids=eligible,
        )
        self.assertFalse(any(e["event"] == "ENTRY_ACTIVATED" for e in events))
        events = engine.trade_manager.on_price(
            "ETHUSDT", 100.04, process_open=False, eligible_signal_ids=eligible,
        )
        opened, = engine.trade_manager.get_open_trades()
        self.assertTrue(any(e["event"] == "ENTRY_ACTIVATED" for e in events))
        self.assertEqual(opened["entry_fill_price"], 100.04)
        from decimal import Decimal

        self.assertEqual(Decimal(str(opened["take_profit"])) % Decimal("0.01"), 0)
        self.assertEqual(Decimal(str(opened["stop_loss"])) % Decimal("0.01"), 0)
        self.assertLess(opened["take_profit"], opened["entry_fill_price"])
        self.assertGreater(opened["stop_loss"], opened["entry_fill_price"])

    def test_persisted_scenario_restores_without_inventing_price_crossing(self):
        settings = self.configured_settings()
        first = FalseBreakoutStrategy()
        first.evaluate(make_context(strategy_settings=settings, price=100.0, price_updated=False))
        exported = first.export_symbol_state("ETHUSDT")
        restored = FalseBreakoutStrategy()
        restored.restore_symbol_state("ETHUSDT", exported)
        signals = restored.evaluate(make_context(strategy_settings=settings, price=100.16))
        self.assertEqual(signals, [])
        self.assertEqual(restored.diagnostics("ETHUSDT")["point_1_reached"], 0)

    def test_engine_persists_scenario_state_atomically_even_without_trade_event(self):
        class Repository:
            def __init__(self):
                self.saved = None

            async def save_trades_with_strategy_states(self, trades, balance, mode, states):
                self.saved = (trades, balance, mode, states)

            async def save_market_price(self, symbol, price):
                return None

        settings = self.configured_settings()
        repository = Repository()
        engine = TradingEngine(
            {"ETHUSDT": settings}, enabled_strategies={"ETHUSDT": {FALSE_BREAKOUT_STRATEGY_ID}},
            repository=repository,
        )
        wall = dict(make_context(strategy_settings=settings).stable_walls[0])
        engine.instrument_tick_sizes["ETHUSDT"] = 0.01
        strategy = next(
            strategy for strategy in engine.strategy_registry.get_enabled()
            if strategy.strategy_id == FALSE_BREAKOUT_STRATEGY_ID
        )
        strategy.evaluate(make_context(
            strategy_settings=settings, price=100.0, price_updated=False,
        ))
        states = {"ETHUSDT": engine.export_strategy_states("ETHUSDT")}
        run(engine.persist_events([], strategy_states=states))
        self.assertIsNotNone(repository.saved)
        self.assertIn("false_breakout", repository.saved[3]["ETHUSDT"])
        restored = TradingEngine(
            {"ETHUSDT": settings}, enabled_strategies={"ETHUSDT": {FALSE_BREAKOUT_STRATEGY_ID}},
            strategy_states={"ETHUSDT": repository.saved[3]["ETHUSDT"]},
        )
        strategy = next(s for s in restored.strategy_registry.get_enabled() if s.strategy_id == FALSE_BREAKOUT_STRATEGY_ID)
        self.assertEqual(strategy.diagnostics("ETHUSDT")["observing"], 1)


class FalseBreakoutTimeoutTests(unittest.TestCase):
    def setUp(self):
        use_legacy_exit_policy(self)

    def make_pending(self, created_at):
        # Isolate the unchanged 900-second PENDING TTL from the new,
        # independently configurable P1 budget.
        manager = TradeManager(TradingSettings(stake_usdt=10, initial_balance_usdt=1000,
                                               false_breakout_p1_to_entry_timeout_seconds=1800))
        settings = PairSettings("ETHUSDT")
        trade = manager.create_trade({
            "signal_id": "fb-timeout", "strategy_id": FALSE_BREAKOUT_STRATEGY_ID,
            "symbol": "ETHUSDT", "wall_side": "sell", "wall_price": 100,
            "wall_id": "ETHUSDT:sell:100:timeout", "wall_size": 1000,
            "wall_ratio": 900, "side": "short", "entry_price": 100.05,
            "stop_loss": 101.0, "take_profit": 99.0,
            "entry_trigger_direction": "cross_down", "reference_price": 100.2,
            "take_profit_bps": 20, "stop_loss_bps": 15, "tick_size": 0.01,
        }, settings)
        trade["created_at"] = created_at
        trade["strategy_metadata"] = {"scenario": {"point_1_reached_at": created_at.isoformat()}}
        return manager, trade

    def test_fixed_timeout_is_900_seconds_and_pending_survives_until_expiry(self):
        self.assertEqual(FALSE_BREAKOUT_PENDING_TIMEOUT_SECONDS, 900)
        now = datetime.now(timezone.utc)
        manager, trade = self.make_pending(now - timedelta(seconds=899))
        self.assertEqual(manager.cancel_expired_false_breakout_pending(now), [])
        events = manager.cancel_expired_false_breakout_pending(now + timedelta(seconds=1))
        self.assertEqual(len(events), 1)
        self.assertEqual(trade["status"], "cancelled")
        self.assertEqual(trade["close_reason"], "FALSE_BREAKOUT_ENTRY_TIMEOUT")

    def test_open_trade_is_never_cancelled_by_pending_timeout(self):
        now = datetime.now(timezone.utc)
        manager, trade = self.make_pending(now - timedelta(seconds=1000))
        trade["status"] = "open"
        self.assertEqual(manager.cancel_expired_false_breakout_pending(now), [])
        self.assertEqual(trade["status"], "open")

    def test_restart_uses_persisted_created_at_and_cancelled_plan_cannot_reopen(self):
        now = datetime.now(timezone.utc)
        manager, trade = self.make_pending(now - timedelta(seconds=901))
        restored = TradeManager(manager.trading_settings)
        restored.restore_state([trade], 1000)
        events = restored.cancel_expired_false_breakout_pending(now)
        self.assertEqual(events[0]["trade"]["close_reason"], "FALSE_BREAKOUT_ENTRY_TIMEOUT")
        restored.on_price("ETHUSDT", 100.04)
        restored.on_price("ETHUSDT", 100.2)
        self.assertEqual(restored.get_open_trades(), [])
        self.assertEqual(restored.get_pending_trades(), [])

    def test_expiry_persists_cancel_and_rolls_back_on_database_error(self):
        class Repository:
            def __init__(self, fail=False):
                self.fail = fail
                self.saved = []

            async def save_trades(self, trades, balance, engine_mode=None):
                if self.fail:
                    raise OSError("db down")
                self.saved.extend(trades)

        now = datetime.now(timezone.utc)
        manager, trade = self.make_pending(now - timedelta(seconds=901))
        repo = Repository()
        engine = TradingEngine({"ETHUSDT": PairSettings("ETHUSDT")}, trade_manager=manager, repository=repo)
        self.assertEqual(run(engine.expire_false_breakout_pending()), 1)
        self.assertEqual(repo.saved[-1]["close_reason"], "FALSE_BREAKOUT_ENTRY_TIMEOUT")

        manager2, trade2 = self.make_pending(now - timedelta(seconds=901))
        failed_engine = TradingEngine(
            {"ETHUSDT": PairSettings("ETHUSDT")}, trade_manager=manager2,
            repository=Repository(fail=True),
        )
        self.assertEqual(run(failed_engine.expire_false_breakout_pending()), 0)
        self.assertEqual(manager2.find_trade("fb-timeout")["status"], "pending")


class StrategySelectionTests(unittest.TestCase):
    def test_multiple_strategies_can_be_enabled_for_one_pair(self):
        engine = TradingEngine({"ETHUSDT": PairSettings("ETHUSDT")})
        runtime = RuntimeController(engine)
        selected = run(runtime.update_enabled_strategies(
            "ETHUSDT", {BOUNCE_STRATEGY_ID, COMBINED_STRATEGY_ID, FALSE_BREAKOUT_STRATEGY_ID}
        ))
        self.assertEqual(selected, {BOUNCE_STRATEGY_ID, COMBINED_STRATEGY_ID, FALSE_BREAKOUT_STRATEGY_ID})


if __name__ == "__main__":
    unittest.main()
