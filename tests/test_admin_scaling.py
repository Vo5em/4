import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app import keyboard as kb
from app.admin import (
    SettingsInput,
    _trendln_level_rows,
    _trendln_role,
    _trendln_snapshot_state,
    _trendln_wall_matches,
    _pair_settings_overview_text,
    dashboard_text,
    navigate_pair_settings_section,
    pair_settings_card_keyboard,
    pair_settings_card_text,
    pair_settings_list_keyboard,
    pair_settings_list_text,
    pair_statistics_text,
    select_settings_pair,
    show_statistics,
    stable_walls_keyboard,
    trendln_levels_keyboard,
    trendln_levels_text,
    update_pair_settings,
)
from app.runtime import RuntimeController
from script.engine import TradingEngine
from script.settings import PairSettings


def run(coroutine):
    try:
        coroutine.send(None)
    except StopIteration as result:
        return result.value
    finally:
        coroutine.close()
    raise AssertionError("test coroutine suspended")


class FakeState:
    def __init__(self):
        self.data = {}
        self.state = None

    async def set_state(self, state):
        self.state = state

    async def update_data(self, **kwargs):
        self.data.update(kwargs)

    async def get_data(self):
        return dict(self.data)

    async def clear(self):
        self.data.clear()
        self.state = None


class FakeMessage:
    def __init__(self):
        self.text = None
        self.reply_markup = None
        self.edit_text = AsyncMock()
        self.answer = AsyncMock()


def make_runtime(count: int) -> RuntimeController:
    settings = {
        f"PAIR{i:03d}USDT": PairSettings(
            f"PAIR{i:03d}USDT", enabled=i % 3 != 0,
        )
        for i in range(count)
    }
    return RuntimeController(TradingEngine(settings))


class SettingsPairScalingTests(unittest.TestCase):
    def test_dashboard_hides_weekly_profit_without_changing_other_metrics(self):
        runtime = make_runtime(1)
        status = runtime.engine.get_status()
        status.pop("weekly_profit_usdt")
        status.update(balance_usdt=1234.56, total_profit_usdt=234.56)
        with patch.object(runtime.engine, "get_status", return_value=status):
            text = dashboard_text(runtime)
        self.assertNotIn("Профит за 7 дней", text)
        self.assertIn("Виртуальный баланс: 1234.56 USDT", text)
        self.assertIn("Профит всего: 234.56 USDT", text)
        self.assertIn("K/D за 7 дней", text)

    def test_pair_statistics_hides_weekly_profit_preserves_total_and_floating(self):
        runtime = make_runtime(1)
        stats = runtime.engine.trade_manager.get_pair_statistics("PAIR000USDT")
        stats.pop("weekly_profit_usdt")
        stats.update(total_profit_usdt=23.45, unrealized_profit_usdt=-1.25)
        with patch.object(runtime.engine.trade_manager, "get_pair_statistics", return_value=stats):
            text = pair_statistics_text(runtime, "PAIR000USDT")
        self.assertNotIn("за 7 дней", text)
        self.assertIn("Прибыль: +23.45 USDT; плавающая -1.25 USDT", text)

    def test_statistics_callback_hides_weekly_profit_preserves_balance(self):
        runtime = make_runtime(1)
        stats = runtime.engine.get_status()
        stats.pop("weekly_profit_usdt")
        stats.update(balance_usdt=1234.56, total_profit_usdt=234.56)
        callback = SimpleNamespace(message=FakeMessage(), answer=AsyncMock())
        with patch.object(runtime.engine, "get_status", return_value=stats):
            run(show_statistics(callback, runtime, FakeState()))
        text = callback.message.edit_text.await_args.args[0]
        self.assertNotIn("Профит за 7 дней", text)
        self.assertIn("Прибыль: 234.56 USDT", text)
        self.assertIn("Баланс: 1234.56 USDT", text)
        self.assertIn("K/D за 7 дней", text)

    def test_settings_summary_is_bounded_and_counts_5_50_100_pairs(self):
        for count in (5, 50, 100):
            runtime = make_runtime(count)
            with self.subTest(pair_count=count):
                text = _pair_settings_overview_text(runtime)
                self.assertLess(len(text), 4096)
                self.assertIn(f"Торговые пары: {count}", text)
                self.assertIn(f"включено {sum(i % 3 != 0 for i in range(count))}", text)
                self.assertIn(f"выключено {sum(i % 3 == 0 for i in range(count))}", text)

    def test_dashboard_stays_within_telegram_limit_for_100_pairs(self):
        runtime = make_runtime(100)
        for symbol in runtime.engine.pair_settings:
            runtime.engine.set_feed_status(symbol, "reconnecting", RuntimeError("stream failure " * 30))
            runtime.engine.strategy_errors[symbol] = {"bounce": "diagnostic failure"}
        text = dashboard_text(runtime)
        self.assertLess(len(text), 4096)
        self.assertIn(f"Пары ({sum(item.enabled for item in runtime.engine.pair_settings.values())} включено)", text)
        self.assertIn("и ещё", text)

    def test_pair_picker_has_two_symbols_per_row_and_ten_per_page(self):
        runtime = make_runtime(50)
        first = pair_settings_list_keyboard(runtime, 0)
        second = pair_settings_list_keyboard(runtime, 1)
        first_symbols = [
            button.callback_data for row in first.inline_keyboard for button in row
            if button.callback_data.startswith("settings_pair_select:")
        ]
        second_symbols = [
            button.callback_data for row in second.inline_keyboard for button in row
            if button.callback_data.startswith("settings_pair_select:")
        ]
        self.assertEqual(len(first_symbols), 10)
        self.assertEqual(len(second_symbols), 10)
        for row in first.inline_keyboard:
            pair_buttons = [button for button in row if button.callback_data.startswith("settings_pair_select:")]
            self.assertLessEqual(len(pair_buttons), 2)
        self.assertIn("стр. 2/5", pair_settings_list_text(runtime, 1))

    def test_selected_pair_card_shows_only_that_pair_and_preserves_context(self):
        runtime = make_runtime(50)
        state = FakeState()
        message = FakeMessage()
        callback = SimpleNamespace(
            data="settings_pair_select:PAIR037USDT:3",
            message=message, answer=AsyncMock(),
        )
        run(select_settings_pair(callback, state, runtime))
        text = message.edit_text.await_args.args[0]
        self.assertIn("PAIR037USDT", text)
        self.assertNotIn("PAIR036USDT", text)
        self.assertEqual(state.data["pair_symbol"], "PAIR037USDT")
        self.assertEqual(state.data["pair_list_page"], 3)

        section_callback = SimpleNamespace(
            data="settings_pair_section:PAIR037USDT:levels",
            message=message, answer=AsyncMock(),
        )
        run(navigate_pair_settings_section(section_callback, state, runtime))
        self.assertEqual(state.data["pair_symbol"], "PAIR037USDT")
        self.assertEqual(state.data["pair_section"], "levels")

    def test_individual_cards_show_current_values_and_all_new_settings(self):
        settings = PairSettings(
            "ETHUSDT", historical_level_timeframe="15m",
            historical_level_active_filter_enabled=True,
            historical_level_candle_count=333,
            historical_level_refresh_seconds=120,
            max_wall_level_distance_bps=13,
            bounce_take_profit_bps=7, bounce_stop_loss_bps=8,
            breakout_take_profit_bps=9, breakout_stop_loss_bps=10,
            false_breakout_point_1_offset_bps=5,
            false_breakout_point_2_distance_bps=12,
            false_breakout_observation_timeout_seconds=600,
            false_breakout_take_profit_bps=20,
            false_breakout_stop_loss_bps=15,
        )
        runtime = RuntimeController(TradingEngine({"ETHUSDT": settings}))
        levels = pair_settings_card_text(runtime, "ETHUSDT", "levels")
        strategies = pair_settings_card_text(runtime, "ETHUSDT", "strategies")
        false = pair_settings_card_text(runtime, "ETHUSDT", "false_breakout")
        self.assertIn("historical_level_timeframe</code>: 15m", levels)
        self.assertIn("historical_level_candle_count</code>: 333", levels)
        self.assertIn("historical_level_pctbound</code>: 0.05", levels)
        self.assertIn("historical_level_min_touches</code>: 1", levels)
        self.assertIn("historical_level_extmethod</code>: METHOD_NUMDIFF", levels)
        self.assertIn("historical_level_accuracy</code>: 2", levels)
        self.assertIn("historical_level_touch_zone_bps</code>: 10.0", levels)
        self.assertIn("historical_level_touch_reset_bps</code>: 30.0", levels)
        self.assertIn("historical_level_touch_min_separation_candles</code>: 3", levels)
        self.assertIn("historical_level_break_confirm_bps</code>: 20.0", levels)
        self.assertIn("historical_level_break_confirm_candles</code>: 2", levels)
        self.assertIn("historical_level_active_filter_enabled</code>: включена", levels)
        self.assertIn("max_wall_level_distance_bps</code>: 13", levels)
        self.assertIn("bounce_take_profit_bps</code>: 7", strategies)
        self.assertIn("breakout_stop_loss_bps</code>: 10", strategies)
        self.assertIn("false_breakout_point_1_offset_bps</code>: 5", false)
        self.assertIn("false_breakout_observation_timeout_seconds</code>: 600", false)
        self.assertIn("900 секунд", false)
        self.assertTrue(all(len(text) < 4096 for text in (levels, strategies, false)))

    def test_none_is_visible_and_command_uses_literal_none(self):
        runtime = RuntimeController(TradingEngine({"ETHUSDT": PairSettings("ETHUSDT")}))
        text = pair_settings_card_text(runtime, "ETHUSDT", "false_breakout")
        self.assertIn("Не задано (none)", text)
        self.assertIn("ETHUSDT false_breakout_point_1_offset_bps none", text)
        self.assertIn("ETHUSDT false_breakout_observation_timeout_seconds none", text)

    def test_setting_update_returns_to_same_pair_and_relevant_card(self):
        runtime = make_runtime(50)
        state = FakeState()
        state.data = {"pair_symbol": "PAIR037USDT", "pair_section": "levels", "pair_list_page": 3}
        state.state = SettingsInput.waiting_for_pair
        message = SimpleNamespace(text="PAIR037USDT historical_level_timeframe 15m", answer=AsyncMock())
        run(update_pair_settings(message, state, runtime))
        self.assertEqual(runtime.engine.pair_settings["PAIR037USDT"].historical_level_timeframe, "15m")
        self.assertEqual(state.data["pair_symbol"], "PAIR037USDT")
        self.assertEqual(state.data["pair_section"], "levels")
        self.assertIn("Настройка historical_level_timeframe сохранена", message.answer.await_args.args[0])
        self.assertIn("PAIR037USDT", message.answer.await_args.args[0])

    def test_trendln_parameters_can_be_changed_through_existing_pair_command(self):
        runtime = RuntimeController(TradingEngine({"ETHUSDT": PairSettings("ETHUSDT")}))
        for parameter, value in (
            ("historical_level_pctbound", "0.005"),
            ("historical_level_min_touches", "3"),
            ("historical_level_extmethod", "method_naive"),
            ("historical_level_accuracy", "4"),
            ("historical_level_touch_zone_bps", "8"),
            ("historical_level_touch_reset_bps", "35"),
            ("historical_level_touch_min_separation_candles", "5"),
            ("historical_level_break_confirm_bps", "25"),
            ("historical_level_break_confirm_candles", "3"),
            ("historical_level_active_filter_enabled", "true"),
        ):
            state = FakeState()
            state.data = {"pair_symbol": "ETHUSDT", "pair_section": "levels"}
            state.state = SettingsInput.waiting_for_pair
            message = SimpleNamespace(
                text=f"ETHUSDT {parameter} {value}", answer=AsyncMock(),
            )
            run(update_pair_settings(message, state, runtime))
            self.assertEqual(state.data["pair_symbol"], "ETHUSDT")
            self.assertEqual(state.data["pair_section"], "levels")
            self.assertIn("сохранена", message.answer.await_args.args[0])
        settings = runtime.engine.pair_settings["ETHUSDT"]
        self.assertEqual(settings.historical_level_pctbound, 0.005)
        self.assertEqual(settings.historical_level_min_touches, 3)
        self.assertEqual(settings.historical_level_extmethod, "METHOD_NAIVE")
        self.assertEqual(settings.historical_level_accuracy, 4)
        self.assertEqual(settings.historical_level_touch_zone_bps, 8.0)
        self.assertEqual(settings.historical_level_touch_reset_bps, 35.0)
        self.assertEqual(settings.historical_level_touch_min_separation_candles, 5)
        self.assertEqual(settings.historical_level_break_confirm_bps, 25.0)
        self.assertEqual(settings.historical_level_break_confirm_candles, 3)
        self.assertTrue(settings.historical_level_active_filter_enabled)

    def test_trendln_current_role_does_not_replace_historical_type(self):
        self.assertEqual(_trendln_role(101.0, 100.0, 0.01), ("RESISTANCE", "выше цены", 100.0))
        self.assertEqual(_trendln_role(99.0, 100.0, 0.01), ("SUPPORT", "ниже цены", -100.0))
        self.assertEqual(_trendln_role(100.005, 100.0, 0.01), ("AT_LEVEL", "AT_LEVEL", 0.0))

    def test_trendln_view_reports_applied_snapshot_and_nearest_sides(self):
        settings = PairSettings("ETHUSDT", historical_level_pctbound=0.01)
        engine = TradingEngine({"ETHUSDT": settings})
        engine.trade_manager.last_prices["ETHUSDT"] = 100.0
        engine.instrument_tick_sizes["ETHUSDT"] = 0.01
        engine.set_historical_levels(
            "ETHUSDT",
            (
                {"price": 101.0, "type": "SUPPORT", "timeframe": "5m", "touch_count": 3,
                 "pivot_count": 3, "independent_touch_count": 0},
                {"price": 99.0, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 2},
                {"price": 100.005, "type": "SUPPORT", "timeframe": "5m", "touch_count": 1},
            ),
            candles_analyzed=480,
            applied_settings={
                "historical_level_timeframe": "5m",
                "historical_level_candle_count": 500,
                "historical_level_refresh_seconds": 300,
                "historical_level_pctbound": 0.05,
                "historical_level_min_touches": 1,
                "historical_level_extmethod": "METHOD_NUMDIFF",
                "historical_level_accuracy": 2,
            },
        )
        engine.get_market_data_health = lambda _symbol: {
            "price_fresh": True, "price_age_seconds": 0.1,
        }
        runtime = RuntimeController(engine)
        rows = _trendln_level_rows(_trendln_snapshot_state(runtime, "ETHUSDT"))
        self.assertEqual(rows[0][0]["type"], "SUPPORT")
        self.assertEqual(rows[0][0]["position"], "выше цены")
        self.assertEqual(rows[1][0]["type"], "RESISTANCE")
        self.assertEqual(rows[1][0]["position"], "ниже цены")
        self.assertEqual(rows[2][0]["position"], "AT_LEVEL")
        text = trendln_levels_text(runtime, "ETHUSDT")
        self.assertIn("В расчёте: pctbound 0.05 (500 bps)", text)
        self.assertIn("сейчас настроено: 0.01", text)
        self.assertIn("проанализировано 480 / запрошено 500", text)
        self.assertIn("исторически SUPPORT · позиция выше цены", text)
        self.assertIn("исторически RESISTANCE · позиция ниже цены", text)
        self.assertIn("UNCONFIRMED", text)
        self.assertIn("Pivots Trendln 3", text)
        self.assertIn("самостоятельные 0", text)
        self.assertIn("только диагностическая метрика", text)
        self.assertLessEqual(len(text), 4096)

    def test_trendln_view_does_not_claim_current_position_without_fresh_price(self):
        settings = PairSettings("ETHUSDT")
        engine = TradingEngine({"ETHUSDT": settings})
        engine.trade_manager.last_prices["ETHUSDT"] = 100.0
        engine.set_historical_levels("ETHUSDT", ({
            "price": 101.0, "type": "SUPPORT", "timeframe": "5m", "touch_count": 2,
        },), candles_analyzed=20, applied_settings={})
        engine.get_market_data_health = lambda _symbol: {
            "price_fresh": False, "price_age_seconds": 25.0,
        }
        runtime = RuntimeController(engine)
        text = trendln_levels_text(runtime, "ETHUSDT")
        self.assertIn("нет актуальной цены", text)
        self.assertIn("Положение уровней относительно Last Price не вычисляется", text)
        self.assertNotIn("текущая роль RESISTANCE", text)
        self.assertLessEqual(len(text), 4096)

    def test_trendln_level_and_wall_pages_are_bounded_and_navigable(self):
        settings = PairSettings("ETHUSDT", max_wall_level_distance_bps=20)
        engine = TradingEngine({"ETHUSDT": settings})
        engine.trade_manager.last_prices["ETHUSDT"] = 100.0
        engine.instrument_tick_sizes["ETHUSDT"] = 0.01
        levels = tuple({
            "price": 100.0 + index / 100,
            "type": "RESISTANCE", "timeframe": "5m", "touch_count": 1,
        } for index in range(1, 31))
        engine.set_historical_levels("ETHUSDT", levels, candles_analyzed=500, applied_settings={
            "historical_level_timeframe": "5m", "historical_level_candle_count": 500,
            "historical_level_refresh_seconds": 300, "historical_level_pctbound": .05,
            "historical_level_min_touches": 1, "historical_level_extmethod": "METHOD_NUMDIFF",
            "historical_level_accuracy": 2,
        })
        support_level = {
            "price": 99.9, "type": "SUPPORT", "timeframe": "5m", "touch_count": 2,
        }
        engine.historical_levels["ETHUSDT"] += (support_level,)
        engine.historical_level_diagnostic_levels["ETHUSDT"] += (support_level,)
        engine.get_market_data_health = lambda _symbol: {"price_fresh": True, "price_age_seconds": .1}
        runtime = RuntimeController(engine)
        page0 = trendln_levels_text(runtime, "ETHUSDT", page=0)
        page1 = trendln_levels_text(runtime, "ETHUSDT", page=1)
        self.assertLessEqual(len(page0), 4096)
        self.assertLessEqual(len(page1), 4096)
        self.assertIn("стр. 1/6", page0)
        self.assertIn("стр. 2/6", page1)
        self.assertIn("99.9 · исторически SUPPORT", page0)
        self.assertNotIn("Нет уровней снизу.", page0)
        keyboard = trendln_levels_keyboard(runtime, "ETHUSDT", "levels", 0)
        callbacks = [button.callback_data for row in keyboard.inline_keyboard for button in row]
        self.assertIn("trendln_view:ETHUSDT:levels:1", callbacks)
        self.assertIn("settings_pair_section:ETHUSDT:l", callbacks)

        from unittest.mock import patch
        stable_walls = [{
            "side": "buy", "price": 100.0 + index / 100,
            "wall_ratio": 900, "status": "STABLE",
        } for index in range(20)]
        with patch("app.admin._wall_snapshot", return_value=({"bid": stable_walls, "ask": []}, {})):
            wall_page0 = trendln_levels_text(runtime, "ETHUSDT", section="walls", page=0)
            wall_page3 = trendln_levels_text(runtime, "ETHUSDT", section="walls", page=3)
            wall_keyboard = trendln_levels_keyboard(runtime, "ETHUSDT", "walls", 0)
        self.assertLessEqual(len(wall_page0), 4096)
        self.assertLessEqual(len(wall_page3), 4096)
        self.assertIn("стр. 1/4", wall_page0)
        self.assertIn("стр. 4/4", wall_page3)
        wall_callbacks = [button.callback_data for row in wall_keyboard.inline_keyboard for button in row]
        self.assertIn("trendln_view:ETHUSDT:walls:1", wall_callbacks)

    def test_trendln_pages_each_side_independently_and_keeps_all_levels(self):
        engine = TradingEngine({"ETHUSDT": PairSettings("ETHUSDT")})
        engine.trade_manager.last_prices["ETHUSDT"] = 100.0
        engine.instrument_tick_sizes["ETHUSDT"] = 0.01
        levels = tuple(
            [{"price": 100.0 + index / 50, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 1}
             for index in range(1, 13)]
            + [{"price": 100.0 - index / 50, "type": "SUPPORT", "timeframe": "5m", "touch_count": 1}
               for index in range(1, 13)]
        )
        engine.set_historical_levels("ETHUSDT", levels, candles_analyzed=500, applied_settings={
            "historical_level_refresh_seconds": 300,
        })
        engine.get_market_data_health = lambda _symbol: {"price_fresh": True, "price_age_seconds": .1}
        runtime = RuntimeController(engine)

        pages = [trendln_levels_text(runtime, "ETHUSDT", page=index) for index in range(3)]
        self.assertTrue(all(len(page) <= 4096 for page in pages))
        self.assertIn("стр. 1/3", pages[0])
        self.assertIn("100.02 · исторически RESISTANCE", pages[0])
        self.assertIn("99.98 · исторически SUPPORT", pages[0])
        self.assertIn("стр. 2/3", pages[1])
        self.assertIn("100.12 · исторически RESISTANCE", pages[1])
        self.assertIn("99.88 · исторически SUPPORT", pages[1])

        rendered_prices = set()
        for page in pages:
            for line in page.splitlines():
                if "· исторически " in line:
                    rendered_prices.add(line.split(" · ", 1)[0])
        self.assertEqual(len(rendered_prices), len(levels))
        self.assertIn("100.02", rendered_prices)
        self.assertIn("99.76", rendered_prices)

        keyboard = trendln_levels_keyboard(runtime, "ETHUSDT", "levels", 0)
        callbacks = [button.callback_data for row in keyboard.inline_keyboard for button in row]
        self.assertIn("trendln_view:ETHUSDT:levels:1", callbacks)
        next_keyboard = trendln_levels_keyboard(runtime, "ETHUSDT", "levels", 1)
        next_callbacks = [button.callback_data for row in next_keyboard.inline_keyboard for button in row]
        self.assertIn("trendln_view:ETHUSDT:levels:2", next_callbacks)

    def test_trendln_single_lower_level_is_visible_on_first_page_and_empty_side_is_explicit(self):
        engine = TradingEngine({"ETHUSDT": PairSettings("ETHUSDT", historical_level_active_filter_enabled=False)})
        engine.trade_manager.last_prices["ETHUSDT"] = 64571.5
        engine.instrument_tick_sizes["ETHUSDT"] = 0.1
        levels = tuple(
            [{"price": 64571.5 + index, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 1}
             for index in range(1, 9)]
            + [{"price": 63849.19, "type": "SUPPORT", "timeframe": "5m", "touch_count": 2}]
        )
        engine.set_historical_levels("ETHUSDT", levels, candles_analyzed=500, applied_settings={
            "historical_level_refresh_seconds": 300,
        })
        engine.get_market_data_health = lambda _symbol: {"price_fresh": True, "price_age_seconds": .1}
        runtime = RuntimeController(engine)
        text = trendln_levels_text(runtime, "ETHUSDT", page=0)
        self.assertIn("63849.19 · исторически SUPPORT", text)
        self.assertNotIn("Нет уровней снизу.", text)
        self.assertIn("фильтр off", text)

        only_above = TradingEngine({"ETHUSDT": PairSettings("ETHUSDT")})
        only_above.trade_manager.last_prices["ETHUSDT"] = 100.0
        only_above.instrument_tick_sizes["ETHUSDT"] = 0.01
        only_above.set_historical_levels("ETHUSDT", ({
            "price": 101.0, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 1,
        },), applied_settings={"historical_level_refresh_seconds": 300})
        only_above.get_market_data_health = lambda _symbol: {"price_fresh": True, "price_age_seconds": .1}
        self.assertIn("Нет уровней снизу.", trendln_levels_text(RuntimeController(only_above), "ETHUSDT"))

    def test_trendln_level_groups_sort_by_distance_and_use_tick_size_for_at_level(self):
        engine = TradingEngine({"ETHUSDT": PairSettings("ETHUSDT")})
        engine.trade_manager.last_prices["ETHUSDT"] = 100.0
        engine.instrument_tick_sizes["ETHUSDT"] = 0.01
        engine.set_historical_levels("ETHUSDT", (
            {"price": 100.03, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 1},
            {"price": 101.0, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 1},
            {"price": 99.0, "type": "SUPPORT", "timeframe": "5m", "touch_count": 1},
            {"price": 99.98, "type": "SUPPORT", "timeframe": "5m", "touch_count": 1},
            {"price": 100.01, "type": "SUPPORT", "timeframe": "5m", "touch_count": 1},
        ), applied_settings={"historical_level_refresh_seconds": 300})
        engine.get_market_data_health = lambda _symbol: {"price_fresh": True, "price_age_seconds": .1}
        above, below, at_level = _trendln_level_rows(_trendln_snapshot_state(RuntimeController(engine), "ETHUSDT"))
        self.assertEqual([row["price"] for row in above], [100.03, 101.0])
        self.assertEqual([row["price"] for row in below], [99.98, 99.0])
        self.assertEqual([row["price"] for row in at_level], [100.01])

    def test_trendln_wall_pairing_uses_historical_type_and_existing_distance_threshold(self):
        from unittest.mock import patch

        settings = PairSettings("ETHUSDT", max_wall_level_distance_bps=13)
        engine = TradingEngine({"ETHUSDT": settings})
        engine.trade_manager.last_prices["ETHUSDT"] = 100.0
        engine.instrument_tick_sizes["ETHUSDT"] = 0.01
        engine.set_historical_levels("ETHUSDT", (
            {"price": 100.1, "type": "SUPPORT", "timeframe": "5m", "touch_count": 3},
            {"price": 100.1, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 4},
        ), candles_analyzed=500, applied_settings={})
        engine.get_market_data_health = lambda _symbol: {"price_fresh": True, "price_age_seconds": .1}
        runtime = RuntimeController(engine)
        snapshot = _trendln_snapshot_state(runtime, "ETHUSDT")
        wall = {"side": "buy", "price": 100.0, "wall_ratio": 900, "status": "STABLE"}
        with patch("app.admin._wall_snapshot", return_value=({"bid": [wall], "ask": []}, {})):
            matches = _trendln_wall_matches(runtime, "ETHUSDT", snapshot)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["historical_type"], "SUPPORT")
        self.assertEqual(matches[0]["price_position"], "ABOVE")
        self.assertEqual(matches[0]["touch_count"], 3)
        self.assertAlmostEqual(matches[0]["distance_bps"], 9.99000999)
        self.assertTrue(matches[0]["passes"])

    def test_trendln_level_card_renders_phase_diagnostics_and_reason(self):
        engine = TradingEngine({"ETHUSDT": PairSettings("ETHUSDT")})
        engine.trade_manager.last_prices["ETHUSDT"] = 100.0
        engine.instrument_tick_sizes["ETHUSDT"] = 0.01
        engine.set_historical_levels("ETHUSDT", ({
            "price": 101.0, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 14,
        },), diagnostic_levels=({
            "price": 101.0, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 14,
            "pivot_count": 14, "independent_touch_count": 3,
            "current_phase_touch_count": 1, "freshness_state": "CONFIRMED_AFTER_BREAK",
            "freshness_reason": "2 закрытия подряд за уровнем на 20 bps.",
            "last_confirmed_transition_at": "2026-01-01T00:10:00+00:00",
        },), candles_analyzed=500, applied_settings={})
        engine.get_market_data_health = lambda _symbol: {"price_fresh": True, "price_age_seconds": .1}
        text = trendln_levels_text(RuntimeController(engine), "ETHUSDT")
        self.assertIn("Pivots Trendln 14", text)
        self.assertIn("самостоятельные 3", text)
        self.assertIn("касания фазы 1", text)
        self.assertIn("UNCONFIRMED", text)
        self.assertIn("2026-01-01T00:10:00+00:00", text)
        self.assertIn("граница фазы вне окна свечей", text)
        self.assertIn("2026-01-01T00:10:00+00:00", text)

    def test_trendln_view_explicitly_reports_missing_side(self):
        engine = TradingEngine({"ETHUSDT": PairSettings("ETHUSDT")})
        engine.trade_manager.last_prices["ETHUSDT"] = 100.0
        engine.instrument_tick_sizes["ETHUSDT"] = 0.01
        engine.set_historical_levels("ETHUSDT", ({
            "price": 101.0, "type": "RESISTANCE", "timeframe": "5m", "touch_count": 2,
        },), candles_analyzed=100, applied_settings={})
        engine.get_market_data_health = lambda _symbol: {"price_fresh": True, "price_age_seconds": .1}
        text = trendln_levels_text(RuntimeController(engine), "ETHUSDT")
        self.assertIn("Нет уровней снизу.", text)


class PairKeyboardScalingTests(unittest.TestCase):
    def test_generic_picker_and_stable_walls_have_two_pair_buttons_per_row(self):
        symbols = [f"PAIR{i:03d}USDT" for i in range(55)]
        picker = kb.paginated_pair_keyboard(
            symbols, 0, lambda symbol: f"select:{symbol}",
            lambda page: f"page:{page}", "settings", columns=2,
        )
        rows = [row for row in picker.inline_keyboard if any(b.callback_data.startswith("select:") for b in row)]
        self.assertTrue(rows)
        self.assertTrue(all(sum(b.callback_data.startswith("select:") for b in row) <= 2 for row in rows))

        runtime = make_runtime(55)
        markup = stable_walls_keyboard(runtime, "PAIR000USDT", "stable", 0, pair_page=1)
        for row in markup.inline_keyboard:
            pair_buttons = [b for b in row if len(b.callback_data.split(":")) == 5 and b.callback_data.startswith("walls:")]
            self.assertLessEqual(len(pair_buttons), 2)
        pair_callbacks = [
            b.callback_data for row in markup.inline_keyboard for b in row
            if b.callback_data.startswith("walls:") and len(b.callback_data.split(":")) == 5
        ]
        self.assertTrue(pair_callbacks)
        self.assertTrue(all(callback.endswith(":1") for callback in pair_callbacks))

    def test_long_pair_names_fit_callbacks_and_rows_remain_bounded(self):
        symbols = ["1000PEPEUSDT", "BTCUSDT", "ETHUSDT"]
        markup = kb.paginated_pair_keyboard(
            symbols, 0, lambda symbol: f"settings_pair_select:{symbol}:0",
            lambda page: f"settings_pair_page:{page}", "settings", columns=2,
        )
        self.assertLessEqual(max(len(button.callback_data) for row in markup.inline_keyboard for button in row), 64)
        self.assertEqual(len(markup.inline_keyboard[0]), 2)


if __name__ == "__main__":
    unittest.main()
