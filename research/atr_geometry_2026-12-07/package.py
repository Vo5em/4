"""Local artifact verification/packaging. No remote operations."""
from analyze import *
import shutil,zipfile,platform
from html.parser import HTMLParser
from urllib.parse import urlparse,unquote
from importlib.metadata import version
README='''Исследование полной ATR-геометрии False Breakout, 07.12.2026

Начните с report.html. conversion.html — все180 пересчётов (10 активных
и2 dormant геометрических поля ×15 пар) и локальный калькулятор.
shadow_plan.html — проект будущего независимого виртуального теста.
HTML и изображения работают без сервера и доступа к сети; оставьте структуру
каталога. Калькулятор ничего не записывает в бот/биржу/PostgreSQL.

reference_ATR.csv — дневная/сигнальная/Entry медиана всех15 пар.
reference_candles_ATR.csv —4320 эталонных5m свечей с ATR/TR в цене и bps.
entry_ATR_all_history.csv —1217 исходных Entry, causal ATR и реальные параметры.
parameter_conversion.csv — исходные bps, R, k, текущие эквиваленты A/B/C,
альтернативные signal/UTC знаменатели. Числа до округления tick.
quantization.csv — идеальные/округлённые P1/P2/TP/SL для обеих сторон.
current_risk.csv — сопоставимый риск при750USDT номинала, не прогноз прибыли.
JSON содержит полные распределения и доказательства происхождения.

Источники и дата:
current_snapshot.json — READ ONLY repeatable-read cryptobase от07.12.2026
01:46:12.039720UTC.109 CLOSED в живой БД на этом срезе.
history_union.json —1217 уникальных закрытий из исторических PostgreSQL
снимков/предсбросной копии и старой пользовательской CSV, без конфликтов.
history_sources.json — происхождение/SHA и ограничения охвата.
inputs — неизменённые копии трёх исторических DB snapshots для восстановления
настроек, trade_levels.py для точной Decimal-квантизации и старого CSV.
CSV не содержит strategy_metadata, поэтому scenario timestamp/P1/P2 для
таких строк не выдумывались. Старые records не переписаны.
candles — публичные Bybit linear5m OHLC, непрерывные, только закрытые
до07.12.2026 01:45UTC. Манифест содержит SHA, источник, tickSize/minNotional.
Рабочие market_prices устарели и не подменяют текущие закрытые candles.

Ключевые ограничения:
День+160Net не установлен однозначно. Ближайший —30.11МСК,+139.03852722,
82 CLOSED; UTC,+108.78605255,73 CLOSED. Это условная калибровка единиц,
не подтверждённый искомый эталон и не оптимальная настройка.
R известен лишь после30.11 21:00UTC. Более ранние расчёты ex-post,
не out-of-time backtest. Прибыльный выбор дня сам создаёт selection bias.
Signal median относится только к сохранённым исполненным сценариям.
Поток всех отказов/WallTracker/L2 отсутствует. Финансовая выгода/частота/DD
новых B/C неизвестны. Пересчёт старых Entry не выдан за replay.
Текущая конфигурация A не идентична всей старой истории:600s тогда не было,
а для CSV часть настроек неизвестна. Фактический Net показан раздельно
по reset-эпохам, не искусственной общей кривой баланса.

Воспроизведение локально:
Сохранённые inputs/candles/union достаточны для пересчёта анализов.
Python + numpy,pandas,matplotlib; versions в environment.json.
Из корня исходного проекта:
research/level_audit_2026-11-29/analysis_env/Scripts/python.exe
research/atr_geometry_2026-12-07/analyze.py
Затем тем же Python последовательно quantization.py, report.py, tests.py.
Скрипты используют каталог своего файла. В архиве сохранены fallback inputs
для source_config и Decimal-калькулятора; полная проверка неизменности
production source hashes требует исходного repo, который в архив не включён.
Не запускайте capture.py/fetch_candles.py/inventory.py для воспроизведения
этого frozen среза: они получают другой момент данных или источники.
Не запускайте inputs/*.py как торговое приложение.
geometry.py — изолированный immutable прототип, НЕ integration в бота.
tests.py:11 проверок ATR/causality/accounting/ratio/freeze/restart/ticks/SHA.
check_calculator.cjs:225 numeric cases,15 пар,3 модели, invalid inputs;
Node minimal DOM, не браузерный screenshot-тест.4 scientific figures просмотрены.
Ни deployment, ни миграция, ни restart, ни изменение параметров не выполнялись.

Архив содержит частную историю торговли; не предназначен для публикации.
Полноценной pg_dump backup в нём нет. .env, паролей и SSH-ключей нет.
manifest.json — SHA256 файлов, bundle_receipt.json — размер/SHA ZIP и CRC.
'''
class Links(HTMLParser):
    def __init__(self):super().__init__();self.refs=[]
    def handle_starttag(self,tag,attrs):
        for key,value in attrs:
            if key in ['href','src'] and value:self.refs.append(value)
def main():
    inp=OUT/'inputs';inp.mkdir(exist_ok=True)
    for path in ['research/level_audit_2026-11-29/database_snapshot_20261129T171515283083Z.json','research/normalization_2026-11-30/database_snapshot_20261130T114557243619Z.json','research/audit7d_2026-12-03/database_snapshot_20261203T113502Z.json']:
        shutil.copyfile(ROOT/path,inp/path.replace('/','__'))
    shutil.copyfile(ROOT/'script/trade_levels.py',inp/'trade_levels.py')
    csv=Path('C:/Users/Egor/Downloads/virtual_trades.csv')
    if csv.exists():shutil.copyfile(csv,inp/'old_virtual_trades.csv')
    (OUT/'README.txt').write_text(README,encoding='utf-8');(OUT/'.gitignore').write_text('__pycache__/\n*.zip\n',encoding='utf-8')
    refs=read('references.json');btc=next(r for r in refs if r['symbol']=='BTCUSDT')
    summary=f'''Полная ATR-геометрия: результат исследования07.12.2026

Календарный день+160USDT однозначно не установлен в доступной истории.
Ближайший:30.11.2026МСК,82 CLOSED,49/33,Net+139.03852722USDT.
По UTC тот же календарный день:73 CLOSED,Net+108.78605255.
Это условный эталон единиц. Требуется уточнение исходного дня, если+160
относилось к другой утраченной истории, часовому поясу или величине.

Все15 пар: восстановлены снимки настроек до/внутри/после дня, рассчитан
ATR14/RMA на закрытых5m свечах и перед всеми1217 доступными Entry.
Дневная медиана выбрана первичной без выбора по последующей прибыли.
Signal median смещена отбором состоявшихся сделок; у NEAR её нет.
Параметры P1/P2/TP/SL подтверждены самими сохранёнными сделками, прочие
пороги — совпадающими snapshots; полного непрерывного журнала изменений нет.

Единое правило: k_j=bps_j/R; B_j=k_j*ATR_now_bps.
C_j=bps_j*clip(ATR_now_bps/R,0.5,2). Границы — иллюстрация, не оптимум.
Один scale на все10 активных геометрических параметров, включая кластер
Trendln/зоны/подтверждение;12 полей с dormant V3, который не включается.
Параметры immutable от создания сценария через PENDING/Entry/restart.
Равенство номинальных bps-отношений не гарантирует равенство фактических
расстояний после tick, разных price anchors и изменения ATR до Entry.

BTC R={btc['reference']:.5f}bps, ATR последней свечи={btc['current_atr']:.5f}bps,
scale={btc['scale_B']:.5f}: SL30→{30*btc['scale_B']:.5f}bps.
При750USDT nominal loss+maker fees≈2.79→{750*(30*btc['scale_B']+7.2)/10000:.5f}USDT.
ADA tick≈7.84bps: P1_B≈15.90bps округляется≈23.51bps (+47.9%).
В экстремальной волатильности B может многократно увеличить денежный риск;
C его ограничивает, но теряет ATR-инвариантность вне границ.

PnL/fees/DD фактической истории посчитаны раздельно по reset-эпохам.
PnL/частота/DD новых B/C НЕ восстановлены: нет полного L2/Scanner replay.
Финансовое преимущество адаптации не доказано. Подготовлен независимый
виртуальный shadow-протокол A/B/C, но он не внедрён и не запущен.

11 локальных тестов пройдены,225 случаев калькулятора пройдены.
Рабочий код, БД, настройки и VPS не изменялись. Deployment/restart не было.
'''
    (OUT/'summary_ru.txt').write_text(summary,encoding='utf-8')
    save('environment.json',{'python':sys.version,'platform':platform.platform(),'libraries':{k:version(k) for k in ['numpy','pandas','matplotlib']}})
    missing=[]
    for p in OUT.glob('*.html'):
        parser=Links();parser.feed(p.read_text(encoding='utf-8'))
        for ref in parser.refs:
            u=urlparse(ref)
            if not u.scheme and not u.netloc and u.path and not (p.parent/unquote(u.path)).exists():missing.append([p.name,ref])
    assert not missing,missing
    assert 'Ran 11 tests' in (OUT/'test_results.txt').read_text(encoding='utf-8-sig') and '\nOK' in (OUT/'test_results.txt').read_text(encoding='utf-8-sig')
    save('artifact_checks.json',{'local_links_missing':missing,'HTML_pages':3,'pairs':15,'parameter_rows':180,'trade_entries':1217,'reference_candles':4320,'research_tests':11,'calculator_tests':read('calculator_test_results.json'),'figure_visual_review':'All4 scientific plots inspected','warning':'No alternative-signal financial backtest claimed'})
    files=[p for p in OUT.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix not in ['.zip','.pyc'] and p.name not in ['manifest.json','bundle_receipt.json']]
    save('manifest.json',{'files':[{'path':p.relative_to(OUT).as_posix(),'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in sorted(files)]});files.append(OUT/'manifest.json')
    dest=OUT/'atr_geometry_bundle.zip'
    with zipfile.ZipFile(dest,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for p in sorted(files):z.write(p,p.relative_to(OUT).as_posix())
    with zipfile.ZipFile(dest) as z:assert z.testzip() is None;count=len(z.namelist())
    receipt={'archive':dest.name,'bytes':dest.stat().st_size,'sha256':hashlib.sha256(dest.read_bytes()).hexdigest(),'CRC':'PASS','members':count,'production_changed':False};save('bundle_receipt.json',receipt);print(json.dumps(receipt))
if __name__=='__main__':main()
