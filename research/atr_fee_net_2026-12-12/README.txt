Start report.html: standalone Russian report; 8 embedded scientific figures.
summary_ru.txt: exact headline results and their validation limits.
pair_configuration.csv: 15 pairs, selected fee4/fee7.2 coefficients, individual vs shared fallback flag.
model_comparison.csv: selected full/forward configurations, both fee models, complete metrics.
search_records.csv: every searched scope/cell with both fee models and first-passage uncertainty.
first_passages.csv: first possible and definite passage times of every evaluated barrier, not only winner.
local_extrema.csv and movements.json: declared-window movements, extrema times and chronology.
trades65.csv / inputs/trades65.json: unchanged fixed 65-trade cohort from previous study.
selected_outcomes.json.gz: exact per-trade cases for chosen configurations.
ticks/*.npz: timestamp/price-change data plus first prints at declared query starts; preserves first-passage.
ticks/*.json and tick_manifest.json: source/coverage/SHA/CRC details.
candles/*.gz: closed minute fallback to fixed cutoff 2026-12-11 23:09 UTC.
Raw daily archives (981 MB) remain separately at research/market_archive_cache, not duplicated in this zip.
230 selected trade-model cases independently validated by scanning raw CSV, without record compression.
18 research tests pass. No production source, DB, fee configuration or VPS changes.

Reproduce on supplied filtered data, no network/DB needed:
python optimize.py
python movement.py
python tables.py
python test_analysis.py
python report.py
python package.py
Python requires numpy/pandas/scipy/matplotlib/requests. Existing local environment:
research/level_audit_2026-11-29/analysis_env/Scripts/python.exe
validate_raw.py additionally requires raw archives or a deliberate public-data re-download with acquire_ticks.py.
acquire_minutes.py is only for deliberate refresh; no online trading code exists here.

Primary fee4 is entry 2bp on initial N plus exit 2bp on exit notional. fee7.2 is 3.6+3.6bp.
Exact flat roundtrip fees on initial notional are a separate convention sensitivity.
Ideal barrier fill and first observed public-print fill are different models; neither proves maker queue fill.
No funding included. Unknown outcomes never forced closed or silently assigned zero.
Historical maxima use full-sample fit and are not future-proof profitability estimates.
Forward historical holdout was already observed in earlier research; no new blinded validation claim.
Same Entry tape is conditional, not a full signal/portfolio replay. One-OPEN gate is a separate sensitivity.
