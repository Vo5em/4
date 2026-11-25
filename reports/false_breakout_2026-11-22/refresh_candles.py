from pathlib import Path
import importlib.util, gzip, csv
p=Path('reports/false_breakout_2026-11-22/reconstruct_false_breakouts.py')
spec=importlib.util.spec_from_file_location('recon',p); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
trades,recon=m.load_trades()
cache=m.read_candles(m.OUT/'bybit_linear_1m_candles.csv.gz')
# fetch current export range from Bybit, then merge with the archived candle cache
fresh,stats=m.fetch_candles(trades)
merged={}
for sym in set(cache)|set(fresh):
    rows={x['start_ms']:x for x in cache.get(sym,[])}
    rows.update({x['start_ms']:x for x in fresh.get(sym,[])})
    merged[sym]=[rows[k] for k in sorted(rows)]
m.write_candles(merged)
print('merged cached and fresh candles', {s:len(v) for s,v in merged.items()})
