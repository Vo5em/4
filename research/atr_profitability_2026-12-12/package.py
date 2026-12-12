"""Validate research artifacts and create a self-contained review bundle."""
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlparse,unquote
import json,gzip,hashlib,zipfile,subprocess,csv,platform
from importlib.metadata import version
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
class Inspect(HTMLParser):
    def __init__(self):super().__init__();self.ids=[];self.links=[];self.images=[];self.tables=[];self.row=None;self.table=None
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if 'id' in a:self.ids.append(a['id'])
        if tag=='a':self.links.append(a.get('href',''))
        if tag=='img':self.images.append(a['src'])
        if tag=='table':self.table=[]
        if tag=='tr':self.row=0
        if tag in ['td','th'] and self.row is not None:self.row+=1
    def handle_endtag(self,tag):
        if tag=='tr':self.table.append(self.row);self.row=None
        if tag=='table':self.tables.append(self.table);self.table=None
def main():
    load=lambda name:json.loads((OUT/name).read_text(encoding='utf-8'));s=load('study_summary.json');rr=load('study_features.json');protocol=load('protocol.json')
    parser=Inspect();parser.feed((OUT/'report.html').read_text(encoding='utf-8'))
    assert len(parser.ids)==len(set(parser.ids));assert len(parser.images)==10
    assert all(len(set(t))==1 for t in parser.tables),[t for t in parser.tables if len(set(t))!=1]
    missing=[]
    for link in parser.links:
        u=urlparse(link)
        if u.scheme or u.netloc:continue
        if u.path and not (OUT/unquote(u.path)).exists():missing.append(link)
        if not u.path and u.fragment:assert u.fragment in parser.ids,link
    assert not missing,missing
    assert len(rr)==65 and len(s['pairs'])==15 and s['grid_size']==48 and not s['failed_geometry_checks']
    assert s['geometry_checks']==2405 and s['snapshot']['read_only']=='on'
    assert sum(r['n'] for r in s['pairs'])==65
    assert all(r['historical_best'] is None for r in s['pairs'] if r['n']<3)
    assert sum(v['actual']['n'] for v in s['categories'].values())==65
    assert 'Ran 14 tests' in (OUT/'test_results.txt').read_text() and (OUT/'test_results.txt').read_text().rstrip().endswith('OK')
    changed=subprocess.run(['git','diff','--name-only'],cwd=ROOT,capture_output=True,text=True,check=True).stdout.splitlines();assert not changed,changed
    prior=load('inputs/prior_ATR_features.json');assert len(prior)==37;assert len({r['id'] for r in rr}-{r['id'] for r in prior})==28
    series=[]
    for p in (OUT/'candles').glob('*.gz'):
        d=json.loads(gzip.decompress(p.read_bytes()));rows=d['candles'];step=d['manifest']['interval_minutes']*60000
        assert all(b[0]-a[0]==step for a,b in zip(rows,rows[1:]));assert rows[-1][0]+step<=int(__import__('datetime').datetime.fromisoformat(s['snapshot']['snapshot_at']).timestamp()*1000)
        series.append({'file':p.name,'rows':len(rows),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
    assert len(series)==30
    pairs=[]
    for r in s['pairs']:
        hist=r['historical_replay'];h=r['forward_holdout'];pairs.append({'symbol':r['symbol'],'n':r['n'],'current_TP_ATR_price_median':r['current_TP_ATR_median'],'current_SL_ATR_price_median':r['current_SL_ATR_median'],'MFE_ATR_lower_median':r['MFE_ATR_median_lower'],'MAE_ATR_lower_median':r['MAE_ATR_median_lower'],'actual_net':r['actual']['net'],'actual_WR':r['actual']['WR'],'historical_best_in_sample':r['historical_best'],'in_sample_alt_net_lower':hist['lower']['net'] if hist else None,'in_sample_alt_WR':hist['lower']['WR'] if hist else None,'forward_model':r['forward_model'],'forward_is_global_fallback':r['forward_is_global_fallback'],'holdout_n':r['holdout_n'],'holdout_net_known_lower':h['lower']['net'],'holdout_unknown':h['unknown'],'status':r['status']})
    with (OUT/'pair_comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=pairs[0]);w.writeheader();w.writerows(pairs)
    readme='''Start: report.html — two-part standalone Russian report; 10 embedded charts.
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
'''
    (OUT/'README.txt').write_text(readme,encoding='utf-8')
    checks={'read_only_snapshot':True,'production_changes':False,'protected_tracked_file_changes':changed,'closed_ATR_trades':65,'pairs':15,'grid_combinations':48,'fully_determined_grid_combinations':45,'geometry_execution_checks':2405,'research_tests_passed':14,'embedded_charts':len(parser.images),'HTML_tables':len(parser.tables),'HTML_row_columns_consistent':True,'missing_links':missing,'public_candle_series':series,'visual_review':['price excursion plots','joint TP/SL heatmaps','case BTC 76166'],'browser_rendering_verified':False,'Python':platform.python_version(),'libraries':{k:version(k) for k in ['numpy','scipy','matplotlib','requests']},'honesty_checks':['No forced exit at original Exit','One unresolved BTC marked explicitly','No full-signal replay claim','Pair full-fit positives separated from forward holdout losses','OHLC envelope not claimed as guaranteed ticker fill bounds','No hidden historical mixing']}
    (OUT/'artifact_checks.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf-8')
    paths=[p for p in OUT.rglob('*') if p.is_file() and '__pycache__' not in str(p) and p.name not in ['manifest.json','bundle_receipt.json','package_log.txt']]
    manifest={str(p.relative_to(OUT)).replace('\\','/'):{'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in paths}
    (OUT/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    archive=ROOT/'research/atr_profitability_2026-12-12_bundle.zip'
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for p in paths+[OUT/'manifest.json']:z.write(p,OUT.name+'/'+str(p.relative_to(OUT)))
    with zipfile.ZipFile(archive) as z:assert z.testzip() is None
    receipt={'path':str(archive),'bytes':archive.stat().st_size,'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'CRC_verified':True};(OUT/'bundle_receipt.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps(receipt))
if __name__=='__main__':main()
