"""Causal research proxy for level-aware False Breakout exits.

Trendln is not installed in the workspace venv, so this script deliberately
labels its rolling 5m pivot clusters as proxies, not exact Trendln snapshots.
It only uses candles fully closed before opened_at and never imports future bars
when choosing a level.
"""
from __future__ import annotations

import bisect
import csv
import gzip
import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from script.independent_touches import analyze_independent_touches
from script.level_phase import analyze_level_phase, classify_level_trading_status

MIN = 60_000
FEE_RATE = 0.00036  # latest Telegram snapshot: maker/maker
LATEST_EXPORT = Path(r"C:\Users\Egor\Downloads\virtual_trades1")


def dt_ms(text):
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return int(value.timestamp() * 1000)


def load_data():
    trades = [r for r in csv.DictReader((OUT / "trade_mfe_mae_1m.csv").open(encoding="utf-8-sig", newline=""))
              if r.get("path_available") == "True"]
    source_rows = list(csv.DictReader(LATEST_EXPORT.open(encoding="utf-8-sig", newline="")))
    source_closed = {str(r["id"]): r for r in source_rows if r.get("status") == "closed"}
    with (OUT / "deduplicated_closed_source_trades.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(source_rows[0])); writer.writeheader()
        writer.writerows(source_closed.values())
    for trade in trades:
        src = source_closed.get(str(trade["id"]), {})
        for key in ("position_notional_usdt", "applied_fee_rate", "fee_rate", "maker_fee_rate", "leverage", "stake_usdt", "take_profit_bps", "stop_loss_bps"):
            trade[key] = src.get(key)
    candles = defaultdict(list)
    with gzip.open(OUT / "bybit_linear_1m_candles.csv.gz", "rt", newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            candles[r["symbol"]].append({"start_ms": int(r["start_ms"]), **{k: float(r[k]) for k in ("open", "high", "low", "close", "volume")}})
    return trades, dict(candles)


def aggregate_5m(rows):
    buckets = defaultdict(list)
    for row in rows:
        buckets[row["start_ms"] // (5 * MIN) * (5 * MIN)].append(row)
    result = []
    for start, items in sorted(buckets.items()):
        if len(items) != 5:
            continue
        result.append({"start_ms": start, "open": items[0]["open"], "high": max(x["high"] for x in items),
                       "low": min(x["low"] for x in items), "close": items[-1]["close"],
                       "volume": sum(x["volume"] for x in items)})
    return result


def causal_proxy_level(row, candles):
    opened = dt_ms(row["opened_at"])
    available = [c for c in candles if c["start_ms"] + 5 * MIN <= opened]
    bars = available[-500:]
    if len(bars) < 30:
        return None
    pivots = []
    # A two-bar right confirmation is available before opened_at, so no future leak.
    for i in range(2, len(bars) - 2):
        low = bars[i]["low"]
        high = bars[i]["high"]
        if low <= min(bars[j]["low"] for j in range(i - 2, i + 3)):
            pivots.append((low, "SUPPORT", i))
        if high >= max(bars[j]["high"] for j in range(i - 2, i + 3)):
            pivots.append((high, "RESISTANCE", i))
    if not pivots:
        return None
    # Cluster like-price pivots within the live configuration's 20 bps pctbound.
    eligible_type = "RESISTANCE" if row["side"].lower() == "long" else "SUPPORT"
    entries = float(row["entry_fill_price_used"])
    candidates = []
    matching = sorted((p for p in pivots if p[1] == eligible_type), key=lambda x: x[0])
    groups = []
    for pivot in matching:
        if not groups or abs(pivot[0] / groups[-1][-1][0] - 1) * 10000 > 20:
            groups.append([pivot])
        else:
            groups[-1].append(pivot)
    for group in groups:
        price = sum(x[0] for x in group) / len(group)
        if (eligible_type == "RESISTANCE" and price <= entries) or (eligible_type == "SUPPORT" and price >= entries):
            continue
        sample = [{"start_time": datetime.fromtimestamp(b["start_ms"] / 1000, timezone.utc),
                   "low": b["low"], "high": b["high"], "close": b["close"]} for b in bars]
        phase = analyze_level_phase(price, sample, break_confirm_bps=20, break_confirm_candles=2,
                                    touch_zone_bps=10, touch_reset_bps=30, touch_min_separation_candles=3)
        touches = analyze_independent_touches(price, sample, touch_zone_bps=10, reset_bps=30,
                                              min_separation_candles=3)
        level = {"price": price, "type": eligible_type, "touch_count": len(group), **phase}
        activity = classify_level_trading_status(level, bars[-1]["close"], price * 1e-8,
                                                price_fresh=True, snapshot_fresh=True)
        if activity["trading_status"] != "ACTIVE" or not activity["trading_filter_eligible"]:
            continue
        dist = abs(price / entries - 1) * 10000
        candidates.append((dist, -len(group), price, activity, touches["count"] if touches else None))
    if not candidates:
        return None
    dist, negpivots, price, activity, touches = min(candidates)
    return {"type": eligible_type, "price": price, "distance_bps": dist,
            "pivot_count": -negpivots, "independent_touch_count": touches,
            "trading_status": activity["trading_status"],
            "current_phase_touch_count": next((p["current_phase_touch_count"] for p in [level]), None)}


def simulate(row, candles, tp_bps, horizon=360):
    opened = dt_ms(row["opened_at"])
    entry = float(row["entry_fill_price_used"])
    stop_bps = float(row.get("stop_loss_bps") or row["stop_loss_bps_from_fill"])
    side = row["side"].lower()
    d = 1 if side == "long" else -1
    tp = entry * (1 + d * tp_bps / 10000)
    sl = entry * (1 - d * stop_bps / 10000)
    first_full = (opened + MIN - 1) // MIN * MIN
    deadline = opened + horizon * MIN
    path = [c for c in candles if first_full <= c["start_ms"] and c["start_ms"] + MIN <= deadline]
    last_complete_start = deadline // MIN * MIN - MIN
    if not path or path[-1]["start_ms"] < last_complete_start:
        return None
    reason = "TIME_STOP"
    exit_price = path[-1]["close"]
    ambiguous = 0
    for c in path:
        hit_tp = c["high"] >= tp if d == 1 else c["low"] <= tp
        hit_sl = c["low"] <= sl if d == 1 else c["high"] >= sl
        if hit_tp and hit_sl:
            exit_price, reason, ambiguous = sl, "AMBIGUOUS_SL_FIRST", 1
            break
        if hit_sl:
            exit_price, reason = sl, "SL"
            break
        if hit_tp:
            exit_price, reason = tp, "TP"
            break
    notional = float(row.get("position_notional_usdt") or 0)
    entry_fee = float(row.get("entry_fee_usdt") or 0)
    gross = notional * (exit_price / entry - 1) * d
    fee_rate = float(row.get("applied_fee_rate") or row.get("fee_rate") or FEE_RATE)
    exit_fee = notional * exit_price / entry * fee_rate
    return {"net": gross - entry_fee - exit_fee, "reason": reason, "ambiguous": ambiguous,
            "tp_bps": tp_bps, "sl_bps": stop_bps, "exit_price": exit_price}


def summary(items):
    values = [x["net_pnl_usdt"] for x in items]
    executed = [x["net_pnl_usdt"] for x in items if x["accepted"]]
    winners = sum(x > 0 for x in executed)
    gains = sum(x for x in values if x > 0)
    losses = -sum(x for x in values if x < 0)
    eq = peak = dd = 0.0
    for v in values:
        eq += v; peak = max(peak, eq); dd = max(dd, peak - eq)
    return {"n": len(values), "net_pnl": round(sum(values), 4), "win_rate_pct": round(winners / len(executed) * 100, 2) if executed else None,
            "profit_factor": round(gains / losses, 4) if losses else None,
            "avg_net_per_trade": round(sum(values) / len(values), 4) if values else None,
            "max_drawdown_usdt": round(dd, 4)}


def main():
    trades, raw = load_data()
    c5 = {s: aggregate_5m(cs) for s, cs in raw.items()}
    levels = {r["id"]: causal_proxy_level(r, c5.get(r["symbol"], [])) for r in trades}
    level_rows = []
    for r in trades:
        level = levels[r["id"]]
        fixed_tp = float(r.get("take_profit_bps") or r["take_profit_bps_from_fill"] or 0)
        base = {"id": r["id"], "symbol": r["symbol"], "side": r["side"], "opened_at": r["opened_at"],
                "baseline_tp_bps": fixed_tp, "sl_bps": float(r["stop_loss_bps_from_fill"] or 0),
                "level_found": level is not None, "obstacle_price": level["price"] if level else None,
                "obstacle_type": level["type"] if level else None, "obstacle_distance_bps": level["distance_bps"] if level else None,
                "obstacle_pivot_count": level["pivot_count"] if level else None,
                "obstacle_independent_touches": level["independent_touch_count"] if level else None,
                "level_method": "causal_5m_pivot_cluster_proxy_not_trendln"}
        level_rows.append(base)
    with (OUT / "adaptive_level_scenarios.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(level_rows[0])); w.writeheader(); w.writerows(level_rows)

    cut = "2026-11-19T12:30:13.445940+00:00"
    variants = [("A_FIXED", None, None, 0),
                ("B_CLIP_ONLY_off3", 3, 12, 0), ("B_CLIP_ONLY_off5", 5, 12, 0),
                ("C_SPACE_ONLY_RR1.0", 0, None, 1.0), ("C_SPACE_ONLY_RR1.25", 0, None, 1.25)]
    variants += [(f"BC_off{o}_RR{rr}", o, 12, rr) for o in (3, 5, 8) for rr in (0.75, 1.0, 1.25)]
    detail, aggregates = [], []
    for name, offset, min_tp, min_rr in variants:
        samples = {"all": [], "train": [], "holdout": [], "long": [], "short": []}
        for r in trades:
            level = levels[r["id"]]
            fixed_tp = float(r.get("take_profit_bps") or r["take_profit_bps_from_fill"] or 0)
            sl = float(r.get("stop_loss_bps") or r["stop_loss_bps_from_fill"] or 0)
            dist = level["distance_bps"] if level else None
            atr = 0.0
            opened = dt_ms(r["opened_at"])
            before = [x for x in raw[r["symbol"]] if x["start_ms"] + MIN <= opened][-14:]
            if len(before) >= 2:
                entry = float(r["entry_fill_price_used"])
                true_ranges = [max(x["high"] - x["low"], abs(x["high"] - before[max(0, i-1)]["close"]), abs(x["low"] - before[max(0, i-1)]["close"])) for i, x in enumerate(before)]
                atr = sum(true_ranges) / len(true_ranges) / entry * 10000
            applied_offset = max(float(offset or 0), 0.15 * atr)
            tp = fixed_tp
            accepted = True
            mode = "fixed_fallback_no_active_level" if level is None and name != "A_FIXED" else "fixed"
            if name.startswith("B_") or name.startswith("BC_"):
                if dist is not None and dist < fixed_tp:
                    tp = min(fixed_tp, max(0.0, dist - applied_offset))
                    mode = "clipped" if tp < fixed_tp else "fixed"
            if name.startswith("C_") or name.startswith("BC_"):
                if dist is None:
                    mode = "fixed_fallback_no_active_level"
                    accepted = True
                    room_tp = fixed_tp
                else:
                    room_tp = min(fixed_tp, max(0.0, dist - applied_offset))
                fee_bps = float(r.get("entry_fee_usdt") or 0) / float(r.get("position_notional_usdt") or 1) * 10000 + float(r.get("applied_fee_rate") or FEE_RATE) * 10000
                risk_net = sl + fee_bps
                reward_net = room_tp - fee_bps
                if dist is not None:
                    accepted = (room_tp >= (min_tp or 0) and reward_net > 0 and
                                (reward_net / risk_net if risk_net else math.inf) >= min_rr)
                if dist is not None and not accepted:
                    mode = "rejected_min_space"
            sim = simulate(r, raw[r["symbol"]], tp) if accepted else None
            if accepted and sim is None:
                continue
            value = (sim["net"] if sim else 0.0)
            item = {"variant": name, "id": r["id"], "symbol": r["symbol"], "side": r["side"],
                    "split": "train" if r["opened_at"] < cut else "holdout", "level_found": level is not None,
                    "level_distance_bps": dist, "fixed_tp_bps": fixed_tp, "chosen_tp_bps": tp,
                    "sl_bps": sl, "atr14_bps": atr, "offset_bps": applied_offset,
                    "accepted": accepted, "decision": mode,
                    "exit_reason": sim["reason"] if sim else "FILTERED",
                    "net_pnl_usdt": value, "ambiguous_sl_first": sim["ambiguous"] if sim else 0}
            detail.append(item)
            samples["all"].append(item)
            samples[item["split"]].append(item)
            samples[r["side"].lower()].append(item)
        for split, group in samples.items():
            if not group: continue
            accepted_items = [x for x in group if x["accepted"]]
            record = {"variant": name, "split": split, "opportunities": len(group),
                      "accepted_trades": len(accepted_items), "skipped": len(group) - len(accepted_items),
                      **summary(group)}
            aggregates.append(record)
    with (OUT / "adaptive_exit_scenarios.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(detail[0])); w.writeheader(); w.writerows(detail)
    with (OUT / "adaptive_exit_summary.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(aggregates[0])); w.writeheader(); w.writerows(aggregates)
    summary_json = {"closed_trade_count": len(trades), "historical_level_method": "causal rolling 5m local pivot clusters; not Trendln; active phase classified by repository level_phase logic",
                    "trendln_available_in_workspace_venv": False, "level_coverage": sum(v is not None for v in levels.values()),
                    "holdout_cutoff_utc": cut, "horizon_min": 360, "fee_model": "maker/maker 0.00036 per side; actual entry fee recorded per trade",
                    "limitations": ["This sample contains only executed/closed trades, not all rejected signals.", "Pivot clusters approximate Trendln level selection.", "One-minute OHLC cannot identify intrabar sequence; SL is assumed first on ambiguous bars.", "The historical ACTIVE phase proxy is reconstructed from rolling 5m candles and may differ from live scanner snapshots.", "Last-window horizon not fully covered trades excluded from that scenario rather than force-closed."],
                    "variants": aggregates}
    (OUT / "adaptive_exit_summary.json").write_text(json.dumps(summary_json, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: summary_json[k] for k in ("closed_trade_count", "level_coverage", "holdout_cutoff_utc", "horizon_min")}, ensure_ascii=False))


if __name__ == "__main__": main()
