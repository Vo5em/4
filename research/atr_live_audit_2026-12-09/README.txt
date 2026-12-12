Start: report.html — standalone Russian report; all 39 charts embedded, no CDN.
trades.csv / features.json: 37 executed trades, DB fields and explicit derived bounds.
geometry_checks.csv: 370 original/applied parameter rows.
checks.json: 1369 per-trade checks. summary.json: metrics and 15-pair summary.
exit_replay.json: all branches of five fixed same-entry exit models, NOT full signal replay.
protocol.json: fixed hypotheses and chronological split/embargo.
test_results.txt: 7 research tests, including a reproducer of the existing MFE checkpoint defect.
source_reference: source copied read-only from VPS. It was never executed on VPS by this audit.
database_snapshot*.json, lifecycle.json, journals: frozen read-only evidence.
inputs: prior fixed-bps snapshot and reset receipt, used only for comparison/provenance.
candles: public Bybit linear 1m/5m OHLC, fixed cutoff; no gaps in 30 series.
Reproduce calculations (requires numpy/scipy/matplotlib):
research/level_audit_2026-11-29/analysis_env/Scripts/python.exe research/atr_live_audit_2026-12-09/analyze.py
.../python.exe research/atr_live_audit_2026-12-09/test_audit.py
.../python.exe research/atr_live_audit_2026-12-09/build_report.py
The test reproducer imports local script classes; protected production sources are unchanged.
No credentials, exchange private requests, production migrations or service controls are included.
Capture scripts are read-only but do not rerun them to reproduce a frozen result.
