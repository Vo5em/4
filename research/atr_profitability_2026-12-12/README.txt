Start: report.html — two-part standalone Russian report; 10 embedded charts.
summary_ru.txt — short standalone conclusions and three priority actions.
all_ATR_trades.csv / study_features.json — all 65 frozen ATR trades; 15-pair table in pair_comparison.csv.
all_model_metrics.csv — complete metric ranges, fees/slippage sensitivity for every finite model.
model_comparison.csv — all/development/holdout/new-since-audit split.
study_summary.json / supplement.json — full outcomes, robustness, category effects and exposure limits.
replay_results.json.gz — per-trade worst/best OHLC path outcomes and explicit unresolved flags.
protocol.json — hypotheses fixed before new fits; no external preregistration claim.
old_control.json — 109 old fixed-bps entries; different signal regime, never used in ATR fitting.
inputs/history_union.json — 1217 historical entries consulted separately; not mixed with 65 ATR fits.
source_reference — read-only source copied from VPS, not modified production files.
database_snapshot*.json, lifecycle.json, journals, case_76166_journal.json — frozen read-only evidence.
candles and old_control_candles — cached public OHLC, including extended post-Exit trajectories.
14 local research tests pass. They do not prove profitability or true exchange fills.

Reproduce locally, using Python with numpy/scipy/matplotlib/requests:
python prepare_features.py
python study.py
python supplement.py
python old_control.py  (cached data included; do not refetch unless intentionally refreshing)
python test_research.py
python report.py
python package.py
Existing local interpreter: research/level_audit_2026-11-29/analysis_env/Scripts/python.exe
Capture scripts are read-only but intentionally not rerun for a frozen result.

Model limitations: fixed observed Entry tape; finite OHLC path-envelope, not tick/orderbook replay;
intrabar order and partial entry minute uncertain; unresolved never forcibly closed;
funding not charged by current virtual model; timestamps local vs exchange differ;
maker assumptions not queue-confirmed; independent signals and portfolio substitutions unknown.
One-OPEN-per-pair gate and minute-close liquidation equity are separate sensitivity calculations.
No production DB changes, deployment, bot restart or online trading logic executed.
