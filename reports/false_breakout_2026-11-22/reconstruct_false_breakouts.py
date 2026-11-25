"""Reconstruct False Breakout outcomes from Bybit one-minute linear klines.

This is an analysis utility only. It reads exports and public market data and
writes derived files under this report directory. It never opens or changes the
trading database.
"""
from __future__ import annotations

import bisect
import csv
import gzip
import hashlib
import json
import math
import os
import statistics
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
LATEST = Path(r"C:\Users\Egor\Downloads\virtual_trades1")
OLDER = Path(r"C:\Users\Egor\Downloads\virtual_trades.csv")
API = "https://api.bybit.com/v5/market/kline"
MINUTE_MS = 60_000
FUTURE_HORIZON_MIN = 360


def parse_dt(value):
    if not value or value == "NULL":
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def number(value, default=None):
    if value in (None, "", "NULL"):
        return default
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def epoch_ms(dt):
    return int(dt.timestamp() * 1000)


def read_csv(path):
    with path.open("r", newline="", encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def load_trades():
    latest = read_csv(LATEST)
    older = read_csv(OLDER)
    # Newer export wins on shared IDs. The prior export contributes no closed
    # trades missing from the newer file, but is retained for reconciliation.
    old_by_id = {row["id"]: row for row in older}
    latest_by_id = {row["id"]: row for row in latest}
    changed = [key for key in old_by_id.keys() & latest_by_id.keys()
               if old_by_id[key].get("status") != latest_by_id[key].get("status")]
    old_only = [row for key, row in old_by_id.items() if key not in latest_by_id]
    closed = [row for row in latest if row.get("status", "").lower() == "closed"]
    closed.sort(key=lambda row: (parse_dt(row.get("opened_at")) or datetime.max.replace(tzinfo=timezone.utc), row["id"]))
    recon = {
        "latest_file": str(LATEST), "latest_rows": len(latest),
        "latest_unique_ids": len(latest_by_id),
        "latest_closed": len(closed),
        "latest_status_counts": dict(Counter(row["status"] for row in latest)),
        "older_file": str(OLDER), "older_rows": len(older),
        "overlap_ids": len(old_by_id.keys() & latest_by_id.keys()),
        "old_only_status_counts": dict(Counter(row["status"] for row in old_only)),
        "old_only_closed_ids": [row["id"] for row in old_only if row["status"] == "closed"],
        "status_changed_ids": changed,
        "latest_sha256": hashlib.sha256(LATEST.read_bytes()).hexdigest(),
        "older_sha256": hashlib.sha256(OLDER.read_bytes()).hexdigest(),
    }
    return closed, recon


def get_kline_chunk(symbol, start_ms, end_ms):
    params = urllib.parse.urlencode({
        "category": "linear", "symbol": symbol, "interval": "1",
        "start": start_ms, "end": end_ms, "limit": 1000,
    })
    req = urllib.request.Request(API + "?" + params, headers={"User-Agent": "Codex-ReadOnly-Analysis/1.0"})
    last_error = None
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                payload = json.loads(response.read())
            if payload.get("retCode") != 0:
                raise RuntimeError(f"Bybit retCode={payload.get('retCode')} {payload.get('retMsg')}")
            return payload.get("result", {}).get("list", [])
        except Exception as error:
            last_error = error
            time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"Bybit request failed for {symbol} {start_ms}-{end_ms}: {last_error}")


def fetch_candles(trades):
    ranges = {}
    for row in trades:
        opened, closed = parse_dt(row.get("opened_at")), parse_dt(row.get("closed_at"))
        if not opened or not closed:
            continue
        symbol = row["symbol"].upper()
        lo = (epoch_ms(opened) // MINUTE_MS) * MINUTE_MS
        hi = ((epoch_ms(opened + timedelta(minutes=FUTURE_HORIZON_MIN)) // MINUTE_MS) + 1) * MINUTE_MS
        old = ranges.get(symbol)
        ranges[symbol] = (min(lo, old[0]) if old else lo, max(hi, old[1]) if old else hi)
    candles_by_symbol = {}
    request_counts = {}
    for symbol, (start, end) in sorted(ranges.items()):
        cursor = start
        seen = {}
        calls = 0
        while cursor < end:
            chunk_end = min(end - 1, cursor + MINUTE_MS * 1000 - 1)
            raw = get_kline_chunk(symbol, cursor, chunk_end)
            calls += 1
            for item in raw:
                if len(item) < 7:
                    continue
                ts = int(item[0])
                if cursor <= ts <= chunk_end:
                    seen[ts] = {
                        "symbol": symbol, "start_ms": ts,
                        "open": float(item[1]), "high": float(item[2]),
                        "low": float(item[3]), "close": float(item[4]),
                        "volume": float(item[5]), "turnover": float(item[6]),
                    }
            cursor = chunk_end // MINUTE_MS * MINUTE_MS + MINUTE_MS
            time.sleep(0.12)
        ordered = [seen[k] for k in sorted(seen)]
        candles_by_symbol[symbol] = ordered
        request_counts[symbol] = {"requests": calls, "candles": len(ordered),
                                  "from_ms": start, "to_ms_exclusive": end}
        print(f"{symbol}: {len(ordered)} one-minute candles from {calls} requests", flush=True)
    return candles_by_symbol, request_counts


def write_candles(candles_by_symbol):
    path = OUT / "bybit_linear_1m_candles.csv.gz"
    fields = ["symbol", "start_ms", "open", "high", "low", "close", "volume", "turnover"]
    with gzip.open(path, "wt", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        for symbol in sorted(candles_by_symbol):
            writer.writerows(candles_by_symbol[symbol])
    return path


def read_candles(path):
    by_symbol = defaultdict(list)
    with gzip.open(path, "rt", newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            by_symbol[row["symbol"]].append({
                "symbol": row["symbol"], "start_ms": int(row["start_ms"]),
                "open": float(row["open"]), "high": float(row["high"]),
                "low": float(row["low"]), "close": float(row["close"]),
                "volume": float(row["volume"]), "turnover": float(row["turnover"]),
            })
    return dict(by_symbol)


def trade_path(row, candles):
    opened, closed = parse_dt(row.get("opened_at")), parse_dt(row.get("closed_at"))
    entry = number(row.get("entry_fill_price"), number(row.get("entry_price")))
    target_entry = number(row.get("entry_price"))
    exit_price = number(row.get("exit_price"))
    side = row.get("side", "").lower()
    direction = 1 if side == "long" else -1
    if not opened or not closed or not entry or not candles:
        return {"id": row["id"], "symbol": row["symbol"], "path_available": False}
    starts = [c["start_ms"] for c in candles]
    open_ms, close_ms = epoch_ms(opened), epoch_ms(closed)
    # A cached series may end before the trade closed. Do not label a partial
    # path as complete merely because one or more candles overlap the lifecycle.
    first_start = open_ms // MINUTE_MS * MINUTE_MS
    last_start = close_ms // MINUTE_MS * MINUTE_MS
    coverage_left = bisect.bisect_left(starts, first_start)
    coverage_right = bisect.bisect_right(starts, last_start)
    expected_starts = list(range(first_start, last_start + MINUTE_MS, MINUTE_MS))
    observed_starts = starts[coverage_left:coverage_right]
    if observed_starts != expected_starts:
        return {"id": row["id"], "symbol": row["symbol"], "path_available": False,
                "coverage_gap_or_missing_boundary": True}
    left = bisect.bisect_right(starts, open_ms) - 1
    left = max(left, 0)
    right = bisect.bisect_left(starts, close_ms)
    window = candles[left:right]
    if not window:
        return {"id": row["id"], "symbol": row["symbol"], "path_available": False}
    durations = max(0.0, (closed - opened).total_seconds() / 60)
    favorable, adverse = [], []
    for candle in window:
        fav_px = candle["high"] if direction == 1 else candle["low"]
        adv_px = candle["low"] if direction == 1 else candle["high"]
        favorable.append((max(0.0, direction * (fav_px / entry - 1) * 10000), candle))
        adverse.append((max(0.0, -direction * (adv_px / entry - 1) * 10000), candle))
    mfe, mfe_candle = max(favorable, key=lambda x: x[0])
    mae, mae_candle = max(adverse, key=lambda x: x[0])
    opened_floor = open_ms // MINUTE_MS * MINUTE_MS
    closed_floor = close_ms // MINUTE_MS * MINUTE_MS
    first_full_start = ((open_ms + MINUTE_MS - 1) // MINUTE_MS) * MINUTE_MS
    fully_contained = [c for c in window if c["start_ms"] >= first_full_start and c["start_ms"] + MINUTE_MS <= close_ms]
    if fully_contained:
        full_favorable = []
        full_adverse = []
        for candle in fully_contained:
            fav_px = candle["high"] if direction == 1 else candle["low"]
            adv_px = candle["low"] if direction == 1 else candle["high"]
            full_favorable.append((max(0.0, direction * (fav_px / entry - 1) * 10000), candle))
            full_adverse.append((max(0.0, -direction * (adv_px / entry - 1) * 10000), candle))
        mfe_full, mfe_full_candle = max(full_favorable, key=lambda x: x[0])
        mae_full, mae_full_candle = max(full_adverse, key=lambda x: x[0])
    else:
        mfe_full = mae_full = None
        mfe_full_candle = mae_full_candle = None
    boundary = {
        "entry_bar_partial": open_ms % MINUTE_MS != 0,
        "exit_bar_partial": close_ms % MINUTE_MS != 0,
        "entry_bar_overlaps": bool(window and window[0]["start_ms"] == opened_floor),
        "exit_bar_overlaps": bool(window and window[-1]["start_ms"] == closed_floor and close_ms % MINUTE_MS != 0),
    }
    early = [c for c in window if first_full_start <= c["start_ms"] < open_ms + 5 * MINUTE_MS and c["start_ms"] + MINUTE_MS <= open_ms + 5 * MINUTE_MS]
    if early:
        if side == "long":
            early_mfe = max(0, (max(c["high"] for c in early) / entry - 1) * 10000)
            early_mae = max(0, (1 - min(c["low"] for c in early) / entry) * 10000)
            first_close_bps = (early[0]["close"] / entry - 1) * 10000
        else:
            early_mfe = max(0, (1 - min(c["low"] for c in early) / entry) * 10000)
            early_mae = max(0, (max(c["high"] for c in early) / entry - 1) * 10000)
            first_close_bps = (entry / early[0]["close"] - 1) * 10000
    else:
        early_mfe = early_mae = first_close_bps = None
    tp_price, sl_price = number(row.get("take_profit")), number(row.get("stop_loss"))
    mfe_to_tp = abs(tp_price / entry - 1) * 10000 if tp_price else number(row.get("take_profit_bps"))
    mae_to_sl = abs(sl_price / entry - 1) * 10000 if sl_price else number(row.get("stop_loss_bps"))
    actual_trigger = None
    both_touched = False
    if tp_price and sl_price:
        # Do not use the partial entry minute to infer event order. It may
        # contain trades that occurred before the virtual entry tick.
        trigger_window = fully_contained
        for candle in trigger_window:
            tp_touch = (candle["high"] >= tp_price) if side == "long" else (candle["low"] <= tp_price)
            sl_touch = (candle["low"] <= sl_price) if side == "long" else (candle["high"] >= sl_price)
            if tp_touch and sl_touch:
                both_touched = True
                actual_trigger = "BOTH_SAME_MINUTE"
                break
            if tp_touch:
                actual_trigger = "TAKE_PROFIT"
                break
            if sl_touch:
                actual_trigger = "STOP_LOSS"
                break
    return {
        "id": row["id"], "signal_id": row.get("signal_id"), "strategy_id": row.get("strategy_id"),
        "path_available": True,
        "symbol": row["symbol"], "side": side, "wall_side": row.get("wall_side"),
        "status": row["status"], "close_reason": row.get("close_reason"),
        "created_at": row.get("created_at"), "opened_at": row.get("opened_at"), "closed_at": row.get("closed_at"),
        "duration_min": durations, "entry_price_point1": target_entry, "entry_fill_price_used": entry,
        "wall_price": number(row.get("wall_price")), "entry_wall_distance_bps": (abs(target_entry / number(row.get("wall_price")) - 1) * 10000 if target_entry and number(row.get("wall_price")) else None),
        "take_profit_price": tp_price, "stop_loss_price": sl_price, "actual_exit_price": exit_price,
        "take_profit_bps_from_fill": mfe_to_tp, "stop_loss_bps_from_fill": mae_to_sl,
        "mfe_bps": mfe_full, "mfe_at_candle_start": datetime.fromtimestamp(mfe_full_candle["start_ms"] / 1000, timezone.utc).isoformat() if mfe_full_candle else None,
        "mfe_minute_from_open": (mfe_full_candle["start_ms"] - opened_floor) / MINUTE_MS if mfe_full_candle else None,
        "mae_bps": mae_full, "mae_at_candle_start": datetime.fromtimestamp(mae_full_candle["start_ms"] / 1000, timezone.utc).isoformat() if mae_full_candle else None,
        "mae_minute_from_open": (mae_full_candle["start_ms"] - opened_floor) / MINUTE_MS if mae_full_candle else None,
        "mfe_bps_including_partial_bars": mfe, "mae_bps_including_partial_bars": mae,
        "mfe_fraction_of_tp": mfe_full / mfe_to_tp if mfe_full is not None and mfe_to_tp else None,
        "mae_fraction_of_sl": mae_full / mae_to_sl if mae_full is not None and mae_to_sl else None,
        "first_5m_mfe_bps": early_mfe, "first_5m_mae_bps": early_mae,
        "first_full_minute_close_directional_bps": first_close_bps,
        "same_minute_tp_sl_touch": both_touched, "first_ohlc_trigger": actual_trigger,
        "n_1m_bars_overlapping_lifecycle": len(window), "n_1m_bars_fully_contained": len(fully_contained), **boundary,
        "price_path_quality": "1m OHLC interval estimate; first/last partial bars flagged",
        "gross_pnl_usdt": number(row.get("gross_pnl_usdt")), "net_pnl_usdt": number(row.get("profit_usdt")),
        "entry_fee_usdt": number(row.get("entry_fee_usdt")), "exit_fee_usdt": number(row.get("exit_fee_usdt")),
    }


def post_close_path(row, candles, horizons=(15, 30, 60)):
    opened, closed = parse_dt(row.get("opened_at")), parse_dt(row.get("closed_at"))
    entry = number(row.get("entry_fill_price"), number(row.get("entry_price")))
    target = number(row.get("take_profit"))
    side = row.get("side", "").lower()
    if not closed or not entry or not candles:
        return {"id": row["id"]}
    close_ms = epoch_ms(closed)
    first_full = ((close_ms + MINUTE_MS - 1) // MINUTE_MS) * MINUTE_MS
    by_start = {c["start_ms"]: c for c in candles}
    result = {"id": row["id"], "symbol": row["symbol"], "side": side, "close_reason": row.get("close_reason")}
    direction = 1 if side == "long" else -1
    for horizon in horizons:
        until = close_ms + horizon * MINUTE_MS
        sample = [c for t, c in by_start.items() if first_full <= t and t + MINUTE_MS <= until]
        label = f"{horizon}m"
        last_full_start = until // MINUTE_MS * MINUTE_MS - MINUTE_MS
        expected = list(range(first_full, last_full_start + MINUTE_MS, MINUTE_MS)) if last_full_start >= first_full else []
        if not expected or [c["start_ms"] for c in sample] != expected:
            result[f"postclose_mfe_{label}_bps"] = None
            result[f"postclose_hit_original_tp_{label}"] = None
            continue
        extreme = max(c["high"] for c in sample) if side == "long" else min(c["low"] for c in sample)
        move = direction * (extreme / entry - 1) * 10000
        result[f"postclose_mfe_{label}_bps"] = max(0.0, move)
        result[f"postclose_hit_original_tp_{label}"] = bool(target and (extreme >= target if side == "long" else extreme <= target))
    return result


def simulate(row, candles, tp_mult, sl_mult, horizon_min):
    opened = parse_dt(row.get("opened_at"))
    if not opened or not candles:
        return None
    entry = number(row.get("entry_fill_price"), number(row.get("entry_price")))
    tp_bps, sl_bps = number(row.get("take_profit_bps")), number(row.get("stop_loss_bps"))
    notional = number(row.get("position_notional_usdt"))
    fee_rate = number(row.get("applied_fee_rate"), number(row.get("fee_rate"), 0.0))
    entry_fee = number(row.get("entry_fee_usdt"), 0.0)
    if not entry or not tp_bps or not sl_bps or not notional:
        return None
    side = row.get("side", "").lower()
    direction = 1 if side == "long" else -1
    tp_price = entry * (1 + direction * tp_bps * tp_mult / 10000)
    sl_price = entry * (1 - direction * sl_bps * sl_mult / 10000)
    opened_ms = epoch_ms(opened)
    first_full = ((opened_ms + MINUTE_MS - 1) // MINUTE_MS) * MINUTE_MS
    deadline = opened_ms + int(horizon_min * MINUTE_MS)
    starts = [c["start_ms"] for c in candles]
    left = bisect.bisect_left(starts, first_full)
    right = bisect.bisect_left(starts, deadline)
    path = [c for c in candles[left:right] if c["start_ms"] + MINUTE_MS <= deadline]
    if not path:
        return None
    exit_price, exit_reason, exit_ms = None, None, None
    ambiguous = 0
    for candle in path:
        if exit_ms is None and candle is not path[0] and candle["start_ms"] != previous_start + MINUTE_MS:
            return None
        tp_touch = candle["high"] >= tp_price if side == "long" else candle["low"] <= tp_price
        sl_touch = candle["low"] <= sl_price if side == "long" else candle["high"] >= sl_price
        if tp_touch and sl_touch:
            # Conservative intrabar ordering: stop is assumed to occur first.
            exit_price, exit_reason, ambiguous = sl_price, "STOP_LOSS_BOTH_TOUCHED", ambiguous + 1
            exit_ms = candle["start_ms"]
            break
        if sl_touch:
            exit_price, exit_reason, exit_ms = sl_price, "STOP_LOSS", candle["start_ms"]
            break
        if tp_touch:
            exit_price, exit_reason, exit_ms = tp_price, "TAKE_PROFIT", candle["start_ms"]
            break
        previous_start = candle["start_ms"]
    if exit_reason == "TIME_STOP" and len(path) and path[-1]["start_ms"] + MINUTE_MS < deadline:
        return None
    if exit_price is None:
        candle = path[-1]
        exit_price, exit_reason, exit_ms = candle["close"], "TIME_STOP", candle["start_ms"] + MINUTE_MS
    gross = notional * (exit_price / entry - 1) * direction
    exit_fee = notional * exit_price / entry * fee_rate
    net = gross - entry_fee - exit_fee
    return {
        "exit_price": exit_price, "exit_reason": exit_reason, "exit_ms": exit_ms,
        "gross_pnl_usdt": gross, "entry_fee_usdt": entry_fee,
        "exit_fee_usdt": exit_fee, "net_pnl_usdt": net,
        "ambiguous_bars_conservative_stop": ambiguous,
        "boundary_candles_excluded": True,
    }


def percentile(values, q):
    xs = sorted(v for v in values if v is not None and math.isfinite(v))
    if not xs:
        return None
    pos = (len(xs) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] if lo == hi else xs[lo] * (hi - pos) + xs[hi] * (pos - lo)


def summarize(trades, paths):
    path_by_id = {row["id"]: row for row in paths}
    result = {}
    groups = {"ALL": trades}
    groups.update({side.upper(): [r for r in trades if r.get("side") == side] for side in ("long", "short")})
    groups.update({sym: [r for r in trades if r["symbol"] == sym] for sym in sorted({r["symbol"] for r in trades})})
    for label, group in groups.items():
        p = [path_by_id.get(r["id"], {}) for r in group]
        path_rows = [x for x in p if x.get("path_available")]
        pnls = [number(r.get("profit_usdt"), 0.0) for r in group]
        gross = [number(r.get("gross_pnl_usdt"), 0.0) for r in group]
        fees = [number(r.get("entry_fee_usdt"), 0.0) + number(r.get("exit_fee_usdt"), 0.0) for r in group]
        wins = sum(x > 0 for x in pnls)
        gross_wins = sum(max(0.0, x) for x in gross)
        gross_losses = sum(min(0.0, x) for x in gross)
        net_wins = sum(max(0.0, x) for x in pnls)
        net_losses = sum(min(0.0, x) for x in pnls)
        mfe = [number(x.get("mfe_bps")) for x in p]
        mae = [number(x.get("mae_bps")) for x in p]
        durations = [number(x.get("duration_min")) for x in p]
        result[label] = {
            "n": len(group), "wins": wins, "losses": len(group) - wins,
            "win_rate": wins / len(group) if group else None,
            "net_pnl_usdt": sum(pnls), "gross_pnl_usdt": sum(gross), "fees_usdt": sum(fees),
            "gross_profit_factor": gross_wins / abs(gross_losses) if gross_losses else None,
            "net_profit_factor": net_wins / abs(net_losses) if net_losses else None,
            "mfe_bps_p25_p50_p75_p90": [percentile(mfe, q) for q in (.25, .5, .75, .9)],
            "mae_bps_p25_p50_p75_p90": [percentile(mae, q) for q in (.25, .5, .75, .9)],
            "duration_min_p25_p50_p75_p90": [percentile(durations, q) for q in (.25, .5, .75, .9)],
            "mfe_mae_covered_n": len(path_rows),
            "first_5m_favorable_gt_10bps_pct": (sum((number(x.get("first_5m_mfe_bps"), 0) >= 10) for x in path_rows) / len(path_rows)) if path_rows else None,
            "immediate_5m_adverse_dominates_pct": (sum(number(x.get("first_5m_mae_bps"), 0) > number(x.get("first_5m_mfe_bps"), 0) for x in path_rows) / len(path_rows)) if path_rows else None,
            "both_tp_sl_same_minute": sum(bool(x.get("same_minute_tp_sl_touch")) for x in p),
            "partial_entry_or_exit_minute": sum(bool(x.get("entry_bar_partial") or x.get("exit_bar_partial")) for x in p),
            "path_coverage_pct": sum(bool(x.get("path_available")) for x in p) / len(p) if p else None,
        }
    return result


def write_csv(path, rows):
    if not rows:
        return
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    trades, recon = load_trades()
    if not trades:
        raise SystemExit("No closed trades found in latest export")
    candle_file = OUT / "bybit_linear_1m_candles.csv.gz"
    if candle_file.exists():
        candles = read_candles(candle_file)
        fetch_stats = {symbol: {"requests": 0, "candles": len(rows), "source": "cached Bybit download"}
                       for symbol, rows in candles.items()}
    else:
        candles, fetch_stats = fetch_candles(trades)
        write_candles(candles)
    paths, post_paths = [], []
    for row in trades:
        series = candles.get(row["symbol"].upper(), [])
        paths.append(trade_path(row, series))
        post_paths.append(post_close_path(row, series))
    path_file = OUT / "trade_mfe_mae_1m.csv"
    write_csv(path_file, paths)
    write_csv(OUT / "post_close_price_path_1m.csv", post_paths)
    summary = summarize(trades, paths)

    # Time-ordered 70/30 split; not used to train a candidate on the holdout.
    opened_times = sorted(parse_dt(row["opened_at"]) for row in trades if parse_dt(row.get("opened_at")))
    cut = opened_times[int(len(opened_times) * .7)] if opened_times else None
    cut_text = cut.isoformat() if cut else None
    full_windows = []
    for tp_mult in (.50, .75, 1.0, 1.25):
        for sl_mult in (.75, 1.0, 1.25):
            for horizon in (30, 60, 120, 240, 360):
                outputs = []
                for row in trades:
                    sim = simulate(row, candles.get(row["symbol"].upper(), []), tp_mult, sl_mult, horizon)
                    if sim is not None:
                        outputs.append({**sim, "id": row["id"], "symbol": row["symbol"], "side": row["side"],
                                        "opened_at": row["opened_at"], "tp_multiplier": tp_mult,
                                        "sl_multiplier": sl_mult, "horizon_min": horizon})
                if not outputs:
                    continue
                for split_name, selected in (
                    ("all", outputs),
                    ("train", [x for x in outputs if cut and parse_dt(x["opened_at"]) < cut]),
                    ("holdout", [x for x in outputs if cut and parse_dt(x["opened_at"]) >= cut]),
                ):
                    if not selected:
                        continue
                    nets = [x["net_pnl_usdt"] for x in selected]
                    pos = sum(max(0, x) for x in nets)
                    neg = sum(min(0, x) for x in nets)
                    full_windows.append({
                        "sample": split_name, "tp_multiplier_of_pair_actual_bps": tp_mult,
                        "sl_multiplier_of_pair_actual_bps": sl_mult, "time_stop_min": horizon,
                        "n": len(selected), "wins": sum(x > 0 for x in nets),
                        "win_rate": sum(x > 0 for x in nets) / len(nets),
                        "net_pnl_usdt": sum(nets), "mean_net_usdt": statistics.mean(nets),
                        "median_net_usdt": statistics.median(nets),
                        "net_profit_factor": pos / abs(neg) if neg else None,
                        "both_boundary_hits_assumed_stop": sum(x["ambiguous_bars_conservative_stop"] for x in selected),
                        "time_stop_exits": sum(x["exit_reason"] == "TIME_STOP" for x in selected),
                    })
    write_csv(OUT / "tp_sl_time_stop_scenarios.csv", full_windows)

    post_by_id = {x["id"]: x for x in post_paths}
    loss_rows = [r for r in trades if number(r.get("profit_usdt"), 0) < 0]
    post_summary = {}
    for reason in ("STOP_LOSS", "TAKE_PROFIT"):
        group = [r for r in trades if r.get("close_reason") == reason]
        post_summary[reason] = {"n": len(group)}
        for horizon in (15, 30, 60):
            key = f"postclose_hit_original_tp_{horizon}m"
            observed = [post_by_id[r["id"]].get(key) for r in group if post_by_id.get(r["id"], {}).get(key) is not None]
            post_summary[reason][f"reach_original_tp_within_{horizon}m"] = sum(observed) if observed else 0
            post_summary[reason][f"n_with_{horizon}m_coverage"] = len(observed)
    post_summary["STOP_LOSS"]["postclose_mfe_15m_bps_p25_p50_p75"] = [
        percentile([number(post_by_id[r["id"]].get("postclose_mfe_15m_bps")) for r in loss_rows], q)
        for q in (.25, .5, .75)
    ]
    quality = {
        "source": "Bybit V5 linear GET /v5/market/kline interval=1; price OHLCV",
        "documentation": "https://bybit-exchange.github.io/docs/v5/market/kline",
        "downloaded_at_utc": datetime.now(timezone.utc).isoformat(),
        "market_data_interval": "1m",
        "trade_closed_count": len(trades),
        "trade_path_available_count": sum(bool(x.get("path_available")) for x in paths),
        "trade_path_unavailable_count": sum(not bool(x.get("path_available")) for x in paths),
        "same_minute_tp_sl_count": sum(bool(x.get("same_minute_tp_sl_touch")) for x in paths),
        "entry_or_exit_partial_minute_count": sum(bool(x.get("entry_bar_partial") or x.get("exit_bar_partial")) for x in paths),
        "holdout_cutoff_opened_at_utc": cut_text,
        "api_fetch": fetch_stats,
        "file_outputs": {"candles": str(candle_file), "mfe_mae": str(path_file)},
        "limitations": [
            "The cached Bybit archive ends before 42 of the 370 closed trades; those lifecycles are excluded from MFE/MAE and alternate-exit results. A fresh Bybit API download failed because DNS resolution is unavailable in this environment.",
            "1m OHLC cannot identify intrabar sequence; a candle touching both TP and SL is counted conservatively as SL in alternate-exit simulations.",
            "Partial entry/exit minute bars can contain prices from outside the exact position interval and are flagged in row-level results.",
            "In alternate exits, the partial entry minute is excluded; time stops use the last fully completed candle close before the horizon.",
            "Bybit last-trade-price candles approximate the bot's lastPrice virtual fills; they are not a tick-exact replay of the bot feed.",
        ],
    }
    report = {
        "trade_export_reconciliation": recon,
        "closed_trade_summary": summary,
        "post_close_favorable_recovery": post_summary,
        "simulation_method": {
            "tp_multipliers": [0.5, 0.75, 1.0, 1.25],
            "sl_multipliers": [0.75, 1.0, 1.25],
            "time_stops_min": [30, 60, 120, 240, 360],
            "fees": "actual trade entry fee plus modeled exit notional * recorded applied_fee_rate",
            "intrabar_rule": "If both boundaries are touched in one fully-contained 1m candle, assume SL occurred first.",
            "split": "Chronological 70/30 holdout by opened_at; cutoff shown in data_quality.json.",
        },
        "data_quality": quality,
    }
    (OUT / "analysis_summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "data_quality.json").write_text(json.dumps(quality, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"closed": len(trades), "summary_all": summary.get("ALL"),
                      "post_close": post_summary, "cutoff": cut_text,
                      "outputs": [str(path_file), str(candle_file), str(OUT / 'tp_sl_time_stop_scenarios.csv')]}, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
