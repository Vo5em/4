"""Artifact and invariants QA; compact review archive includes filtered ticks."""
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlparse,unquote
from datetime import datetime,timezone
import json,gzip,hashlib,zipfile,subprocess,csv
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
class Inspect(HTMLParser):
    def __init__(self):super().__init__();self.ids=[];self.links=[];self.images=[];self.tables=[];self.table=None;self.row=None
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
    load=lambda n:json.loads((OUT/n).read_text(encoding='utf-8'));d=load('results.json');r=load('inputs/trades65.json');ref=load('inputs/reference.json');manifest=load('tick_manifest.json');raw=load('raw_validation.json');mov=load('movements.json')
    assert len(r)==65 and len({x['id'] for x in r})==65 and d['cohort_n']==65
    old=ROOT/'research/atr_profitability_2026-12-12/study_features.json'
    if old.exists():assert hashlib.sha256(old.read_bytes()).hexdigest()==hashlib.sha256((OUT/'inputs/trades65.json').read_bytes()).hexdigest()
    assert not d['actual_fee_validation_errors'];assert raw['passed'] and not raw['errors'] and raw['tested_trade_model_pairs']==230
    assert sum(x.get('available',False) for x in manifest['series'])==29;assert len(manifest['series'])==manifest['tasks'];assert not [x for x in manifest['series'] if x.get('error')]
    for m in manifest['series']:
        if not m.get('available'):continue
        p=OUT/'ticks'/(m['symbol']+m['day']+'.npz');assert hashlib.sha256(p.read_bytes()).hexdigest()==m['npz_sha256'];assert m['gzip_CRC_EOF'] and m['filter_version']==3
        day=int(datetime.fromisoformat(m['day']+'T00:00:00+00:00').timestamp()*1e6);assert day<=m['first_us']<=m['last_us']<day+86400*1e6
    for pp in d['pair_fits'].values():
        assert len(pp)==15
        for p in pp:
            if p['n']<3:assert p['full_fit'] is None and 'Недостаточно данных' in p['status']
    assert mov['tick_only_original_window_n']==58
    tests=(OUT/'test_results.txt').read_text();assert 'Ran 18 tests' in tests and tests.rstrip().endswith('OK')
    parsed=Inspect();parsed.feed((OUT/'report.html').read_text(encoding='utf-8'));assert len(parsed.ids)==len(set(parsed.ids));assert len(parsed.images)==8;assert all(len(set(t))==1 for t in parsed.tables),[t for t in parsed.tables if len(set(t))!=1]
    missing=[]
    for link in parsed.links:
        u=urlparse(link)
        if u.scheme or u.netloc:continue
        if u.path and not (OUT/unquote(u.path)).exists():missing.append(link)
        if not u.path and u.fragment:assert u.fragment in parsed.ids
    assert not missing,missing
    changed=subprocess.run(['git','diff','--name-only'],cwd=ROOT,capture_output=True,text=True,check=True).stdout.splitlines();assert not changed,changed
    # Cohort CSV contains the user-requested fixed inputs for all 65 trades.
    columns=['id','symbol','side','scenario_at','opened_at','closed_at','fill','atr_price','scale','tick','notional','tp','sl','exit','tp_bps','sl_bps','current_tp_ATR_price','current_sl_ATR_price','entry_fee','exit_fee','profit_usdt','duration_minutes']
    with (OUT/'trades65.csv').open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=columns,extrasaction='ignore');w.writeheader();w.writerows(r)
    readme='''Start report.html: standalone Russian report; 8 embedded scientific figures.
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
'''
    (OUT/'README.txt').write_text(readme,encoding='utf-8')
    qa={'cohort':65,'same_previous_cohort':True,'pairs':15,'research_tests':18,'independent_raw_csv_cases':230,'raw_csv_errors':[],'downloaded_raw_archive_bytes':sum(x.get('bytes',0) for x in manifest['series']),'available_tick_days':29,'tick_only_original_trade_n':58,'figures':len(parsed.images),'HTML_tables':len(parsed.tables),'HTML_column_counts_consistent':True,'missing_local_links':missing,'visual_review':['pair MFE/MAE CDF','two-fee Net heatmaps','NEAR74614 first-stop/later-TP example','configuration Net chart'],'browser_rendering_verified':False,'protected_tracked_files_modified':changed,'production_changes':False,'fee7.2_validation_errors':d['actual_fee_validation_errors'],'limitations':['Ideal barrier fills unconfirmed by maker queue','7 original trade trajectories use minute fallback','First partial minute and equal-timestamp ordering uncertainty retained','Forward unknown outcomes disclosed','Full-sample 15-pair fitted profits are overfit estimates','Funding not included','Raw daily archives retained separately, filtered data included']}
    (OUT/'artifact_checks.json').write_text(json.dumps(qa,ensure_ascii=False,indent=2),encoding='utf-8')
    paths=[p for p in OUT.rglob('*') if p.is_file() and '__pycache__' not in str(p) and p.name not in ['manifest.json','bundle_receipt.json','package_log.txt']]
    hashes={str(p.relative_to(OUT)).replace('\\','/'):{'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in paths}
    (OUT/'manifest.json').write_text(json.dumps(hashes,ensure_ascii=False,indent=2),encoding='utf-8')
    archive=ROOT/'research/atr_fee_net_2026-12-12_bundle.zip'
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for p in paths+[OUT/'manifest.json']:z.write(p,OUT.name+'/'+str(p.relative_to(OUT)))
    with zipfile.ZipFile(archive) as z:assert z.testzip() is None
    receipt={'path':str(archive),'bytes':archive.stat().st_size,'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'CRC_verified':True};(OUT/'bundle_receipt.json').write_text(json.dumps(receipt,indent=2));print(json.dumps(receipt))
if __name__=='__main__':main()
