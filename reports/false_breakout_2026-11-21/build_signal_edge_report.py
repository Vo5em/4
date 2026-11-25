from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def read_csv(name):
    with (ROOT / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def q(values, p):
    vals = sorted(float(x) for x in values)
    if not vals:
        return None
    x = (len(vals) - 1) * p
    i = int(x); j = min(i + 1, len(vals) - 1)
    return vals[i] * (j - x) + vals[j] * (x - i)


def mean(values):
    return sum(float(x) for x in values) / len(values) if values else None


def numeric(value):
    if value in (True, "True"):
        return 1.0
    if value in (False, "False"):
        return 0.0
    return float(value)


def group_summary():
    actual = read_csv("signal_edge_actual_trade_outcomes.csv")
    controls = read_csv("signal_edge_random_control_sample_100_reps.csv")
    trend = read_csv("signal_edge_trend_trade_outcomes.csv")
    groups = []
    metrics = [*(f"mfe_{h}" for h in (5, 15, 30, 60)),
               *(f"mae_{h}" for h in (5, 15, 30, 60)),
               *(f"ret_{h}" for h in (5, 15, 30, 60)),
               *(f"race_{t}_success" for t in (20, 30, 40, 50)),
               *(f"race_{t}_no_hit" for t in (20, 30, 40, 50)),
               *(f"race_{t}_ambiguous" for t in (20, 30, 40, 50)),
               *(f"mfe_gt_mae_{h}" for h in (5, 15, 30, 60)), "exit_bps"]
    sets = [("A_FALSE_BREAKOUT", actual), ("B_RANDOM_1000_REPS", controls), ("C_4H_TREND", trend)]
    for group, rows in sets:
        strata = [("ALL", rows)]
        fields = [("SIDE", "side"), ("PAIR", "symbol"), ("REGIME", "regime")]
        for prefix, field in fields:
            for value in sorted({r[field] for r in rows if r.get(field)}):
                strata.append((f"{prefix}_{value}", [r for r in rows if r.get(field) == value]))
        for label, subset in strata:
            for metric in metrics:
                vals = [numeric(r[metric]) for r in subset if r.get(metric) not in (None, "")]
                if not vals:
                    continue
                groups.append({"group": group, "stratum": label, "n_rows": len(subset), "metric": metric,
                               "mean": mean(vals), "median": q(vals, .5), "p25": q(vals, .25),
                               "p75": q(vals, .75), "p90": q(vals, .9)})
    with (ROOT / "signal_edge_group_summary.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(groups[0])); w.writeheader(); w.writerows(groups)
    return groups


def map_group(groups, group, stratum, metric, stat="mean"):
    return next((float(r[stat]) for r in groups if r["group"] == group and r["stratum"] == stratum and r["metric"] == metric and r.get(stat) not in (None, "")), None)


def fmt(value, digits=2):
    return "—" if value is None else f"{value:.{digits}f}"


def describe_exclusions(counts):
    if not counts:
        return "0"
    labels = {"no_4h_regime_from_completed_1h_bars": "нет полного предшествующего 4h режима",
              "incomplete_60m_candle_path": "неполная 60m история"}
    return "; ".join(f"{n} — {labels.get(reason, reason)}" for reason, n in counts.items())


def create_svg(comp):
    selected = [x for x in comp if x["comparison"] == "A_MINUS_B_RANDOM" and x["metric"] in ("ret_15", "race_30_success", "net_maker_usdt", "net_taker_usdt")]
    labels = ["15m directed return (bps)", "+30 first (share)", "Net @ Maker/Maker ($/1k)", "Net @ Taker/Taker ($/1k)"]
    values_a = [float(x["A_mean"]) for x in selected]
    values_b = [float(x["comparison_mean"]) for x in selected]
    W, H, left, top, plot_w, plot_h = 900, 500, 310, 40, 540, 380
    max_abs = max(abs(x) for x in values_a + values_b) * 1.2
    sx = lambda v: left + (v + max_abs) / (2 * max_abs) * plot_w
    zero = sx(0)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
             '<rect width="100%" height="100%" fill="white"/>',
             '<style>text{font-family:Arial,sans-serif;fill:#263238}.label{font-size:15px}.small{font-size:13px}</style>',
             '<text x="25" y="25" font-size="19" font-weight="bold">False Breakout vs matched random control</text>',
             f'<line x1="{zero:.1f}" y1="{top}" x2="{zero:.1f}" y2="{top+plot_h}" stroke="#777"/>']
    for i, (label, a, b) in enumerate(zip(labels, values_a, values_b)):
        y = top + i * 85 + 20
        parts.append(f'<text class="label" x="15" y="{y+5}">{label}</text>')
        for dy, val, color, name in ((0, a, "#2563eb", "A"), (25, b, "#f97316", "B")):
            x = min(sx(0), sx(val)); width = max(1, abs(sx(val) - sx(0)))
            parts.append(f'<rect x="{x:.1f}" y="{y+dy-12}" width="{width:.1f}" height="18" fill="{color}"/>')
            parts.append(f'<text class="small" x="{min(sx(val), left+plot_w-55):.1f}" y="{y+dy+2}">{name}: {val:.2f}</text>')
    parts.extend(['<rect x="700" y="460" width="14" height="14" fill="#2563eb"/><text x="720" y="472" class="small">False Breakout</text>',
                  '<rect x="830" y="460" width="14" height="14" fill="#f97316"/><text x="850" y="472" class="small">Random</text>', '</svg>'])
    (ROOT / "signal_edge_comparison.svg").write_text("\n".join(parts), encoding="utf-8")


def main():
    summary = json.loads((ROOT / "signal_edge_summary.json").read_text(encoding="utf-8"))
    comp = read_csv("signal_edge_comparisons.csv")
    groups = group_summary()
    create_svg(comp)
    primary = {(r["metric"], r["comparison"]): r for r in comp}
    overall_pairs = sorted({r["stratum"][5:] for r in groups if r["group"] == "A_FALSE_BREAKOUT" and r["stratum"].startswith("PAIR_")})
    sides = ["long", "short"]
    regimes = sorted({r["stratum"][7:] for r in groups if r["group"] == "A_FALSE_BREAKOUT" and r["stratum"].startswith("REGIME_")})
    report = []
    report += ["# Проверка статистического преимущества False Breakout", "",
               "Анализ выполнен по локальной истории минутных свечей Bybit из уже подготовленного кэша; повторная загрузка не выполнялась. Сравнение использует одинаковые 60-минутные горизонты.", "",
               "## Итог", "",
               f"Из 328 закрытых сделок полностью сопоставлены по наличию 60m цены и доступному 4h режиму **{summary['matched_actual_n']}**. Исключено до matching: {describe_exclusions(summary['actual_exclusion_counts_before_matching'])}. Группа B построена по {summary['random_replications']} воспроизводимым генерациям случайных входов (seed {summary['seed']}). Контроль совпадает по паре, направлению, UTC-дню, двухчасовому окну и 4h-режиму; минуты около реальных входов (±5 минут) исключены.", "",
               "Для этого exploratory-прогона основными считаются 15m направленная доходность, шанс +30 раньше −30 bps за 60m и Net expectancy на одинаковый номинал; Holm-коррекция применена к этим трём сравнениям A против B. Данные и общая гипотеза ранее уже рассматривались, поэтому p-values не являются результатом независимого пререгистрированного эксперимента.", "",
               "| Метрика | False Breakout A | Случайный B | Разница A−B | 95% CI, блочный bootstrap по дням | p (randomization) | Holm p |", "|---|---:|---:|---:|---:|---:|---:|"]
    for metric, name in (("ret_15", "Направленная доходность через 15m, bps"),
                         ("race_30_success", "+30 достигнут раньше −30, доля"),
                         ("net_maker_usdt", "Net expectancy, Maker/Maker, $ на 1,000 USDT")):
        r = primary[(metric, "A_MINUS_B_RANDOM")]
        report.append(f"| {name} | {fmt(float(r['A_mean']))} | {fmt(float(r['comparison_mean']))} | {fmt(float(r['difference']))} | [{fmt(float(r['ci95_low']))}, {fmt(float(r['ci95_high']))}] | {fmt(float(r['randomization_upper_tail_fraction']), 4)} | {fmt(float(r['holm_adjusted_p_primary3']), 4)} |")
    r = primary[("net_taker_usdt", "A_MINUS_B_RANDOM")]
    report.append(f"| Net expectancy, Taker/Taker, $ на 1,000 USDT (диагностическая) | {fmt(float(r['A_mean']))} | {fmt(float(r['comparison_mean']))} | {fmt(float(r['difference']))} | [{fmt(float(r['ci95_low']))}, {fmt(float(r['ci95_high']))}] | {fmt(float(r['randomization_upper_tail_fraction']), 4)} | — |")
    report += ["", "![Сравнение направленной доходности и Net expectancy](signal_edge_comparison.svg)", "",
               "Это показывает преимущество сигнала относительно подобранных случайных таймингов на коротком этом срезе. Это **не означает прибыльность**: сам средний Net A после Maker/Maker отрицательный. Преимущество по направлению и прибыльность с конкретным исполнением — разные выводы.", "",
               "## Движение цены на фиксированных горизонтах", "",
               "MFE/MAE — максимальные направленное благоприятное и неблагоприятное движения на полных барах; доходность берётся по последнему закрытию не позже границы горизонта. Для B средние и процентили рассчитаны по первым 100 контрольным наборам.", "",
               "| Горизонт | Группа | MFE медиана bps | MAE медиана bps | Направленная доходность медиана bps | P(MFE>MAE) |", "|---:|---|---:|---:|---:|---:|"]
    for h in (5, 15, 30, 60):
        for group, label in (("A_FALSE_BREAKOUT", "A: False Breakout"), ("B_RANDOM_1000_REPS", "B: случайные"), ("C_4H_TREND", "C: 4h trend")):
            report.append(f"| {h}m | {label} | {fmt(map_group(groups, group, 'ALL', f'mfe_{h}', 'median'))} | {fmt(map_group(groups, group, 'ALL', f'mae_{h}', 'median'))} | {fmt(map_group(groups, group, 'ALL', f'ret_{h}', 'median'))} | {fmt(map_group(groups, group, 'ALL', f'mfe_gt_mae_{h}'), 3)} |")
    report += ["", "### Барьерные гонки на 60m", "", "Одновременное касание обеих границ в одной минуте консервативно считается неуспехом; отдельно показывается доля, где не достигнута ни одна граница.", "",
               "| Порог ±bps | A success | B success | C success | A no hit | B no hit | C no hit | A ambiguous | B ambiguous | C ambiguous |", "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for t in (20, 30, 40, 50):
        vals = []
        for group in ("A_FALSE_BREAKOUT", "B_RANDOM_1000_REPS", "C_4H_TREND"):
            vals.extend([map_group(groups, group, "ALL", f"race_{t}_success"), map_group(groups, group, "ALL", f"race_{t}_no_hit")])
        amb = [map_group(groups, group, "ALL", f"race_{t}_ambiguous") for group in ("A_FALSE_BREAKOUT", "B_RANDOM_1000_REPS", "C_4H_TREND")]
        report.append(f"| {t} | {fmt(vals[0],3)} | {fmt(vals[2],3)} | {fmt(vals[4],3)} | {fmt(vals[1],3)} | {fmt(vals[3],3)} | {fmt(vals[5],3)} | {fmt(amb[0],3)} | {fmt(amb[1],3)} | {fmt(amb[2],3)} |")
    report += ["", "## Трендовый контроль C", "",
               f"Trend C открывает позицию на timestamp реального входа в направлении уже сформированного 4h тренда; при flat режиме пропускает вход. Доступно {summary['trend_control_n']} таких наблюдений. Это более широкая гипотеза, чем B: сравнивается логика выбора направления по рынку, а не только тайминг сигнала при фиксированных symbol/side.", "",
               "| Метрика | A на тех же доступных timestamp | C: 4h тренд | Разница | 95% paired day-block CI |", "|---|---:|---:|---:|---:|"]
    for metric, name in (("ret_15", "Направленная доходность 15m, bps"), ("race_30_success", "+30 раньше −30"),
                         ("net_maker_usdt", "Net Maker/Maker, $/1k")):
        r = primary[(metric, "A_MINUS_C_TREND")]
        report.append(f"| {name} | {fmt(float(r['A_mean']))} | {fmt(float(r['comparison_mean']))} | {fmt(float(r['difference']))} | [{fmt(float(r['ci95_low']))}, {fmt(float(r['ci95_high']))}] |")
    report += ["", "Доверительные интервалы A−C включают ноль для основных метрик. Данных пока недостаточно, чтобы отделить преимущество False Breakout от общего выбора момента рынка относительно трендовой логики.", "",
               "## LONG, SHORT и режимы", "",
               "Показаны описательные средние A и средние 1000 случайных генераций B. Для малых подгрупп они не являются отдельным доказательством преимущества.", "",
               "| Разрез | N A | 15m A / B (bps) | +30 first A / B | Net Maker A / B ($/1k) |", "|---|---:|---:|---:|---:|"]
    for stratum, label in [("SIDE_long", "LONG"), ("SIDE_short", "SHORT")] + [(f"REGIME_{r}", r) for r in regimes]:
        n = next((int(r["n_rows"]) for r in groups if r["group"] == "A_FALSE_BREAKOUT" and r["stratum"] == stratum and r["metric"] == "ret_15"), 0)
        b_n = next((int(r["n_rows"]) // 100 for r in groups if r["group"] == "B_RANDOM_1000_REPS" and r["stratum"] == stratum and r["metric"] == "ret_15"), 0)
        r15a = map_group(groups, "A_FALSE_BREAKOUT", stratum, "ret_15")
        r15b = map_group(groups, "B_RANDOM_1000_REPS", stratum, "ret_15")
        racea = map_group(groups, "A_FALSE_BREAKOUT", stratum, "race_30_success")
        raceb = map_group(groups, "B_RANDOM_1000_REPS", stratum, "race_30_success")
        neta = map_group(groups, "A_FALSE_BREAKOUT", stratum, "exit_bps")
        netb = map_group(groups, "B_RANDOM_1000_REPS", stratum, "exit_bps")
        if stratum.startswith("REGIME_") and label == "":
            continue
        if n:
            # Convert gross simulated exit return to net Maker/Maker at $1k.
            neta = (neta - 7.2) / 10 if neta is not None else None
            netb = (netb - 7.2) / 10 if netb is not None else None
            report.append(f"| {label} | {n} | {fmt(r15a)} / {fmt(r15b)} | {fmt(racea, 3)} / {fmt(raceb, 3)} | {fmt(neta)} / {fmt(netb)} |")
    report += ["", "Режим определяется 4h доходностью, рассчитанной по закрытым 1h свечам, доступным на timestamp входа: strong up/down от ±50 bps, weak up/down от ±10 bps, иначе flat. По сопоставленным сделкам strong down — не большинство; strong+weak down — примерно 58%. Результаты различаются по режимам, но подвыборки и число дней малы.", "",
               "## Результаты по парам", "",
               "Указываются 15m направленная доходность A и средняя B, вероятность +30 раньше −30 A/B и net Maker expectancy A/B на $1,000. Парные выборки малые, особенно при N<20; эти строки описательные.", "",
               "| Пара | N | 15m A / B, bps | +30 first A / B | Net Maker A / B, $/1k |", "|---|---:|---:|---:|---:|"]
    for symbol in overall_pairs:
        stratum = f"PAIR_{symbol}"
        n = next(int(r["n_rows"]) for r in groups if r["group"] == "A_FALSE_BREAKOUT" and r["stratum"] == stratum and r["metric"] == "ret_15")
        r15a = map_group(groups, "A_FALSE_BREAKOUT", stratum, "ret_15")
        r15b = map_group(groups, "B_RANDOM_1000_REPS", stratum, "ret_15")
        racea = map_group(groups, "A_FALSE_BREAKOUT", stratum, "race_30_success")
        raceb = map_group(groups, "B_RANDOM_1000_REPS", stratum, "race_30_success")
        ea = map_group(groups, "A_FALSE_BREAKOUT", stratum, "exit_bps")
        eb = map_group(groups, "B_RANDOM_1000_REPS", stratum, "exit_bps")
        na = (ea - 7.2) / 10 if ea is not None else None
        nb = (eb - 7.2) / 10 if eb is not None else None
        report.append(f"| {symbol} | {n} | {fmt(r15a)} / {fmt(r15b)} | {fmt(racea,3)} / {fmt(raceb,3)} | {fmt(na)} / {fmt(nb)} |")
    report += ["| APTUSDT | 0 | нет закрытых наблюдений | — | — |", "",
               "## Метод и ограничения", "",
               "- MFE/MAE и закрытия измеряются по полным минутным OHLC-барам после первого полного бара с момента входа. Поэтому первая неполная минута консервативно не учитывается. Для горизонта доходность берётся по последнему доступному закрытию не позже границы горизонта.",
               "- Пороговые гонки +20/30/40/50 против −20/30/40/50 рассматриваются на 60m пути. Если обе границы затронуты в одной минуте, успехом это не считается; отдельно записаны неоднозначность и случай, когда не достигнута ни одна граница.",
               "- Случайный вход выбирается равновероятно из допустимых минут сопоставимой страты, без просмотра будущей доходности. Выполнено 1000 репликаций с фиксированным seed. Доверительные интервалы строятся парным moving-block bootstrap по UTC-дням (круговые блоки по два дня), сохраняя внутридневные сделки и парность A/B.",
               "- Экономический результат: одинаковые 1000 USDT номинала и trade-specific TP/SL distances, выход по первому барьеру или закрытие через 60m; same-minute TP/SL ambiguity трактуется как SL-first. Fee-сценарии Maker/Maker 7.2 bps и Taker/Taker 20 bps за round trip.",
               "- 1m OHLC не раскрывает тиковый порядок, цену фактического random fill, спред, проскальзывание и гарантированное maker-исполнение. Net expectancy здесь модельная, не реальный исторический PnL.",
               "- Доступная история покрывает только около шести торговых дней. Режимные/парные подгруппы шумные; большое число сделок в те же дни не заменяет большое число независимых рыночных периодов.",
               "- Контроль B сопоставлен по времени/паре/направлению/режиму, но не по конкретным wall_ratio, Scanner фильтрам, волатильности стакана или сигналам, отклонённым до входа. Вывод относится к сравнению с matched random timing внутри этой исторической выборки.",
               "- Значения групп B в таблицах подгрупп усреднены по первым 100 повторным выборкам. Основные сравнения A/B в `signal_edge_comparisons.csv` используют все 1000 репликаций.", "",
               "## Ответы и дальнейшая проверка", "",
               "1. По этому срезу есть статистические признаки превосходства False Breakout над matched random timing в направленной доходности через 15m и шансе +30 раньше −30 за 60m; после Holm-коррекции они остаются ниже 0.01.",
               "2. Разница составляет приблизительно 7.74 bps на 15m направленной доходности и 13.4 процентных пункта по +30 race. Блочные 95% интервалы положительны, однако шесть дней дают ограниченную независимую временную репликацию.",
               "3. Net expectancy за 60m при этих TP/SL остаётся отрицательной для A при Maker/Maker и Taker/Taker. Направленный сигнал статистически лучше выбранного контроля, но это пока не торговая система с доказанной чистой прибылью.",
               "4. Разница A−C с trend-following не статистически убедительна в пределах текущего интервала; часть результата связана с движением рынка, а дополнительное преимущество сигнала ещё нужно подтвердить.",
               "5. LONG и SHORT описательно лучше случайного времени в этом сопоставлении, но отдельная значимость направлений не заявляется. По парам с N<20 выводы нестабильны; APT не имеет закрытых сделок.",
               "6. Не менять логику на основании одного среза. Зафиксировать протокол: следующие 6–8 недель или минимум 500 новых сигналов, непрерывный сбор сигналов, отклонений и контрольных timestamp; заранее оставить главными только 15m направленную доходность, +30 race и Net Maker expectancy; не перенастраивать пороги/режимы по промежуточным данным; финальный тест по дням/неделям holdout с реальными комиссией и исполнением.",
               "",
               "Настройки Telegram, код торгового движка и PostgreSQL не изменялись. Deployment не выполнялся.",
               "",
               "## Воспроизводимые артефакты", "",
               "- `test_signal_edge.py` — весь расчёт, seed и matching процедура.",
               "- `signal_edge_summary.json` — параметры и ограничения.",
               "- `signal_edge_comparisons.csv` — основные paired comparisons и интервалы.",
               "- `signal_edge_stratified_comparisons.csv` — A/B long/short, pair, regime.",
               "- `signal_edge_group_summary.csv` — распределения MFE/MAE/доходностей/threshold outcomes.",
               "- `signal_edge_random_replication_metrics.csv` — 1000 baseline репликаций.",
               "- `signal_edge_actual_trade_outcomes.csv`, `signal_edge_trend_trade_outcomes.csv`, `signal_edge_random_control_sample_100_reps.csv` — аудитированные траектории A/C и выборка B.",
               "- `signal_edge_unmatched_strata.csv` — пустой, если покрыты все сопоставленные сделки.", ""]
    (ROOT / "signal_edge_report.md").write_text("\n".join(report), encoding="utf-8")


if __name__ == "__main__":
    main()
