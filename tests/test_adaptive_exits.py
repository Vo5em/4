import unittest

from script.adaptive_exits import plan_adaptive_exit
from script.settings import PairSettings


class AdaptiveExitPlannerTests(unittest.TestCase):
    def settings(self, **overrides):
        return PairSettings("BTCUSDT", maker_fee_rate=0.00036, **overrides)

    def active(self, price, kind, position, **extra):
        return {
            "price": price, "type": kind, "price_position": position,
            "trading_status": "ACTIVE", "trading_filter_eligible": True,
            "independent_touch_count": 2, **extra,
        }

    def test_no_eligible_obstacle_falls_back_to_fixed_tp(self):
        result = plan_adaptive_exit(
            side="long", entry_price=100, base_tp_bps=80, stop_loss_bps=40,
            tick_size=0.01,
            historical_levels=[self.active(100.5, "RESISTANCE", "ABOVE", independent_touch_count=0)],
            closed_candles=[], settings=self.settings(),
        )
        self.assertTrue(result["accepted"])
        self.assertEqual(result["policy"], "FIXED_FALLBACK_NO_ACTIVE_OBSTACLE")
        self.assertEqual(result["take_profit_bps"], 80)

    def test_long_tp_clips_before_nearest_active_resistance(self):
        result = plan_adaptive_exit(
            side="long", entry_price=100, base_tp_bps=80, stop_loss_bps=40,
            tick_size=0.01,
            historical_levels=[
                self.active(100.4, "RESISTANCE", "ABOVE"),
                self.active(100.7, "RESISTANCE", "ABOVE"),
                self.active(100.2, "SUPPORT", "BELOW"),
            ],
            closed_candles=[], settings=self.settings(
                false_breakout_adaptive_offset_bps=3,
                false_breakout_adaptive_min_net_rr=0.5,
            ),
        )
        self.assertTrue(result["accepted"])
        self.assertEqual(result["obstacle"]["price"], 100.4)
        self.assertAlmostEqual(result["take_profit_bps"], 37.0)
        self.assertEqual(result["stop_loss_bps"], 40)

    def test_insufficient_net_space_rejects_entry(self):
        result = plan_adaptive_exit(
            side="short", entry_price=100, base_tp_bps=80, stop_loss_bps=40,
            tick_size=0.01,
            historical_levels=[self.active(99.85, "SUPPORT", "BELOW")],
            closed_candles=[], settings=self.settings(false_breakout_adaptive_offset_bps=3),
        )
        self.assertFalse(result["accepted"])
        self.assertEqual(result["policy"], "REJECTED_MIN_SPACE")

    def test_level_must_be_active_and_trade_filter_eligible(self):
        levels = [
            self.active(100.2, "RESISTANCE", "ABOVE", trading_status="TEST"),
            self.active(100.3, "RESISTANCE", "ABOVE", trading_filter_eligible=False),
        ]
        result = plan_adaptive_exit(
            side="long", entry_price=100, base_tp_bps=80, stop_loss_bps=40,
            tick_size=0.01, historical_levels=levels, closed_candles=[],
            settings=self.settings(),
        )
        self.assertEqual(result["policy"], "FIXED_FALLBACK_NO_ACTIVE_OBSTACLE")

    def test_invalid_inputs_raise(self):
        with self.assertRaises(ValueError):
            plan_adaptive_exit(
                side="long", entry_price=0, base_tp_bps=80, stop_loss_bps=40,
                tick_size=0.01, historical_levels=[], closed_candles=[],
                settings=self.settings(),
            )


if __name__ == "__main__":
    unittest.main()
