"""Validate deliverables and archive research artifacts only."""
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlparse,unquote
import json,hashlib,gzip,zipfile,subprocess,re
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[1]
class Parser(HTMLParser):
    def __init__(self):super().__init__();self.links=[];self.ids=[];self.images=[];self.tables=0
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if 'id' in a:self.ids.append(a['id'])
        if tag=='a':self.links.append(a.get('href',''))
        if tag=='img':self.images.append(a['src'])
        if tag=='table':self.tables+=1
def main():
    read=lambda p:json.loads((OUT/p).read_text(encoding='utf-8'))
    s=read('summary.json');f=read('features.json');doc=(OUT/'report.html').read_text(encoding='utf-8');p=Parser();p.feed(doc)
    assert len(set(p.ids))==len(p.ids);assert len(p.images)==39;assert all(x.startswith('data:image/png;base64,') for x in p.images)
    assert len([x for x in p.ids if x.startswith('trade')])==37
    missing=[]
    for link in p.links:
        u=urlparse(link)
        if u.scheme or u.netloc:continue
        if u.path and not (OUT/unquote(u.path)).exists():missing.append(link)
        if not u.path and u.fragment:assert u.fragment in p.ids,link
    assert not missing,missing
    assert len(s['pairs'])==15 and s['checks']==1369 and not s['failed_checks']
    assert 'Ran 7 tests' in (OUT/'test_results.txt').read_text() and (OUT/'test_results.txt').read_text().rstrip().endswith('OK')
    assert s['snapshot']['read_only']=='on'
    candles=[]
    for path in (OUT/'candles').glob('*.gz'):
        d=json.loads(gzip.decompress(path.read_bytes()));rows=d['candles'];step=d['manifest']['interval_minutes']*60000
        assert all(b[0]-a[0]==step for a,b in zip(rows,rows[1:]));assert rows[-1][0]+step<=int(__import__('datetime').datetime.fromisoformat(s['snapshot']['snapshot_at']).timestamp()*1000)
        candles.append({'file':path.name,'rows':len(rows),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
    assert len(candles)==30
    changed=subprocess.run(['git','diff','--name-only'],cwd=ROOT,capture_output=True,text=True,check=True).stdout.splitlines();assert not changed,changed
    summary='''Аудит ATR False Breakout. Снимок 09.12.2026 01:44:48 UTC / 04:44:48 МСК.
37 CLOSED, 15 побед, 22 поражения. WR 40.54%, PF 0.8495.
Gross +7.73192791, комиссии 19.98560692, Net -12.25367901 USDT.
1369 проверок арифметики/геометрии/Entry/учёта без расхождений; 15 эталонов ATR пересчитаны независимо.
5 сделок с TP>=100 или SL>=60 bps объясняются исходными коэффициентами пары и ATR scale.
Подтверждён дефект диагностики: MFE/MAE без торгового события остаются в RAM, рестарт может потерять экстремум.
Реальный пример NEAR #73245: DB MFE=0, полностью внутренние 1m свечи подтверждают 74.10 bps.
22 убытка: рыночный MFE достиг 25/50/75/90/95% TP в 12/5/1/0/0 случаях.
Четыре ограниченные TP/SL-гипотезы: ни одна не даёт положительного результата на 13 holdout сделках.
Maker/Maker — условная модель LastPrice, без подтверждения лимитного исполнения очередью.
Индивидуальные точные TP/SL не рекомендованы: 7 пар без сделок, остальные n=1..15.
Отчёт report.html включает все 37 карточек/графиков, формулы, все 15 пар и ограничения replay.
Production DB, настройки, исходники бота, служба и VPS не изменялись. Только SELECT и чтение файлов/журналов.
'''
    (OUT/'summary_ru.txt').write_text(summary,encoding='utf-8')
    readme='''Start: report.html — standalone Russian report; all 39 charts embedded, no CDN.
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
'''
    (OUT/'README.txt').write_text(readme,encoding='utf-8')
    qa={'html_local_links_missing':missing,'trade_cards':37,'embedded_charts':len(p.images),'tables':p.tables,'candle_series':candles,'research_tests':7,'geometry_execution_checks':s['checks'],'confirmed_diagnostic_defect_reproduced':True,'visual_QA':['equity/scale','excursion distribution','NEAR 73245 candlestick card'],'browser_visual_QA':False,'protected_tracked_files_modified':changed,'production_changes':False,'limitations':['No full historical ticker/orderbook stream','No exact queue maker-fill simulation','First/last minute uncertainty and local/exchange clock difference','MFE checkpoints lost across restart','Holdout only 13 trades','No full signal or portfolio backtest']}
    (OUT/'artifact_checks.json').write_text(json.dumps(qa,ensure_ascii=False,indent=2),encoding='utf-8')
    files={str(x.relative_to(OUT)).replace('\\','/'):{'bytes':x.stat().st_size,'sha256':hashlib.sha256(x.read_bytes()).hexdigest()} for x in OUT.rglob('*') if x.is_file() and '__pycache__' not in str(x) and x.name not in ['manifest.json','bundle_receipt.json']}
    (OUT/'manifest.json').write_text(json.dumps(files,ensure_ascii=False,indent=2),encoding='utf-8')
    archive=ROOT/'research/atr_live_audit_2026-12-09_bundle.zip'
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for x in OUT.rglob('*'):
            if x.is_file() and '__pycache__' not in str(x) and x.name!='bundle_receipt.json':z.write(x,OUT.name+'/'+str(x.relative_to(OUT)))
    with zipfile.ZipFile(archive) as z:assert z.testzip() is None
    receipt={'path':str(archive),'bytes':archive.stat().st_size,'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'CRC_verified':True}
    (OUT/'bundle_receipt.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps(receipt))
if __name__=='__main__':main()
