"""Opt-in, level-aware False Breakout exit planning for V3 experiments."""

from __future__ import annotations

from math import isfinite


def _atr_bps(candles, entry: float, period: int = 14) -> float:
    rows = []
    for candle in candles:
        try:
            high, low, close = float(candle["high"]), float(candle["low"]), float(candle["close"])
            if min(high, low, close) <= 0 or high < low:
                continue
            rows.append((high, low, close))
        except (KeyError, TypeError, ValueError):
            continue
    rows = rows[-(period + 1):]
    if len(rows) < 2:
        return 0.0
    true_ranges = [
        max(high - low, abs(high - rows[i - 1][2]), abs(low - rows[i - 1][2]))
        for i, (high, low, _) in enumerate(rows[1:], start=1)
    ]
    return sum(true_ranges) / len(true_ranges) / entry * 10000


def plan_adaptive_exit(*, side: str, entry_price: float, base_tp_bps: float,
                       stop_loss_bps: float, tick_size: float,
                       historical_levels, closed_candles, settings) -> dict:
    """Use the nearest genuinely ACTIVE opposing level; otherwise use fixed TP.

    V3 is intentionally non-invasive: this pure function never changes a live
    trade and only returns the proposed new-entry plan and its audit metadata.
    """
    if side not in {"long", "short"} or min(entry_price, base_tp_bps, stop_loss_bps, tick_size) <= 0:
        raise ValueError("side, entry, TP, SL and tickSize must be valid positive values")
    expected_type = "RESISTANCE" if side == "long" else "SUPPORT"
    expected_position = "ABOVE" if side == "long" else "BELOW"
    candidates = []
    for level in historical_levels:
        try:
            price = float(level["price"])
            if (str(level.get("type", "")).upper() != expected_type
                    or level.get("trading_status") != "ACTIVE"
                    or level.get("trading_filter_eligible") is not True
                    or level.get("price_position") != expected_position
                    or int(level.get("current_phase_touch_count") or level.get("independent_touch_count") or 0) < 1):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        distance = ((price / entry_price - 1) if side == "long" else (entry_price / price - 1)) * 10000
        if distance <= 0 or not isfinite(distance):
            continue
        candidates.append((distance, price, level))
    if not candidates:
        return {"accepted": True, "take_profit_bps": float(base_tp_bps),
                "stop_loss_bps": float(stop_loss_bps), "policy": "FIXED_FALLBACK_NO_ACTIVE_OBSTACLE",
                "obstacle": None, "offset_bps": None, "net_reward_risk": None}

    distance, price, level = min(candidates, key=lambda item: item[0])
    atr_bps = _atr_bps(closed_candles, entry_price)
    tick_buffer_bps = 2 * tick_size / entry_price * 10000
    offset = max(settings.false_breakout_adaptive_offset_bps, 0.15 * atr_bps, tick_buffer_bps)
    accessible_tp_bps = min(float(base_tp_bps), distance - offset)
    tp_bps = min(float(base_tp_bps), accessible_tp_bps)
    round_trip_fee_bps = 2 * settings.maker_fee_rate * 10000
    net_reward_bps = tp_bps - round_trip_fee_bps
    net_risk_bps = float(stop_loss_bps) + round_trip_fee_bps
    net_rr = net_reward_bps / net_risk_bps if net_risk_bps > 0 else 0.0
    accepted = (tp_bps >= settings.false_breakout_adaptive_min_take_profit_bps
                and net_reward_bps > 0
                and net_rr >= settings.false_breakout_adaptive_min_net_rr)
    return {
        "accepted": accepted,
        "take_profit_bps": float(tp_bps if tp_bps < base_tp_bps else base_tp_bps),
        "stop_loss_bps": float(stop_loss_bps),
        "policy": "ADAPTIVE_TP_AND_MIN_SPACE" if accepted else "REJECTED_MIN_SPACE",
        "obstacle": {"price": price, "type": expected_type,
                     "distance_bps": distance,
                     "pivot_count": level.get("pivot_count", level.get("touch_count")),
                     "current_phase_touch_count": level.get("current_phase_touch_count"),
                     "independent_touch_count": level.get("independent_touch_count"),
                     "timeframe": level.get("timeframe"),
                     "trading_status": level.get("trading_status"),
                     "last_confirmed_break_at": level.get("last_confirmed_break_at")},
        "atr14_bps": atr_bps,
        "offset_bps": offset,
        "net_reward_risk": net_rr,
        "round_trip_fee_bps": round_trip_fee_bps,
    }
