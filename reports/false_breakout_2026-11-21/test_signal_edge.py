"""Matched random-entry and higher-timeframe trend controls for False Breakout.

Uses only the bundled 1m Bybit candle cache; no network, database or bot code
mutation. Random control candidates are matched on pair, side, UTC day, 2-hour
time bucket and a 4h regime known from completed 1h candles at entry.
"""
from __future__ import annotations

import csv
import gzip
import json
import math
import random
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TRADES_FILE = ROOT / "trade_mfe_mae_1m.csv"
CANDLES_FILE = ROOT / "bybit_linear_1m_candles.csv.gz"
OUT = ROOT
SEED = 20261122
N_REPS = 1000
N_BOOT = 3000
HORIZONS = (5, 15, 30, 60)
THRESHOLDS = (20, 30, 40, 50)
NOTIONAL = 1000.0
FEES_BPS = {"maker_maker_7_2bps": 7.2, "taker_taker_20bps": 20.0}
REGIME_BPS = 50.0  # four-hour direction stronger than ±0.50% is strong trend


def parse_dt(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def read_inputs():
    with TRADES_FILE.open(encoding="utf-8-sig", newline="") as f:
        trades = list(csv.DictReader(f))
    candles = defaultdict(list)
    with gzip.open(CANDLES_FILE, "rt", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            candles[row["symbol"]].append({
                "t": int(row["start_ms"]), "o": float(row["open"]),
                "h": float(row["high"]), "l": float(row["low"]), "c": float(row["close"]),
            })
    for rows in candles.values():
        rows.sort(key=lambda x: x["t"])
    return trades, candles


def regime_maps(candles):
    """Trend regime at minute t from the latest completed 1h close vs 4h ago."""
    result = {}
    for symbol, rows in candles.items():
        hourly = {}
        buckets = defaultdict(list)
        for c in rows:
            buckets[c["t"] // 3_600_000].append(c)
        for hour, values in buckets.items():
            values.sort(key=lambda x: x["t"])
            if len(values) != 60:
                continue
            hourly[(hour + 1) * 3_600_000] = values[-1]["c"]
        closes = sorted(hourly.items())
        times = [x[0] for x in closes]
        vals = [x[1] for x in closes]
        mapping = {}
        for i, (end_ms, close) in enumerate(closes):
            if i < 4:
                continue
            ret_bps = (close / vals[i - 4] - 1) * 10000
            if ret_bps <= -REGIME_BPS:
                regime, trend = "STRONG_DOWN", "short"
            elif ret_bps >= REGIME_BPS:
                regime, trend = "STRONG_UP", "long"
            elif ret_bps < -10:
                regime, trend = "WEAK_DOWN", "short"
            elif ret_bps > 10:
                regime, trend = "WEAK_UP", "long"
            else:
                regime, trend = "FLAT", None
            mapping[end_ms] = (regime, trend, ret_bps)
        result[symbol] = (times, mapping)
    return result


def regime_at(symbol, t, maps):
    times, values = maps[symbol]
    # latest hourly candle whose close timestamp is no later than entry
    lo, hi = 0, len(times)
    while lo < hi:
        mid = (lo + hi) // 2
        if times[mid] <= t:
            lo = mid + 1
        else:
            hi = mid
    return values.get(times[lo - 1]) if lo else None


def path_stats(rows, start_i, entry_ms, entry, side, tp_bps, sl_bps):
    """Use complete 1m bars after entry; 60m max horizon, TP/SL stop race."""
    first_bar = ((entry_ms + 60_000 - 1) // 60_000) * 60_000
    entry_index = start_i
    while entry_index < len(rows) and rows[entry_index]["t"] < first_bar:
        entry_index += 1
    out = {"sample_covered": False}
    if entry_index >= len(rows) or rows[entry_index]["t"] + 60 * 60_000 > rows[-1]["t"] + 60_000:
        return out
    out["sample_covered"] = True
    sign = 1 if side == "long" else -1
    tp_price = entry * (1 + sign * tp_bps / 10000)
    sl_price = entry * (1 - sign * sl_bps / 10000)
    price_at = {}
    path_by_h = {h: [] for h in HORIZONS}
    used_bar_times = []
    for c in rows[entry_index:]:
        elapsed = (c["t"] + 60_000 - entry_ms) / 60_000
        if elapsed > 60.000001:
            break
        used_bar_times.append(c["t"])
        directional_hi = ((c["h"] / entry - 1) if side == "long" else (entry / c["l"] - 1)) * 10000
        directional_lo = ((c["l"] / entry - 1) if side == "long" else (entry / c["h"] - 1)) * 10000
        for h in HORIZONS:
            if elapsed <= h + 1e-9:
                path_by_h[h].append((directional_hi, directional_lo))
        # nearest close at/after the requested fixed horizon
        close_ms = c["t"] + 60_000
        for h in HORIZONS:
            if close_ms <= entry_ms + h * 60_000:
                price_at[h] = c["c"]
        if "exit_bps" not in out:
            hit_tp = c["h"] >= tp_price if side == "long" else c["l"] <= tp_price
            hit_sl = c["l"] <= sl_price if side == "long" else c["h"] >= sl_price
            if hit_tp and hit_sl:
                out.update(exit_bps=-sl_bps, exit_reason="AMBIGUOUS_SL_FIRST", ambiguous=True)
            elif hit_sl:
                out.update(exit_bps=-sl_bps, exit_reason="SL", ambiguous=False)
            elif hit_tp:
                out.update(exit_bps=tp_bps, exit_reason="TP", ambiguous=False)
    if any(h not in price_at for h in HORIZONS):
        out["sample_covered"] = False
        return out
    expected_bars = max(0, ((entry_ms + 60 * 60_000 - 60_000) // 60_000) - (first_bar // 60_000) + 1)
    if (len(used_bar_times) != expected_bars
            or any(b - a != 60_000 for a, b in zip(used_bar_times, used_bar_times[1:]))):
        out["sample_covered"] = False
        return out
    for h in HORIZONS:
        vals = path_by_h[h]
        if not vals:
            out["sample_covered"] = False
            return out
        out[f"mfe_{h}"] = max(x[0] for x in vals)
        out[f"mae_{h}"] = -min(x[1] for x in vals)
        out[f"ret_{h}"] = sign * (price_at[h] / entry - 1) * 10000
        out[f"mfe_gt_mae_{h}"] = out[f"mfe_{h}"] > out[f"mae_{h}"]
    # First threshold race. Same-bar dual hits are conservative failure; no hit is distinct.
    for threshold in THRESHOLDS:
        first_pos = first_neg = None
        ambiguous = False
        for n, c in enumerate(rows[entry_index:], start=1):
            if c["t"] + 60_000 > entry_ms + 60 * 60_000:
                break
            hi = ((c["h"] / entry - 1) if side == "long" else (entry / c["l"] - 1)) * 10000
            lo = ((c["l"] / entry - 1) if side == "long" else (entry / c["h"] - 1)) * 10000
            pos = hi >= threshold
            neg = lo <= -threshold
            if pos and neg:
                if first_pos is None and first_neg is None:
                    ambiguous = True
                if first_pos is None:
                    first_pos = n
                if first_neg is None:
                    first_neg = n
                break
            if pos and first_pos is None:
                first_pos = n
            if neg and first_neg is None:
                first_neg = n
            if first_pos is not None and first_neg is not None:
                break
        out[f"race_{threshold}_success"] = first_pos is not None and not ambiguous and (first_neg is None or first_pos < first_neg)
        out[f"race_{threshold}_ambiguous"] = ambiguous
        out[f"race_{threshold}_no_hit"] = first_pos is None and first_neg is None
    if "exit_bps" not in out:
        # Neither boundary hit: time-based exit at the fixed 60m horizon close.
        exit_price = price_at[60]
        out.update(exit_bps=(exit_price / entry - 1) * 10000 * sign,
                   exit_reason="TIME_60M_NO_BOUNDARY", ambiguous=False)
    return out


def percentile(values, q):
    vals = sorted(values)
    if not vals:
        return None
    x = (len(vals) - 1) * q
    a = int(x); b = min(a + 1, len(vals) - 1)
    return vals[a] * (b - x) + vals[b] * (x - a)


def mean(values):
    return sum(values) / len(values) if values else None


def write_csv(path, rows):
    if not rows:
        return
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)


def main():
    trades, candles = read_inputs()
    maps = regime_maps(candles)
    by_symbol = candles
    # Pair real entries with exact 60m horizon and trade-specific bps risk/target.
    actual = []
    actual_exclusion_counts = Counter()
    for tr in trades:
        if tr["status"] != "closed" or tr["path_available"] != "True":
            continue
        symbol = tr["symbol"]
        t = int(parse_dt(tr["opened_at"]).timestamp() * 1000)
        rows = by_symbol[symbol]
        idx = max(0, next((i for i, c in enumerate(rows) if c["t"] >= (t // 60_000) * 60_000), len(rows)))
        regime = regime_at(symbol, t, maps)
        if not regime:
            actual_exclusion_counts["no_4h_regime_from_completed_1h_bars"] += 1
            continue
        side = tr["side"]
        stat = path_stats(rows, idx, t, float(tr["entry_fill_price_used"]), side,
                          float(tr["take_profit_bps_from_fill"]), float(tr["stop_loss_bps_from_fill"]))
        if not stat["sample_covered"]:
            actual_exclusion_counts["incomplete_60m_candle_path"] += 1
            continue
        stat.update({"trade_id": tr["id"], "symbol": symbol, "side": side,
                     "opened_at": tr["opened_at"], "day": parse_dt(tr["opened_at"]).date().isoformat(),
                     "hour_bucket": parse_dt(tr["opened_at"]).hour // 2,
                     "regime": regime[0], "regime_return_4h_bps": regime[2],
                     "entry": float(tr["entry_fill_price_used"]),
                     "tp_bps": float(tr["take_profit_bps_from_fill"]),
                     "sl_bps": float(tr["stop_loss_bps_from_fill"])})
        actual.append(stat)

    # Candidate control outcomes precomputed without looking at returns to select them.
    actual_by_symbol_day = defaultdict(list)
    for a in actual:
        actual_by_symbol_day[(a["symbol"], a["day"])].append(int(parse_dt(a["opened_at"]).timestamp() * 1000))
    candidates = defaultdict(list)
    candidate_lookup = {}
    for a in actual:
        key = (a["symbol"], a["side"], a["day"], a["hour_bucket"], a["regime"])
        if key in candidate_lookup:
            continue
        symbol, side, day, bucket, regime = key
        rows = by_symbol[symbol]
        # Same pair/day/time bucket/regime; exclude actual entry minutes ±5m.
        available = []
        for i, c in enumerate(rows):
            dt = datetime.fromtimestamp(c["t"] / 1000, tz=timezone.utc)
            if dt.date().isoformat() != day or dt.hour // 2 != bucket:
                continue
            entry_ms = c["t"] + 60_000
            r = regime_at(symbol, entry_ms, maps)
            if not r or r[0] != regime:
                continue
            if any(abs(entry_ms - sig_t) < 5 * 60_000 for sig_t in actual_by_symbol_day[(symbol, day)]):
                continue
            available.append((i, entry_ms, c["c"], c["t"]))
        candidate_lookup[key] = available
    # Reject trade strata without candidates; never silently relax match criteria.
    matched = []
    exclusions = Counter()
    all_candidate_stats = {}
    needed_keys = {(a["symbol"], a["side"], a["day"], a["hour_bucket"], a["regime"]) for a in actual}
    for key in needed_keys:
        rows = by_symbol[key[0]]
        all_candidate_stats[key] = candidate_lookup[key]
    for a in actual:
        key = (a["symbol"], a["side"], a["day"], a["hour_bucket"], a["regime"])
        if not all_candidate_stats[key]:
            exclusions[(a["symbol"], a["side"], a["regime"])] += 1
            continue
        rows = by_symbol[a["symbol"]]
        valid_controls = []
        for i, entry_ms, price, _ in all_candidate_stats[key]:
            m = path_stats(rows, i, entry_ms, price, a["side"], a["tp_bps"], a["sl_bps"])
            if m.get("sample_covered"):
                valid_controls.append(m)
        all_candidate_stats[a["trade_id"]] = valid_controls
        if not valid_controls:
            exclusions[(a["symbol"], a["side"], a["regime"])] += 1
            continue
        matched.append(a)
    if not matched:
        raise RuntimeError("No matched observations; inspect candle coverage and strata.")

    # Precompute C at the exact real signal time, direction determined by completed 4h trend.
    c_rows = []
    for a in matched:
        regime = regime_at(a["symbol"], int(parse_dt(a["opened_at"]).timestamp() * 1000), maps)
        trend_side = regime[1]
        if trend_side is None:
            continue
        rows = by_symbol[a["symbol"]]
        t = int(parse_dt(a["opened_at"]).timestamp() * 1000)
        idx = max(0, next((i for i, c in enumerate(rows) if c["t"] >= (t // 60_000) * 60_000), len(rows)))
        s = path_stats(rows, idx, t, a["entry"], trend_side, a["tp_bps"], a["sl_bps"])
        if s.get("sample_covered"):
            c_rows.append({**s, "trade_id": a["trade_id"], "symbol": a["symbol"],
                           "side": trend_side, "source_signal_side": a["side"],
                           "day": a["day"], "regime": regime[0]})

    # Randomized matched datasets; one candidate per actual trade per replication.
    rng = random.Random(SEED)
    rep_rows = []
    strat_rep_rows = []
    sampled_controls = []
    rep_metrics = ["net_maker_usdt", "net_taker_usdt", "ret_15", "race_30_success"]
    for rep in range(N_REPS):
        sample = []
        for a in matched:
            available = all_candidate_stats[a["trade_id"]]
            sample.append(rng.choice(available))
        for metric in rep_metrics:
            vals = []
            for item in sample:
                if metric.startswith("net_"):
                    fee = FEES_BPS["maker_maker_7_2bps"] if metric == "net_maker_usdt" else FEES_BPS["taker_taker_20bps"]
                    vals.append((item["exit_bps"] - fee) / 10000 * NOTIONAL)
                else:
                    vals.append(float(item[metric]))
            rep_rows.append({"replication": rep, "metric": metric, "n": len(vals), "mean": mean(vals),
                             "median": percentile(vals, .5), "p05": percentile(vals, .05), "p95": percentile(vals, .95)})
        strata = {"ALL": list(range(len(matched)))}
        for label, field in (("SIDE", "side"), ("PAIR", "symbol"), ("REGIME", "regime")):
            values = sorted({a[field] for a in matched})
            for value in values:
                strata[f"{label}_{value}"] = [i for i, a in enumerate(matched) if a[field] == value]
        for label, indices in strata.items():
            if not indices:
                continue
            for metric in ("ret_15", "race_30_success", "net_maker_usdt"):
                vals = []
                for i in indices:
                    item = sample[i]
                    if metric == "net_maker_usdt":
                        vals.append((item["exit_bps"] - FEES_BPS["maker_maker_7_2bps"]) / 10000 * NOTIONAL)
                    else:
                        vals.append(float(item[metric]))
                strat_rep_rows.append({"replication": rep, "stratum": label, "metric": metric,
                                       "n": len(vals), "mean": mean(vals)})
        if rep < 100:
            for a, b in zip(matched, sample):
                sampled_controls.append({"replication": rep, "trade_id": a["trade_id"], "symbol": a["symbol"],
                                         "side": a["side"], "day": a["day"], "regime": a["regime"],
                                         **{k: b.get(k) for k in b if k.startswith(("mfe_", "mae_", "ret_", "race_"))},
                                         "exit_bps": b["exit_bps"], "exit_reason": b["exit_reason"]})

    # Use each replication as uncertainty in B, paired differences bootstrapped in circular 2-day blocks.
    dates = sorted({a["day"] for a in matched})
    day_indices = {d: [i for i, a in enumerate(matched) if a["day"] == d] for d in dates}
    metrics = ["ret_15", "race_30_success", "net_maker_usdt", "net_taker_usdt"]
    comparisons = []
    primary_rows = []
    rng_boot = random.Random(SEED + 1)
    rep_rng = random.Random(SEED + 2)
    point_b_values = {m: [] for m in metrics}
    for m in metrics:
        bmeans = []
        for rep in range(N_REPS):
            # Recreate the same deterministic control draw sequence in the order above by retaining summaries.
            rr = rep_rows[rep * len(rep_metrics) + rep_metrics.index(m)]
            bmeans.append(float(rr["mean"]))
        point_b_values[m] = bmeans
    # point estimates for A and C
    a_map = {"ret_15": [x["ret_15"] for x in matched],
             "race_30_success": [float(x["race_30_success"]) for x in matched],
             "net_maker_usdt": [(x["exit_bps"] - FEES_BPS["maker_maker_7_2bps"]) / 10000 * NOTIONAL for x in matched],
             "net_taker_usdt": [(x["exit_bps"] - FEES_BPS["taker_taker_20bps"]) / 10000 * NOTIONAL for x in matched]}
    c_map = {"ret_15": [x["ret_15"] for x in c_rows],
             "race_30_success": [float(x["race_30_success"]) for x in c_rows],
             "net_maker_usdt": [(x["exit_bps"] - FEES_BPS["maker_maker_7_2bps"]) / 10000 * NOTIONAL for x in c_rows],
             "net_taker_usdt": [(x["exit_bps"] - FEES_BPS["taker_taker_20bps"]) / 10000 * NOTIONAL for x in c_rows]}
    # Keep first control realization per trade only for paired bootstrap differences; randomization interval covers B.
    control_by_trade = defaultdict(list)
    # Rerun the seeded control sampling exactly, storing paired results for all repetitions.
    rrng = random.Random(SEED)
    for rep in range(N_REPS):
        for a in matched:
            control_by_trade[a["trade_id"]].append(rrng.choice(all_candidate_stats[a["trade_id"]]))
    for m in metrics:
        c_vals = c_map[m]
        c_name = "C_TREND"
        a_vals = a_map[m]
        for gname, rhs, n in (("B_RANDOM", None, len(matched)), (c_name, c_vals, len(c_vals))):
            if gname == "B_RANDOM":
                point_diff = mean(a_vals) - mean(point_b_values[m])
                pvalue = (sum(1 for x in point_b_values[m] if x >= mean(a_vals)) + 1) / (N_REPS + 1)
                reps_boot = []
                for _ in range(N_BOOT):
                    # Circular moving-block bootstrap over days, retaining pair/time dependence.
                    selected_days = []
                    while len(selected_days) < len(dates):
                        start = rng_boot.randrange(len(dates))
                        selected_days.extend([dates[start], dates[(start + 1) % len(dates)]])
                    selected_days = selected_days[:len(dates)]
                    indices = [i for d in selected_days for i in day_indices[d]]
                    # Random replicate controls sampled within their matched strata.
                    rep = rep_rng.randrange(N_REPS)
                    diffs = []
                    for i in indices:
                        a = matched[i]
                        b = control_by_trade[a["trade_id"]][rep]
                        av = a["exit_bps"] if m.startswith("net_") else a[m]
                        bv = b["exit_bps"] if m.startswith("net_") else b[m]
                        if m.startswith("net_"):
                            fee = FEES_BPS["maker_maker_7_2bps"] if m == "net_maker_usdt" else FEES_BPS["taker_taker_20bps"]
                            av = (av - fee) / 10000 * NOTIONAL
                            bv = (bv - fee) / 10000 * NOTIONAL
                        diffs.append(av - bv)
                    reps_boot.append(mean(diffs))
                low, high = percentile(reps_boot, .025), percentile(reps_boot, .975)
                bmean = mean(point_b_values[m])
            else:
                if not rhs:
                    continue
                point_diff = mean(a_vals) - mean(rhs)
                # C paired subset by trade id; bootstrap within corresponding day cluster.
                c_by_id = {x["trade_id"]: x for x in c_rows}
                valid = [a for a in matched if a["trade_id"] in c_by_id]
                pair_diffs = []
                pair_days = []
                pair_a_values = []
                pair_c_values = []
                for a in valid:
                    b = c_by_id[a["trade_id"]]
                    av = a["exit_bps"] if m.startswith("net_") else a[m]
                    bv = b["exit_bps"] if m.startswith("net_") else b[m]
                    if m.startswith("net_"):
                        fee = FEES_BPS["maker_maker_7_2bps"] if m == "net_maker_usdt" else FEES_BPS["taker_taker_20bps"]
                        av = (av - fee) / 10000 * NOTIONAL
                        bv = (bv - fee) / 10000 * NOTIONAL
                    pair_diffs.append(av - bv)
                    pair_days.append(a["day"])
                    pair_a_values.append(av)
                    pair_c_values.append(bv)
                point_diff = mean(pair_diffs)
                by_day = defaultdict(list)
                for day, delta in zip(pair_days, pair_diffs):
                    by_day[day].append(delta)
                available_days = sorted(by_day)
                ci_samples = []
                for _ in range(N_BOOT):
                    day_sample = []
                    while len(day_sample) < len(available_days):
                        start = rng_boot.randrange(len(available_days))
                        day_sample.extend([available_days[start], available_days[(start + 1) % len(available_days)]])
                    sample_diffs = [d for day in day_sample[:len(available_days)] for d in by_day[day]]
                    ci_samples.append(mean(sample_diffs))
                low, high = percentile(ci_samples, .025), percentile(ci_samples, .975)
                a_mean_for_c = mean(pair_a_values)
                bmean = mean(pair_c_values)
                pvalue = None
                n = len(valid)
                a_output_mean = a_mean_for_c
            if gname == "B_RANDOM":
                a_output_mean = mean(a_vals)
            comparisons.append({"metric": m, "comparison": f"A_MINUS_{gname}", "n_A": len(matched), "n_comparison": n,
                                "A_mean": a_output_mean, "comparison_mean": bmean,
                                "difference": point_diff, "ci95_low": low, "ci95_high": high,
                                "randomization_upper_tail_fraction": pvalue})

    # Holm correction across the three preregistered A-vs-random primary metrics.
    primary = {"ret_15", "race_30_success", "net_maker_usdt"}
    p_rows = [x for x in comparisons if x["comparison"] == "A_MINUS_B_RANDOM" and x["metric"] in primary]
    ordered = sorted(p_rows, key=lambda x: x["randomization_upper_tail_fraction"])
    running = 0.0
    for rank, row in enumerate(ordered):
        adjusted = min(1.0, row["randomization_upper_tail_fraction"] * (len(ordered) - rank))
        running = max(running, adjusted)
        row["holm_adjusted_p_primary3"] = running
    for row in comparisons:
        row.setdefault("holm_adjusted_p_primary3", None)

    # Descriptive metrics by group, side, pair and 4h market regime.
    group_rows = []
    def summarize(name, rows, selector=None):
        if selector:
            rows = [x for x in rows if selector(x)]
        if not rows:
            return
        for metric in [*(f"mfe_{h}" for h in HORIZONS), *(f"mae_{h}" for h in HORIZONS),
                       *(f"ret_{h}" for h in HORIZONS), *(f"race_{t}_success" for t in THRESHOLDS),
                       *(f"race_{t}_no_hit" for t in THRESHOLDS), "exit_bps"]:
            vals = [float(x[metric]) for x in rows]
            group_rows.append({"group": name, "n": len(rows), "metric": metric, "mean": mean(vals),
                               "median": percentile(vals, .5), "p25": percentile(vals, .25),
                               "p75": percentile(vals, .75), "p90": percentile(vals, .9)})
    summarize("A_FALSE_BREAKOUT", matched)
    for side in ("long", "short"):
        summarize(f"A_{side.upper()}", matched, lambda x, s=side: x["side"] == s)
    for symbol in sorted({x["symbol"] for x in matched}):
        summarize(f"A_PAIR_{symbol}", matched, lambda x, s=symbol: x["symbol"] == s)
    for regime in sorted({x["regime"] for x in matched}):
        summarize(f"A_REGIME_{regime}", matched, lambda x, r=regime: x["regime"] == r)
    summarize("C_TREND", c_rows)

    # Actual and trend row files preserve outcomes; 100 first B replications are a reproducible audit sample.
    write_csv(OUT / "signal_edge_actual_trade_outcomes.csv", matched)
    write_csv(OUT / "signal_edge_trend_trade_outcomes.csv", c_rows)
    write_csv(OUT / "signal_edge_random_control_sample_100_reps.csv", sampled_controls)
    write_csv(OUT / "signal_edge_random_replication_metrics.csv", rep_rows)
    # Side/pair/regime comparison to the matching random control, descriptive when n is small.
    stratified_comparisons = []
    strata = {"ALL": matched}
    for label, field in (("SIDE", "side"), ("PAIR", "symbol"), ("REGIME", "regime")):
        for value in sorted({a[field] for a in matched}):
            strata[f"{label}_{value}"] = [a for a in matched if a[field] == value]
    for stratum, observations in strata.items():
        ids = {a["trade_id"] for a in observations}
        for metric in ("ret_15", "race_30_success", "net_maker_usdt"):
            if metric == "net_maker_usdt":
                av = [(a["exit_bps"] - FEES_BPS["maker_maker_7_2bps"]) / 10000 * NOTIONAL for a in observations]
            else:
                av = [float(a[metric]) for a in observations]
            bvals = [float(x["mean"]) for x in strat_rep_rows if x["stratum"] == stratum and x["metric"] == metric]
            stratified_comparisons.append({"stratum": stratum, "metric": metric, "n": len(observations),
                                           "A_mean": mean(av), "B_mean_over_1000_reps": mean(bvals),
                                           "A_minus_B": mean(av) - mean(bvals),
                                           "B_p05": percentile(bvals, .05), "B_p95": percentile(bvals, .95),
                                           "A_trade_ids": ";".join(a["trade_id"] for a in observations)})
    write_csv(OUT / "signal_edge_stratified_comparisons.csv", stratified_comparisons)
    write_csv(OUT / "signal_edge_group_metrics.csv", group_rows)
    write_csv(OUT / "signal_edge_comparisons.csv", comparisons)
    exclusions_rows = [{"symbol": k[0], "side": k[1], "regime": k[2], "excluded_trade_count": v,
                        "reason": "no control candidate under exact matching strata"} for k, v in exclusions.items()]
    write_csv(OUT / "signal_edge_unmatched_strata.csv", exclusions_rows)
    summary = {
        "seed": SEED, "random_replications": N_REPS, "bootstrap_replications": N_BOOT,
        "source_closed_trades": len(trades), "actual_usable_fixed_60m": len(actual),
        "matched_actual_n": len(matched), "trend_control_n": len(c_rows),
            "random_control_exact_strata": "same pair, same side, same UTC date, same 2-hour UTC bucket, same 4h regime; control minute is selected without future returns; actual-entry minutes +/-5m excluded",
        "trend_regime": "4h return from latest 1h close available at entry versus four completed 1h closes earlier; strong trend threshold +/-50 bps, weak trend +/-10 bps, else flat",
        "fixed_horizon_minutes": list(HORIZONS), "threshold_race_bps": list(THRESHOLDS),
        "economic_test": {"nominal_usdt": NOTIONAL, "fees_roundtrip_bps": FEES_BPS,
                          "tp_sl": "same trade-specific TP/SL distances for A and matched B; same distances paired to A timestamps for C; max 60m, close at horizon if neither boundary hit; same-bar dual hit assumes SL first"},
        "unmatched_actual_n": len(actual) - len(matched), "exclusions": exclusions_rows,
        "actual_exclusion_counts_before_matching": dict(actual_exclusion_counts),
        "limitations": [
            "Only 328 executed trades are represented; control rows are sampled against these timestamps, not the full opportunity process.",
            "1m bars cannot resolve intrabar ordering, entry slippage or actual maker fills; same-bar threshold races count as failure and TP/SL dual hits assume stop first.",
            "The candle cache spans a short interval and covers only listed pairs/dates; regime strata and small-pair estimates are noisy.",
            "Controls are matched in 2-hour UTC windows and 4h regime to reduce confounding, but cannot match every wall/scanner/volatility feature.",
            "C is a broad trend-following comparator evaluated at real signal timestamps; it answers a different question than B.",
            "Directional return metrics are price movements, not levered PnL; economic metrics use equal 1000 USDT notional and specified fee scenarios."
        ]
    }
    (OUT / "signal_edge_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({"actual": len(actual), "matched": len(matched), "trend": len(c_rows),
                      "random_reps": N_REPS, "comparisons": comparisons, "unmatched": summary["unmatched_actual_n"]}, indent=2))


if __name__ == "__main__":
    main()
